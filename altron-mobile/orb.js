/* Звёздное небо и энергетическое «ядро» ULTRON.
   Цвет ядра — красный (Альтрон), оттенок и движение — эмоция.
   Состояния: idle (тихо светится), listening (ускоряется, циан), thinking (кольца крутятся быстрее),
   speaking (поверхность «волнуется» в такт голосу). Уважает prefers-reduced-motion. */
(function () {
  "use strict";
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
  const DPR = () => Math.min(window.devicePixelRatio || 1, 2);

  // ---------------------------------------------------------- звёзды
  const sc = document.getElementById("stars");
  const sx = sc.getContext("2d");
  let stars = [];
  function makeStars() {
    const d = DPR();
    sc.width = innerWidth * d; sc.height = innerHeight * d;
    const n = Math.round(Math.min(220, (innerWidth * innerHeight) / 5200));
    stars = Array.from({ length: n }, () => ({
      x: Math.random() * sc.width, y: Math.random() * sc.height,
      r: (Math.random() * 1.1 + 0.25) * d,
      a: Math.random() * 0.6 + 0.2, sp: Math.random() * 0.6 + 0.15, ph: Math.random() * 6.28,
      hue: Math.random() < 0.12 ? 350 : (Math.random() < 0.3 ? 190 : 250),
    }));
  }
  function drawStars(t) {
    sx.clearRect(0, 0, sc.width, sc.height);
    for (const s of stars) {
      const tw = reduce.matches ? 1 : 0.55 + 0.45 * Math.sin(t * 0.001 * s.sp + s.ph);
      sx.globalAlpha = s.a * tw;
      sx.fillStyle = `hsl(${s.hue} 80% 88%)`;
      sx.beginPath(); sx.arc(s.x, s.y, s.r, 0, 6.283); sx.fill();
    }
    sx.globalAlpha = 1;
  }

  // ---------------------------------------------------------- ядро
  const cc = document.getElementById("core");
  const cx = cc.getContext("2d");
  const PRESETS = {
    idle:      { speed: 0.25, wobble: 0.025, glow: 0.62, cyan: 0.25, spin: 0.15 },
    listening: { speed: 1.0,  wobble: 0.06,  glow: 0.95, cyan: 1.0,  spin: 0.6 },
    thinking:  { speed: 1.6,  wobble: 0.05,  glow: 0.85, cyan: 0.45, spin: 1.6 },
    speaking:  { speed: 0.9,  wobble: 0.10,  glow: 1.0,  cyan: 0.35, spin: 0.7 },
    sleeping:  { speed: 0.08, wobble: 0.01,  glow: 0.30, cyan: 0.1,  spin: 0.05 },
  };
  // персонаж → основной цвет ядра
  const PERSONA_RGB = { ultron: [255, 42, 69] };
  // эмоция → оттенок и характер движения
  const MOODS = {
    neutral:   { rgb: null,            mix: 0,    speed: 1,   wobble: 0,     glow: 0 },
    joy:       { rgb: [255, 200, 70],  mix: 0.6,  speed: 1.3, wobble: 0.03,  glow: 0.15 },
    amused:    { rgb: [255, 130, 60],  mix: 0.55, speed: 1.4, wobble: 0.04,  glow: 0.1 },
    surprised: { rgb: [235, 245, 255], mix: 0.6,  speed: 1.6, wobble: 0.05,  glow: 0.3 },
    curious:   { rgb: [170, 110, 255], mix: 0.6,  speed: 1.1, wobble: 0.02,  glow: 0.05 },
    proud:     { rgb: [255, 170, 40],  mix: 0.55, speed: 0.9, wobble: 0.01,  glow: 0.2 },
    calm:      { rgb: [60, 220, 200],  mix: 0.5,  speed: 0.6, wobble: -0.01, glow: -0.05 },
    sad:       { rgb: [70, 110, 255],  mix: 0.65, speed: 0.5, wobble: -0.01, glow: -0.15 },
    concern:   { rgb: [255, 120, 175], mix: 0.55, speed: 0.7, wobble: 0,     glow: 0 },
    angry:     { rgb: [255, 10, 10],   mix: 0.7,  speed: 2.0, wobble: 0.07,  glow: 0.2 },
    cold:      { rgb: [150, 200, 255], mix: 0.6,  speed: 0.5, wobble: -0.01, glow: -0.1 },
  };
  let personaRgb = PERSONA_RGB.ultron, mood = MOODS.neutral;
  const col = { r: 255, g: 42, b: 69 };
  function moodTarget() {
    const k = mood.rgb ? mood.mix : 0;
    const m = mood.rgb || personaRgb;
    return [0, 1, 2].map((i) => personaRgb[i] + (m[i] - personaRgb[i]) * k);
  }
  const C = (a, f = 1) => `rgba(${Math.round(Math.min(255, col.r * f))},${Math.round(Math.min(255, col.g * f))},${Math.round(Math.min(255, col.b * f))},${a})`;
  const cur = { ...PRESETS.idle };
  let target = PRESETS.idle;
  let level = 0, levelTarget = 0;
  let phase = 0, spin = 0, last = performance.now();
  let particles = [];
  let W = 0, H = 0;

  function resize() {
    const d = DPR();
    const r = cc.getBoundingClientRect();
    W = cc.width = Math.max(1, r.width * d);
    H = cc.height = Math.max(1, r.height * d);
    particles = Array.from({ length: 70 }, () => ({
      a: Math.random() * 6.283, rr: 1.15 + Math.random() * 0.9, sp: (Math.random() * 0.5 + 0.2) * (Math.random() < 0.5 ? -1 : 1),
      s: Math.random() * 1.6 + 0.4, tilt: Math.random() * 0.6 + 0.2, red: Math.random() < 0.65,
    }));
    makeStars();
    if (reduce.matches) frame(performance.now(), true);
  }

  function lerp(a, b, k) { return a + (b - a) * k; }

  function drawCore(dt) {
    for (const k in cur) cur[k] = lerp(cur[k], target[k], Math.min(1, dt * 3));
    level = lerp(level, levelTarget, Math.min(1, dt * 12));
    const tc = moodTarget();
    col.r = lerp(col.r, tc[0], Math.min(1, dt * 2.5)); col.g = lerp(col.g, tc[1], Math.min(1, dt * 2.5)); col.b = lerp(col.b, tc[2], Math.min(1, dt * 2.5));
    const glow = Math.max(0.2, cur.glow + mood.glow);
    phase += dt * cur.speed * mood.speed * 2.2;
    spin += dt * cur.spin;

    const d = DPR();
    const mx = W / 2, my = H / 2;
    const R = Math.min(W, H) * 0.2;
    cx.clearRect(0, 0, W, H);
    cx.globalCompositeOperation = "lighter";

    // внешний ореол
    const halo = cx.createRadialGradient(mx, my, R * 0.3, mx, my, R * 3.2);
    halo.addColorStop(0, C(0.30 * glow + level * 0.15));
    halo.addColorStop(0.45, C(0.10 * glow, 0.5));
    halo.addColorStop(1, "rgba(0,0,0,0)");
    cx.fillStyle = halo; cx.fillRect(0, 0, W, H);

    // кольца
    const rings = [
      { r: 1.55, w: 1.2, tilt: 0.32, rot: spin * 0.9, col: null, a: 0.55, dash: [10, 14] },
      { r: 1.85, w: 1.0, tilt: 0.55, rot: -spin * 0.6 + 1, col: "69,233,255", a: 0.25 + cur.cyan * 0.45, dash: [3, 9] },
      { r: 2.2,  w: 0.8, tilt: 0.18, rot: spin * 0.35 + 2, col: null, a: 0.25, dash: [] },
    ];
    for (const g of rings) {
      cx.save();
      cx.translate(mx, my); cx.rotate(g.rot * 0.25);
      cx.scale(1, g.tilt + 0.25 * Math.sin(phase * 0.1 + g.r));
      cx.beginPath(); cx.arc(0, 0, R * g.r, 0, 6.283);
      cx.setLineDash(g.dash.map((v) => v * d));
      cx.lineDashOffset = -spin * 40 * d;
      cx.strokeStyle = g.col ? `rgba(${g.col},${g.a})` : C(g.a); cx.lineWidth = g.w * d;
      cx.shadowColor = g.col ? `rgba(${g.col},0.8)` : C(0.8); cx.shadowBlur = 8 * d;
      cx.stroke();
      cx.restore();
    }
    cx.setLineDash([]);

    // частицы на орбитах
    for (const p of particles) {
      p.a += dt * p.sp * (0.4 + cur.speed);
      const rr = R * (p.rr + (target === PRESETS.thinking ? -0.15 * Math.sin(phase + p.a) : 0));
      const x = mx + Math.cos(p.a) * rr;
      const y = my + Math.sin(p.a) * rr * p.tilt;
      const front = Math.sin(p.a) > 0;
      cx.fillStyle = p.red ? C(front ? 0.85 : 0.35, 1.15) : `rgba(120,240,255,${(front ? 0.7 : 0.25) * (0.4 + cur.cyan)})`;
      cx.beginPath(); cx.arc(x, y, p.s * d * (front ? 1.2 : 0.8), 0, 6.283); cx.fill();
    }

    // «живая» поверхность ядра
    const pts = 96;
    const wob = Math.max(0.005, cur.wobble + mood.wobble) + level * 0.22;
    cx.beginPath();
    for (let i = 0; i <= pts; i++) {
      const a = (i / pts) * 6.283;
      const n = Math.sin(a * 3 + phase) * 0.5 + Math.sin(a * 5 - phase * 1.3) * 0.3 + Math.sin(a * 8 + phase * 2.1) * 0.2;
      const r = R * (1 + n * wob);
      const x = mx + Math.cos(a) * r, y = my + Math.sin(a) * r;
      i ? cx.lineTo(x, y) : cx.moveTo(x, y);
    }
    const body = cx.createRadialGradient(mx - R * 0.25, my - R * 0.3, R * 0.05, mx, my, R * 1.15);
    body.addColorStop(0, `rgba(${Math.round(235 + col.r * 0.08)},${Math.round(225 + col.g * 0.1)},${Math.round(225 + col.b * 0.1)},${Math.min(1, 0.85 * glow + 0.15)})`);
    body.addColorStop(0.25, C(Math.min(1, 0.9 * glow), 1.2));
    body.addColorStop(0.7, C(Math.min(1, 0.75 * glow), 0.78));
    body.addColorStop(1, C(0.1, 0.25));
    cx.fillStyle = body;
    cx.shadowColor = C(0.9); cx.shadowBlur = (24 + level * 30) * d * glow;
    cx.fill();
    cx.shadowBlur = 0;

    // циановая «искра» внутри, когда слушает
    if (cur.cyan > 0.3) {
      const sp = cx.createRadialGradient(mx, my, 0, mx, my, R * 0.9);
      sp.addColorStop(0, `rgba(160,250,255,${(cur.cyan - 0.3) * 0.5 + level * 0.3})`);
      sp.addColorStop(1, "rgba(69,233,255,0)");
      cx.fillStyle = sp; cx.beginPath(); cx.arc(mx, my, R * 0.9, 0, 6.283); cx.fill();
    }
    cx.globalCompositeOperation = "source-over";
  }

  let running = true;
  function frame(t, once) {
    const dt = Math.min(0.05, (t - last) / 1000); last = t;
    if (reduce.matches) {
      // без движения: один кадр при смене состояния
      for (const k in cur) cur[k] = target[k];
      phase = 0; spin = 0;
      drawStars(t); drawCore(0);
      return;
    }
    drawStars(t); drawCore(dt);
    if (!once && running) requestAnimationFrame(frame);
  }

  window.Orb = {
    set(state) {
      target = PRESETS[state] || PRESETS.idle;
      document.body.dataset.state = state;
      if (reduce.matches) frame(performance.now(), true);
    },
    level(v) {
      levelTarget = Math.max(0, Math.min(1, v || 0));
      const av = document.getElementById("avatar");   // портрет светится в такт голосу (только он, не вся страница)
      if (av) av.style.setProperty("--lvl", levelTarget.toFixed(2));
    },
    persona(key) { personaRgb = PERSONA_RGB[key] || PERSONA_RGB.ultron; if (reduce.matches) frame(performance.now(), true); },
    mood(name) { mood = MOODS[name] || MOODS.neutral; if (reduce.matches) frame(performance.now(), true); },
    pause(p) {
      const was = running; running = !p;
      if (running && !was && !reduce.matches) { last = performance.now(); requestAnimationFrame(frame); }
    },
  };

  addEventListener("resize", resize);
  document.addEventListener("visibilitychange", () => Orb.pause(document.hidden));
  reduce.addEventListener?.("change", () => { resize(); if (!reduce.matches) requestAnimationFrame(frame); });
  resize();
  requestAnimationFrame(frame);
})();
