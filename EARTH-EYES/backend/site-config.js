/**
 * Site Configuration Store (backend/site-config.js)
 * =================================================
 * Zero-dependency persistent JSON store for live site branding, announcement
 * banner, maintenance mode, feature toggles, Forest Eyes map defaults, and
 * Hazard Lens presets managed from /admin27.
 */
'use strict';

const fs = require('fs');
const path = require('path');

const DATA_FILE = process.env.SITE_CONFIG_FILE
  ? path.resolve(process.env.SITE_CONFIG_FILE)
  : path.join(__dirname, 'data', 'site-config.json');

const DEFAULT_CONFIG = {
  branding: {
    siteTitle: 'Earth Intelligence Platform — Forest Eyes & River Eyes',
    forestTitle: 'Forest Eyes',
    riverTitle: 'River Eyes',
    hazardTitle: 'Hazard Lens',
    defaultMode: 'forest',
  },
  banner: {
    enabled: false,
    text: '',
    tone: 'info',
    linkLabel: '',
    linkUrl: '',
  },
  maintenance: {
    enabled: false,
    message: 'Earth Eyes is undergoing scheduled maintenance. Please check back shortly.',
  },
  features: {
    hazardLens: true,
    leaderboard: true,
    leaderboardSubmissions: true,
    treePlanner: true,
    treeko: true,
    aqua: true,
    treeShop: true,
    shopOrders: true,
  },
  forest: {
    defaultRadiusKm: 10,
    defaultLat: 20,
    defaultLon: 0,
    defaultZoom: 3,
  },
  hazardPresets: {
    river: [
      { name: 'Joshimath, Chamoli (India)', lat: 30.555, lon: 79.565 },
      { name: 'Rhine at Cologne (Germany)', lat: 50.94, lon: 6.96 },
      { name: 'Amazon near Manaus (Brazil)', lat: -3.13, lon: -59.95 },
      { name: 'Derna, Libya (2023 dam failure)', lat: 32.76, lon: 22.64 },
      { name: 'Sindh, Indus (Pakistan)', lat: 26.2, lon: 68.37 },
    ],
    forest: [
      { name: 'Lábrea, Amazonas (Brazil)', lat: -7.6, lon: -64.6 },
      { name: 'Novo Progresso, Pará (Brazil)', lat: -7.1, lon: -55.4 },
      { name: 'Porto Velho, Rondônia (Brazil)', lat: -9.2, lon: -64.4 },
      { name: 'São Félix do Xingu, Pará (Brazil)', lat: -6.6, lon: -52.3 },
      { name: 'Riau, Sumatra (Indonesia)', lat: -0.2, lon: 101.95 },
    ],
  },
  updatedAt: null,
};

const FEATURE_KEYS = Object.keys(DEFAULT_CONFIG.features);
const VALID_TONES = new Set(['info', 'success', 'warning']);

function cleanText(value) {
  return String(value ?? '')
    .replace(/[\u0000-\u001f\u007f]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function badRequest(message) {
  return Object.assign(new Error(message), { status: 400 });
}

function isPlainObject(v) {
  return Boolean(v) && typeof v === 'object' && !Array.isArray(v);
}

function mergeDefaults(raw) {
  const base = structuredClone(DEFAULT_CONFIG);
  if (!isPlainObject(raw)) return base;

  if (isPlainObject(raw.branding)) {
    Object.assign(base.branding, raw.branding);
  }
  if (isPlainObject(raw.banner)) {
    Object.assign(base.banner, raw.banner);
  }
  if (isPlainObject(raw.maintenance)) {
    Object.assign(base.maintenance, raw.maintenance);
  }
  if (isPlainObject(raw.features)) {
    for (const key of FEATURE_KEYS) {
      if (typeof raw.features[key] === 'boolean') {
        base.features[key] = raw.features[key];
      }
    }
  }
  if (isPlainObject(raw.forest)) {
    Object.assign(base.forest, raw.forest);
  }
  if (isPlainObject(raw.hazardPresets)) {
    if (Array.isArray(raw.hazardPresets.river)) {
      base.hazardPresets.river = structuredClone(raw.hazardPresets.river);
    }
    if (Array.isArray(raw.hazardPresets.forest)) {
      base.hazardPresets.forest = structuredClone(raw.hazardPresets.forest);
    }
  }
  if (typeof raw.updatedAt === 'string' || raw.updatedAt === null) {
    base.updatedAt = raw.updatedAt;
  }
  return base;
}

function validateString(val, label, minLen, maxLen) {
  if (typeof val !== 'string') throw badRequest(`${label} must be text.`);
  const cleaned = cleanText(val);
  if (cleaned.length < minLen || cleaned.length > maxLen) {
    throw badRequest(`${label} must be between ${minLen} and ${maxLen} characters.`);
  }
  return cleaned;
}

function validateNumber(val, label, min, max, integerOnly = false) {
  const n = typeof val === 'number' ? val : Number(String(val ?? '').trim());
  if (!Number.isFinite(n)) throw badRequest(`${label} must be a valid number.`);
  if (integerOnly && !Number.isInteger(n)) throw badRequest(`${label} must be a whole number.`);
  if (n < min || n > max) throw badRequest(`${label} must be between ${min} and ${max}.`);
  return integerOnly ? n : Number(n.toFixed(5));
}

function validatePresets(list, label) {
  if (!Array.isArray(list)) throw badRequest(`${label} presets must be an array.`);
  if (list.length > 12) throw badRequest(`${label} presets cannot exceed 12 items.`);
  return list.map((item, i) => {
    if (!isPlainObject(item)) throw badRequest(`${label} preset #${i + 1} must be an object.`);
    return {
      name: validateString(item.name, `${label} preset #${i + 1} name`, 2, 80),
      lat: validateNumber(item.lat, `${label} preset #${i + 1} latitude`, -85, 85, false),
      lon: validateNumber(item.lon, `${label} preset #${i + 1} longitude`, -180, 180, false),
    };
  });
}

function createConfigStore(dataFile = DATA_FILE) {
  let writeQueue = Promise.resolve();

  function atomicWriteSync(cfg) {
    fs.mkdirSync(path.dirname(dataFile), { recursive: true });
    const tmpFile = `${dataFile}.tmp`;
    fs.writeFileSync(tmpFile, JSON.stringify(cfg, null, 2) + '\n', 'utf8');
    fs.renameSync(tmpFile, dataFile);
  }

  function loadConfig() {
    try {
      if (fs.existsSync(dataFile)) {
        const parsed = JSON.parse(fs.readFileSync(dataFile, 'utf8'));
        return mergeDefaults(parsed);
      }
    } catch (err) {
      console.warn('[site-config] Failed to read config file, writing defaults:', err.message);
    }
    const defaults = structuredClone(DEFAULT_CONFIG);
    atomicWriteSync(defaults);
    return defaults;
  }

  function saveConfig(cfg) {
    const snapshot = structuredClone(cfg);
    writeQueue = writeQueue.then(() => {
      atomicWriteSync(snapshot);
    });
    return writeQueue;
  }

  let config = loadConfig();

  function getConfig() {
    return structuredClone(config);
  }

  async function updateConfig(patch) {
    if (!isPlainObject(patch)) {
      throw badRequest('Configuration update must be a JSON object.');
    }

    const next = structuredClone(config);

    if (patch.branding !== undefined) {
      if (!isPlainObject(patch.branding)) throw badRequest('branding must be an object.');
      const b = patch.branding;
      if (b.siteTitle !== undefined) next.branding.siteTitle = validateString(b.siteTitle, 'Site title', 1, 120);
      if (b.forestTitle !== undefined) next.branding.forestTitle = validateString(b.forestTitle, 'Forest Eyes title', 1, 60);
      if (b.riverTitle !== undefined) next.branding.riverTitle = validateString(b.riverTitle, 'River Eyes title', 1, 60);
      if (b.hazardTitle !== undefined) next.branding.hazardTitle = validateString(b.hazardTitle, 'Hazard Lens title', 1, 60);
      if (b.defaultMode !== undefined) {
        const m = cleanText(b.defaultMode).toLowerCase();
        if (m !== 'forest' && m !== 'river') throw badRequest('Default mode must be "forest" or "river".');
        next.branding.defaultMode = m;
      }
    }

    if (patch.banner !== undefined) {
      if (!isPlainObject(patch.banner)) throw badRequest('banner must be an object.');
      const bn = patch.banner;
      if (bn.enabled !== undefined) {
        if (typeof bn.enabled !== 'boolean') throw badRequest('Banner enabled flag must be a boolean.');
        next.banner.enabled = bn.enabled;
      }
      if (bn.text !== undefined) next.banner.text = validateString(bn.text, 'Banner text', 0, 240);
      if (bn.tone !== undefined) {
        const tone = cleanText(bn.tone).toLowerCase();
        if (!VALID_TONES.has(tone)) throw badRequest('Banner tone must be "info", "success", or "warning".');
        next.banner.tone = tone;
      }
      if (bn.linkLabel !== undefined) next.banner.linkLabel = validateString(bn.linkLabel, 'Banner link label', 0, 40);
      if (bn.linkUrl !== undefined) {
        const url = validateString(bn.linkUrl, 'Banner link URL', 0, 300);
        if (url && !/^(https?:\/\/|\/|#)/i.test(url)) {
          throw badRequest('Banner link URL must start with https://, http://, /, or #.');
        }
        next.banner.linkUrl = url;
      }
    }

    if (patch.maintenance !== undefined) {
      if (!isPlainObject(patch.maintenance)) throw badRequest('maintenance must be an object.');
      const mt = patch.maintenance;
      if (mt.enabled !== undefined) {
        if (typeof mt.enabled !== 'boolean') throw badRequest('Maintenance enabled flag must be a boolean.');
        next.maintenance.enabled = mt.enabled;
      }
      if (mt.message !== undefined) {
        next.maintenance.message = validateString(mt.message, 'Maintenance message', 1, 300);
      }
    }

    if (patch.features !== undefined) {
      if (!isPlainObject(patch.features)) throw badRequest('features must be an object.');
      for (const [k, v] of Object.entries(patch.features)) {
        if (!FEATURE_KEYS.includes(k)) throw badRequest(`Unknown feature key: ${k}`);
        if (typeof v !== 'boolean') throw badRequest(`Feature "${k}" must be a boolean.`);
        next.features[k] = v;
      }
    }

    if (patch.forest !== undefined) {
      if (!isPlainObject(patch.forest)) throw badRequest('forest must be an object.');
      const f = patch.forest;
      if (f.defaultRadiusKm !== undefined) {
        next.forest.defaultRadiusKm = validateNumber(f.defaultRadiusKm, 'Default radius (km)', 1, 50, true);
      }
      if (f.defaultLat !== undefined) {
        next.forest.defaultLat = validateNumber(f.defaultLat, 'Default latitude', -85, 85, false);
      }
      if (f.defaultLon !== undefined) {
        next.forest.defaultLon = validateNumber(f.defaultLon, 'Default longitude', -180, 180, false);
      }
      if (f.defaultZoom !== undefined) {
        next.forest.defaultZoom = validateNumber(f.defaultZoom, 'Default zoom', 2, 16, true);
      }
    }

    if (patch.hazardPresets !== undefined) {
      if (!isPlainObject(patch.hazardPresets)) throw badRequest('hazardPresets must be an object.');
      if (patch.hazardPresets.river !== undefined) {
        next.hazardPresets.river = validatePresets(patch.hazardPresets.river, 'River');
      }
      if (patch.hazardPresets.forest !== undefined) {
        next.hazardPresets.forest = validatePresets(patch.hazardPresets.forest, 'Forest');
      }
    }

    next.updatedAt = new Date().toISOString();
    await saveConfig(next);
    config = next;
    return structuredClone(config);
  }

  async function resetConfig() {
    const next = structuredClone(DEFAULT_CONFIG);
    next.updatedAt = new Date().toISOString();
    await saveConfig(next);
    config = next;
    return structuredClone(config);
  }

  return { getConfig, updateConfig, resetConfig };
}

const defaultStore = createConfigStore(DATA_FILE);

module.exports = {
  getConfig: defaultStore.getConfig,
  updateConfig: defaultStore.updateConfig,
  resetConfig: defaultStore.resetConfig,
  createConfigStore,
  DEFAULT_CONFIG,
  DATA_FILE,
};
