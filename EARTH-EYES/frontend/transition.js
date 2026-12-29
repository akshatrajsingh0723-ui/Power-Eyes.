/**
 * NatureWaterTransition — Ultra-Lightweight 60fps Canvas Transition Engine
 * ========================================================================
 * 1. Forest -> River: Screen floods with rising water, bubbles, light rays,
 *    and schools of BIGGER majestic river fish (Koi, Salmon, Trout, Perch)
 *    swimming across the submerged screen with oscillating fins and tails.
 * 2. River -> Forest: Simple flat geometric PINE TREES (triangular layered)
 *    rise from the bottom, accompanied by flocks of BIRDS soaring across the
 *    canopy and sky with flapping wings and bird audio chirps.
 *    Curtain parts to seamlessly reveal Forest Eyes.
 * 3. -> Solar: banks of clouds roll in from both sides and close over the
 *    screen, the sun flashes through the seam with a burst of rays and lights
 *    them gold, then the clouds part to the sides and reveal Solar Eyes.
 * 4. Web Audio API synthesized sounds (water flood, forest rumble, birds,
 *    wind and a sunlight chime).
 */

class NatureWaterTransition {
  constructor(canvasId) {
    this.canvas = document.getElementById(canvasId);
    if (!this.canvas) {
      console.error(`Transition canvas '${canvasId}' not found.`);
      return;
    }
    this.ctx = this.canvas.getContext('2d', { alpha: true });
    this.isAnimating = false;
    this.animId = null;
    this.audioEnabled = true;
    this.audioCtx = null;

    this.width = 0;
    this.height = 0;
    this.dpr = 1; // Force DPR=1 for maximum performance

    this.resize();
    window.addEventListener('resize', () => this.resize());

    this.bubbles = [];
    this.droplets = [];
    this.fishes = [];
    this.pineTrees = [];
    this.birds = [];
    this._leaves = [];
    this._clouds = null; // Solar scene: painted cloud banks and gradients, kept while the window size stays the same

    // Paint the Solar clouds while the page is idle, so the first switch to Solar starts without a hitch
    const prep = () => { try { this.initCloudScene(); } catch (e) {} };
    if (window.requestIdleCallback) window.requestIdleCallback(prep, { timeout: 8000 });
    else setTimeout(prep, 3000);
  }

  resize() {
    this.width = window.innerWidth;
    this.height = window.innerHeight;
    this.canvas.width = this.width;
    this.canvas.height = this.height;
    this.ctx.setTransform(1, 0, 0, 1, 0, 0);
  }

  // =========================================================================
  // AUDIO ENGINE (Web Audio API Synthesizer)
  // =========================================================================
  initAudio() {
    if (!this.audioEnabled) return;
    try {
      if (!this.audioCtx) {
        this.audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      }
      if (this.audioCtx.state === 'suspended') this.audioCtx.resume();
    } catch (e) {}
  }

  playWaterAudio() {
    if (!this.audioEnabled || !this.audioCtx) return;
    const ctx = this.audioCtx, now = ctx.currentTime;
    try {
      // Water surge pink noise
      const buf = ctx.createBuffer(1, ctx.sampleRate * 2.2, ctx.sampleRate);
      const d = buf.getChannelData(0);
      let b0 = 0, b1 = 0, b2 = 0;
      for (let i = 0; i < d.length; i++) {
        const w = Math.random() * 2 - 1;
        b0 = 0.99886 * b0 + w * 0.0555;
        b1 = 0.99332 * b1 + w * 0.0751;
        b2 = 0.969 * b2 + w * 0.1539;
        d[i] = (b0 + b1 + b2) * 0.13;
      }
      const src = ctx.createBufferSource(); src.buffer = buf;
      const flt = ctx.createBiquadFilter(); flt.type = 'lowpass';
      flt.frequency.setValueAtTime(120, now);
      flt.frequency.exponentialRampToValueAtTime(1100, now + 1);
      flt.frequency.exponentialRampToValueAtTime(200, now + 2.1);
      const g = ctx.createGain();
      g.gain.setValueAtTime(0.001, now);
      g.gain.linearRampToValueAtTime(0.32, now + 0.9);
      g.gain.exponentialRampToValueAtTime(0.001, now + 2.1);
      src.connect(flt); flt.connect(g); g.connect(ctx.destination);
      src.start(now); src.stop(now + 2.2);
    } catch (e) {}
  }

  playForestAudio() {
    if (!this.audioEnabled || !this.audioCtx) return;
    const ctx = this.audioCtx, now = ctx.currentTime;
    try {
      // 1. Earth growth low harmonic rumble
      const osc = ctx.createOscillator();
      const g = ctx.createGain();
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(55, now);
      osc.frequency.exponentialRampToValueAtTime(105, now + 0.6);
      osc.frequency.exponentialRampToValueAtTime(40, now + 1.5);
      g.gain.setValueAtTime(0.001, now);
      g.gain.linearRampToValueAtTime(0.24, now + 0.5);
      g.gain.exponentialRampToValueAtTime(0.0001, now + 1.8);
      osc.connect(g); g.connect(ctx.destination);
      osc.start(now); osc.stop(now + 1.8);

      // 2. Wind canopy swoosh
      const buf = ctx.createBuffer(1, ctx.sampleRate * 1.8, ctx.sampleRate);
      const d = buf.getChannelData(0);
      for (let i = 0; i < d.length; i++) d[i] = (Math.random() * 2 - 1) * 0.1;
      const src = ctx.createBufferSource(); src.buffer = buf;
      const bp = ctx.createBiquadFilter(); bp.type = 'bandpass'; bp.Q.value = 1.8;
      bp.frequency.setValueAtTime(200, now);
      bp.frequency.exponentialRampToValueAtTime(1200, now + 0.8);
      bp.frequency.exponentialRampToValueAtTime(250, now + 1.7);
      const ng = ctx.createGain();
      ng.gain.setValueAtTime(0.001, now);
      ng.gain.linearRampToValueAtTime(0.26, now + 0.7);
      ng.gain.exponentialRampToValueAtTime(0.001, now + 1.8);
      src.connect(bp); bp.connect(ng); ng.connect(ctx.destination);
      src.start(now); src.stop(now + 1.8);

      // 3. Cheerful Forest Bird Chirps
      const chirpTimes = [now + 0.32, now + 0.68, now + 1.08];
      const chirpPitches = [
        [2400, 3600, 2700],
        [3000, 4400, 3200],
        [2700, 3900, 2900]
      ];
      chirpTimes.forEach((ct, idx) => {
        try {
          const cOsc = ctx.createOscillator();
          const cGain = ctx.createGain();
          cOsc.type = 'sine';
          const [f0, f1, f2] = chirpPitches[idx];
          cOsc.frequency.setValueAtTime(f0, ct);
          cOsc.frequency.exponentialRampToValueAtTime(f1, ct + 0.04);
          cOsc.frequency.exponentialRampToValueAtTime(f2, ct + 0.12);
          cGain.gain.setValueAtTime(0.0001, ct);
          cGain.gain.linearRampToValueAtTime(0.07, ct + 0.02);
          cGain.gain.exponentialRampToValueAtTime(0.0001, ct + 0.13);
          cOsc.connect(cGain);
          cGain.connect(ctx.destination);
          cOsc.start(ct);
          cOsc.stop(ct + 0.14);
        } catch(e) {}
      });
    } catch (e) {}
  }

  playSolarAudio() {
    if (!this.audioEnabled || !this.audioCtx) return;
    const ctx = this.audioCtx, now = ctx.currentTime;
    try {
      // 1. Wind as the clouds roll in: band-passed brown noise that swells and settles
      const n = Math.floor(ctx.sampleRate * 1.4);
      const buf = ctx.createBuffer(1, n, ctx.sampleRate), d = buf.getChannelData(0);
      let b = 0;
      for (let i = 0; i < n; i++) { b = 0.97 * b + (Math.random() * 2 - 1) * 0.12; d[i] = b; }
      const src = ctx.createBufferSource(); src.buffer = buf;
      const bp = ctx.createBiquadFilter(); bp.type = 'bandpass'; bp.Q.value = 0.9;
      bp.frequency.setValueAtTime(260, now);
      bp.frequency.exponentialRampToValueAtTime(820, now + 0.75);
      bp.frequency.exponentialRampToValueAtTime(320, now + 1.3);
      const wg = ctx.createGain();
      wg.gain.setValueAtTime(0.0001, now);
      wg.gain.linearRampToValueAtTime(0.22, now + 0.7);
      wg.gain.exponentialRampToValueAtTime(0.0001, now + 1.35);
      src.connect(bp); bp.connect(wg); wg.connect(ctx.destination);
      src.start(now); src.stop(now + 1.4);

      // 2. Warm pad (G major) swelling as the sun breaks through (p ≈ 0.38 of the 2 s transition)
      const t1 = now + 0.75;
      const lp = ctx.createBiquadFilter(); lp.type = 'lowpass';
      lp.frequency.setValueAtTime(350, t1);
      lp.frequency.exponentialRampToValueAtTime(2000, t1 + 0.4);
      lp.frequency.exponentialRampToValueAtTime(500, t1 + 1.3);
      const pad = ctx.createGain();
      pad.gain.setValueAtTime(0.0001, now);
      pad.gain.setValueAtTime(0.0001, t1);
      pad.gain.linearRampToValueAtTime(0.09, t1 + 0.35);
      pad.gain.exponentialRampToValueAtTime(0.0001, t1 + 1.35);
      lp.connect(pad); pad.connect(ctx.destination);
      [196, 293.66, 392].forEach((f, i) => {
        const o = ctx.createOscillator();
        o.type = i === 1 ? 'triangle' : 'sine';
        o.frequency.setValueAtTime(f, t1);
        o.detune.setValueAtTime((i - 1) * 6, t1);
        o.connect(lp); o.start(t1); o.stop(t1 + 1.4);
      });

      // 3. Soft rising chime at the flash (bell: fundamental + a quiet inharmonic partial)
      [[784, 0.12], [987.8, 0.22], [1174.7, 0.32], [1568, 0.44]].forEach(([f, dt]) => {
        try {
          const ct = t1 + dt;
          [[f, 0.05, 0.9], [f * 2.76, 0.012, 0.35]].forEach(([fr, peak, decay]) => {
            const o = ctx.createOscillator();
            const g = ctx.createGain();
            o.type = 'sine';
            o.frequency.setValueAtTime(fr, ct);
            g.gain.setValueAtTime(0.0001, ct);
            g.gain.linearRampToValueAtTime(peak, ct + 0.015);
            g.gain.exponentialRampToValueAtTime(0.0001, ct + decay);
            o.connect(g); g.connect(ctx.destination);
            o.start(ct); o.stop(ct + decay + 0.05);
          });
        } catch (e) {}
      });
    } catch (e) {}
  }

  // =========================================================================
  // TRANSITION 1: FOREST -> RIVER (Water Flood + BIGGER Swimming Fish)
  // =========================================================================
  floodToRiver(onMidpoint, onComplete) {
    if (this.isAnimating) return;
    this.isAnimating = true;
    this.initAudio();
    this.playWaterAudio();

    this.canvas.style.display = 'block';
    this.canvas.style.opacity = '1';

    const overlay = document.getElementById('transition-ambient-overlay');
    if (overlay) overlay.className = 'transition-ambient-overlay active-water';

    this.bubbles = [];
    this.droplets = [];
    for (let i = 0; i < 65; i++) {
      this.bubbles.push({
        x: Math.random() * this.width,
        y: this.height + Math.random() * 200,
        r: 2 + Math.random() * 5.5,
        sy: 2.2 + Math.random() * 4.2,
        ws: 2 + Math.random() * 3,
        wd: 5 + Math.random() * 10,
        a: 0.35 + Math.random() * 0.55
      });
    }

    // Initialize bigger fish
    this.initFishes();

    const dur = 2300;
    const t0 = performance.now();
    let mid = false;

    const loop = (now) => {
      const el = now - t0;
      const p = Math.min(el / dur, 1);
      const t = el / 1000;
      this.ctx.clearRect(0, 0, this.width, this.height);

      let waterY;
      if (p < 0.48) {
        const e = p / 0.48;
        const ease = e < 0.5 ? 4*e*e*e : 1 - Math.pow(-2*e+2, 3) / 2;
        waterY = this.height - (this.height + 90) * ease;
      } else if (p <= 0.55) {
        waterY = -90;
      } else {
        const e = (p - 0.55) / 0.45;
        waterY = -90 + (this.height + 180) * e * e * (3 - 2*e);
      }

      if (p >= 0.50 && !mid) { mid = true; if (onMidpoint) onMidpoint(); }

      this.drawWater(waterY, t, p);

      if (p < 1) {
        this.animId = requestAnimationFrame(loop);
      } else {
        this.finish(onComplete);
      }
    };
    this.animId = requestAnimationFrame(loop);
  }

  initFishes() {
    this.fishes = [];
    const w = this.width, h = this.height;

    // Vibrant palettes for majestic river fish
    const pals = [
      // Golden / Orange Japanese Koi with crimson spots
      { body: '#ea580c', belly: '#fef08a', fin: '#f97316', spots: '#dc2626' },
      // Shimmering Turquoise River Perch / Blue Moonfish
      { body: '#0284c7', belly: '#e0f2fe', fin: '#38bdf8', spots: '#06b6d4' },
      // Ruby King Salmon
      { body: '#e11d48', belly: '#ffe4e6', fin: '#fb7185', spots: '#be123c' },
      // Emerald Mountain Trout
      { body: '#059669', belly: '#dcfce7', fin: '#34d399', spots: '#047857' },
      // Royal Azure Arapaima
      { body: '#2563eb', belly: '#dbeafe', fin: '#60a5fa', spots: '#1d4ed8' },
    ];

    // 1. Five BIG / GIANT River Fish (Length 125px – 170px!)
    // Placed across the screen so they are immediately visible as water rises
    const bigDepths = [
      { yRatio: 0.32, dir: 1,  sz: 145, spd: 4.5, palIdx: 0, xStart: w * 0.15 },
      { yRatio: 0.50, dir: -1, sz: 160, spd: 4.8, palIdx: 1, xStart: w * 0.85 },
      { yRatio: 0.68, dir: 1,  sz: 135, spd: 4.2, palIdx: 2, xStart: w * 0.05 },
      { yRatio: 0.82, dir: -1, sz: 150, spd: 4.6, palIdx: 3, xStart: w * 0.90 },
      { yRatio: 0.40, dir: 1,  sz: 130, spd: 5.0, palIdx: 4, xStart: -80 }
    ];

    for (let i = 0; i < bigDepths.length; i++) {
      const cfg = bigDepths[i];
      this.fishes.push({
        x: cfg.xStart,
        y: h * cfg.yRatio,
        baseY: h * cfg.yRatio,
        vx: cfg.dir * cfg.spd,
        dir: cfg.dir,
        sz: cfg.sz,
        depth: 2, // foreground
        isBig: true,
        wSpd: 5.2 + Math.random() * 1.5, // Majestic slower tail wag
        wPh: i * 1.2,
        sA: 8 + Math.random() * 6,
        sF: 1.1 + Math.random() * 0.4,
        pal: pals[cfg.palIdx]
      });
    }

    // 2. Six Medium Fish (Length 65px – 90px)
    for (let i = 0; i < 6; i++) {
      const dir = (i % 2 === 0) ? 1 : -1;
      const yR = 0.22 + i * 0.11;
      const spd = 4.8 + Math.random() * 1.5;
      const sz = 65 + Math.random() * 25;
      const xStart = dir > 0 ? (i * w * 0.18) % w : w - ((i * w * 0.18) % w);
      this.fishes.push({
        x: xStart,
        y: h * yR,
        baseY: h * yR,
        vx: dir * spd,
        dir, sz,
        depth: 1, // midground
        isBig: false,
        wSpd: 7.5 + Math.random() * 3,
        wPh: Math.random() * Math.PI * 2,
        sA: 6 + Math.random() * 6,
        sF: 1.5 + Math.random() * 0.8,
        pal: pals[(i + 1) % pals.length]
      });
    }

    // 3. Seven Schooling Small Fish (Length 28px – 42px)
    for (let i = 0; i < 7; i++) {
      const dir = (i % 3 === 0) ? -1 : 1;
      const yR = 0.18 + (i % 5) * 0.15;
      const spd = 5.2 + Math.random() * 2.2;
      const sz = 28 + Math.random() * 14;
      const xStart = dir > 0 ? (i * 140) : w - (i * 140);
      this.fishes.push({
        x: xStart,
        y: h * yR,
        baseY: h * yR,
        vx: dir * spd,
        dir, sz,
        depth: 0, // background
        isBig: false,
        wSpd: 11 + Math.random() * 4,
        wPh: Math.random() * Math.PI * 2,
        sA: 4 + Math.random() * 4,
        sF: 2.0 + Math.random() * 1.0,
        pal: pals[(i + 2) % pals.length]
      });
    }
  }

  drawWater(waterY, t, progress) {
    const ctx = this.ctx, w = this.width, h = this.height;
    if (waterY >= h) return;

    // Water body gradient
    const bg = ctx.createLinearGradient(0, Math.max(0, waterY), 0, h);
    bg.addColorStop(0, 'rgba(8,47,73,0.96)');
    bg.addColorStop(0.35, 'rgba(3,105,161,0.93)');
    bg.addColorStop(1, 'rgba(2,6,23,0.98)');
    ctx.fillStyle = bg;
    ctx.fillRect(0, Math.max(0, waterY), w, h - Math.max(0, waterY));

    // Light rays
    if (waterY < h * 0.5) {
      ctx.save();
      ctx.globalCompositeOperation = 'screen';
      for (let i = 0; i < 5; i++) {
        const rx = w * 0.2 * i + Math.sin(t * 1.2 + i) * 45;
        const rg = ctx.createLinearGradient(rx, waterY, rx + 70, h);
        rg.addColorStop(0, 'rgba(56,189,248,0.22)');
        rg.addColorStop(1, 'rgba(6,182,212,0)');
        ctx.fillStyle = rg;
        ctx.beginPath();
        ctx.moveTo(rx - 25, Math.max(0, waterY));
        ctx.lineTo(rx + 75, Math.max(0, waterY));
        ctx.lineTo(rx + 190, h);
        ctx.lineTo(rx + 25, h);
        ctx.fill();
      }
      ctx.restore();
    }

    // Waves at water surface
    this.wave(waterY + 12, 0.007, 3.2, t, 18, 'rgba(2,132,199,0.85)');
    this.wave(waterY, 0.012, -2.4, t, 14, 'rgba(6,182,212,0.9)');
    this.wave(waterY - 6, 0.017, 4.2, t, 10, 'rgba(56,189,248,0.95)', true);

    // Swimming fish (Bigger fish included!)
    this.drawFish(waterY, t);

    // Bubbles
    for (const b of this.bubbles) {
      b.y -= b.sy;
      if (b.y < waterY) { b.y = h + Math.random() * 30; b.x = Math.random() * w; }
      const bx = b.x + Math.sin(t * b.ws + b.r) * b.wd;
      ctx.beginPath(); ctx.arc(bx, b.y, b.r, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(224,242,254,${b.a * 0.65})`; ctx.fill();
      ctx.beginPath(); ctx.arc(bx - b.r * 0.3, b.y - b.r * 0.3, b.r * 0.35, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(255,255,255,${b.a * 0.9})`; ctx.fill();
    }

    // Splash droplets
    if (progress < 0.48 && waterY > 0 && Math.random() < 0.55) {
      this.droplets.push({
        x: Math.random() * w, y: waterY,
        vx: (Math.random() - 0.5) * 8, vy: -Math.random() * 11 - 3,
        r: 1.5 + Math.random() * 2.8, a: 1
      });
    }
    for (let i = this.droplets.length - 1; i >= 0; i--) {
      const d = this.droplets[i];
      d.x += d.vx; d.y += d.vy; d.vy += 0.48; d.a -= 0.026;
      if (d.a <= 0 || d.y > h) { this.droplets.splice(i, 1); continue; }
      ctx.beginPath(); ctx.arc(d.x, d.y, d.r, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(186,230,253,${d.a})`; ctx.fill();
    }
  }

  drawFish(waterY, t) {
    const ctx = this.ctx, h = this.height;

    for (const f of this.fishes) {
      f.x += f.vx;
      f.y = f.baseY + Math.sin(t * f.sF + f.wPh) * f.sA;

      // Only draw when underwater
      if (f.y < waterY - 30 || f.y > h + 60) continue;

      ctx.save();
      ctx.translate(f.x, f.y);
      if (f.dir < 0) ctx.scale(-1, 1);

      const s = f.sz;
      const wig = Math.sin(t * f.wSpd + f.wPh);
      const ta = wig * 0.36;

      ctx.globalAlpha = f.depth === 2 ? 0.98 : (f.depth === 1 ? 0.86 : 0.65);

      // 1. CAUDAL FIN (Tail)
      ctx.save();
      ctx.translate(-s * 0.45, 0);
      ctx.rotate(ta);
      ctx.beginPath();
      ctx.moveTo(0, 0);
      // Top lobe of tail
      ctx.bezierCurveTo(-s * 0.2, -s * 0.16, -s * 0.42, -s * 0.38, -s * 0.58, -s * 0.32 + wig * 3);
      // Tail center indent
      ctx.bezierCurveTo(-s * 0.42, -s * 0.1, -s * 0.38, 0, -s * 0.35, 0);
      // Bottom lobe of tail
      ctx.bezierCurveTo(-s * 0.38, 0, -s * 0.42, s * 0.1, -s * 0.58, s * 0.32 - wig * 3);
      ctx.bezierCurveTo(-s * 0.42, s * 0.38, -s * 0.2, s * 0.16, 0, 0);
      ctx.fillStyle = f.pal.fin;
      ctx.fill();

      // Tail fin rays for big fish
      if (f.isBig) {
        ctx.strokeStyle = 'rgba(255,255,255,0.45)';
        ctx.lineWidth = 1.3;
        ctx.beginPath();
        ctx.moveTo(0, 0); ctx.lineTo(-s * 0.54, -s * 0.28 + wig * 3);
        ctx.moveTo(0, 0); ctx.lineTo(-s * 0.46, -s * 0.11);
        ctx.moveTo(0, 0); ctx.lineTo(-s * 0.46, s * 0.11);
        ctx.moveTo(0, 0); ctx.lineTo(-s * 0.54, s * 0.28 - wig * 3);
        ctx.stroke();
      }
      ctx.restore();

      // 2. MAIN BODY
      ctx.beginPath();
      ctx.moveTo(s * 0.52, 0); // Snout
      // Upper back curve
      ctx.bezierCurveTo(s * 0.3, -s * 0.26, -s * 0.15, -s * 0.24, -s * 0.45, 0);
      // Lower belly curve
      ctx.bezierCurveTo(-s * 0.15, s * 0.24, s * 0.3, s * 0.24, s * 0.52, 0);
      ctx.closePath();

      const bg = ctx.createLinearGradient(0, -s * 0.25, 0, s * 0.25);
      bg.addColorStop(0, f.pal.body);
      bg.addColorStop(0.65, f.pal.body);
      bg.addColorStop(1, f.pal.belly);
      ctx.fillStyle = bg;
      ctx.fill();

      // Spot markings for big fish (Koi pattern)
      if (f.isBig && f.pal.spots) {
        ctx.save();
        ctx.fillStyle = f.pal.spots;
        ctx.beginPath();
        ctx.ellipse(s * 0.15, -s * 0.08, s * 0.13, s * 0.07, -0.2, 0, Math.PI * 2);
        ctx.fill();
        ctx.beginPath();
        ctx.ellipse(-s * 0.1, -s * 0.09, s * 0.14, s * 0.08, 0.15, 0, Math.PI * 2);
        ctx.fill();
        ctx.beginPath();
        ctx.ellipse(-s * 0.28, -s * 0.04, s * 0.08, s * 0.05, -0.1, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }

      // 3. DORSAL FIN (On Back)
      ctx.beginPath();
      ctx.moveTo(-s * 0.18, -s * 0.18);
      ctx.quadraticCurveTo(0, -s * 0.42, s * 0.18, -s * 0.16);
      ctx.quadraticCurveTo(0, -s * 0.22, -s * 0.18, -s * 0.18);
      ctx.fillStyle = f.pal.fin;
      ctx.fill();

      // 4. PECTORAL FIN (Fluttering with swim rhythm)
      const pecAngle = Math.sin(t * f.wSpd * 1.3 + f.wPh) * 0.22;
      ctx.save();
      ctx.translate(s * 0.22, s * 0.06);
      ctx.rotate(0.3 + pecAngle);
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.quadraticCurveTo(s * 0.08, s * 0.18, -s * 0.16, s * 0.22);
      ctx.quadraticCurveTo(-s * 0.08, s * 0.08, 0, 0);
      ctx.fillStyle = f.pal.fin;
      ctx.globalAlpha = 0.88;
      ctx.fill();
      ctx.restore();

      // 5. GILL COVER CURVE (Operculum)
      ctx.beginPath();
      ctx.arc(s * 0.18, 0, s * 0.16, -Math.PI * 0.42, Math.PI * 0.42);
      ctx.strokeStyle = 'rgba(0,0,0,0.22)';
      ctx.lineWidth = Math.max(1, s * 0.015);
      ctx.stroke();

      // 6. EYE (Realistic with bright catchlight)
      const eyeR = Math.max(2, s * 0.052);
      const eyeX = s * 0.36;
      const eyeY = -s * 0.06;
      ctx.beginPath();
      ctx.arc(eyeX, eyeY, eyeR, 0, Math.PI * 2);
      ctx.fillStyle = '#ffffff';
      ctx.fill();
      ctx.beginPath();
      ctx.arc(eyeX + eyeR * 0.15, eyeY, eyeR * 0.65, 0, Math.PI * 2);
      ctx.fillStyle = '#0f172a';
      ctx.fill();
      ctx.beginPath();
      ctx.arc(eyeX + eyeR * 0.35, eyeY - eyeR * 0.25, eyeR * 0.28, 0, Math.PI * 2);
      ctx.fillStyle = '#ffffff';
      ctx.fill();

      // 7. BARBEL / WHISKERS (For Big Majestic Koi)
      if (f.isBig) {
        ctx.beginPath();
        ctx.moveTo(s * 0.5, s * 0.02);
        ctx.quadraticCurveTo(s * 0.57, s * 0.08 + wig * 2, s * 0.53, s * 0.15);
        ctx.strokeStyle = f.pal.fin;
        ctx.lineWidth = 1.6;
        ctx.stroke();
      }

      // 8. SCALE IRIDESCENT SHEEN
      ctx.beginPath();
      ctx.ellipse(s * 0.05, -s * 0.06, s * 0.24, s * 0.06, -0.08, 0, Math.PI * 2);
      ctx.fillStyle = 'rgba(255,255,255,0.32)';
      ctx.fill();

      ctx.restore();
    }
  }

  wave(baseY, freq, speed, t, amp, fill, foam = false) {
    const ctx = this.ctx, w = this.width, h = this.height;
    ctx.save(); ctx.beginPath(); ctx.moveTo(0, h);
    const step = 10;
    for (let x = 0; x <= w + step; x += step) {
      const y = baseY + Math.sin(x * freq + t * speed) * amp + Math.cos(x * freq * 1.8 - t * 1.5) * (amp * 0.4);
      ctx.lineTo(x, y);
    }
    ctx.lineTo(w, h); ctx.closePath();
    ctx.fillStyle = fill; ctx.fill();
    if (foam) {
      ctx.beginPath();
      for (let x = 0; x <= w + step; x += step) {
        const y = baseY + Math.sin(x * freq + t * speed) * amp + Math.cos(x * freq * 1.8 - t * 1.5) * (amp * 0.4);
        if (x === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
      }
      ctx.lineWidth = 2.5; ctx.strokeStyle = '#f0f9ff'; ctx.stroke();
    }
    ctx.restore();
  }

  // =========================================================================
  // TRANSITION 2: RIVER -> FOREST (Pine Trees + Soaring Flocks of Birds)
  // Simple flat GEOMETRIC PINE TREES (triangular layered) + Flocks of Birds
  // ZERO LAG — ultra-lightweight pure vector fills.
  // =========================================================================
  treesAbsorbToForest(onMidpoint, onComplete) {
    if (this.isAnimating) return;
    this.isAnimating = true;
    this.initAudio();
    this.playForestAudio();

    this.canvas.style.display = 'block';
    this.canvas.style.opacity = '1';

    const overlay = document.getElementById('transition-ambient-overlay');
    if (overlay) overlay.className = 'transition-ambient-overlay active-forest';

    // 1. Pre-generate simple flat pine trees
    this.initPineTrees();

    // 2. Pre-generate soaring flocks of birds
    this.initBirds();

    const dur = 1850; // Snappy and smooth
    const t0 = performance.now();
    let mid = false;

    const loop = (now) => {
      const el = now - t0;
      const p = Math.min(el / dur, 1);
      const t = el / 1000;
      this.ctx.clearRect(0, 0, this.width, this.height);

      let growth = 0, dissolve = 0;
      if (p < 0.45) {
        const e = p / 0.45;
        growth = Math.min(1, e * e * (3 - 2*e) * 1.1);
      } else if (p <= 0.55) {
        growth = 1;
      } else {
        growth = 1;
        const e = (p - 0.55) / 0.45;
        dissolve = e * e * (3 - 2*e);
      }

      if (p >= 0.48 && !mid) { mid = true; if (onMidpoint) onMidpoint(); }

      // 1. Forest green sky & ground background
      this.drawForestGround(growth, dissolve);

      // 2. Flat geometric pine trees rising from bottom
      this.drawPineTrees(growth, dissolve);

      // 3. Flocks of BIRDS soaring across the canopy and sky
      this.drawBirds(growth, dissolve, t);

      // 4. Floating leaf particles during dissolve
      this.drawLeafParticles(p, dissolve, t);

      if (p < 1) {
        this.animId = requestAnimationFrame(loop);
      } else {
        this.finish(onComplete);
      }
    };
    this.animId = requestAnimationFrame(loop);
  }

  initPineTrees() {
    this.pineTrees = [];
    const w = this.width;

    const count = 28;
    for (let i = 0; i < count; i++) {
      const layer = i % 3; // 0=back, 1=mid, 2=fore
      const x = (i / count) * (w + 200) - 100 + (Math.random() - 0.5) * (w / count) * 0.6;

      let treeH, trunkW, trunkH;
      if (layer === 0) {
        treeH = 180 + Math.random() * 100;
        trunkW = 10 + Math.random() * 4;
        trunkH = 22 + Math.random() * 8;
      } else if (layer === 1) {
        treeH = 240 + Math.random() * 130;
        trunkW = 13 + Math.random() * 5;
        trunkH = 28 + Math.random() * 10;
      } else {
        treeH = 320 + Math.random() * 180;
        trunkW = 16 + Math.random() * 8;
        trunkH = 35 + Math.random() * 14;
      }

      const baseW = treeH * (0.55 + Math.random() * 0.15);

      const greens = [
        { dark: '#2d6a1e', mid: '#4a8c3f', light: '#6aad5a' },
        { dark: '#1e6630', mid: '#3a8a50', light: '#5aaa6a' },
        { dark: '#3a7a2a', mid: '#5a9a4a', light: '#7aba6a' },
        { dark: '#2a7035', mid: '#4a9055', light: '#6ab075' },
        { dark: '#357a25', mid: '#559a45', light: '#75ba65' },
      ];
      const col = greens[i % greens.length];

      this.pineTrees.push({
        x, layer, treeH, baseW, trunkW, trunkH,
        col,
        trunkColor: '#6b4423',
        delay: layer * 0.06 + Math.random() * 0.08
      });
    }

    this.pineTrees.sort((a, b) => a.layer - b.layer);
  }

  // =========================================================================
  // BIRDS FLOCK SYSTEM (River -> Forest)
  // =========================================================================
  initBirds() {
    this.birds = [];
    const w = this.width, h = this.height;

    // Vibrant high-contrast forest bird species
    const birdColors = [
      // Golden Hawk / Eagle (Warm radiant amber & gold)
      { body: '#d97706', farWing: '#b45309', nearWing: '#fbbf24' },
      // Silver Crane / White Swift (Crisp high-contrast white & silver)
      { body: '#f1f5f9', farWing: '#cbd5e1', nearWing: '#ffffff' },
      // Azure Mountain Bluebird / Kingfisher (Vibrant electric blue)
      { body: '#0284c7', farWing: '#0369a1', nearWing: '#38bdf8' },
      // Fiery Crimson Cardinal (Ruby & coral)
      { body: '#e11d48', farWing: '#be123c', nearWing: '#fb7185' },
      // Sleek Dark Forest Falcon (Deep midnight silhouette)
      { body: '#0f172a', farWing: '#020617', nearWing: '#334155' },
    ];

    // Group A: High Soaring Flock (6-7 birds flying across upper sky in loose V formation)
    const flockCount = 7;
    const vApexX = w * 0.25;
    const vApexY = h * 0.14;
    for (let i = 0; i < flockCount; i++) {
      const side = (i % 2 === 0) ? 1 : -1;
      const rank = Math.floor((i + 1) / 2);
      const bx = vApexX - rank * 42 + (Math.random() - 0.5) * 15;
      const by = vApexY + side * rank * 24 + (Math.random() - 0.5) * 12;

      this.birds.push({
        x: bx,
        y: by,
        baseY: by,
        vx: 6.2 + Math.random() * 1.5,
        vy: -0.4 + Math.random() * 0.6,
        dir: 1,
        ws: 28 + Math.random() * 12, // wingspan
        flapSpd: 11 + Math.random() * 3,
        flapPhase: i * 0.6,
        isGliding: false,
        colors: birdColors[i % birdColors.length],
        alpha: 0.88
      });
    }

    // Group B: Foreground Majestic Soaring Birds (3 large birds swooping across upper-mid screen)
    const bigBirds = [
      { x: -60, y: h * 0.26, vx: 7.5, vy: -1.0, ws: 68, flapSpd: 7.5, colorIdx: 0 },
      { x: w * 0.35, y: h * 0.20, vx: 6.8, vy: 0.3, ws: 58, flapSpd: 8.2, colorIdx: 1 },
      { x: -140, y: h * 0.38, vx: 8.2, vy: -1.2, ws: 62, flapSpd: 7.8, colorIdx: 2 }
    ];
    for (const b of bigBirds) {
      this.birds.push({
        x: b.x,
        y: b.y,
        baseY: b.y,
        vx: b.vx,
        vy: b.vy,
        dir: 1,
        ws: b.ws,
        flapSpd: b.flapSpd,
        flapPhase: Math.random() * Math.PI * 2,
        isGliding: false,
        colors: birdColors[b.colorIdx],
        alpha: 0.95
      });
    }

    // Group C: Forest Take-Off Birds (4 birds ascending from the rising tree line into the sky)
    for (let i = 0; i < 4; i++) {
      const bx = w * 0.15 + i * w * 0.22 + (Math.random() - 0.5) * 40;
      const by = h * 0.52 + Math.random() * 50;
      this.birds.push({
        x: bx,
        y: by,
        baseY: by,
        vx: 5.0 + Math.random() * 2.0,
        vy: -4.5 - Math.random() * 2.5, // Ascending upwards into the sky
        dir: 1,
        ws: 34 + Math.random() * 14,
        flapSpd: 13 + Math.random() * 3, // Rapid flapping during take-off
        flapPhase: i * 0.9,
        isGliding: false,
        colors: birdColors[(i + 3) % birdColors.length],
        alpha: 0.92
      });
    }
  }

  drawBirds(growth, dissolve, t) {
    if (growth <= 0.05) return;
    const ctx = this.ctx;
    const alphaFade = Math.min(1, growth * 2.2) * (1 - dissolve * 0.92);
    if (alphaFade <= 0) return;

    for (const b of this.birds) {
      // Advance bird position
      b.x += b.vx;
      b.y += b.vy + Math.sin(t * 2.5 + b.flapPhase) * 0.8;

      ctx.save();
      ctx.translate(b.x, b.y);
      if (b.dir < 0) ctx.scale(-1, 1);

      // Pitch follows trajectory
      const pitch = Math.atan2(b.vy, b.vx) * 0.5;
      ctx.rotate(pitch);

      ctx.globalAlpha = b.alpha * alphaFade;

      const ws = b.ws;
      // Wing flapping cycle
      const flap = Math.sin(t * b.flapSpd + b.flapPhase);
      const wingRot = flap * 0.65;

      // 1. Bird Body & Tail (Aerodynamic profile)
      ctx.fillStyle = b.colors.body;
      ctx.beginPath();
      // Beak tip
      ctx.moveTo(ws * 0.44, 0);
      // Head crown to back
      ctx.quadraticCurveTo(ws * 0.22, -ws * 0.09, 0, -ws * 0.06);
      // Lower back to tail
      ctx.lineTo(-ws * 0.34, -ws * 0.04);
      // Forked tail feathers
      ctx.lineTo(-ws * 0.54, -ws * 0.12);
      ctx.lineTo(-ws * 0.42, 0);
      ctx.lineTo(-ws * 0.54, ws * 0.12);
      // Tail base to belly
      ctx.lineTo(-ws * 0.34, ws * 0.04);
      // Throat and breast
      ctx.quadraticCurveTo(ws * 0.12, ws * 0.12, ws * 0.34, ws * 0.04);
      ctx.closePath();
      ctx.fill();

      // 2. Far Wing (Background wing)
      ctx.save();
      ctx.translate(-ws * 0.02, -ws * 0.04);
      ctx.rotate(-wingRot);
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.quadraticCurveTo(ws * 0.08, -ws * 0.42, ws * 0.02, -ws * 0.88);
      ctx.quadraticCurveTo(-ws * 0.16, -ws * 0.68, -ws * 0.22, 0);
      ctx.closePath();
      ctx.fillStyle = b.colors.farWing;
      ctx.fill();
      ctx.restore();

      // 3. Near Wing (Foreground wing)
      ctx.save();
      ctx.translate(ws * 0.04, 0);
      ctx.rotate(wingRot * 0.96);
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.quadraticCurveTo(ws * 0.14, -ws * 0.48, ws * 0.06, -ws * 0.98);
      ctx.quadraticCurveTo(-ws * 0.18, -ws * 0.78, -ws * 0.24, 0);
      ctx.closePath();
      ctx.fillStyle = b.colors.nearWing;
      ctx.fill();
      ctx.restore();

      ctx.restore();
    }
  }

  drawForestGround(growth, dissolve) {
    const ctx = this.ctx, w = this.width, h = this.height;
    if (growth <= 0.02) return;

    const coverH = h * Math.min(growth * 1.4, 1.15);
    const topY = h - coverH;
    const alpha = Math.min(1, growth * 2) * (1 - dissolve * 0.92);
    if (alpha <= 0) return;

    ctx.save();
    ctx.globalAlpha = alpha;

    const g = ctx.createLinearGradient(0, topY, 0, h);
    g.addColorStop(0, '#1a4d1a');
    g.addColorStop(0.4, '#2d6a2d');
    g.addColorStop(0.8, '#1a5c1a');
    g.addColorStop(1, '#0f3d0f');
    ctx.fillStyle = g;
    ctx.fillRect(0, Math.max(0, topY), w, h - Math.max(0, topY));

    ctx.restore();
  }

  drawPineTrees(growth, dissolve) {
    const ctx = this.ctx, w = this.width, h = this.height;
    const alpha = (1 - dissolve * 0.96);
    if (alpha <= 0 || growth <= 0) return;

    ctx.save();
    ctx.globalAlpha = alpha;

    for (const tree of this.pineTrees) {
      const treeGrowth = Math.max(0, Math.min(1, (growth - tree.delay) / (1 - tree.delay)));
      if (treeGrowth <= 0) continue;

      // Curtain parting during dissolve
      const isLeft = tree.x < w * 0.5;
      const partDir = isLeft ? -1 : 1;
      const partOffset = partDir * dissolve * w * 0.48;

      const cx = tree.x + partOffset;
      const baseY = h;
      const visibleH = tree.treeH * treeGrowth;

      // Draw trunk
      const trunkTop = baseY - tree.trunkH * treeGrowth;
      ctx.fillStyle = tree.trunkColor;
      ctx.fillRect(cx - tree.trunkW / 2, trunkTop, tree.trunkW, tree.trunkH * treeGrowth);

      // Draw 3 triangular tiers
      const tierCount = 3;
      const tierH = visibleH / (tierCount + 0.3);

      for (let ti = 0; ti < tierCount; ti++) {
        const tierIdx = tierCount - 1 - ti;
        const widthScale = 0.45 + tierIdx * 0.28;
        const halfW = tree.baseW * widthScale * treeGrowth / 2;

        const tierBottom = baseY - tree.trunkH * treeGrowth - tierIdx * tierH * 0.72;
        const tierTop = tierBottom - tierH;

        let fillColor;
        if (tierIdx === 0) fillColor = tree.col.light;
        else if (tierIdx === 1) fillColor = tree.col.mid;
        else fillColor = tree.col.dark;

        ctx.fillStyle = fillColor;
        ctx.beginPath();
        ctx.moveTo(cx, tierTop);
        ctx.lineTo(cx - halfW, tierBottom);
        ctx.lineTo(cx + halfW, tierBottom);
        ctx.closePath();
        ctx.fill();
      }
    }

    ctx.restore();
  }

  drawLeafParticles(progress, dissolve, t) {
    if (dissolve <= 0.05) return;
    const ctx = this.ctx;

    if (Math.random() < 0.4 && (!this._leaves || this._leaves.length < 22)) {
      if (!this._leaves) this._leaves = [];
      this._leaves.push({
        x: Math.random() * this.width,
        y: Math.random() * this.height * 0.8,
        vx: 3 + Math.random() * 5,
        vy: 0.5 + Math.random() * 2,
        rot: Math.random() * Math.PI * 2,
        spin: (Math.random() - 0.5) * 0.15,
        sz: 6 + Math.random() * 10,
        a: 1,
        col: ['#4a8c3f', '#6aad5a', '#3a8a50', '#559a45', '#7aba6a'][Math.floor(Math.random() * 5)]
      });
    }

    if (this._leaves) {
      for (let i = this._leaves.length - 1; i >= 0; i--) {
        const l = this._leaves[i];
        l.x += l.vx;
        l.y += l.vy + Math.sin(t * 3 + l.sz) * 1.2;
        l.rot += l.spin;
        l.a -= 0.018;
        if (l.a <= 0 || l.x > this.width + 50) { this._leaves.splice(i, 1); continue; }

        ctx.save();
        ctx.translate(l.x, l.y);
        ctx.rotate(l.rot);
        ctx.globalAlpha = l.a;
        ctx.fillStyle = l.col;
        ctx.beginPath();
        ctx.ellipse(0, 0, l.sz, l.sz * 0.4, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
    }
  }

  // =========================================================================
  // TRANSITION 3: -> SOLAR (clouds close in, the sun flashes through, the clouds part)
  // Two banks of cumulus roll in from the left and right edges and meet in the
  // middle: the screen is fully covered from p ≈ 0.36 until they part at 0.54
  // (the apps swap at 0.5, during the flash). Light leaks through the seam, then the sun flashes
  // through it with a burst of rays and lights the clouds gold; the banks drift
  // back out to the sides, a little towards the viewer, and thin out to reveal
  // Solar Eyes.
  // The banks are painted once into off-screen canvases at half resolution
  // (clouds are soft, so it does not show) and kept while the window size stays
  // the same: a frame only moves those canvases and fills a few cached gradients.
  // Closing uses cubic-bezier(0.32, 0.72, 0, 1) (they slide in like drawers: moving
  // at once, settling as they meet); parting uses cubic-bezier(0.23, 1, 0.32, 1)
  // (an exit: the app shows quickly).
  // =========================================================================
  cloudsToSolar(onMidpoint, onComplete) {
    if (this.isAnimating) return;
    this.isAnimating = true;
    const reduce = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    this.initAudio();
    if (!reduce) this.playSolarAudio();

    const overlay = document.getElementById('transition-ambient-overlay');
    if (overlay) overlay.className = 'transition-ambient-overlay active-solar';

    this.initCloudScene();

    this.canvas.style.display = 'block';
    this.canvas.style.opacity = '1';

    if (reduce) {
      // Reduced motion: nothing slides, turns or flashes. A still frame of the closed clouds with the
      // sun behind them (drawn once, off screen) fades in, the apps swap under it, and it fades out.
      const still = this._cloudStill || (this._cloudStill = document.createElement('canvas'));
      still.width = this.width; still.height = this.height;
      this.drawCloudScene(0.5, 0, still.getContext('2d'));
      const rdur = 700, r0 = performance.now();
      let rmid = false;
      const fade = (now) => {
        const p = Math.min((now - r0) / rdur, 1);
        const a = p < 0.35 ? p / 0.35 : p > 0.6 ? (1 - p) / 0.4 : 1;
        this.ctx.clearRect(0, 0, this.width, this.height);
        this.ctx.globalAlpha = a;
        this.ctx.drawImage(still, 0, 0);
        this.ctx.globalAlpha = 1;
        if (p >= 0.5 && !rmid) { rmid = true; if (onMidpoint) onMidpoint(); }
        if (p < 1) this.animId = requestAnimationFrame(fade);
        else this.finish(onComplete);
      };
      this.animId = requestAnimationFrame(fade);
      return;
    }

    const dur = 2000;
    const t0 = performance.now();
    let mid = false;

    const loop = (now) => {
      const el = now - t0;
      const p = Math.min(el / dur, 1);
      this.ctx.clearRect(0, 0, this.width, this.height);

      if (p >= 0.5 && !mid) { mid = true; if (onMidpoint) onMidpoint(); }

      this.drawCloudScene(p, el / 1000);

      if (p < 1) {
        this.animId = requestAnimationFrame(loop);
      } else {
        this.finish(onComplete);
      }
    };
    this.animId = requestAnimationFrame(loop);
  }

  initCloudScene() {
    const w = this.width, h = this.height, ctx = this.ctx;
    if (!w || !h) return;
    if (this._clouds && this._clouds.w === w && this._clouds.h === h) return; // same size: the painted banks still fit
    const m = Math.min(w, h);
    const sunX = w * 0.5, sunY = h * 0.42;                 // on the seam, a little above the middle
    const sunR = Math.max(30, m * 0.065);
    const far = Math.hypot(Math.max(sunX, w - sunX), Math.max(sunY, h - sunY));

    // Overcast colours: the gold comes from the sun, later
    const FRONT = { top: '#dfe6f0', bottom: '#b8c4d6', shadow: [150, 166, 192], light: [236, 241, 248], hi: [252, 253, 255] };
    const BACK = { top: '#aab6ca', bottom: '#7f8ea8', shadow: [112, 126, 152], light: [194, 204, 220], hi: [218, 225, 236] };
    // A layer = a left and a right bank. Closed, each bank's solid body reaches `ov` past the middle, so the two
    // overlap there whatever their billows do; off screen, the billows are past the screen edge.
    const layer = (pal, R, seeds, ovFrac, inAt, inDur, outAt, zoom, phase) => {
      const ov = w * ovFrac + R * 0.15;
      const bodyW = w * 0.5 + ov + w * 0.06;             // the outer edge stays off screen even when closed
      return {
        ov, off: -(R * 1.5) - 8, inAt, inDur, outAt, zoom, phase,
        banks: seeds.map(seed => this.paintCloudBank(bodyW, R, h, seed, pal)),
      };
    };
    const R = Math.max(56, m * 0.16);
    // The back layer leads on the way in and trails on the way out; the front one meets at 0.36 and parts at 0.54
    const back = layer(BACK, R * 1.15, [11, 29], 0.10, 0.00, 0.32, 0.58, 0.06, 1.3);
    const front = layer(FRONT, R, [7, 53], 0.04, 0.03, 0.33, 0.54, 0.12, 0);

    // Unit gradients (radius 1, drawn through translate + scale)
    const unit = (stops) => {
      const g = ctx.createRadialGradient(0, 0, 0, 0, 0, 1);
      for (const [o, c] of stops) g.addColorStop(o, c);
      return g;
    };
    const leak = unit([[0, 'rgba(255,246,214,1)'], [0.22, 'rgba(255,228,160,0.75)'], [0.6, 'rgba(255,206,120,0.22)'], [1, 'rgba(255,196,110,0)']]);
    const glow = unit([[0, 'rgba(255,250,228,1)'], [0.18, 'rgba(255,230,160,0.8)'], [0.5, 'rgba(255,196,100,0.28)'], [1, 'rgba(255,170,80,0)']]);
    const tint = unit([[0, 'rgba(255,214,128,0.9)'], [0.35, 'rgba(255,196,110,0.5)'], [1, 'rgba(255,184,96,0)']]);
    const flash = unit([[0, 'rgba(255,253,244,1)'], [0.45, 'rgba(255,243,212,0.9)'], [1, 'rgba(255,230,176,0.7)']]);
    const disc = ctx.createRadialGradient(-sunR * 0.25, -sunR * 0.25, 0, 0, 0, sunR);
    disc.addColorStop(0, '#fffdf3');
    disc.addColorStop(0.55, '#fff0bd');
    disc.addColorStop(0.86, '#ffd36a');
    disc.addColorStop(1, '#f5b83d');
    // Rays around the origin, long enough to reach the corners
    const rayLen = far * 1.1;
    const rays = new Path2D();
    const RAYS = 18;
    for (let k = 0; k < RAYS; k++) {
      const a = k / RAYS * Math.PI * 2;
      const len = rayLen * (k % 2 ? 0.62 : 1);
      const half = k % 2 ? 0.026 : 0.04;
      rays.moveTo(Math.cos(a) * sunR * 1.15, Math.sin(a) * sunR * 1.15);
      rays.lineTo(Math.cos(a - half) * len, Math.sin(a - half) * len);
      rays.lineTo(Math.cos(a + half) * len, Math.sin(a + half) * len);
      rays.closePath();
    }
    const raysGrad = ctx.createRadialGradient(0, 0, sunR, 0, 0, rayLen);
    raysGrad.addColorStop(0, 'rgba(255,236,170,0.75)');
    raysGrad.addColorStop(0.3, 'rgba(255,214,130,0.28)');
    raysGrad.addColorStop(1, 'rgba(255,200,110,0)');

    this._clouds = { w, h, sunX, sunY, sunR, far, back, front, leak, glow, tint, flash, disc, rays, raysGrad };
  }

  // One bank of cumulus, seen from the left (the right bank is drawn mirrored). Local x runs from the bank's outer
  // edge (0) to the end of its solid body (bodyW); the lobes of the leading edge stick out beyond bodyW.
  paintCloudBank(bodyW, R, h, seed, pal) {
    const padY = R, cw = bodyW + R * 1.5, ch = h + padY * 2, S = 0.5;
    const img = document.createElement('canvas');
    img.width = Math.ceil(cw * S); img.height = Math.ceil(ch * S);
    const g = img.getContext('2d');
    g.scale(S, S);
    const rnd = NatureWaterTransition._rng(seed);
    const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;

    // 1. The solid body: opaque, so the screen is covered wherever it reaches (the puffs only give it a shape)
    const base = g.createLinearGradient(0, 0, 0, ch);
    base.addColorStop(0, pal.top); base.addColorStop(1, pal.bottom);
    g.fillStyle = base; g.fillRect(0, 0, bodyW - R * 0.15, ch);

    // 2. Where the puffs go: big ones over the body, smaller ones between them, and along the leading edge an
    //    uneven column of big lobes, each with a few small lobes on its outer side (a cauliflower edge)
    const puffs = [];
    const scatter = (step, rMin, rMax, keep, xMax) => {
      for (let y = -R * 0.3; y < ch + R * 0.3; y += step * 0.8) {
        for (let x = rnd() * step * 0.5; x < xMax; x += step) {
          if (rnd() < keep) puffs.push([x + (rnd() - 0.5) * step * 0.8, y + (rnd() - 0.5) * step * 0.6, R * (rMin + rnd() * (rMax - rMin))]);
        }
      }
    };
    scatter(R * 1.3, 0.7, 1.15, 1, bodyW - R * 0.6);
    scatter(R * 0.7, 0.35, 0.55, 0.35, bodyW - R * 0.4);
    for (let y = -padY * 0.6; y < ch + padY * 0.6;) {
      const r = R * (0.55 + rnd() * 0.5);
      const x = bodyW - r * 0.3 + (rnd() - 0.5) * R * 0.7;
      puffs.push([x, y, r]);
      for (let k = 0, n = Math.floor(rnd() * 2.2); k < n; k++) {
        const a = (rnd() - 0.5) * 2.4;                    // within about 70° of the leading direction
        puffs.push([x + Math.cos(a) * r * 0.62, y + Math.sin(a) * r * 0.62, r * (0.38 + rnd() * 0.22)]);
      }
      y += r * (0.9 + rnd() * 0.6);
    }
    // Top to bottom: each puff's bright top overlaps the shaded underside of the puffs above it
    puffs.sort((a, b) => a[1] - b[1]);

    // 3. Each puff is soft-edged (no rim, so neighbours merge): a shaded underside a little lower, then the lit
    //    top, offset towards the light (up, and towards the middle of the screen where the sun will be)
    const sh0 = rgba(pal.shadow, 0.8), sh1 = rgba(pal.shadow, 0.6), sh2 = rgba(pal.shadow, 0);
    const hi = rgba(pal.hi, 1), li0 = rgba(pal.light, 0.95), li1 = rgba(pal.light, 0.5), li2 = rgba(pal.light, 0);
    for (const [x, y, r] of puffs) {
      const sy = y + r * 0.2;
      let gr = g.createRadialGradient(x, sy, 0, x, sy, r);
      gr.addColorStop(0, sh0); gr.addColorStop(0.6, sh1); gr.addColorStop(1, sh2);
      g.fillStyle = gr; g.beginPath(); g.arc(x, sy, r, 0, Math.PI * 2); g.fill();
      const lx = x + r * 0.1, ly = y - r * 0.12, lr = r * 0.88;
      gr = g.createRadialGradient(lx + lr * 0.1, ly - lr * 0.2, 0, lx, ly, lr);
      gr.addColorStop(0, hi); gr.addColorStop(0.6, li0); gr.addColorStop(0.85, li1); gr.addColorStop(1, li2);
      g.fillStyle = gr; g.beginPath(); g.arc(lx, ly, lr, 0, Math.PI * 2); g.fill();
    }

    // 4. Cloud bases are darker: shade the lower part (only where something is painted)
    g.globalCompositeOperation = 'source-atop';
    const shade = g.createLinearGradient(0, 0, 0, ch);
    shade.addColorStop(0, 'rgba(255,255,255,0.12)');
    shade.addColorStop(0.45, 'rgba(70,84,112,0)');
    shade.addColorStop(1, 'rgba(52,64,92,0.28)');
    g.fillStyle = shade; g.fillRect(0, 0, cw, ch);
    g.globalCompositeOperation = 'source-over';

    return { img, bodyW, padY, cw, ch };
  }

  drawCloudScene(p, t, ctx = this.ctx) {
    const C = this._clouds;
    if (!C) return;
    const w = this.width, h = this.height;
    const NWT = NatureWaterTransition, c01 = NWT._c01, smooth = NWT._smooth;

    ctx.save();

    // 1. The banks, back layer first: in from the sides (drawer curve), out again (ease-out) while they come a
    //    little towards the viewer and thin out at the end
    const fade = 1 - smooth(c01((p - 0.72) / 0.22));
    for (const L of [C.back, C.front]) {
      const close = NWT._easeDrawer(c01((p - L.inAt) / L.inDur));
      const part = NWT._easeOut(c01((p - L.outAt) / (1 - L.outAt)));
      if (close <= 0 || fade <= 0) continue;
      const closed = w * 0.5 + L.ov;
      const lead = L.off + (closed - L.off) * close - (closed - L.off + w * 0.05) * part; // left bank's leading edge
      const zoom = 1 + L.zoom * part;
      L.banks.forEach((b, i) => {
        const bob = Math.sin(t * 0.9 + i * 2.1 + L.phase) * h * 0.005;
        ctx.save();
        ctx.globalAlpha = fade;
        if (zoom !== 1) { ctx.translate(w / 2, h / 2); ctx.scale(zoom, zoom); ctx.translate(-w / 2, -h / 2); }
        if (i === 1) { ctx.translate(w - lead, bob); ctx.scale(-1, 1); } else ctx.translate(lead, bob);
        ctx.drawImage(b.img, -b.bodyW, -b.padY, b.cw, b.ch);
        ctx.restore();
      });
    }

    // 2. The sun's timeline
    const leakA = smooth(c01((p - 0.20) / 0.14)) * (1 - smooth(c01((p - 0.48) / 0.12))); // light through the seam
    const burst = NWT._easeOut(c01((p - 0.38) / 0.16));                                  // the sun breaks through
    const sunA = burst * (1 - smooth(c01((p - 0.54) / 0.18)));                           // ... and fades as they part
    const flashA = smooth(Math.max(0, 1 - Math.abs(p - 0.48) / 0.075));                  // one brief flash
    const lit = Math.max(leakA * 0.3, sunA);                                             // clouds warm up around it

    // 3. Sunlight on the clouds (source-atop: only where clouds are painted)
    if (lit > 0.01) {
      ctx.save();
      ctx.globalCompositeOperation = 'source-atop';
      ctx.globalAlpha = lit * 0.85;
      ctx.translate(C.sunX, C.sunY); ctx.scale(C.far * 0.85, C.far * 0.85);
      ctx.fillStyle = C.tint; ctx.fillRect(-1, -1, 2, 2);
      ctx.restore();
    }

    // 4. A tall streak of light where the banks meet
    if (leakA > 0.01) {
      ctx.save();
      ctx.globalCompositeOperation = 'screen';
      ctx.globalAlpha = leakA;
      ctx.translate(C.sunX, C.sunY); ctx.scale(Math.max(24, w * 0.05), h * 0.7);
      ctx.fillStyle = C.leak; ctx.fillRect(-1, -1, 2, 2);
      ctx.restore();
    }

    // 5. The sun: glow and turning rays that grow out of the seam, then the disc
    if (sunA > 0.01) {
      ctx.save();
      ctx.translate(C.sunX, C.sunY);
      ctx.globalCompositeOperation = 'screen';
      ctx.globalAlpha = sunA;
      const gr = C.sunR * (3 + 5 * burst);
      ctx.save(); ctx.scale(gr, gr); ctx.fillStyle = C.glow; ctx.fillRect(-1, -1, 2, 2); ctx.restore();
      const k = 0.25 + 0.75 * burst;
      ctx.save(); ctx.rotate(t * 0.12); ctx.scale(k, k);
      ctx.globalAlpha = sunA * 0.6; ctx.fillStyle = C.raysGrad; ctx.fill(C.rays);
      ctx.restore();
      ctx.globalCompositeOperation = 'source-over';
      ctx.globalAlpha = sunA;
      const s = 0.55 + 0.45 * burst;
      ctx.scale(s, s);
      ctx.fillStyle = C.disc; ctx.beginPath(); ctx.arc(0, 0, C.sunR, 0, Math.PI * 2); ctx.fill();
      ctx.restore();
    }

    // 6. The flash, brightest at the sun, over the whole screen
    if (flashA > 0.01) {
      ctx.save();
      ctx.globalAlpha = flashA * 0.82;
      ctx.translate(C.sunX, C.sunY); ctx.scale(C.far, C.far);
      ctx.fillStyle = C.flash; ctx.fillRect(-1, -1, 2, 2);
      ctx.restore();
    }

    ctx.restore();
  }

  // CSS cubic-bezier(x1, y1, x2, y2) as a function of linear progress (Newton steps, bisection if they stall)
  static _bezier(x1, y1, x2, y2) {
    const cx = 3 * x1, bx = 3 * (x2 - x1) - cx, ax = 1 - cx - bx;
    const cy = 3 * y1, by = 3 * (y2 - y1) - cy, ay = 1 - cy - by;
    const X = s => ((ax * s + bx) * s + cx) * s, Y = s => ((ay * s + by) * s + cy) * s;
    const dX = s => (3 * ax * s + 2 * bx) * s + cx;
    return (x) => {
      if (x <= 0) return 0;
      if (x >= 1) return 1;
      let s = x;
      for (let i = 0; i < 8; i++) {
        const e = X(s) - x;
        if (Math.abs(e) < 1e-6) return Y(s);
        const d = dX(s);
        if (Math.abs(d) < 1e-6) break;
        s -= e / d;
        if (s < 0 || s > 1) break;
      }
      let lo = 0, hi = 1;
      s = x;
      for (let i = 0; i < 40; i++) {
        const v = X(s);
        if (Math.abs(v - x) < 1e-6) break;
        if (v < x) lo = s; else hi = s;
        s = (lo + hi) / 2;
      }
      return Y(s);
    };
  }

  // mulberry32: the same clouds on every run
  static _rng(seed) {
    let a = seed >>> 0;
    return () => {
      a = (a + 0x6D2B79F5) >>> 0;
      let t = a;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  static _c01(v) { return v < 0 ? 0 : v > 1 ? 1 : v; }
  static _smooth(e) { return e * e * (3 - 2 * e); }

  renderPreview(mode = 'river', progress = 0.5) {
    this.canvas.style.display = 'block';
    this.canvas.style.opacity = '1';
    this.ctx.clearRect(0, 0, this.width, this.height);
    if (mode === 'river') {
      if (!this.fishes || this.fishes.length === 0) this.initFishes();
      const waterY = this.height * (1 - progress);
      this.drawWater(waterY, 1.2, progress);
    } else if (mode === 'solar') {
      this.initCloudScene();
      this.drawCloudScene(progress, 1.2);
    } else {
      if (!this.pineTrees || this.pineTrees.length === 0) this.initPineTrees();
      if (!this.birds || this.birds.length === 0) this.initBirds();
      const growth = Math.min(1, progress * 1.5);
      const dissolve = Math.max(0, (progress - 0.5) * 2);
      this.drawForestGround(growth, dissolve);
      this.drawPineTrees(growth, dissolve);
      this.drawBirds(growth, dissolve, 1.2);
    }
  }

  finish(onComplete) {
    this.canvas.style.opacity = '0';
    this._leaves = [];
    this.birds = [];
    this.fishes = [];
    setTimeout(() => {
      this.canvas.style.display = 'none';
      const overlay = document.getElementById('transition-ambient-overlay');
      if (overlay) overlay.className = 'transition-ambient-overlay';
      this.isAnimating = false;
      if (onComplete) onComplete();
    }, 250);
  }
}

// The two curves of the cloud transition (CSS equivalents in the comment above cloudsToSolar)
NatureWaterTransition._easeDrawer = NatureWaterTransition._bezier(0.32, 0.72, 0, 1);
NatureWaterTransition._easeOut = NatureWaterTransition._bezier(0.23, 1, 0.32, 1);

window.NatureWaterTransition = NatureWaterTransition;
