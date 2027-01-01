/**
 * Earth Intelligence Platform — shared Gemma 4 client (gemma.js)
 * ==============================================================
 * One place that talks to Gemma 4, used by Treeko (Forest Eyes), Aqua (River Eyes)
 * and the Hazard Lens. Server-side only: keys come from the .env file.
 *
 * Providers, tried in this order:
 *   1. Amazon Bedrock  (Gemma 4)  — if BEDROCK_API_KEY and BEDROCK_MODEL_ID are set
 *   2. Gemini API      (Gemma 4)  — GEMINI_API_KEYS (or GEMINI_API_KEY) + GEMMA_MODELS
 *   3. Gemini API      (Gemini)   — only if GEMINI_FALLBACK_MODEL is set
 * Gemma 4 on the free Gemini API often answers "500", hangs or refuses at random, so every
 * attempt is time-capped and retried inside one overall budget. Every answer reports which
 * provider/model produced it, so the UI can be honest about it.
 *
 * Several Google keys (GEMINI_API_KEYS=key1,key2,key3): every Gemini attempt is sent with all
 * of them at the same time, the first good answer is used and the slower ones are cancelled
 * (raceKeys). A key that hits its quota (429) is skipped for that model until Google's retry
 * time; a rejected key (401/403/invalid) is skipped for KEY_REJECTED_REST_MS. Racing makes
 * answers faster and keeps the chat working when one key is down, but each question uses
 * quota on every key, so it does not add capacity.
 */
'use strict';

const GEMINI_API = 'https://generativelanguage.googleapis.com/v1beta/models/';
const RETRYABLE = new Set([429, 500, 502, 503, 504]);
const HEDGE_MS = Number(process.env.GEMMA_HEDGE_MS) || 15000; // start a 2nd Gemma attempt if the 1st is this slow
const KEY_REJECTED_REST_MS = 10 * 60 * 1000;

/** GEMINI_API_KEYS (comma-separated) plus GEMINI_API_KEY, without blanks or repeats. */
function geminiKeys() {
  const all = `${process.env.GEMINI_API_KEYS || ''},${process.env.GEMINI_API_KEY || ''}`.split(',');
  return [...new Set(all.map(k => k.trim()).filter(Boolean))];
}

const settings = () => ({
  geminiKeys: geminiKeys(),
  gemmaModels: (process.env.GEMMA_MODELS || 'gemma-4-26b-a4b-it,gemma-4-31b-it')
    .split(',').map(s => s.trim()).filter(Boolean),
  // Gemini backup models, comma-separated: each has its own free-tier quota, so a second one helps
  fallbacks: (process.env.GEMINI_FALLBACK_MODEL || '').split(',').map(x => x.trim()).filter(Boolean),
  bedrockKey: (process.env.BEDROCK_API_KEY || process.env.AWS_BEARER_TOKEN_BEDROCK || '').trim(),
  bedrockRegion: (process.env.BEDROCK_REGION || 'us-east-1').trim(),
  bedrockModel: (process.env.BEDROCK_MODEL_ID || '').trim(),
  attempts: Number(process.env.GEMMA_ATTEMPTS) || 3,
  // Each attempt is capped, and so is the whole call (the chat UIs give up at ~75 s).
  timeoutMs: Number(process.env.GEMMA_TIMEOUT_MS) || 35000,
  budgetMs: Number(process.env.GEMMA_BUDGET_MS) || 70000,
});

function httpError(status, message) {
  return Object.assign(new Error(message), { status });
}

const sleep = ms => new Promise(r => setTimeout(r, ms));

function buildPlan(cfg) {
  const plan = [];
  if (cfg.bedrockKey && cfg.bedrockModel) {
    plan.push(...Array(2).fill({ provider: 'bedrock', model: cfg.bedrockModel }));
  }
  if (cfg.geminiKeys.length) {
    // first model, then each other model once (so a hedged 2nd attempt uses a different model),
    // then the first model's remaining attempts
    const [first, ...others] = cfg.gemmaModels;
    if (first) {
      plan.push({ provider: 'gemini', model: first });
      for (const model of others) plan.push({ provider: 'gemini', model });
      plan.push(...Array(Math.max(0, cfg.attempts - 1)).fill({ provider: 'gemini', model: first }));
    }
    for (const model of cfg.fallbacks) plan.push({ provider: 'gemini', model, fallback: true });
  }
  return plan;
}

/** What the server is set up to use (for /api/health — never includes keys). */
function describe() {
  return buildPlan(settings())
    .filter((s, i, a) => a.findIndex(x => x.provider === s.provider && x.model === s.model) === i)
    .map(s => (s.fallback ? 'backup model' : `${s.provider === 'gemini' ? 'google-ai-studio' : s.provider}:${s.model}`));
}

/**
 * @param {object} req
 * @param {string} [req.system]    System prompt (prepended to the first user turn: Gemma has no system role)
 * @param {Array}  req.contents    Gemini-style contents: [{role:'user'|'model', parts:[{text}|{inline_data:{mime_type,data}}]}]
 * @param {object} [req.schema]    JSON schema → JSON answer
 * @param {number} [req.timeoutMs] Per-attempt timeout (raised to the configured minimum)
 * @returns {Promise<{text:string, model:string, provider:string}>}
 */
/**
 * jsonMode (with a schema): 'schema' = constrained decoding (default), 'prompt' = the schema is
 * only described in the prompt. GEMMA_JSON_MODE overrides it for every caller.
 */
async function generate({ system, contents, schema, timeoutMs, jsonMode } = {}, fetchImpl = fetch) {
  const cfg = settings();
  const plan = buildPlan(cfg);
  if (!plan.length) throw httpError(503, 'AI is not set up: add GEMINI_API_KEY (or a Bedrock key) to the server settings.');
  if (!Array.isArray(contents) || !contents.length) throw httpError(400, 'Nothing to send to the model.');

  const turns = withSystem(contents, system, schema);
  const deadline = Date.now() + cfg.budgetMs;
  const gemmaSteps = plan.filter(s => !s.fallback);
  const backups = plan.filter(s => s.fallback);
  // Keep 30 s of the budget for the backup, if there is one.
  const gemmaDeadline = deadline - (backups.length ? 30000 : 0);
  const perAttemptMs = Math.max(timeoutMs || 0, cfg.timeoutMs);
  const check = text => {
    // Gemma sometimes gets stuck repeating itself ("type-type-type-…"): count it as a failed attempt
    if (looksDegenerate(text)) throw Object.assign(new Error('Answer was stuck repeating itself'), { retry: true });
    // In 'prompt' JSON mode nothing forces valid JSON, so check it (constrained answers too: cheap)
    if (schema) {
      try { parseJson(text); } catch { throw Object.assign(new Error('Answer was not valid JSON'), { retry: true }); }
    }
    return text;
  };
  // Each key's answer is checked on its own, so a fast but broken answer cannot win the race.
  const call = (step, ms, signal) => (step.provider === 'bedrock'
    ? callBedrock(step.model, turns, cfg, ms, fetchImpl, signal).then(check)
    : raceKeys(cfg, step.model, (key, keySignal) =>
      callGemini(step.model, turns, schema, key, ms, fetchImpl, keySignal, process.env.GEMMA_JSON_MODE || jsonMode).then(check), signal));
  const answer = (step, text) => {
    // The backup model is reported generically: the UI only names Gemma models.
    const isGemma = step.model.startsWith('gemma');
    return { text, model: isGemma ? step.model : 'backup model', provider: step.provider === 'gemini' ? 'google-ai-studio' : step.provider, gemma: isGemma };
  };
  let lastErr;

  // 1. Gemma 4, hedged: Gemma on the free API sometimes hangs, so if an attempt has not answered
  //    after HEDGE_MS a second one starts next to it (at most 2 at once); the first good answer
  //    wins and the other is cancelled. A failure starts the next attempt straight away.
  if (gemmaSteps.length) {
    const result = await new Promise(resolve => {
      const running = new Set();
      const dead = new Set(); // models that failed for good (missing, bad request…)
      let next = 0, done = false, hedgeTimer = null;
      const finish = value => {
        if (done) return;
        done = true;
        clearTimeout(hedgeTimer);
        for (const c of running) c.abort();
        resolve(value);
      };
      const launch = () => {
        if (done) return;
        while (next < gemmaSteps.length && dead.has(gemmaSteps[next].model)) next++;
        const left = gemmaDeadline - Date.now();
        if (next >= gemmaSteps.length || left < 5000) { if (!running.size) finish(null); return; }
        const step = gemmaSteps[next++];
        const ctl = new AbortController();
        running.add(ctl);
        clearTimeout(hedgeTimer);
        hedgeTimer = setTimeout(() => { if (running.size < 2) launch(); }, HEDGE_MS);
        call(step, Math.min(perAttemptMs, left), ctl.signal).then(
          text => { running.delete(ctl); finish(answer(step, text)); },
          err => {
            running.delete(ctl);
            if (done) return;
            lastErr = err;
            console.warn(`[gemma] ${step.provider}:${step.model} failed (${err.upstreamStatus || err.name}: ${redactSecrets(String(err.message).slice(0, 120), cfg)})`);
            if (!isRetryable(err)) dead.add(step.model);
            setTimeout(launch, 300);
          });
      };
      launch();
    });
    if (result) return result;
  }

  // 2. Backup models, one after another, with whatever time is left
  for (const step of backups) {
    const left = deadline - Date.now();
    if (left < 5000) break;
    try {
      return answer(step, await call(step, Math.min(left, 20000)));
    } catch (err) {
      lastErr = err;
      console.warn(`[gemma] ${step.provider}:${step.model} failed (${err.upstreamStatus || err.name}: ${redactSecrets(String(err.message).slice(0, 120), cfg)})`);
      await sleep(300);
    }
  }
  if (lastErr && isKeyRejection(lastErr)) throw httpError(502, 'The AI key was rejected. Check the keys in the server settings.');
  if (lastErr?.upstreamStatus === 429) throw httpError(502, 'Too many AI requests right now (rate limit). Try again in a minute.');
  throw httpError(502, 'Gemma 4 could not answer right now. Please try again.');
}

const NETWORK_ERR_CODES = new Set([
  'ECONNRESET', 'ETIMEDOUT', 'ENOTFOUND', 'EAI_AGAIN', 'ECONNREFUSED',
  'UND_ERR_CONNECT_TIMEOUT', 'UND_ERR_SOCKET',
]);

/** Remove configured keys, Google AIza keys, and Bearer tokens before writing logs. */
function redactSecrets(text, cfg = settings()) {
  let out = String(text ?? '');
  for (const secret of [...(cfg?.geminiKeys || []), cfg?.bedrockKey || '']) {
    if (secret && secret.length >= 6) out = out.split(secret).join('[REDACTED]');
  }
  out = out.replace(/AIza[0-9A-Za-z_-]{10,}/g, '[REDACTED]');
  out = out.replace(/\bBearer\s+\S+/gi, 'Bearer [REDACTED]');
  return out;
}

const isRetryable = err => RETRYABLE.has(err?.upstreamStatus) || !!err?.retry ||
  err?.name === 'TimeoutError' || err?.name === 'AbortError' ||
  err instanceof TypeError || NETWORK_ERR_CODES.has(err?.code || err?.cause?.code);
// Google answers 400 "API key not valid" for a wrong key, 401/403 for a key without access
const isKeyRejection = err => err?.upstreamStatus === 401 || err?.upstreamStatus === 403 ||
  (err?.upstreamStatus === 400 && /api[ _-]?key/i.test(String(err?.message || '')));

// Keys that are resting: 'key' (rejected) or 'key|model' (that model's quota is used up) -> until (ms)
const keyRest = new Map();
const keyNo = (cfg, key) => cfg.geminiKeys.indexOf(key) + 1; // logs name keys "#1", "#2"…, never the key

function usableKeys(cfg, model) {
  const now = Date.now();
  const ok = cfg.geminiKeys.filter(k => !((keyRest.get(k) || 0) > now || (keyRest.get(`${k}|${model}`) || 0) > now));
  return ok.length ? ok : cfg.geminiKeys; // every key resting: try them all rather than none
}

function restKey(cfg, key, model, err) {
  if (isKeyRejection(err)) {
    keyRest.set(key, Date.now() + KEY_REJECTED_REST_MS);
    console.warn(`[gemma] key #${keyNo(cfg, key)} was rejected (HTTP ${err.upstreamStatus}); skipped for ${KEY_REJECTED_REST_MS / 60000} min`);
  } else if (err.upstreamStatus === 429) {
    const ms = Math.min(Math.max(err.retryAfterMs || 60000, 5000), 10 * 60 * 1000);
    keyRest.set(`${key}|${model}`, Date.now() + ms);
    console.warn(`[gemma] key #${keyNo(cfg, key)} hit its ${model} quota; skipped for that model for ${Math.round(ms / 1000)} s`);
  }
}

/**
 * Sends one attempt with every usable key at once. Resolves with the first good answer and
 * cancels the others; rejects only when every key failed, with the most telling error.
 * @param {(key:string, signal:AbortSignal) => Promise<string>} attempt
 */
function raceKeys(cfg, model, attempt, signal) {
  const keys = usableKeys(cfg, model);
  if (!keys.length) return Promise.reject(httpError(503, 'No AI keys configured.'));
  const started = Date.now();
  return new Promise((resolve, reject) => {
    const ctls = keys.map(() => new AbortController());
    const errors = [];
    let pending = keys.length, settled = false;
    const abortAll = () => ctls.forEach(c => c.abort());
    const settle = () => { settled = true; signal?.removeEventListener('abort', abortAll); };
    if (signal?.aborted) abortAll(); else signal?.addEventListener('abort', abortAll, { once: true });
    keys.forEach((key, i) => {
      Promise.resolve().then(() => attempt(key, ctls[i].signal)).then(text => {
        if (settled) return;
        settle();
        ctls.forEach((c, j) => { if (j !== i) c.abort(); }); // the slower keys are cancelled
        if (keys.length > 1) {
          console.log(`[gemma] ${model}: key #${keyNo(cfg, key)} answered first of ${keys.length} (${((Date.now() - started) / 1000).toFixed(1)} s)`);
        }
        resolve(text);
      }, err => {
        if (settled) return; // a slower key, cancelled after another one answered
        restKey(cfg, key, model, err);
        errors.push(err);
        if (--pending === 0) { settle(); reject(pickError(errors)); }
      });
    });
  });
}

/** The error that best describes a lost race: a model or quota problem rather than one bad key. */
function pickError(errors) {
  const notKey = errors.filter(e => !isKeyRejection(e));
  const pool = notKey.length ? notKey : errors;
  return pool.find(isRetryable) || pool[0];
}

/** True for answers stuck in a loop: words or phrases repeated back to back, or very little variety. */
function looksDegenerate(text) {
  const s = String(text || '');
  if (/(\b[a-z]{2,20}[\s,.;:-]+)\1{7,}/i.test(s)) return true;
  // a phrase three times in a row: "near-neutral, near-neutral, near-neutral"
  if (/([a-z][^\n]{10,80}?[\s,.;:-]+)\1{2,}/i.test(s)) return true;
  // other signs of the same failure: "enough-to-study-the-category-of-the", long runs of blanks
  // after a word (JSON indentation follows a newline, so it does not count)
  if (/\b[a-z]+(?:-[a-z]+){5,}/i.test(s) || /\S {12,}/.test(s)) return true;
  const words = s.toLowerCase().match(/[a-z]{2,}/g) || [];
  return words.length > 120 && new Set(words).size / words.length < 0.2;
}

/** Gemma has no system role: put the instructions (and the JSON contract) in the first user turn. */
function withSystem(contents, system, schema) {
  const header = [
    system,
    schema && `Reply with ONLY a JSON object (no markdown fences) matching this JSON schema:\n${JSON.stringify(schema)}`,
  ].filter(Boolean).join('\n\n');
  if (!header) return contents;
  const [first, ...rest] = contents;
  return [{ ...first, parts: [{ text: `${header}\n\n---\n\n` }, ...first.parts] }, ...rest];
}

/** Aborts on the caller's signal or after ms, whichever comes first. */
function timeoutSignal(ms, signal) {
  return signal ? AbortSignal.any([signal, AbortSignal.timeout(ms)]) : AbortSignal.timeout(ms);
}

async function callGemini(model, contents, schema, apiKey, timeoutMs, fetchImpl, signal, jsonMode) {
  // 'prompt' mode exists for Treeko: with the schema enforced (constrained decoding) Gemma 4 26B
  // looped in 7 of 8 test answers to "What is the soil profile?" ("slightly acidic to neutral,
  // slightly acidic to neutral, …"); asked for JSON in the prompt only, with Google's recommended
  // Gemma sampling, in 0 of 4. The Hazard Lens answered faster with the schema, so it keeps it.
  // The schema text is always in the prompt too (withSystem).
  const body = { contents };
  const isGemma = model.startsWith('gemma');
  // the Gemini backup keeps the schema unless GEMMA_JSON_MODE=prompt is set for everything
  const promptOnly = jsonMode === 'prompt' && (isGemma || process.env.GEMMA_JSON_MODE === 'prompt');
  if (promptOnly && isGemma) {
    // Minimal thinking: by default Gemma 4 wrote 1000-1500 hidden "thought" tokens first
    // (27-38 s per answer, and they count against maxOutputTokens); minimal answered in 6-7 s.
    body.generationConfig = { temperature: 1.0, topP: 0.95, topK: 64, maxOutputTokens: 2048, thinkingConfig: { thinkingLevel: 'minimal' } };
  }
  if (schema && !promptOnly) {
    body.generationConfig = { ...body.generationConfig, responseMimeType: 'application/json', responseJsonSchema: schema };
  }
  // Gemini backup: minimal "thinking" answers in ~2-3 s instead of 5-15 s
  if (model.startsWith('gemini')) {
    body.generationConfig = { ...body.generationConfig, thinkingConfig: { thinkingLevel: 'minimal' } };
  }
  // Every answer is capped (Aqua had no cap): long essays cost quota and are never needed here
  body.generationConfig = { maxOutputTokens: 4096, ...body.generationConfig };
  const res = await fetchImpl(GEMINI_API + encodeURIComponent(model) + ':generateContent', {
    method: 'POST',
    headers: { 'content-type': 'application/json', 'x-goog-api-key': apiKey },
    body: JSON.stringify(body),
    signal: timeoutSignal(timeoutMs, signal),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    // 429 answers say how long to wait: {"@type": "...RetryInfo", "retryDelay": "37s"}
    const retryInfo = (data?.error?.details || []).find(d => String(d?.['@type'] || '').endsWith('RetryInfo'));
    const retryAfterMs = parseFloat(retryInfo?.retryDelay) * 1000 || undefined;
    throw Object.assign(new Error(data?.error?.message || `HTTP ${res.status}`), { upstreamStatus: res.status, retryAfterMs });
  }

  const candidate = data?.candidates?.[0];
  const finish = candidate?.finishReason;
  // Gemma 4 may return its reasoning as parts flagged "thought": never show those.
  const text = (candidate?.content?.parts || []).filter(p => !p.thought).map(p => p.text || '').join('').trim();
  if (!text || (finish && finish !== 'STOP')) {
    // RECITATION / MAX_TOKENS / empty answers are random with Gemma: just try again.
    throw Object.assign(new Error(`No usable answer (${finish || data?.promptFeedback?.blockReason || 'empty'})`), { retry: true });
  }
  return text;
}

/** Amazon Bedrock Converse API with a Bedrock API key (bearer token) — no AWS SDK needed. */
async function callBedrock(modelId, contents, cfg, timeoutMs, fetchImpl, signal) {
  const messages = contents.map(c => ({
    role: c.role === 'model' ? 'assistant' : 'user',
    content: c.parts.map(p => p.inline_data
      ? { image: { format: String(p.inline_data.mime_type || 'image/jpeg').split('/')[1].replace('jpg', 'jpeg'), source: { bytes: p.inline_data.data } } }
      : { text: p.text || '' }),
  }));
  const url = `https://bedrock-runtime.${cfg.bedrockRegion}.amazonaws.com/model/${encodeURIComponent(modelId)}/converse`;
  const res = await fetchImpl(url, {
    method: 'POST',
    headers: { 'content-type': 'application/json', authorization: `Bearer ${cfg.bedrockKey}` },
    body: JSON.stringify({ messages, inferenceConfig: { maxTokens: 2048, temperature: 0.4 } }),
    signal: timeoutSignal(timeoutMs, signal),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(data?.message || `HTTP ${res.status}`), { upstreamStatus: res.status });
  // Skip reasoning blocks; keep only the answer text.
  const text = (data?.output?.message?.content || []).map(b => b.text || '').join('').trim();
  if (!text) throw Object.assign(new Error(`Empty answer (${data?.stopReason || 'unknown'})`), { retry: true });
  return text;
}

/** Parses a JSON answer, tolerating ```json fences or a sentence around the object. */
function parseJson(text) {
  const clean = String(text).trim().replace(/^```(?:json)?\s*/i, '').replace(/```\s*$/, '');
  try {
    return JSON.parse(clean);
  } catch (err) {
    const a = clean.indexOf('{'), b = clean.lastIndexOf('}');
    if (a < 0 || b <= a) throw err;
    return JSON.parse(clean.slice(a, b + 1));
  }
}

module.exports = { generate, parseJson, describe, settings, looksDegenerate, raceKeys, keyRest, redactSecrets };
