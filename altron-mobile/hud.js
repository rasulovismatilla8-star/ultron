/* U.L.T.R.O.N. — главная панель (HUD).
   В приложении на ПК работает через мост pywebview (голос, камера, окна); в браузере — через REST ядра (?token=…).
   Все цифры настоящие: /dashboard, /system, /perf. Ничего демонстрационного. */
(function () {
  "use strict";
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const LS = {
    get(k, d) { try { const v = localStorage.getItem("ultron.hud." + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem("ultron.hud." + k, JSON.stringify(v)); } catch {} },
  };
  const S = { desktop: false, api: null, server: "", token: "", state: "idle", level: 0, visible: true,
    confirm: null, bot: "", steps: "", camOn: false, settings: {}, page: "home", mode: null, anim: LS.get("anim", "full") };

  // ---------------------------------------------------------------- связь с ядром
  async function api(path, opts = {}) {
    const r = await fetch(S.server + path, { ...opts, headers: { "Authorization": "Bearer " + S.token, "Content-Type": "application/json", ...(opts.headers || {}) } });
    if (!r.ok) throw new Error(r.status + "");
    return r;
  }
  const getJSON = async (p) => (await api(p)).json();
  const sendJSON = async (p, method, body) => (await api(p, { method, body: JSON.stringify(body || {}) })).json();

  function toast(text, ms = 3000) {
    const t = $("#toast"); t.textContent = text; t.hidden = false;
    clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), ms);
  }
  function setOnline(on) {
    const el = $("#online"); el.classList.toggle("off", !on); el.lastElementChild.textContent = on ? "Online" : "Offline";
  }

  // ---------------------------------------------------------------- звёзды (рисуются один раз)
  function drawStars() {
    const c = $("#stars"), dpr = Math.min(2, devicePixelRatio || 1);
    c.width = innerWidth * dpr; c.height = innerHeight * dpr;
    const g = c.getContext("2d"); g.clearRect(0, 0, c.width, c.height);
    let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
    for (let i = 0; i < 260; i++) {
      const x = rnd() * c.width, y = rnd() * c.height * 0.8, r = rnd() * 1.3 * dpr;
      g.fillStyle = `rgba(${170 + rnd() * 80},${200 + rnd() * 55},255,${0.25 + rnd() * 0.6})`;
      g.beginPath(); g.arc(x, y, r, 0, 7); g.fill();
    }
  }

  // ---------------------------------------------------------------- ядро v5: голографическая Земля (≤30 кадров/с, пауза, когда окно скрыто)
  const core = { t: 0, last: 0, energy: 0, flash: 0, rot: -1.0, sparks: [] };
  function accentRGB() { return getComputedStyle(document.body).getPropertyValue("--accent-rgb").trim() || "47,200,255"; }
  // грубые контуры материков [долгота, широта] — для точечной голограммы этого достаточно
  const LAND = [
    [[-168,66],[-162,70],[-140,70],[-125,70],[-95,72],[-80,73],[-62,66],[-55,52],[-66,45],[-70,41],[-76,35],[-81,31],[-80,25],[-82,29],[-90,30],[-97,27],[-97,22],[-87,21],[-88,16],[-83,9],[-79,8],[-86,13],[-92,15],[-105,20],[-110,24],[-112,30],[-117,32],[-122,37],[-124,42],[-124,48],[-130,55],[-140,60],[-152,59],[-158,57],[-165,61]],
    [[-50,60],[-42,60],[-20,70],[-18,77],[-30,83],[-60,82],[-70,77],[-55,70]],
    [[-80,9],[-72,12],[-62,10],[-50,1],[-35,-6],[-39,-14],[-41,-22],[-48,-28],[-53,-34],[-58,-38],[-62,-41],[-65,-47],[-69,-52],[-72,-50],[-74,-42],[-72,-30],[-71,-18],[-76,-14],[-81,-5],[-80,1]],
    [[-10,36],[-9,43],[-2,44],[-5,48],[2,51],[8,54],[10,58],[5,62],[15,69],[25,71],[40,68],[55,69],[70,73],[80,73],[100,77],[115,74],[130,72],[140,72],[160,70],[180,68],[180,65],[170,60],[160,58],[156,51],[142,47],[140,40],[130,35],[127,38],[122,40],[121,32],[120,25],[110,20],[108,12],[104,9],[100,13],[99,8],[103,2],[98,8],[94,16],[90,22],[86,20],[80,15],[78,8],[73,17],[70,22],[66,25],[57,25],[56,27],[50,30],[48,29],[52,24],[56,22],[58,18],[52,15],[44,12],[40,16],[35,28],[33,31],[35,36],[28,37],[26,40],[23,36],[22,40],[19,42],[13,45],[16,41],[18,40],[12,38],[8,44],[3,43],[-1,37],[-6,36]],
    [[-17,21],[-16,28],[-10,30],[-6,35],[10,37],[11,33],[20,31],[25,32],[32,31],[34,28],[39,18],[43,12],[51,12],[49,5],[40,-3],[39,-10],[40,-15],[35,-24],[33,-29],[27,-34],[20,-35],[18,-31],[15,-26],[12,-17],[13,-8],[9,-1],[9,4],[5,6],[-4,5],[-8,4],[-13,8],[-17,14]],
    [[114,-22],[122,-18],[130,-12],[137,-12],[142,-11],[146,-19],[153,-26],[150,-37],[141,-38],[135,-35],[131,-32],[115,-34]],
    [[130,31],[135,34],[140,36],[142,41],[141,45],[144,44],[140,39],[136,36]],
    [[-5,50],[1,51],[0,53],[-3,56],[-5,58],[-6,56],[-3,54],[-5,52]],
    [[109,1],[117,7],[119,1],[116,-4],[110,-3]], [[95,5],[106,-6],[101,-3]], [[131,-1],[141,-3],[150,-10],[141,-9],[135,-4]],
    [[44,-25],[47,-25],[50,-15],[49,-12],[44,-17]], [[-24,64],[-14,64],[-14,66],[-22,66]], [[172,-41],[178,-38],[174,-46],[167,-46]],
  ];
  function inPoly(x, y, p) {
    let c = false;
    for (let i = 0, j = p.length - 1; i < p.length; j = i++) {
      const [xi, yi] = p[i], [xj, yj] = p[j];
      if ((yi > y) !== (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) c = !c;
    }
    return c;
  }
  let GLOBE_DOTS = null;
  function globeDots() {
    if (GLOBE_DOTS) return GLOBE_DOTS;
    const pts = [], D = Math.PI / 180;
    for (let lat = -56; lat <= 82; lat += 2.3) {
      const step = 2.3 / Math.max(0.3, Math.cos(lat * D));
      for (let lon = -180; lon < 180; lon += step)
        if (LAND.some((p) => inPoly(lon, lat, p))) pts.push([lat * D, lon * D, Math.random() < 0.14]);
    }
    return (GLOBE_DOTS = pts);
  }
  const CITIES = [{ n: "Москва", lat: 55.75, lon: 37.62, c: "56,240,176" }, { n: "Нью-Йорк", lat: 40.71, lon: -74.0, c: "255,77,141" }, { n: "Токио", lat: 35.68, lon: 139.69, c: "255,194,74" }];
  function drawCore(now) {
    requestAnimationFrame(drawCore);
    const fps = S.anim === "low" ? 15 : 30;
    if (!S.visible || document.hidden || S.anim === "off" && core.drawn || ST.on && !ST.min || S.page !== "home") return;
    if (now - core.last < 1000 / fps) return;
    const dt = Math.min(0.1, (now - core.last) / 1000 || 0.03); core.last = now; core.drawn = true;
    const c = $("#core"); if (!c) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1), W = c.clientWidth, H = c.clientHeight;
    if (!W || !H) return;
    if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
    const g = c.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const st = S.state, rgb = accentRGB();
    const R = Math.min(W * 0.33, H * 0.33), cx = W / 2, cy = H * 0.42;
    const speed = st === "thinking" ? 2.6 : st === "speaking" ? 1.6 : st === "listening" ? 1.3 : 0.6;
    core.t += dt * speed;
    const target = st === "speaking" ? 0.35 + S.level * 1.6 : st === "listening" ? 0.25 + S.level * 2.2 : st === "thinking" ? 0.3 : 0.08;
    core.energy += (Math.min(1, target) - core.energy) * 0.18; core.flash *= 0.94;
    const e = core.energy + core.flash, t = core.t;
    core.rot += dt * (0.09 + e * 0.35);
    g.clearRect(0, 0, W, H);

    // пьедестал и луч
    const py = cy + R * 1.32;
    const beam = g.createLinearGradient(0, py, 0, cy - R * 0.3);
    beam.addColorStop(0, `rgba(${rgb},${0.28 + e * 0.2})`); beam.addColorStop(1, `rgba(${rgb},0)`);
    g.fillStyle = beam; g.beginPath(); g.moveTo(cx - R * 0.55, py); g.lineTo(cx - R * 1.05, cy - R * 0.3); g.lineTo(cx + R * 1.05, cy - R * 0.3); g.lineTo(cx + R * 0.55, py); g.closePath(); g.fill();
    for (let k = 0; k < 6; k++) {
      const rx = R * (1.3 - k * 0.17), ry = rx * 0.17, a = 0.12 + (k % 2 ? 0.25 : 0.5) * (1 - k * 0.12);
      g.strokeStyle = `rgba(${rgb},${a})`; g.lineWidth = k === 0 ? 2.5 : 1.3;
      g.shadowColor = `rgba(${rgb},.9)`; g.shadowBlur = k === 0 ? 16 : 6;
      g.beginPath(); g.ellipse(cx, py + k * 4, rx, ry, 0, 0, Math.PI * 2); g.stroke();
      if (k === 1) { g.setLineDash([R * 0.08, R * 0.05]); g.lineDashOffset = -t * 30; g.beginPath(); g.ellipse(cx, py + 4, rx * 0.92, ry * 0.92, 0, 0, Math.PI * 2); g.stroke(); g.setLineDash([]); }
    }
    g.shadowBlur = 0;

    // атмосфера
    const atm = g.createRadialGradient(cx, cy, R * 0.85, cx, cy, R * 1.45);
    atm.addColorStop(0, `rgba(${rgb},${0.35 + e * 0.3})`); atm.addColorStop(0.35, `rgba(${rgb},0.1)`); atm.addColorStop(1, "rgba(0,0,0,0)");
    g.fillStyle = atm; g.beginPath(); g.arc(cx, cy, R * 1.45, 0, 7); g.fill();
    // океан
    const sea = g.createRadialGradient(cx - R * 0.35, cy - R * 0.4, R * 0.1, cx, cy, R);
    sea.addColorStop(0, "rgba(40,110,200,.55)"); sea.addColorStop(0.6, "rgba(8,36,90,.75)"); sea.addColorStop(1, "rgba(2,12,34,.92)");
    g.fillStyle = sea; g.beginPath(); g.arc(cx, cy, R, 0, 7); g.fill();

    const T = 0.38, sT = Math.sin(T), cT = Math.cos(T);
    const proj = (lat, lon) => {
      const dl = lon + core.rot, cl = Math.cos(lat), sl = Math.sin(lat);
      return [cx + cl * Math.sin(dl) * R, cy - (cT * sl - sT * cl * Math.cos(dl)) * R, sT * sl + cT * cl * Math.cos(dl)];
    };
    // сетка
    g.lineWidth = 0.7;
    for (let m = 0; m < 12; m++) {
      const lon = m * Math.PI / 6; g.beginPath(); let started = false;
      for (let la = -88; la <= 88; la += 4) { const [x, y, z] = proj(la * Math.PI / 180, lon); if (z > 0) { started ? g.lineTo(x, y) : g.moveTo(x, y); started = true; } else started = false; }
      g.strokeStyle = `rgba(${rgb},0.16)`; g.stroke();
    }
    for (let la = -60; la <= 60; la += 30) {
      g.beginPath(); let started = false;
      for (let lo = 0; lo <= 360; lo += 4) { const [x, y, z] = proj(la * Math.PI / 180, lo * Math.PI / 180); if (z > 0) { started ? g.lineTo(x, y) : g.moveTo(x, y); started = true; } else started = false; }
      g.strokeStyle = `rgba(${rgb},${la === 0 ? 0.3 : 0.14})`; g.stroke();
    }
    // материки точками; «огни городов» — золотистые
    for (const [lat, lon, lit] of globeDots()) {
      const [x, y, z] = proj(lat, lon);
      if (z <= 0.02) continue;
      const s = 0.55 + z * 1.25;
      g.fillStyle = lit ? `rgba(255,214,120,${0.35 + z * 0.65})` : `rgba(${rgb},${0.18 + z * 0.75})`;
      g.fillRect(x - s / 2, y - s / 2, s, s);
    }
    // блик и кромка
    const hl = g.createRadialGradient(cx - R * 0.45, cy - R * 0.5, 0, cx - R * 0.45, cy - R * 0.5, R * 0.9);
    hl.addColorStop(0, "rgba(255,255,255,.12)"); hl.addColorStop(1, "rgba(255,255,255,0)");
    g.fillStyle = hl; g.beginPath(); g.arc(cx, cy, R, 0, 7); g.fill();
    g.strokeStyle = `rgba(${rgb},${0.7 + e * 0.3})`; g.lineWidth = 1.6; g.shadowColor = `rgba(${rgb},1)`; g.shadowBlur = 18 + e * 14;
    g.beginPath(); g.arc(cx, cy, R, 0, 7); g.stroke(); g.shadowBlur = 0;
    // города-метки на глобусе
    g.font = "600 11px 'Exo 2', sans-serif"; g.textAlign = "left";
    for (const ct of CITIES) {
      const [x, y, z] = proj(ct.lat * Math.PI / 180, ct.lon * Math.PI / 180);
      if (z <= 0.1) continue;
      const p = (t * 0.8 + ct.lon) % 1.6 / 1.6;
      g.strokeStyle = `rgba(${ct.c},${(1 - p) * z})`; g.lineWidth = 1.4; g.beginPath(); g.arc(x, y, 3 + p * 14, 0, 7); g.stroke();
      g.fillStyle = `rgba(${ct.c},${z})`; g.shadowColor = `rgba(${ct.c},1)`; g.shadowBlur = 10; g.beginPath(); g.arc(x, y, 3, 0, 7); g.fill(); g.shadowBlur = 0;
      if (z > 0.35) { g.fillStyle = `rgba(230,245,255,${z})`; g.fillText(ct.n, x + 7, y - 6); }
    }
    // орбиты со спутниками
    for (let k = 0; k < 3; k++) {
      const rx = R * (1.42 + k * 0.16), ry = rx * (0.24 + k * 0.05), rot = -0.32 + k * 0.38;
      g.strokeStyle = `rgba(${rgb},${0.34 - k * 0.07})`; g.lineWidth = 1;
      g.beginPath(); g.ellipse(cx, cy, rx, ry, rot, 0, Math.PI * 2); g.stroke();
      const a = t * (0.35 + k * 0.17) * (k % 2 ? -1 : 1) + k * 2;
      for (let j = 0; j < 12; j++) {
        const aa = a - j * 0.03 * (k % 2 ? -1 : 1);
        const ex = Math.cos(aa) * rx, ey = Math.sin(aa) * ry;
        const x = cx + ex * Math.cos(rot) - ey * Math.sin(rot), y = cy + ex * Math.sin(rot) + ey * Math.cos(rot);
        g.fillStyle = `rgba(${rgb},${(1 - j / 12) * 0.9})`; g.beginPath(); g.arc(x, y, j ? 1.8 * (1 - j / 14) : 3.4, 0, 7); g.fill();
      }
    }
    // голос: волна вокруг и искры
    if (e > 0.12) {
      g.strokeStyle = `rgba(${rgb},${0.25 + e * 0.45})`; g.lineWidth = 1.5; g.beginPath();
      for (let i = 0; i <= 140; i++) {
        const a = i / 140 * Math.PI * 2, rr = R * 1.12 + Math.sin(a * 7 + t * 4) * e * 9 + Math.sin(a * 13 - t * 3) * e * 5;
        const x = cx + Math.cos(a) * rr, y = cy + Math.sin(a) * rr; i ? g.lineTo(x, y) : g.moveTo(x, y);
      }
      g.stroke();
    }
    if (e > 0.2 && core.sparks.length < 60 && Math.random() < e) { const a = Math.random() * Math.PI * 2; core.sparks.push({ a, r: R * 1.02, v: 30 + Math.random() * 80 * e, life: 1 }); }
    core.sparks = core.sparks.filter((p) => (p.life -= dt * 0.9) > 0);
    for (const p of core.sparks) { p.r += p.v * dt; g.fillStyle = `rgba(${rgb},${p.life * 0.9})`; g.beginPath(); g.arc(cx + Math.cos(p.a) * p.r, cy + Math.sin(p.a) * p.r, 1.6, 0, 7); g.fill(); }
  }

  // ---------------------------------------------------------------- голосовая волна под ядром
  const waveHist = new Array(64).fill(0);
  function drawWave() {
    const c = $("#wave"), g = c.getContext("2d"), W = c.width, H = c.height;
    g.clearRect(0, 0, W, H);
    if ($("#askInput") === document.activeElement || $("#askInput").value) return;
    const rgb = accentRGB(), n = waveHist.length, bw = W / n;
    for (let i = 0; i < n; i++) {
      const v = waveHist[i], h = Math.max(1.5, v * H * 0.95);
      g.fillStyle = `rgba(${rgb},${0.25 + v * 0.75})`;
      g.fillRect(i * bw + bw * 0.25, (H - h) / 2, bw * 0.5, h);
    }
  }
  setInterval(() => {
    if (!S.visible || document.hidden) return;
    const idle = S.state === "idle" || S.state === "sleeping";
    waveHist.push(idle ? 0.02 + Math.random() * 0.03 : Math.min(1, S.level * 2.5 + Math.random() * 0.05));
    waveHist.shift(); S.level *= 0.85; drawWave();
  }, 70);

  // ---------------------------------------------------------------- часы
  const DAYS = ["воскресенье", "понедельник", "вторник", "среда", "четверг", "пятница", "суббота"];
  const MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];
  function tick() {
    const d = new Date();
    $("#clock").textContent = String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
    $("#date").textContent = `${DAYS[d.getDay()][0].toUpperCase() + DAYS[d.getDay()].slice(1)}, ${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
    setTimeout(tick, 1000 - d.getMilliseconds() + 5);
  }

  // ---------------------------------------------------------------- состояние ядра
  const STATE_TEXT = { idle: "Онлайн", sleeping: "Не слушаю", listening: "Слушаю", thinking: "Думаю", speaking: "Говорю" };
  function setState(s) {
    S.state = s || "idle"; document.body.dataset.state = S.state;
    $("#coreState").textContent = STATE_TEXT[S.state] || S.state;
  }

  // ---------------------------------------------------------------- система и погода
  const hist = { cpu: [], gpu: [], ram: [] };
  function spark(key) {
    const c = $(`.spark[data-key="${key}"]`); if (!c) return;
    const g = c.getContext("2d"), W = c.width, H = c.height, d = hist[key], rgb = accentRGB();
    g.clearRect(0, 0, W, H); if (d.length < 2) return;
    g.beginPath();
    d.forEach((v, i) => { const x = i / 59 * W, y = H - 2 - v / 100 * (H - 4); i ? g.lineTo(x, y) : g.moveTo(x, y); });
    g.strokeStyle = `rgba(${rgb},.95)`; g.lineWidth = 1.4; g.stroke();
    g.lineTo((d.length - 1) / 59 * W, H); g.lineTo(0, H); g.closePath();
    const gr = g.createLinearGradient(0, 0, 0, H); gr.addColorStop(0, `rgba(${rgb},.3)`); gr.addColorStop(1, `rgba(${rgb},0)`);
    g.fillStyle = gr; g.fill();
  }
  function push(key, v) { hist[key].push(v); if (hist[key].length > 60) hist[key].shift(); spark(key); }
  function renderSystem(s) {
    if (!s) return;
    $("#sCpu").textContent = Math.round(s.cpu) + "%"; push("cpu", s.cpu);
    if (s.gpu) { $("#sGpu").textContent = `${s.gpu.util}% · ${s.gpu.temp}°`; push("gpu", s.gpu.util); }
    else $("#sGpu").textContent = "нет данных";
    $("#sRam").textContent = `${Math.round(s.ram_pct)}% · ${s.ram_used}/${s.ram_total} ГБ`; push("ram", s.ram_pct);
    if (s.disk) { $("#sDisk").textContent = `${Math.round(s.disk.pct)}% · своб. ${s.disk.free} ГБ`; $("#sDiskBar").style.width = s.disk.pct + "%"; }
    const n = s.net || {};
    $("#sNet").textContent = n.online ? `вх ${fmtRate(n.down_kbps)} · исх ${fmtRate(n.up_kbps)}` : "нет сети";
    $("#batRow").hidden = !s.battery;
    if (s.battery) { $("#sBat").textContent = `${s.battery.pct}%${s.battery.plugged ? " · зарядка" : ""}`; $("#sBatBar").style.width = s.battery.pct + "%"; }
    v5System(s);
  }
  const fmtRate = (k) => k >= 1024 ? (k / 1024).toFixed(1) + " МБ/с" : k + " КБ/с";
  // (вход/выход — словами: стрелки в шрифте Exo 2 читаются плохо)

  const WX = {
    clear: '<svg class="sun" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4.5"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
    partly: '<svg viewBox="0 0 24 24"><path class="sun" d="M8 3v1.5M3.5 8H5M4.8 4.8l1 1M11.2 4.8l-1 1" stroke="#ffd24a"/><circle cx="8" cy="8" r="2.8" stroke="#ffd24a"/><path class="cloud" stroke="#b8d8ff" d="M8 19h9a4 4 0 00.6-7.95A5.5 5.5 0 007.3 12.6 3.3 3.3 0 008 19z"/></svg>',
    cloudy: '<svg class="cloud" viewBox="0 0 24 24"><path d="M7 18h10a4 4 0 00.6-7.95A5.5 5.5 0 006.3 11.6 3.3 3.3 0 007 18z"/></svg>',
    fog: '<svg class="cloud" viewBox="0 0 24 24"><path d="M4 9h16M3 13h18M5 17h14"/></svg>',
    drizzle: '<svg class="rain" viewBox="0 0 24 24"><path d="M7 14h10a4 4 0 00.6-7.95A5.5 5.5 0 006.3 7.6 3.3 3.3 0 007 14z"/><path d="M9 17v1M13 17v1M17 17v1"/></svg>',
    rain: '<svg class="rain" viewBox="0 0 24 24"><path d="M7 13h10a4 4 0 00.6-7.95A5.5 5.5 0 006.3 6.6 3.3 3.3 0 007 13z"/><path d="M8 16l-1 3M12 16l-1 3M16 16l-1 3"/></svg>',
    snow: '<svg class="snow" viewBox="0 0 24 24"><path d="M7 13h10a4 4 0 00.6-7.95A5.5 5.5 0 006.3 6.6 3.3 3.3 0 007 13z"/><path d="M8 17h.01M12 19h.01M16 17h.01"/></svg>',
    storm: '<svg class="storm" viewBox="0 0 24 24"><path d="M7 13h10a4 4 0 00.6-7.95A5.5 5.5 0 006.3 6.6 3.3 3.3 0 007 13z"/><path d="M12 14l-2 4h3l-2 4"/></svg>',
  };
  function renderWeather(w) {
    if (!w) { $("#wxCity").textContent = "Нет данных о погоде"; return; }
    $("#wxIcon").innerHTML = WX[w.icon] || WX.cloudy;
    $("#wxCity").textContent = w.city + (w.country ? ", " + w.country : "");
    $("#wxTemp").textContent = (w.temp > 0 ? "+" : "") + w.temp + "°";
    $("#wxText").textContent = w.text[0].toUpperCase() + w.text.slice(1) + ` · ощущается ${w.feels}°`;
    $("#wxDays").innerHTML = "";
    for (const d of w.days || []) {
      const el = document.createElement("div");
      el.innerHTML = `${d.label}${WX[d.icon] || WX.cloudy}<b>${d.max}°</b>${d.min}°`;
      el.title = `${d.text}, осадки ${d.rain}%`;
      $("#wxDays").appendChild(el);
    }
    $("#wxMeta").innerHTML = `<span>💧 ${w.humidity}%</span><span>💨 ${w.wind} м/с</span><span>обновлено ${w.updated}</span>`;
  }

  // ---------------------------------------------------------------- план и напоминания
  function renderPlan(items, rems) {
    const ul = $("#plan"); ul.innerHTML = "";
    if (!items.length) { ul.innerHTML = '<li class="plan-empty">Пусто. Скажи «добавь в план …» или впиши ниже.</li>'; }
    for (const it of items) {
      const li = document.createElement("li"); if (it.done) li.classList.add("done");
      const cb = document.createElement("input"); cb.type = "checkbox"; cb.checked = it.done; cb.setAttribute("aria-label", it.text);
      cb.onchange = async () => { const r = await sendJSON("/plan/" + it.id, "PATCH", { done: cb.checked }); renderPlan(r.plan, S.rems || []); };
      const sp = document.createElement("span"); sp.textContent = it.text;
      const del = document.createElement("button"); del.className = "del"; del.type = "button"; del.textContent = "×"; del.setAttribute("aria-label", "Удалить «" + it.text + "»");
      del.onclick = async () => { const r = await sendJSON("/plan/" + it.id, "DELETE"); renderPlan(r.plan, S.rems || []); };
      li.append(cb, sp, del); ul.appendChild(li);
    }
    S.rems = rems;
    const ru = $("#rems"); ru.innerHTML = "";
    for (const r of (rems || []).slice(0, 4)) {
      const li = document.createElement("li"); li.innerHTML = `${r.alarm ? "⏰" : "🔔"} <b></b> — <span></span>`;
      li.querySelector("b").textContent = r.text; li.querySelector("span").textContent = r.when; ru.appendChild(li);
    }
  }

  // ---------------------------------------------------------------- устройства (индикаторы микрофона и камеры)
  function renderDevices(d) {
    if (!d) return;
    const mic = d.mic || {};
    $("#micDot").className = "dot" + (mic.on ? " on" : "");
    $("#micText").textContent = mic.on === null || mic.on === undefined ? "Микрофон: только в приложении на ПК"
      : mic.paused ? `Микрофон выключен (${mic.key || ""})` : mic.error ? mic.error : `Микрофон: ${mic.device || "включён"}`;
    $("#tgMic").checked = !!mic.on; $("#tgMic").disabled = mic.on === null || mic.on === undefined;
    $("#tgClap").checked = !!d.clap; $("#tgWake").checked = !!d.wake;
    renderCamera(d.camera || {});
  }
  function renderCamera(c) {
    const st = c.state || "off";
    S.camOn = ["on", "tracking", "starting"].includes(st);
    if (!S.camOn) ST.min = false;
    ST.on = S.camOn; if (c.mouse !== undefined) ST.mouse = !!c.mouse; updateStage();
    $("#stageState").textContent = st === "tracking" ? "● Камера · рука найдена" : "● Камера";
    const label = { off: "Выключена", starting: "Включается…", on: "Включена", tracking: "Рука найдена", missing: "Нужна установка", error: "Ошибка" }[st] || st;
    const el = $("#camState"); el.textContent = label; el.className = "cam-state" + (st === "tracking" ? " track" : S.camOn ? " on" : "");
    $("#btnCam").textContent = S.camOn ? "Выключить камеру" : "Включить режим жестов";
    $("#camHint").textContent = st === "missing" ? "Для жестов нужны OpenCV и MediaPipe — их пока нет. Попроси Ультрона подготовить установку."
      : st === "error" ? ("Камера: " + (c.error || "ошибка")) : c.allowed === false ? "Камера запрещена в настройках." : "Камера выключена. Включается только по твоей просьбе.";
    $("#camImg").hidden = !S.camOn; $("#camOff").hidden = S.camOn && !$("#camImg").hidden;
    if (!S.camOn) { $("#gesture").hidden = true; $("#camImg").removeAttribute("src"); }
    previewLoop();
  }
  async function previewLoop() {
    if (previewLoop.running || !S.desktop) return;
    previewLoop.running = true;
    while (S.camOn) {
      if (S.visible && !document.hidden) {
        try { const b = await S.api.camera_frame(); if (b) { $("#camImg").src = "data:image/jpeg;base64," + b; $("#camImg").hidden = false; $("#camOff").hidden = true; } } catch {}
      }
      await new Promise((r) => setTimeout(r, 200));
    }
    previewLoop.running = false;
  }

  // ---------------------------------------------------------------- диалог
  function startReply(userText) {
    if (userText !== undefined) $("#dlgUser").textContent = userText ? "Ты: " + userText : "";
    S.bot = ""; S.steps = "";
    $("#dlgText").textContent = ""; $("#dlgText").classList.add("typing"); $("#dlgSteps").textContent = ""; $("#dlgFiles").innerHTML = "";
  }
  function addText(t) { S.bot += t; $("#dlgText").textContent = S.bot; }
  function addStep(t) { S.steps += t; $("#dlgSteps").textContent = S.steps; }
  function endReply(finalText) {
    $("#dlgText").classList.remove("typing");
    if (finalText && !S.bot) { S.bot = finalText; $("#dlgText").textContent = finalText; }
  }
  function renderFiles(items) {
    const box = $("#dlgFiles"); box.innerHTML = "";
    for (const it of items || []) {
      const b = document.createElement("button"); b.type = "button"; b.title = it.path;
      b.innerHTML = '<span class="n"></span><span class="nm"></span><span class="where"></span>';
      b.querySelector(".n").textContent = it.n; b.querySelector(".nm").textContent = it.name; b.querySelector(".where").textContent = it.where;
      b.onclick = () => sendJSON("/files/open", "POST", { path: it.path }).catch(() => toast("Не получилось открыть"));
      box.appendChild(b);
    }
  }

  // ---------------------------------------------------------------- отправка фраз
  function say(text, confirmId) {
    text = (text || "").trim(); if (!text) return;
    $("#lastCmd").textContent = text;
    if (S.desktop) { S.api.ask(text, confirmId || null); return; }   // в приложении: ответ ещё и голосом
    chatWeb(text, confirmId);
  }
  async function chatWeb(text, confirmId) {
    startReply(text); setState("thinking");
    try {
      const r = await api("/chat", { method: "POST", body: JSON.stringify({ text, confirm_id: confirmId || null, source: "hud" }) });
      const rd = r.body.getReader(), dec = new TextDecoder(); let buf = "";
      for (;;) {
        const { value, done } = await rd.read(); if (done) break;
        buf += dec.decode(value, { stream: true }); let i;
        while ((i = buf.indexOf("\n")) >= 0) { const ln = buf.slice(0, i).trim(); buf = buf.slice(i + 1); if (ln) onEvent(JSON.parse(ln), true); }
      }
    } catch (e) { addText("Нет связи с ядром: " + e.message); }
    endReply(); setState("idle"); refreshSoon();
  }

  // ---------------------------------------------------------------- события (из приложения и из потока /chat)
  function onEvent(ev, web) {
    try { v5Log(ev); } catch {}
    switch (ev.type) {
      case "state": setState(ev.state); break;
      case "level": S.level = Math.max(S.level, ev.v || 0); break;
      case "user": startReply(ev.text); $("#lastCmd").textContent = ev.text; break;
      case "start": startReply(); break;
      case "status": if (!S.bot) $("#dlgText").textContent = ev.text; break;
      case "step": addStep(ev.text); break;
      case "delta": if (web || true) addText(ev.text); break;
      case "files": renderFiles(ev.items); S.lastFiles = ev.items; break;
      case "done": endReply(ev.text); if (ev.replace) $("#dlgText").textContent = ev.replace; refreshSoon(); break;
      case "confirm": showConfirm(ev); break;
      case "confirm_done": hideConfirm(); break;
      case "toast": toast(ev.text, ev.ms); break;
      case "sys": toast(ev.text, 5000); break;
      case "mic": refreshDevices(); break;
      case "camera": renderCamera(ev); break;
      case "gesture": onGesture(ev); break;
      case "mouse": ST.mouse = !!ev.on; updateStage(); if (!ev.on && S.camOn) toast("Управление рукой выключено", 2500); break;
      case "hand_action": if (!ST.app) toast(ev.label, 1800); break;
      case "holoapp": holoApp(ev); break;
      case "mode": applyMode(ev); break;
      case "activate": core.flash = 1; document.body.classList.remove("flash"); void document.body.offsetWidth; document.body.classList.add("flash"); break;
      case "appear": S.visible = true; refresh(); break;
      case "page": showPage(ev.page); break;
      case "hidden": S.visible = false; break;
      case "brain": renderBrainChip(ev); if (!$("#brainModal").hidden) loadBrains(); loadRouter(); break;
      case "room": if (S.page === "room") loadRoom(); loadQuota(); break;
      case "vision": renderVision(ev); break;
      case "publish": if (S.page === "portfolio") loadPortfolio();
        if (ev.state === "done") toast("✅ " + (ev.text || ev.url || "опубликовано"), 12000);
        else if (ev.state === "error") toast("⚠ " + (ev.text || "не получилось"), 12000);
        else if (ev.text) toast(ev.text, 3000);
        break;
    }
  }

  // ---------------------------------------------------------------- режимы
  const MODE_NAMES = { programming: "Программирование", english: "Английский", focus: "Фокус", gaming: "Игры", movie: "Кино", work: "Работа", home: "Дом" };
  function applyMode(ui) {
    const m = ui.mode;
    document.body.classList.remove("mode-focus", "mode-movie", "mode-gaming", "mode-programming", "mode-english");
    if (m && !["home", "work"].includes(m)) document.body.classList.add("mode-" + m);
    S.mode = m;
    $$(".actions [data-mode]").forEach((b) => b.classList.toggle("active", b.dataset.mode === m));
    const task = ui.task || (m && MODE_NAMES[m] && !["home", "work"].includes(m) ? "режим «" + MODE_NAMES[m] + "»" : "");
    $("#taskLine").hidden = !task; $("#taskText").textContent = task;
    if (ui.show_hud) { core.flash = 1; }
  }

  // ---------------------------------------------------------------- подтверждение
  function showConfirm(c) { S.confirm = c; $("#confirmText").textContent = c.question; $("#confirm").hidden = false; $("#cYes").focus(); }
  function hideConfirm() { S.confirm = null; $("#confirm").hidden = true; }
  function answer(word) { const c = S.confirm; if (!c) return; hideConfirm(); say(word, c.id); }

  // ---------------------------------------------------------------- жесты: панель предложений
  // Страницы собираются из текущего состояния: режимы, недавние проекты, план, найденные файлы, музыка.
  // Наведение — указательный палец; нажатие — щипок или задержка 1,2 с; свайп — страница; кулак — закрыть.
  const IC = {
    code: '<path d="M8 7l-5 5 5 5M16 7l5 5-5 5"/>', globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',
    en: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 15V9h4M7 12h3M14 15V9l4 6V9"/>', film: '<rect x="3" y="6" width="14" height="12" rx="2"/><path d="M17 10l4-2v8l-4-2"/>',
    focus: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/>',
    folder: '<path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z"/>', check: '<circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/>',
    file: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/>', play: '<path d="M9 5v14M15 5v14"/>', next: '<path d="M6 6l8 6-8 6zM18 6v12"/>',
    up: '<path d="M4 9v6h4l5 4V5L8 9zM16 9a4 4 0 010 6M18.5 6.5a8 8 0 010 11"/>', down: '<path d="M4 9v6h4l5 4V5L8 9z"/>', mute: '<path d="M4 9v6h4l5 4V5L8 9zM17 9l4 6M21 9l-4 6"/>',
    home: '<path d="M3 11l9-7 9 7M5 10v10h14V10"/>', stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
  };
  function gesturePages() {
    const pages = [{ title: "Быстрые действия", items: [
      { label: "Программирование", say: "включи режим программирования", icon: IC.code },
      { label: "English", say: "хочу заниматься английским", icon: IC.en },
      { label: "Браузер", say: "открой браузер", icon: IC.globe },
      { label: "Кино", say: "включи режим кино", icon: IC.film },
      { label: "Фокус", say: "включи режим фокуса", icon: IC.focus },
      { label: "Начать работу", say: "давай начнём работу", icon: IC.home },
    ] }];
    const proj = ((S.dash && S.dash.projects) || []).slice(0, 3).map((p) => ({ label: "Открыть «" + p.name + "»", say: "открой проект " + p.name + " в vs code", icon: IC.folder }));
    const plan = ((S.dash && S.dash.plan) || []).filter((i) => !i.done).slice(0, 3).map((i) => ({ label: "Готово: " + i.text, plan: i.id, icon: IC.check }));
    const cont = [...proj, ...plan].slice(0, 6);
    if (cont.length) pages.push({ title: "Продолжить", items: cont });
    if (S.lastFiles && S.lastFiles.length) pages.push({ title: "Найденные файлы", items: S.lastFiles.slice(0, 6).map((f) => ({ label: f.name, file: f.path, icon: IC.file })) });
    pages.push({ title: "Музыка и звук", items: [
      { label: "Пауза / играть", say: "пауза", icon: IC.play }, { label: "Следующий трек", say: "следующий трек", icon: IC.next },
      { label: "Громче", say: "громче", icon: IC.up }, { label: "Тише", say: "тише", icon: IC.down },
      { label: "Без звука", say: "выключи звук", icon: IC.mute }, { label: "Замолчать", stop: true, icon: IC.stop },
    ] });
    return pages;
  }
  const G = { pages: [], page: 0, hover: null, since: 0, raf: 0, pointing: false };
  function openGestureMenu() {
    G.pages = gesturePages(); if (G.page >= G.pages.length) G.page = 0;
    renderGesturePage(); $("#gesture").hidden = false; dwell();
  }
  function closeGestureMenu() { $("#gesture").hidden = true; $("#gCursor").hidden = true; setHover(null); }
  function renderGesturePage() {
    const pg = G.pages[G.page]; $("#gPageTitle").textContent = pg.title;
    const g = $("#gGrid"); g.innerHTML = "";
    pg.items.forEach((b, i) => {
      const el = document.createElement("div"); el.className = "g-btn"; el.dataset.i = i;
      el.innerHTML = `<svg viewBox="0 0 24 24">${b.icon}</svg><span></span><i class="g-ring"></i>`; el.querySelector("span").textContent = b.label;
      el.onclick = () => press(el);           // мышью тоже можно
      g.appendChild(el);
    });
    $("#gDots").innerHTML = G.pages.map((_, i) => `<i class="${i === G.page ? "on" : ""}"></i>`).join("");
    setHover(null);
  }
  function setHover(el) {
    if (el === G.hover) return;
    if (G.hover) { G.hover.classList.remove("hover"); G.hover.style.setProperty("--p", 0); }
    G.hover = el; G.since = performance.now(); if (el) el.classList.add("hover");
  }
  function dwell() {   // кольцо заполняется, пока палец держится на кнопке; 1,2 с — нажатие
    cancelAnimationFrame(G.raf);
    if ($("#gesture").hidden) return;
    if (G.hover && G.pointing) {
      const p = Math.max(0, Math.min(1, (performance.now() - G.since) / 1200)); G.hover.style.setProperty("--p", p);
      if (p >= 1) { press(G.hover); G.since = performance.now() + 800; }
    }
    G.raf = requestAnimationFrame(dwell);
  }
  async function press(el) {
    const b = G.pages[G.page] && G.pages[G.page].items[+el.dataset.i]; if (!b) return;
    el.classList.add("fire"); setTimeout(() => el.classList.remove("fire"), 450);
    toast("👌 " + b.label, 1500);
    if (b.stop) { if (S.desktop) S.api.stop(); closeGestureMenu(); return; }
    if (b.plan) {
      const r = await sendJSON("/plan/" + b.plan, "PATCH", { done: true }); renderPlan(r.plan, S.rems || []);
      if (S.dash) S.dash.plan = r.plan; G.pages = gesturePages(); if (G.page >= G.pages.length) G.page = 0; renderGesturePage(); return;
    }
    if (b.file) { sendJSON("/files/open", "POST", { path: b.file }).catch(() => toast("Не получилось открыть")); closeGestureMenu(); return; }
    closeGestureMenu(); say(b.say);
  }
  function onGesture(ev) {
    if (stageVisible() && stageGesture(ev)) return;      // камера на весь экран — своя виртуальная панель
    const ov = $("#gesture"), cur = $("#gCursor");
    $("#camGesture").textContent = { palm: "✋ ладонь", point: "☝ указательный", pinch: "🤏 щипок", fist: "✊ кулак" }[ev.gesture] || "";
    if (ev.event === "palm") openGestureMenu();
    if (ev.event === "stop") { closeGestureMenu(); if (S.desktop) S.api.stop(); toast("✋ Стоп"); return; }
    if (ev.event === "fist") { closeGestureMenu(); return; }
    if (ov.hidden) {
      if (ev.event === "swipe_left" || ev.event === "swipe_right") switchPage(ev.event === "swipe_right" ? 1 : -1);
      return;
    }
    if (ev.event === "swipe_left" || ev.event === "swipe_right") {
      G.page = (G.page + (ev.event === "swipe_right" ? 1 : -1) + G.pages.length) % G.pages.length; renderGesturePage(); return;
    }
    G.pointing = ev.x != null && (ev.gesture === "point" || ev.gesture === "pinch");
    if (G.pointing) {
      cur.hidden = false;
      const x = Math.max(0, Math.min(1, (ev.x - 0.15) / 0.7)) * innerWidth, y = Math.max(0, Math.min(1, (ev.y - 0.15) / 0.7)) * innerHeight;
      cur.style.left = x + "px"; cur.style.top = y + "px"; cur.classList.toggle("pinch", ev.gesture === "pinch");
      const hit = document.elementFromPoint(x, y);
      setHover(hit ? hit.closest(".g-btn") : null);
    } else { cur.hidden = true; setHover(null); }
    if (ev.event === "pinch" && G.hover) press(G.hover);
  }

  // ---------------------------------------------------------------- сцена: камера на весь экран + голограммы
  // Страницы: «Открытые окна» (живые снимки) → «Приложения» (все из «Пуска», по 18) → «Ультрон» (режимы и звук).
  // Нажатие — тычок пальцем (или задержать курсор на карточке 2 с). Открыл приложение/окно — дальше палец = мышь Windows.
  const ST = { on: false, min: false, mouse: false, app: null, hover: null, since: 0, raf: 0, pointing: false,
    page: 0, apps: [], wins: [], winsAt: 0 };
  const ACTS = [
    { label: "Программирование", say: "включи режим программирования", icon: IC.code },
    { label: "English", say: "хочу заниматься английским", icon: IC.en },
    { label: "Кино", say: "включи режим кино", icon: IC.film },
    { label: "Фокус", say: "включи режим фокуса", icon: IC.focus },
    { label: "Пауза / играть", say: "пауза", icon: IC.play },
    { label: "Следующий трек", say: "следующий трек", icon: IC.next },
    { label: "Громче", say: "громче", icon: IC.up },
    { label: "Тише", say: "тише", icon: IC.down },
  ];
  const APPS_PER_PAGE = 18;
  function holoPages() {
    const n = Math.max(1, Math.ceil(ST.apps.length / APPS_PER_PAGE));
    const pages = [{ kind: "wins", title: "Открытые окна" }];
    if (ST.apps.some((a) => a.fav)) pages.push({ kind: "apps", title: "Избранное", fav: true });
    for (let i = 0; i < n; i++) pages.push({ kind: "apps", title: n > 1 ? `Приложения ${i + 1}/${n}` : "Приложения", from: i * APPS_PER_PAGE });
    pages.push({ kind: "acts", title: "Ультрон" });
    return pages;
  }
  function stageVisible() { return ST.on && !ST.min && !ST.mouse; }
  function updateStage() {
    const show = stageVisible();
    $("#stage").hidden = !show;
    stagePreview();
    if (show) { stageDwell(); loadHolo(); }
  }
  async function loadHolo() {
    if (!S.desktop) return;
    if (!ST.apps.length) { try { ST.apps = await S.api.holo_apps(); } catch {} }
    await refreshWins(true); renderHolo();
  }
  async function refreshWins(force) {
    if (!S.desktop || (!force && Date.now() - ST.winsAt < 3000)) return;
    ST.winsAt = Date.now();
    try { ST.wins = await S.api.holo_windows(); } catch {}
  }
  function cardIcon(icon, name) {
    return icon ? `<img alt="" src="data:image/png;base64,${icon}">` : (name || "?").trim()[0].toUpperCase();
  }
  function renderHolo() {
    const pages = holoPages(); ST.page = Math.max(0, Math.min(ST.page, pages.length - 1));
    const pg = pages[ST.page], g = $("#holoGrid");
    $("#holoTitle").textContent = pg.title;
    $("#holoDots").innerHTML = pages.map((_, i) => `<i class="${i === ST.page ? "on" : ""}"></i>`).join("");
    g.className = "holo-grid " + pg.kind; g.innerHTML = "";
    const add = (html, data) => { const el = document.createElement("div"); el.className = "holo-card s-hit" + (pg.kind === "wins" ? " win" : "");
      el.setAttribute("role", "listitem"); el.innerHTML = html; Object.assign(el.dataset, data); el.onclick = () => stagePress(el); g.appendChild(el); return el; };
    if (pg.kind === "wins") {
      if (!ST.wins.length) g.innerHTML = '<div class="holo-empty">Открытых окон нет. Листай дальше — там все приложения 👋</div>';
      for (const w of ST.wins) {
        const el = add(`${w.thumb ? `<img class="shot" alt="" src="data:image/jpeg;base64,${w.thumb}">` : '<div class="shot">свёрнуто</div>'}<span class="nm"></span><span class="ap"></span>`, { hwnd: w.hwnd });
        el.querySelector(".nm").textContent = w.title; el.querySelector(".ap").textContent = w.app;
      }
    } else if (pg.kind === "apps") {
      const list = pg.fav ? ST.apps.filter((a) => a.fav).sort((a, b) => a.fav - b.fav) : ST.apps.slice(pg.from, pg.from + APPS_PER_PAGE);
      for (const a of list) {
        const el = add(`<div class="ic">${cardIcon(a.icon, a.name)}</div><div class="nm"></div>`, { appid: a.appid });
        el.querySelector(".nm").textContent = a.name;
      }
    } else {
      ACTS.forEach((b, i) => { const el = add(`<div class="ic"><svg viewBox="0 0 24 24">${b.icon}</svg></div><div class="nm"></div>`, { act: i }); el.querySelector(".nm").textContent = b.label; });
    }
    stageSetHover(null);
  }
  function holoPage(d) { const n = holoPages().length; ST.page = (ST.page + d + n) % n; renderHolo(); if (ST.page === 0) refreshWins(true).then(renderHolo); }
  function stagePreview() {
    // 30 кадров/с потоком MJPEG прямо с локального сервера: браузер показывает его сам, мост pywebview не занят
    const img = $("#stageImg"), want = S.server + "/camera/stream?token=" + encodeURIComponent(S.token);
    if (stageVisible() && S.desktop) { if (img.dataset.src !== want) { img.dataset.src = want; img.src = want; } }
    else if (img.dataset.src) { img.removeAttribute("src"); delete img.dataset.src; }   // закрыть поток
    if (!stagePreview.timer && S.desktop) {
      stagePreview.timer = setInterval(async () => {     // снимки окон — раз в 4 с и только на их странице
        if (!stageVisible() || ST.app || ST.page !== 0 || document.hidden) return;
        await refreshWins(true); renderHolo();
      }, 4000);
    }
  }
  function stageSetHover(el) {
    if (el === ST.hover) return;
    if (ST.hover) ST.hover.classList.remove("hover");
    ST.hover = el; ST.since = performance.now(); if (el) el.classList.add("hover");
  }
  function stageDwell() {    // запасной способ: держать курсор на карточке 2 с
    cancelAnimationFrame(ST.raf);
    if (!stageVisible()) return;
    if (ST.hover && ST.pointing && performance.now() - ST.since >= 2000) { stagePress(ST.hover); ST.since = performance.now() + 1500; }
    ST.raf = requestAnimationFrame(stageDwell);
  }
  function stagePress(el) {
    if (!el) return;
    el.classList.add("fire"); setTimeout(() => el.classList.remove("fire"), 450);
    if (el.id === "stageMouse") { S.api.mouse_mode(true); return; }
    if (el.id === "stageMin") { ST.min = true; updateStage(); toast("Камера работает в панели «Камера». Нажми на картинку, чтобы развернуть.", 3500); return; }
    if (el.id === "stageOff") { S.api.device("camera", false).then(renderDevices); return; }
    if (el.id === "holoPrev") { holoPage(-1); return; }
    if (el.id === "holoNext") { holoPage(1); return; }
    const d = el.dataset;
    if (d.hwnd) { toast("Открываю окно голограммой. Ладонь 1 с — назад.", 3000); S.api.holo_open("", +d.hwnd); return; }
    if (d.appid) { const nm = el.querySelector(".nm").textContent; toast("Открываю «" + nm + "» голограммой…", 3000); S.api.holo_open(d.appid, 0); return; }
    if (d.act !== undefined) { const b = ACTS[+d.act]; toast("👆 " + b.label, 1500); say(b.say); }
  }
  function drawSkeleton(lm) {
    const c = $("#stageSkel"), W = c.clientWidth, H = c.clientHeight;
    if (c.width !== W) { c.width = W; c.height = H; }
    const g = c.getContext("2d"); g.clearRect(0, 0, W, H);
    if (!lm) return;
    const iw = 16, ih = 9, k = Math.max(W / iw, H / ih), ox = (W - iw * k) / 2, oy = (H - ih * k) / 2;
    const P = lm.map(([x, y]) => [ox + x * iw * k, oy + y * ih * k]);
    const rgb = accentRGB();
    const bones = [[0,1],[1,2],[2,3],[3,4],[0,5],[5,6],[6,7],[7,8],[5,9],[9,10],[10,11],[11,12],[9,13],[13,14],[14,15],[15,16],[13,17],[17,18],[18,19],[19,20],[0,17]];
    g.strokeStyle = `rgba(${rgb},.7)`; g.lineWidth = 2.5; g.shadowColor = `rgba(${rgb},1)`; g.shadowBlur = 10;
    for (const [a, b] of bones) { g.beginPath(); g.moveTo(...P[a]); g.lineTo(...P[b]); g.stroke(); }
    g.fillStyle = "#fff"; for (const [x, y] of P) { g.beginPath(); g.arc(x, y, 3, 0, 7); g.fill(); }
    g.shadowBlur = 0;
  }
  const G_NAMES = { palm: "✋ ладонь", point: "☝ палец", pinch: "☝ палец", fist: "✊ кулак", three: "☝ палец" };
  const LEGEND_GRID = "☝ палец — курсор &nbsp;·&nbsp; 👆 <b>тычок</b> пальцем — нажать (или задержать на кнопке 2 с) &nbsp;·&nbsp; 👋 махнуть ладонью — листать &nbsp;·&nbsp; ✋ ладонь 1 с — назад &nbsp;·&nbsp; ✊ кулак 1 с — выключить";
  const LEGEND_APP = "☝ палец — курсор по окну &nbsp;·&nbsp; 👆 <b>тычок</b> — нажать &nbsp;·&nbsp; 👆👆 — двойное &nbsp;·&nbsp; 👆 задержать 1 с — правая кнопка &nbsp;·&nbsp; ✌ два пальца вверх/вниз — прокрутка &nbsp;·&nbsp; 👋 махнуть — другое окно &nbsp;·&nbsp; ✋ ладонь 1 с — назад к голограммам";
  function holoApp(ev) {    // окно программы стало (или перестало быть) голограммой
    ST.app = ev.on ? ev : null;
    $("#stage").classList.toggle("app-mode", !!ev.on);
    $("#stageLegend").innerHTML = ev.on ? LEGEND_APP : LEGEND_GRID;
    const f = $("#holoFrame");
    if (!ev.on) { f.hidden = true; ST.winsAt = 0; loadHolo(); return; }
    const k = ev.k || 1, [x, y, w, h] = ev.rect;
    f.style.left = (x / k - window.screenX) + "px"; f.style.top = (y / k - window.screenY - 46) + "px";
    f.style.width = (w / k) + "px"; f.style.height = (h / k) + "px";
    $("#holoFrameTitle").textContent = ev.title || ""; f.hidden = false;
  }
  function stageGesture(ev) {
    $("#stageGesture").textContent = (G_NAMES[ev.gesture] || "покажи руку") + (ev.press > 0.3 ? " · нажатие " + Math.round(ev.press * 100) + "%" : "");
    drawSkeleton(ev.lm);
    if (ST.app) {                                   // голограмма программы: нажимает сам Ультрон по окну, тут только подсказки
      const msg = { click: "👆 Нажатие", double: "👆👆 Двойное", right: "Правая кнопка", scroll: "", swipe_left: "◀ Окно", swipe_right: "Окно ▶" }[ev.action];
      if (msg) toast(msg, 900);
      return true;
    }
    if (ev.event === "swipe_left" || ev.event === "swipe_right") { holoPage(ev.event === "swipe_right" ? 1 : -1); return true; }
    if (ev.event === "back") { if (ST.page !== 0) { ST.page = 0; renderHolo(); } toast("✋ Назад", 1200); return true; }
    const cur = $("#stageCursor");
    ST.pointing = ev.x != null && ev.gesture !== "palm" && ev.gesture !== "fist";
    if (ST.pointing) {
      const r = $("#stage").getBoundingClientRect();
      const cx = ev.sx ?? ev.x, cy = ev.sy ?? ev.y;
      const x = Math.max(0, Math.min(1, (cx - 0.2) / 0.6)) * r.width, y = Math.max(0, Math.min(1, (cy - 0.2) / 0.55)) * r.height;
      cur.hidden = false; cur.style.left = x + "px"; cur.style.top = y + "px"; cur.style.setProperty("--press", ev.press || 0);
      const hit = document.elementFromPoint(r.left + x, r.top + y);
      stageSetHover(hit ? hit.closest(".s-hit") : null);
    } else { cur.hidden = true; stageSetHover(null); }
    if ((ev.event === "tap" || ev.event === "double_tap") && ST.hover) {
      cur.classList.remove("tap"); void cur.offsetWidth; cur.classList.add("tap");
      stagePress(ST.hover);
    }
    return true;
  }

  // ---------------------------------------------------------------- страницы
  const PAGES = ["home", "perf", "memory", "room", "portfolio", "guide", "settings"];
  function showPage(p) {
    S.page = p; document.body.dataset.page = p;
    $$(".pages button").forEach((b) => (b.dataset.page === p ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current")));
    $("#pageHome").hidden = p !== "home"; $("#pagePerf").hidden = p !== "perf"; $("#pageMemory").hidden = p !== "memory"; $("#pageSettings").hidden = p !== "settings"; $("#pageRoom").hidden = p !== "room"; $("#pagePortfolio").hidden = p !== "portfolio"; $("#pageGuide").hidden = p !== "guide";
    if (p === "portfolio") loadPortfolio();
    if (p === "room") startRoom();
    if (p === "perf") loadPerf(); if (p === "memory") loadMemory(); if (p === "settings") loadSettings();
  }
  function switchPage(d) { showPage(PAGES[(PAGES.indexOf(S.page) + d + PAGES.length) % PAGES.length]); }

  // ---------------------------------------------------------------- производительность
  async function loadPerf() {
    if (S.page !== "perf") return;
    try {
      const d = await getJSON("/perf");
      const kv = (el, rows) => { el.innerHTML = ""; for (const [k, v] of rows) { const a = document.createElement("span"); a.className = "k"; a.textContent = k; const b = document.createElement("span"); b.className = "v"; b.textContent = v; el.append(a, b); } };
      kv($("#perfSelf"), [["Процесс", "pythonw #" + d.self.pid], ["Память (в RAM)", d.self.ram_mb + " МБ"], ["Резерв (private)", d.self.private_mb + " МБ"],
        ["Процессор", d.self.cpu.toFixed(1) + "%"], ["Потоков", d.self.threads], ["Распознавание речи", d.whisper],
        ["Камера", (d.app.camera && d.app.camera.state) || "выкл"], ["Кеш голоса", (d.app.tts_cache_mb ?? "—") + " МБ"]]);
      const models = d.models.length ? d.models.map((m) => [m.name, m.until.includes("облако") ? "облачный мозг (Anthropic), на ПК ничего не занимает" : `${m.size_gb} ГБ, на видеокарте ${m.vram_gb} ГБ, до ${m.until}`]) : [["Загружено", "ничего — модель выгружена"]];
      models.push(["Выгружать через", d.keep_alive + " без вопросов"]);
      d.ollama_procs.forEach((p) => models.push([p.name, p.ram_mb + " МБ в RAM"]));
      kv($("#perfModels"), models);
      const s = d.system;
      kv($("#perfSys"), [["CPU", Math.round(s.cpu) + "%"], ["RAM", `${s.ram_pct}% (${s.ram_used} из ${s.ram_total} ГБ)`],
        ["GPU", s.gpu ? `${s.gpu.name}: ${s.gpu.util}%, ${s.gpu.mem_used}/${s.gpu.mem_total} МБ, ${s.gpu.temp}°` : "нет данных"],
        ["Диск", s.disk ? `своб. ${s.disk.free} из ${s.disk.total} ГБ` : "—"], ["Батарея", s.battery ? `${s.battery.pct}%${s.battery.plugged ? ", на зарядке" : ""}` : "—"],
        ["Сеть", s.net.online ? `вх ${fmtRate(s.net.down_kbps)} · исх ${fmtRate(s.net.up_kbps)}` : "нет"]]);
      const tb = $("#perfProcs"); tb.innerHTML = "";
      for (const p of d.processes) { const tr = document.createElement("tr"); [p.app, (p.ram_mb / 1024).toFixed(2) + " ГБ", p.cpu + "%", p.count].forEach((v) => { const td = document.createElement("td"); td.textContent = v; tr.appendChild(td); }); tb.appendChild(tr); }
    } catch (e) { toast("Не удалось получить данные: " + e.message); }
    clearTimeout(loadPerf.t); loadPerf.t = setTimeout(loadPerf, 3000);
  }

  // ---------------------------------------------------------------- память
  async function loadMemory() {
    try {
      const [m, p] = await Promise.all([getJSON("/memory"), getJSON("/projects")]);
      renderFacts(m.full || []);
      const pu = $("#projects"); pu.innerHTML = "";
      if (!p.projects.length) pu.innerHTML = '<li class="empty-note">Пока пусто — проекты появятся, когда я открою их в VS Code.</li>';
      for (const it of p.projects) { const li = document.createElement("li"); li.textContent = it.name; const s = document.createElement("span"); s.className = "small"; s.textContent = `${it.path} · ${new Date(it.ts * 1000).toLocaleString("ru")}`; li.appendChild(s); pu.appendChild(li); }
      const th = $("#taskHist"); th.innerHTML = "";
      if (!p.tasks.length) th.innerHTML = '<li class="empty-note">Задач ещё не было.</li>';
      for (const t of p.tasks) { const li = document.createElement("li"); li.textContent = (t.ok ? "✔ " : "⚠ ") + t.text; const s = document.createElement("span"); s.className = "small"; s.textContent = new Date(t.ts * 1000).toLocaleString("ru") + " — " + t.result; li.appendChild(s); th.appendChild(li); }
    } catch (e) { toast("Память недоступна: " + e.message); }
  }
  function renderFacts(list) {
    const ul = $("#facts"); ul.innerHTML = "";
    if (!list.length) ul.innerHTML = '<li class="empty-note">Я пока ничего о тебе не запомнил.</li>';
    for (const f of list) {
      const li = document.createElement("li");
      const inp = document.createElement("input"); inp.value = f.text; inp.setAttribute("aria-label", "Факт");
      inp.onchange = async () => { const r = await sendJSON("/memory", "PUT", { old: f.text, new: inp.value }); renderFacts(r.facts); toast("Сохранено"); };
      const src = document.createElement("span"); src.className = "src"; src.textContent = (f.source === "user" ? "ты сказал" : "заметил") + " · " + new Date(f.ts * 1000).toLocaleDateString("ru");
      const del = document.createElement("button"); del.type = "button"; del.textContent = "✕"; del.setAttribute("aria-label", "Удалить факт");
      del.onclick = async () => { const r = await sendJSON("/memory", "PUT", { old: f.text, new: "" }); renderFacts(r.facts); };
      li.append(inp, src, del); ul.appendChild(li);
    }
  }

  // ---------------------------------------------------------------- настройки
  const SET_GROUPS = [
    ["Голос", [
      ["TTS_ENGINE", "Движок голоса", "select", [["elevenlabs", "ElevenLabs — живой голос (облако, нужен ключ)"], ["silero", "Silero — офлайн, на этом ПК"], ["edge", "Edge — онлайн, бесплатно"], ["piper", "Piper — простой офлайн"]]],
      ["__ELEVEN", "Ключ ElevenLabs", "secret", "ELEVENLABS_API_KEY"],
      ["ELEVEN_VOICE_ID", "Голос ElevenLabs", "select", [["JBFqnCBsd6RMkjVDRZzb", "George — спокойный, тёплый"], ["pNInz6obpgDQGcFmaJgB", "Adam — деловой, низкий"], ["onwK4e9ZLuTAKqWW03F9", "Daniel — британский диктор"], ["N2lVS1w4EtoT3dr4eOWO", "Callum — хрипловатый, загадочный"], ["TX3LPaxmHKxFdv7VOQHJ", "Liam — молодой, чёткий"]]],
      ["ELEVEN_SPEED", "Скорость ElevenLabs", "select", [["0.9", "Медленнее"], ["1.0", "Обычная"], ["1.1", "Быстрее"], ["1.2", "Очень быстро"]]],
      ["VOICE_STYLE", "Характер голоса", "select", [["ai", "Голос ИИ — студия + лёгкое пространство"], ["studio", "Студийный, чистый"], ["soft", "Мягкий, спокойный (прежний)"], ["classic", "Металлический"]]],
      ["SILERO_SPEAKER", "Диктор (офлайн-голос)", "select", [["aidar", "Айдар — низкий, спокойный"], ["eugene", "Евгений — мягче, моложе"]]],
      ["VOICE_RATE", "Скорость речи", "select", [["slow", "Медленнее"], ["medium", "Обычная"], ["fast", "Быстрее"]]],
      ["SPEAK_REPLIES", "Отвечать голосом", "bool"],
      ["SPEAK_MAX_SENTENCES", "Сколько предложений читать вслух (0 — всё)", "select", [["3", "3"], ["6", "6"], ["10", "10"], ["0", "всё"]]],
      ["BARGE_IN", "Перебивать голосом («Ультрон» / «стоп»)", "bool"],
      ["TTS_VOICE_EN", "Голос для английского (онлайн)", "select", [["en-GB-RyanNeural", "Ryan (британский)"], ["en-GB-ThomasNeural", "Thomas (британский)"], ["en-US-GuyNeural", "Guy (американский)"]]],
    ]],
    ["Язык", [["LANGUAGES", "Распознавание речи", "select", [["ru,en", "Русский + английский (автоопределение)"], ["ru", "Только русский"], ["en", "Только английский"]]]]],
    ["Активация", [
      ["WAKE_ENABLED", "Слово «Ультрон»", "bool"], ["WAKE_SENSITIVITY", "Чувствительность к имени", "range", [0.3, 0.9, 0.05]],
      ["CLAP_ENABLED", "Два хлопка", "bool"], ["CLAP_SENSITIVITY", "Чувствительность к хлопкам", "range", [0.1, 0.9, 0.05]],
    ]],
    ["Камера и жесты", [["CAMERA_ALLOWED", "Разрешить камеру (включается только по просьбе)", "bool"],
      ["CAMERA_INDEX", "Какая камера", "select", [["0", "Встроенная (ноутбук)"], ["1", "Вторая: USB-камера или телефон"], ["2", "Третья"]]],
      ["CAMERA_NIGHT", "Ночной режим (светлее, но медленнее)", "bool"], ["GESTURES_SHOW_PREVIEW", "Показывать картинку с камеры", "bool"]]],
    ["Модель ИИ", [["__BRAIN", "Режим Ультрона — выбрать мозг (Claude или бесплатные модели)", "brainmode"],
      ["CLAUDE_MODE", "Мозг", "select", [["always", "Claude — облачный мозг (Ollama не нужна)"], ["auto", "Локальный + Claude для сложных вопросов"], ["off", "Только локальный (Ollama)"]]],
      ["CLAUDE_MODEL", "Модель Claude", "select", [["claude-opus-5-5", "Claude Opus 5.5 — умнее всех ($4/$20 за 1M токенов)"], ["claude-sonnet-5-5", "Claude Sonnet 5.5 — быстрее и дешевле ($2/$10)"], ["claude-haiku-5-5", "Claude Haiku 5.5 — самый быстрый и дешёвый ($0.10/$0.50)"]]],
      ["OLLAMA_MODEL", "Локальная модель", "models"],
      ["THINK_ANALYSIS", "Обдумывать сложные вопросы (~20 с)", "bool"], ["__KEY", "Ключ Claude API", "secret", "ANTHROPIC_API_KEY"],
      ["__GROQ", "Ключ Groq (бесплатно, console.groq.com/keys)", "secret", "GROQ_API_KEY"],
      ["__GEMINI", "Ключ Google AI Studio (бесплатно, aistudio.google.com/apikey)", "secret", "GEMINI_API_KEY"]]],
    ["OpenRouter и Agent Room", [
      ["__OPENROUTER", "Ключ OpenRouter", "secret", "OPENROUTER_API_KEY"],
      ["BRAIN_PROVIDER", "Через кого работает мозг Ультрона", "select", [["anthropic", "Claude — прямой ключ Anthropic"], ["openrouter", "OpenRouter — бесплатные модели"], ["groq", "Groq — бесплатно, очень быстро"], ["gemini", "Google AI Studio — Gemini бесплатно"]]],
      ["OPENROUTER_BRAIN_MODEL", "Модель мозга через OpenRouter", "ormodel"],
      ["ROOM_CREATOR", "Креатор — идеи, подзадачи, концепции", "ormodel"],
      ["ROOM_RESEARCHER", "Ресерчер — поиск в интернете", "ormodel"],
      ["ROOM_CODER", "Кодер — пишет код", "ormodel"],
      ["ROOM_TESTER", "Тестер — проверяет и тестирует", "ormodel"],
      ["ROOM_ANALYST", "Аналитик — разбор и выводы", "ormodel"],
      ["PROJECTS_DIR", "Куда класть созданные проекты (пусто — папка пользователя)", "text"],
      ["ROOM_WEB", "Интернет для ресерчера", "select", [["free", "Бесплатно — поиск самого Ультрона"], ["openrouter", "Поиск OpenRouter (платный, точнее)"], ["off", "Без интернета"]]],
      ["ROOM_AUTO", "Тяжёлые задачи («напиши … и проверь») отдавать команде", "bool"],
      ["ROOM_ASK", "Перед работой креатор задаёт уточняющие вопросы", "bool"]]],
    ["Погода", [["HOME_CITY", "Город", "text"]]],
    ["Режимы", [["ENGLISH_URL", "Платформа для английского", "text"], ["ENGLISH_BRIGHTNESS", "Яркость в режиме английского (пусто — не трогать)", "text"], ["MOVIE_APP", "Плеер для кино (пусто — VLC или YouTube)", "text"], ["__MODES", "Свои режимы", "modes"]]],
    ["Окно разговора", [["UI_MODE", "Где показывать разговор, когда я говорю «Ультрон»", "select", [["full", "Во весь экран (эта панель)"], ["corner", "Маленьким окошком в углу"]]]]],
    ["Запуск", [["__AUTOSTART", "Запускать вместе с Windows", "autostart"], ["HUD_ON_START", "Открывать панель при запуске", "bool"]]],
    ["Производительность", [["OLLAMA_KEEP_ALIVE", "Держать модель в памяти после вопроса", "select", [["5m", "5 минут"], ["15m", "15 минут"], ["30m", "30 минут"], ["2h", "2 часа"]]],
      ["PROACTIVE", "Предупреждать самому (батарея, диск, память)", "bool"], ["__ANIM", "Анимации панели", "anim"]]],
    ["Тема", [["__THEME", "Цвет", "theme"]]],
    ["Разрешения", [["PERM_APPS", "Программы и окна", "perm"], ["PERM_FILES", "Файлы и папки", "perm"], ["PERM_WEB", "Браузер и интернет", "perm"], ["PERM_MEDIA", "Звук и музыка", "perm"],
      ["PERM_VSCODE", "VS Code и проекты", "perm"], ["PERM_MESSAGES", "Сообщения (отправлять без вопроса)", "perm"],
      ["PERM_TERMINAL", "Терминал (опасные команды — всегда с вопросом)", "perm"], ["PERM_COMPUTER", "Управление экраном: видеть, кликать, печатать", "perm"], ["PERM_POWER", "Питание ПК", "perm"]]],
  ];
  const PERM_DEF = { PERM_POWER: "ask" };
  async function saveSetting(k, v) {
    try {
      await sendJSON("/settings", "POST", { [k]: v }); S.settings[k] = v;
      toast(k === "UI_MODE" ? (v === "corner" ? "Со следующего разговора — окошко в углу" : "Со следующего разговора — во весь экран") : "Сохранено", k === "UI_MODE" ? 3000 : 1200);
      if (k === "HOME_CITY") loadWeather(true);
    }
    catch (e) { toast("Не сохранилось: " + e.message); }
  }
  async function loadSettings() {
    let d; try { d = await getJSON("/settings"); } catch (e) { toast("Настройки недоступны"); return; }
    S.settings = d.settings; const box = $("#settings"); box.innerHTML = "";
    const [sec, start, modesList] = await Promise.all([getJSON("/secret").catch(() => ({})), getJSON("/startup").catch(() => ({})), getJSON("/modes").catch(() => ({ modes: [] }))]);
    for (const [title, fields] of SET_GROUPS) {
      const p = document.createElement("article"); p.className = "panel"; p.innerHTML = `<h2></h2>`; p.querySelector("h2").textContent = title;
      for (const [k, label, type, opts] of fields) {
        const f = document.createElement("label"); f.className = "field" + (type === "bool" || type === "autostart" ? " row" : "");
        const span = document.createElement("span"); span.textContent = label; f.appendChild(span);
        let input;
        if (type === "bool" || type === "autostart") {
          input = document.createElement("input"); input.type = "checkbox";
          input.checked = type === "autostart" ? !!start.autostart : S.settings[k] === "1";
          input.onchange = type === "autostart" ? async () => { await sendJSON("/startup", "POST", { autostart: input.checked }); toast(input.checked ? "Буду запускаться с Windows" : "Автозапуск выключен"); }
            : () => saveSetting(k, input.checked ? "1" : "0");
        } else if (type === "select" || type === "perm" || type === "models") {
          input = document.createElement("select");
          const list = type === "perm" ? [["allow", "можно"], ["ask", "спрашивать"], ["deny", "запрещено"]] : type === "models" ? (d.models || []).map((m) => [m, m]) : opts;
          for (const [v, t] of list) { const o = document.createElement("option"); o.value = v; o.textContent = t; input.appendChild(o); }
          input.value = S.settings[k] || (type === "perm" ? PERM_DEF[k] || "allow" : list[0] && list[0][0]);
          input.onchange = () => saveSetting(k, input.value);
        } else if (type === "range") {
          input = document.createElement("input"); input.type = "range"; [input.min, input.max, input.step] = opts; input.value = S.settings[k] || 0.5;
          const out = document.createElement("span"); out.className = "hint"; out.textContent = (+input.value).toFixed(2);
          input.oninput = () => (out.textContent = (+input.value).toFixed(2)); input.onchange = () => saveSetting(k, input.value);
          f.appendChild(input); f.appendChild(out); p.appendChild(f); continue;
        } else if (type === "ormodel") {
          input = modelSelect(S.settings[k] || "", (v) => saveSetting(k, v));
        } else if (type === "text") {
          input = document.createElement("input"); input.type = "text"; input.value = S.settings[k] || ""; input.onchange = () => saveSetting(k, input.value.trim());
        } else if (type === "secret") {
          const name = opts || "ANTHROPIC_API_KEY", eleven = name === "ELEVENLABS_API_KEY", orKey = name === "OPENROUTER_API_KEY";
          const freeKey = name === "GROQ_API_KEY" || name === "GEMINI_API_KEY";
          input = document.createElement("input"); input.type = "password"; input.placeholder = sec[name] === "encrypted" ? "сохранён (зашифрован)" : eleven ? "sk_…" : orKey ? "sk-or-…" : name === "GROQ_API_KEY" ? "gsk_…" : name === "GEMINI_API_KEY" ? "AIza…" : "sk-ant-…";
          input.onchange = async () => {
            const r = await sendJSON("/secret", "POST", { name, value: input.value }); input.value = ""; input.placeholder = r[name] === "encrypted" ? "сохранён (зашифрован)" : "не задан";
            toast("Ключ сохранён в зашифрованном виде. Проверяю…", 4000);
            try {
              if (eleven) {
                const c = await sendJSON("/eleven/check", "POST"); toast((c.ok ? "✔ ElevenLabs работает: " : "✖ ElevenLabs: ") + c.text, 7000);
                if (c.ok) { if (S.settings.TTS_ENGINE !== "elevenlabs") await saveSetting("TTS_ENGINE", "elevenlabs"); playElevenTest(); }
              } else if (freeKey) {
                toast("Ключ сохранён. Выберите модель в «Режиме Ультрона»", 4000); openBrains();
              } else if (orKey) {
                const c = await sendJSON("/openrouter/check", "POST"); toast((c.ok ? "✔ OpenRouter работает: " : "✖ OpenRouter: ") + c.text, 8000);
              } else { const c = await sendJSON("/claude/check", "POST"); toast((c.ok ? "✔ Claude работает: " : "✖ Claude не отвечает: ") + c.text, 7000); }
            } catch (e) { toast("Проверка не удалась: " + e.message, 6000); }
          };
          const h = document.createElement("span"); h.className = "hint"; h.textContent = "Хранится зашифрованным (Windows DPAPI) и обратно не показывается.";
          f.append(input, h); p.appendChild(f); continue;
        } else if (type === "brainmode") {
          input = document.createElement("button"); input.type = "button"; input.className = "btn"; input.textContent = "Открыть «Режим Ультрона»";
          input.onclick = (e) => { e.preventDefault(); openBrains(); };
        } else if (type === "anim") {
          input = document.createElement("select");
          for (const [v, t] of [["full", "Полные (30 кадров/с)"], ["low", "Экономные (15 кадров/с)"], ["off", "Без анимаций"]]) { const o = document.createElement("option"); o.value = v; o.textContent = t; input.appendChild(o); }
          input.value = S.anim; input.onchange = () => { S.anim = input.value; LS.set("anim", S.anim); document.body.classList.toggle("no-anim", S.anim === "off"); core.drawn = false; };
        } else if (type === "theme") {
          input = document.createElement("div"); input.className = "themes";
          for (const [v, c] of [["cyan", "#2fc8ff"], ["violet", "#a77bff"], ["crimson", "#ff4d6d"], ["emerald", "#35f0b0"]]) {
            const b = document.createElement("button"); b.type = "button"; b.style.background = c; b.setAttribute("aria-label", v); b.setAttribute("aria-pressed", String((LS.get("theme", "cyan")) === v));
            b.onclick = () => { LS.set("theme", v); applyTheme(); $$(".themes button").forEach((x) => x.setAttribute("aria-pressed", String(x === b))); };
            input.appendChild(b);
          }
        } else if (type === "modes") {
          input = document.createElement("div");
          const custom = modesList.modes.filter((m) => m.custom);
          if (!custom.length) { input.className = "hint"; input.textContent = "Нет своих режимов. Скажи: «создай режим чтение: открой телеграм и сделай громкость 20»."; }
          for (const m of custom) {
            const row = document.createElement("div"); row.className = "field row";
            const t = document.createElement("span"); t.textContent = `${m.name}: ${m.steps}`;
            const del = document.createElement("button"); del.type = "button"; del.className = "btn small ghost"; del.textContent = "Удалить";
            del.onclick = async () => { await sendJSON("/modes/" + encodeURIComponent(m.key), "DELETE"); row.remove(); loadCustomModes(); };
            row.append(t, del); input.appendChild(row);
          }
        }
        f.appendChild(input); p.appendChild(f);
      }
      box.appendChild(p);
    }
  }
  async function playElevenTest() {
    try {
      const r = await fetch(S.server + "/eleven/test", { method: "POST", headers: { Authorization: "Bearer " + S.token } });
      if (!r.ok) return;
      const a = new Audio(URL.createObjectURL(await r.blob())); a.play().catch(() => {});
    } catch (e) { /* проба голоса — не обязательна */ }
  }
  function applyTheme() { const t = LS.get("theme", "cyan"); if (t === "cyan") delete document.body.dataset.theme; else document.body.dataset.theme = t; }

  // ---------------------------------------------------------------- лента новостей (справа на главной)
  // Футбол и программирование. Сервер обновляет ленты каждые 10 минут,
  // панель подтягивает их сама; свежие новости подсвечиваются.
  const NW = { cat: LS.get("newsCat", "all"), items: [], seen: new Set(LS.get("newsSeen", [])), timer: 0 };
  const NEWS_TABS = [["all", "Все"], ["football", "Футбол"], ["code", "Код"]];
  function ago(ts) {
    const m = Math.max(0, Math.round((Date.now() / 1000 - ts) / 60));
    return m < 1 ? "только что" : m < 60 ? m + " мин" : m < 1440 ? Math.round(m / 60) + " ч" : Math.round(m / 1440) + " д";
  }
  async function loadNews(force) {
    clearTimeout(NW.timer);
    NW.timer = setTimeout(() => loadNews(), 4 * 60 * 1000);
    if (!force && (!S.visible || document.hidden)) return;
    try {
      const d = await getJSON("/news?cat=" + NW.cat + (force ? "&force=1" : ""));
      NW.cats = d.cats; NW.items = d.items; NW.updated = d.updated; renderNews(d.counts);
    } catch { if (!NW.items.length) $("#newsList").innerHTML = '<li class="empty-note">Новости сейчас недоступны.</li>'; }
  }
  function renderNews(counts) {
    const tabs = $("#newsTabs");
    tabs.innerHTML = "";
    for (const [k, name] of NEWS_TABS) {
      if (k !== "all" && NW.cats && !NW.cats[k]) continue;   // вкладки только тех лент, что есть на сервере
      const b = document.createElement("button"); b.type = "button"; b.setAttribute("role", "tab");
      b.setAttribute("aria-selected", String(NW.cat === k)); b.textContent = name;
      if (k !== "all" && NW.cats && NW.cats[k]) b.style.setProperty("--nc", NW.cats[k].color);
      b.onclick = () => { NW.cat = k; LS.set("newsCat", k); loadNews(); };
      tabs.appendChild(b);
    }
    const ul = $("#newsList"); ul.innerHTML = "";
    if (!NW.items.length) { ul.innerHTML = '<li class="empty-note">Пока пусто.</li>'; return; }
    const firstRun = !NW.seen.size;
    NW.items.forEach((it, i) => {
      const li = document.createElement("li"); li.className = "news-item";
      const fresh = !firstRun && !NW.seen.has(it.url);
      if (fresh) li.classList.add("fresh");
      const c = (NW.cats && NW.cats[it.cat]) || { color: "#2fc8ff", name: "" };
      li.style.setProperty("--nc", c.color); li.style.animationDelay = Math.min(i, 20) * 25 + "ms";
      const tag = document.createElement("span"); tag.className = "nt"; tag.textContent = c.name;
      const meta = document.createElement("small"); meta.textContent = `${it.source} · ${ago(it.ts)}`;
      const a = document.createElement("button"); a.type = "button"; a.className = "nl"; a.textContent = it.title; a.title = "Открыть в браузере";
      a.onclick = async () => { try { await sendJSON("/news/open", "POST", { url: it.url }); } catch { toast("Не открылось"); } };
      const top = document.createElement("div"); top.className = "nh"; top.append(tag, meta);
      if (fresh) { const n = document.createElement("b"); n.className = "nnew"; n.textContent = "новое"; top.appendChild(n); }
      li.append(top, a); ul.appendChild(li);
    });
    NW.items.forEach((it) => NW.seen.add(it.url));
    LS.set("newsSeen", [...NW.seen].slice(-400));
    $("#newsUpd").textContent = NW.updated ? "обновлено " + new Date(NW.updated * 1000).toLocaleTimeString("ru", { hour: "2-digit", minute: "2-digit" }) : "";
  }

  // ---------------------------------------------------------------- счётчик бесплатных запросов
  async function loadQuota() {
    try {
      const d = await getJSON("/openrouter/quota"), q = d.quota, chip = $("#quotaChip");
      if (!q) { chip.hidden = true; return; }
      chip.hidden = false; $("#quotaText").textContent = `${q.remaining}/${q.limit}`;
      chip.className = "quota-chip" + (q.remaining < 6 ? " bad" : q.remaining < 15 ? " warn" : "");
      chip.title = `Бесплатные запросы OpenRouter: осталось ${q.remaining} из ${q.limit} на сегодня (мозг на бесплатных моделях и Agent Room). Обнуляется ночью.`;
    } catch {}
  }

  // ---------------------------------------------------------------- портфолио
  const PF = { filter: "all", list: [], improve: null };
  const KIND = { web: "Сайт / игра", python: "Python", node: "Node.js" };
  async function loadPortfolio() {
    try {
      const d = await getJSON("/portfolio"); PF.list = d.projects; $("#pfRoot").textContent = d.root;
      renderPortfolio();
      if (PF.list.some((p) => p.kind === "web" && !p.thumb)) { clearTimeout(PF.t); PF.t = setTimeout(() => S.page === "portfolio" && loadPortfolio(), 6000); }
    } catch { $("#pfGrid").innerHTML = '<p class="small">Ядро недоступно.</p>'; }
  }
  function renderPublished() {
    const grid = $("#pfGrid"); grid.innerHTML = ""; grid.classList.add("pub-mode");
    const list = PF.list.filter((p) => p.github || p.url || p.vercel).sort((a, b) => (b.published || 0) - (a.published || 0));
    if (!list.length) { grid.innerHTML = '<p class="small">Пока ничего не опубликовано. Нажми «На GitHub» у проекта или скажи «опубликуй змейку».</p>'; return; }
    const copy = async (txt, what) => { try { await navigator.clipboard.writeText(txt); toast("Скопировал " + what, 3500); } catch { toast(txt, 10000); } };
    const top = document.createElement("div"); top.className = "pub-top";
    const all = document.createElement("button"); all.type = "button"; all.className = "btn small ghost publish"; all.textContent = "📋 Скопировать все ссылки";
    all.onclick = () => copy(list.map((p) => `${p.title || p.name}: ${p.url}${p.vercel && p.vercel !== p.url ? "  (Vercel: " + p.vercel + ")" : ""}${p.github && p.github !== p.url ? "  (код: " + p.github + ")" : ""}`).join("\n"), "все ссылки");
    const n = document.createElement("span"); n.className = "small"; n.textContent = `Опубликовано проектов: ${list.length}`;
    top.append(n, all); grid.appendChild(top);
    for (const p of list) {
      const row = document.createElement("article"); row.className = "pub-row";
      const pic = document.createElement("div"); pic.className = "pub-pic";
      if (p.thumb) { const img = document.createElement("img"); img.alt = ""; img.loading = "lazy"; img.src = `${S.server}/portfolio/thumb/${encodeURIComponent(p.name)}?token=${encodeURIComponent(S.token)}&t=${Math.round(p.mtime)}`; pic.appendChild(img); }
      else pic.textContent = p.kind === "python" ? "🐍" : "⬢";
      const mid = document.createElement("div"); mid.className = "pub-mid";
      const t = document.createElement("b"); t.textContent = p.title || p.name;
      const when = document.createElement("small"); when.textContent = p.published ? "опубликовано " + new Date(p.published * 1000).toLocaleString("ru", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
      const links = document.createElement("div"); links.className = "pub-links";
      const link = (ico, label, url, what) => {
        if (!url) return;
        const a = document.createElement("a"); a.href = "#"; a.className = "pub-link"; a.title = "Открыть: " + url;
        a.innerHTML = `<span class="ico"></span><span class="lbl"></span><span class="url"></span>`;
        a.querySelector(".ico").textContent = ico; a.querySelector(".lbl").textContent = label; a.querySelector(".url").textContent = url.replace(/^https:\/\//, "");
        a.onclick = async (e) => { e.preventDefault(); try { await sendJSON("/portfolio/open", "POST", { name: p.name, what }); } catch (er) { toast("Не открылось: " + er.message); } };
        const c = document.createElement("button"); c.type = "button"; c.className = "pub-copy"; c.title = "Скопировать ссылку"; c.textContent = "⧉"; c.onclick = () => copy(url, "ссылку");
        const wrap = document.createElement("div"); wrap.className = "pub-link-row"; wrap.append(a, c); links.appendChild(wrap);
      };
      const site = p.url && /github\.io|vercel\.app/.test(p.url) ? p.url : "";
      link("🌐", "Сайт", site, "site");
      link("⎇", "GitHub", p.github, "github");
      if (p.vercel && p.vercel !== site) link("▲", "Vercel", p.vercel, "vercel");
      mid.append(t, when, links);
      const btns = document.createElement("div"); btns.className = "pub-btns";
      const mk = (txt, fn, cls) => { const b = document.createElement("button"); b.type = "button"; b.className = "btn small" + (cls ? " " + cls : ""); b.textContent = txt; b.onclick = fn; btns.appendChild(b); };
      const open = async (what) => { try { const d = await sendJSON("/portfolio/open", "POST", { name: p.name, what }); toast(d.text, 2500); } catch (e) { toast("Не открылось: " + e.message); } };
      mk("VS Code", () => open("vscode"));
      if (p.github) mk("GitHub", () => open("github"), "ghost publish");
      if (site) mk("Сайт", () => open("site"), "ghost publish");
      if (p.vercel) mk("▲ Vercel", () => open("vercel"), "ghost vercel");
      const busy = p.publish && /auth|copy|repo|push|pages|deploy/.test(p.publish.state || "");
      mk(busy ? "Публикую…" : "Обновить", async (ev) => {
        if (busy) return; const b = ev.currentTarget; b.disabled = true; b.textContent = "Публикую…";
        try { const d = await sendJSON("/publish", "POST", { name: p.name }); toast(d.text, 4000); } catch (e) { toast("Не получилось: " + e.message, 5000); }
      }, "ghost");
      row.append(pic, mid, btns); grid.appendChild(row);
    }
  }
  function renderPortfolio() {
    const grid = $("#pfGrid"); grid.innerHTML = ""; grid.classList.remove("pub-mode");
    const pc = $("#pfPubCount"); if (pc) pc.textContent = PF.list.filter((p) => p.github || p.url || p.vercel).length;
    if (PF.filter === "pub") { renderPublished(); return; }
    const list = PF.list.filter((p) => PF.filter === "all" || (PF.filter === "ultron" ? p.ultron : p.kind === PF.filter));
    if (!list.length) { grid.innerHTML = '<p class="small">Здесь пока пусто.</p>'; return; }
    for (const p of list) {
      const card = document.createElement("article"); card.className = "pf-card" + (p.ultron ? " ultron" : "");
      const pic = document.createElement("div"); pic.className = "pf-pic";
      if (p.thumb) { const img = document.createElement("img"); img.alt = ""; img.loading = "lazy"; img.src = `${S.server}/portfolio/thumb/${encodeURIComponent(p.name)}?token=${encodeURIComponent(S.token)}&t=${Math.round(p.mtime)}`; pic.appendChild(img); }
      else { pic.classList.add("ph"); pic.textContent = p.kind === "python" ? "🐍" : p.kind === "node" ? "⬢" : "…"; }
      if (p.ultron) { const b = document.createElement("span"); b.className = "pf-badge"; b.textContent = "✦ Ультрон"; pic.appendChild(b); }
      const body = document.createElement("div"); body.className = "pf-body";
      const t = document.createElement("b"); t.textContent = p.title || p.name;
      const m = document.createElement("small"); m.textContent = `${KIND[p.kind] || p.kind} · ${new Date(p.mtime * 1000).toLocaleDateString("ru", { day: "numeric", month: "short", year: "numeric" })}`;
      const btns = document.createElement("div"); btns.className = "pf-btns";
      const mk = (txt, fn, cls) => { const b = document.createElement("button"); b.type = "button"; b.className = "btn small" + (cls ? " " + cls : ""); b.textContent = txt; b.onclick = fn; btns.appendChild(b); };
      const open = async (what) => { try { const d = await sendJSON("/portfolio/open", "POST", { name: p.name, what }); toast(d.text, 2500); } catch (e) { toast("Не открылось: " + e.message); } };
      mk("VS Code", () => open("vscode"));
      if (p.kind === "web") mk("Браузер", () => open("browser"), "ghost");
      const live = p.url && /github\.io|vercel\.app/.test(p.url);
      if (p.url) { const l = document.createElement("span"); l.className = "pf-link"; l.textContent = live ? "🌐 онлайн" : "⎇ GitHub"; l.title = p.url; pic.appendChild(l); }
      if (live) mk("Сайт", () => open("site"), "ghost publish");
      if (p.url) mk("Ссылка", async () => { try { await navigator.clipboard.writeText(p.url); toast("Скопировал: " + p.url, 5000); } catch { toast(p.url, 10000); } }, "ghost publish");
      if (p.github) mk("GitHub", () => open("github"), "ghost publish");
      if (p.vercel) mk("▲ Vercel", () => open("vercel"), "ghost vercel");
      if (p.kind === "web") {
        const busyV = p.publish && p.publish.target === "vercel" && /copy|deploy/.test(p.publish.state || "");
        const lv = p.vercel ? "Обновить на Vercel" : "На Vercel";
        mk(busyV ? "Выкладываю…" : lv, async (ev) => {
          const b = ev.currentTarget; if (busyV) return;
          if (!b.classList.contains("confirm")) { b.classList.add("confirm"); b.textContent = "Выложить на Vercel?"; setTimeout(() => { b.classList.remove("confirm"); b.textContent = lv; }, 4000); return; }
          b.textContent = "Выкладываю…"; b.disabled = true;
          try { const d = await sendJSON("/publish", "POST", { name: p.name, target: "vercel" }); toast(d.text, 5000); } catch (e) { toast("Не получилось: " + e.message, 5000); }
        }, "ghost vercel");
      }
      {
        const busy = p.publish && /auth|copy|repo|push|pages|deploy/.test(p.publish.state || "");
        const label = p.github ? "Обновить на GitHub" : "На GitHub";
        mk(busy ? "Публикую…" : label, async (ev) => {
          const b = ev.currentTarget; if (busy) return;
          if (!b.classList.contains("confirm")) { b.classList.add("confirm"); b.textContent = "Залить в публичный GitHub?"; setTimeout(() => { b.classList.remove("confirm"); b.textContent = label; }, 4000); return; }
          b.textContent = "Публикую…"; b.disabled = true;
          try { const d = await sendJSON("/publish", "POST", { name: p.name }); toast(d.text, 4000); } catch (e) { toast("Не получилось: " + e.message, 5000); }
        }, "ghost publish");
      }
      mk("Доработать", () => { PF.improve = p; $("#improveName").textContent = p.name; $("#improveInput").value = ""; $("#improve").hidden = false; setTimeout(() => $("#improveInput").focus(), 30); }, "ghost accent");
      mk("Папка", () => open("folder"), "ghost");
      body.append(t, m, btns); card.append(pic, body); grid.appendChild(card);
    }
  }
  // ---------------------------------------------------------------- v4: загрузочная заставка
  function bootSequence() {
    const box = $("#boot"); if (!box) return;
    if (S.anim === "off" || sessionStorage.getItem("ultronBooted")) { box.remove(); return; }
    sessionStorage.setItem("ultronBooted", "1");
    const lines = ["ИНИЦИАЛИЗАЦИЯ ЯДРА", "НЕЙРОСЕТЬ · ПОДКЛЮЧЕНО", "ГОЛОСОВОЙ МОДУЛЬ · ГОТОВ", "СЕНСОРЫ · ОНЛАЙН", "АГЕНТЫ · НА СВЯЗИ", "U.L.T.R.O.N. · ВСЕ СИСТЕМЫ В НОРМЕ"];
    const ul = box.querySelector("ul");
    lines.forEach((l, i) => setTimeout(() => { const li = document.createElement("li"); li.textContent = "› " + l; ul.appendChild(li); box.querySelector(".boot-bar i").style.width = ((i + 1) / lines.length * 100) + "%"; }, 160 + i * 230));
    setTimeout(() => box.classList.add("out"), 160 + lines.length * 230 + 350);
    setTimeout(() => box.remove(), 160 + lines.length * 230 + 1100);
  }


  function bindPortfolio() {
    if (new URLSearchParams(location.search).get("pf") === "pub") { PF.filter = "pub"; $$("#pfFilter button").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.f === "pub"))); }
    $$("#pfFilter button").forEach((b) => (b.onclick = () => { PF.filter = b.dataset.f; $$("#pfFilter button").forEach((x) => x.setAttribute("aria-pressed", String(x === b))); renderPortfolio(); }));
    $("#improveCancel").onclick = () => ($("#improve").hidden = true);
    $("#improveGo").onclick = async () => {
      const what = $("#improveInput").value.trim(); if (!what || !PF.improve) return;
      try {
        await sendJSON("/room/run", "POST", { task: `Доработай проект ${PF.improve.name}: ${what}`, project: PF.improve.name });
        $("#improve").hidden = true; toast("Команда взялась за доработку", 3000); showPage("room");
      } catch (e) { toast("Не запустилось: " + e.message, 5000); }
    };
  }

  // ---------------------------------------------------------------- «Режим Ультрона»: выбор мозга
  // Claude (Haiku / Sonnet / Opus) по ключу Anthropic и бесплатные модели OpenRouter, Groq, Google AI Studio.
  const BRAIN_COLORS = { anthropic: "#e08a5f", openrouter: "#8b7bff", groq: "#f55036", gemini: "#4c8df6" };
  const BR = { cat: null };
  function brainLabel(cur) {
    if (!cur || !cur.model) return "мозг";
    if (cur.provider === "anthropic") return cur.model.replace(/^claude-(\w+)-(\d+)-(\d+)$/, (m, n, a, b) => "Claude " + n[0].toUpperCase() + n.slice(1) + " " + a + "." + b);
    return shortModel(cur.model).replace(/ · free$/, "");
  }
  function renderBrainChip(cur) {
    if (!cur) return;
    BR.cur = cur;
    $("#brainName").textContent = brainLabel(cur);
    const c = BRAIN_COLORS[cur.provider] || "var(--accent)"; $("#brainDot").style.background = c; $("#brainDot").style.color = c;
    $("#brainChip").title = "Режим Ультрона: " + brainLabel(cur) + (cur.provider === "anthropic" ? " (Claude)" : " (бесплатно)");
  }
  async function loadBrainChip() { try { renderBrainChip((await getJSON("/brain/catalog")).current); } catch {} }
  async function openBrains() { $("#brainModal").hidden = false; await loadBrains(); }
  async function loadBrains() {
    const box = $("#brainGroups");
    let d; try { d = BR.cat = await getJSON("/brain/catalog"); } catch (e) { box.innerHTML = '<p class="small">Ядро недоступно.</p>'; return; }
    renderBrainChip(d.current);
    $("#brainSub").textContent = `Сейчас: ${brainLabel(d.current)}. Бесплатных моделей доступно: ${d.free_count}. Всё работает в облаке — память ПК не тратится.`;
    box.innerHTML = "";
    for (const g of d.groups) {
      const sec = document.createElement("section"); sec.className = "bm-group" + (g.has_key ? "" : " nokey");
      sec.style.setProperty("--pc", BRAIN_COLORS[g.provider] || "var(--accent)");
      const h = document.createElement("div"); h.className = "bm-ghead";
      const t = document.createElement("b"); t.textContent = g.name;
      const badge = document.createElement("span"); badge.className = "bm-badge " + (g.paid ? "paid" : "free"); badge.textContent = g.paid ? "по ключу Anthropic" : "бесплатно";
      const note = document.createElement("small"); note.textContent = g.note;
      h.append(t, badge, note); sec.appendChild(h);
      if (!g.has_key) {   // ключа нет — сразу можно вставить его тут же
        const row = document.createElement("div"); row.className = "bm-key";
        const inp = document.createElement("input"); inp.type = "password"; inp.placeholder = "вставьте ключ " + g.name.split(" ·")[0];
        inp.setAttribute("aria-label", "Ключ " + g.name);
        const save = document.createElement("button"); save.type = "button"; save.className = "btn small"; save.textContent = "Сохранить";
        save.onclick = async () => {
          if (!inp.value.trim()) return;
          await sendJSON("/secret", "POST", { name: g.key_name, value: inp.value.trim() }); inp.value = "";
          toast("Ключ сохранён в зашифрованном виде", 3000); loadBrains();
        };
        const link = document.createElement("a"); link.href = g.keys_url; link.target = "_blank"; link.rel = "noopener"; link.textContent = "получить ключ";
        link.onclick = (e) => { e.preventDefault(); if (S.desktop) say("открой сайт " + g.keys_url); else window.open(g.keys_url, "_blank"); };
        row.append(inp, save, link); sec.appendChild(row);
      }
      if (g.error) { const er = document.createElement("p"); er.className = "small"; er.textContent = g.error; sec.appendChild(er); }
      const grid = document.createElement("div"); grid.className = "bm-grid";
      for (const m of g.models) {
        const b = document.createElement("button"); b.type = "button"; b.className = "bm-card";
        const on = d.current.provider === g.provider && d.current.model === m.id;
        if (on) b.classList.add("on");
        b.disabled = !g.has_key;
        const nm = document.createElement("b"); nm.textContent = m.name;
        const sub = document.createElement("small");
        sub.textContent = m.note || (m.ctx ? `контекст ${m.ctx >= 1e6 ? (m.ctx / 1e6).toFixed(m.ctx % 1e6 ? 1 : 0) + "M" : Math.round(m.ctx / 1000) + "K"}` : m.id);
        b.append(nm, sub);
        if (on) { const ck = document.createElement("i"); ck.textContent = "✓"; ck.setAttribute("aria-label", "выбрано"); b.appendChild(ck); }
        b.onclick = async () => {
          const r = await sendJSON("/brain/select", "POST", { provider: g.provider, model: m.id });
          if (!r.ok) { toast(r.text || "Не переключилось", 5000); return; }
          renderBrainChip(r.current); toast("Мозг: " + brainLabel(r.current), 2500); loadBrains();
        };
        grid.appendChild(b);
      }
      if (!g.models.length && g.has_key && !g.error) { const em = document.createElement("p"); em.className = "small"; em.textContent = "Список пуст."; grid.appendChild(em); }
      if (!g.models.length && !g.has_key) { const em = document.createElement("p"); em.className = "small"; em.textContent = "Добавьте бесплатный ключ — здесь появятся все модели провайдера."; grid.appendChild(em); }
      sec.appendChild(grid); box.appendChild(sec);
    }
  }

  // ---------------------------------------------------------------- Agent Room
  // Комната команды ИИ-агентов: персонажи бродят, а когда идёт задача — садятся за свой стол и работают.
  // Внешность персонажа зависит от компании модели (цвет и «антенна»), подпись — роль и модель.
  const RM = { st: null, timer: 0, raf: 0, bots: {}, models: null, lastLog: "" };
  const PROV = [
    [/^~?anthropic\//, "#e08a5f", "spark"], [/^~?google\//, "#4c8df6", "gem"], [/^~?deepseek\//, "#5b7cff", "wave"],
    [/^~?nvidia\//, "#7cc400", "eye"], [/^~?meta\//, "#a07bff", "loop"], [/^~?openai\//, "#19c39a", "hex"]];
  function provStyle(model, fallback) {
    for (const [re, c, a] of PROV) if (re.test(model || "")) return { color: c, ant: a };
    return { color: fallback, ant: "dot" };
  }
  function shortModel(m) {
    if (!m) return "модель не выбрана";
    return m.replace(/^~/, "").split("/").pop().replace(/:free$/, " · free").replace(/-latest$/, "").replace(/-/g, " ")
      .replace(/\b([a-z])/g, (c) => c.toUpperCase());
  }
  const ROOM_DESK_X = [0.14, 0.32, 0.5, 0.68, 0.86];
  const ROLE_ICON = { creator: "✦", researcher: "⌕", coder: "</>", tester: "✓", analyst: "◔" };
  const STAGE_TEXT = { creator: "Креатор придумывает концепцию", researcher: "Ресерчер ищет в интернете", coder: "Кодер пишет код",
    tester: "Тестер проверяет в браузере", analyst: "Аналитик подводит итог" };

  function roomBot(role, i) {
    let b = RM.bots[role.key];
    if (!b) {
      b = RM.bots[role.key] = { x: 0.16 + 0.68 * (i / 4), y: 0.66 + Math.random() * 0.12, tx: 0, ty: 0, wait: 1 + Math.random() * 2,
        walk: 0, face: 1, blink: Math.random() * 4, i, look: 0, prev: "idle", tilt: 0 };
      b.tx = b.x; b.ty = b.y;
    }
    b.role = role; b.i = i;
    return b;
  }

  async function loadRoom() {
    if (S.page !== "room") return;
    try {
      const st = await getJSON("/room/state");
      const demo = new URLSearchParams(location.search).get("roomdemo");
      if (demo) {   // для проверки вида комнаты без ключа
        st.ready = true; st.job = { status: "running", stage: "coder", folder: "", title: "Neon Snake", palette: ["#0b0f1e", "#151c34", "#39ff88", "#ff3df0", "#e9f1ff"] };
        Object.assign(st.agents.creator, { state: "done", bubble: "Неоновая змейка: частицы, тряска экрана, синтез-звуки" });
        Object.assign(st.agents.researcher, { state: "done", bubble: "Web Audio: осциллятор + огибающая — звук без файлов" });
        Object.assign(st.agents.coder, { state: "working", bubble: "Пишу код…" });
        Object.assign(st.agents.tester, { state: demo === "2" ? "error" : "idle", bubble: "" });
        st.events = [{ ts: 1, role: "creator", kind: "done", text: "Концепция: неоновая змейка" }, { ts: 2, role: "coder", kind: "work", text: "Пишу код…" }];
        if (demo === "ask") { st.job = null; st.pending = { task: "Сделай игру змейка", questions: ["Какой стиль: неон, пиксель-арт или минимализм?", "Какие фишки: звуки, рекорды, уровни?", "Играть на ПК или на телефоне?"] }; }
        if (demo === "done") { st.job = { status: "done", stage: "", folder: "C:\\Users\\you\\neon-snake-by-ultron", entry: "x/index.html", title: "Neon Snake", summary: "Игра готова: неоновая змейка с частицами, звуками и рекордами. Тестер открыл её в браузере — ошибок нет." }; }
      }
      RM.st = st;
      st.roles.forEach((r, i) => roomBot(r, i));
      renderRoomSide(st);
    } catch (e) { $("#roomStatus").textContent = "нет связи с ядром"; }
    clearTimeout(RM.timer);
    RM.timer = setTimeout(loadRoom, RM.st && ((RM.st.job && RM.st.job.status === "running") || RM.st.pending) ? 800 : 2500);
  }

  function renderRoomSide(st) {
    const job = st.job, status = $("#roomStatus");
    const running = job && job.status === "running";
    status.className = "room-status" + (running || st.pending ? " busy" : job && job.status === "done" ? " ok" : job && job.status === "error" ? " bad" : "");
    const stageName = job && job.stage && (st.roles.find((r) => r.key === job.stage) || {}).name;
    status.textContent = !st.ready ? "нужен ключ OpenRouter" : st.pending ? "ждём ваших ответов" : running ? `работает: ${stageName || "команда"}`
      : job && job.status === "done" ? "задача готова" : job && job.status === "error" ? "сбой" : "команда отдыхает";
    $("#roomRun").disabled = !st.ready || running;
    $("#roomHint").textContent = st.ready ? "Можно и голосом: «Ультрон, через агентов сделай …». Креатор сначала задаст пару вопросов, чтобы вышло красиво."
      : "Добавьте ключ OpenRouter: Настройки → OpenRouter и Agent Room. Все модели работают в облаке — память ПК не нагружается.";
    // этапы
    const pipe = $("#roomPipe"), order = st.roles.map((r) => r.key), cur = job && job.stage ? order.indexOf(job.stage) : -1;
    const sigP = JSON.stringify([job && job.status, job && job.stage, order.map((k) => (st.agents[k] || {}).state)]);
    if (pipe.dataset.sig !== sigP) {
      pipe.dataset.sig = sigP; pipe.innerHTML = "";
      st.roles.forEach((r, i) => {
        const li = document.createElement("li"), ag = st.agents[r.key] || {};
        const done = (job && job.status === "done") || ag.state === "done" || (running && cur > i && ag.state !== "idle");
        li.className = (running && job.stage === r.key ? "active" : done ? "done" : "") + (ag.state === "error" ? " error" : "");
        li.style.setProperty("--rc", provStyle(r.model, r.color).color);
        li.innerHTML = "<i></i><span></span>"; li.querySelector("i").textContent = ROLE_ICON[r.key] || "•"; li.querySelector("span").textContent = r.name;
        li.title = r.name + ": " + r.job; pipe.appendChild(li);
      });
    }
    // вопросы креатора
    const ask = $("#roomAsk"), p = st.pending;
    ask.hidden = !p;
    if (p && ask.dataset.sig !== p.task + p.questions.join("|")) {
      ask.dataset.sig = p.task + p.questions.join("|");
      $("#roomAskTask").textContent = "Задача: " + p.task;
      const ol = $("#roomAskList"); ol.innerHTML = "";
      for (const q of p.questions) { const li = document.createElement("li"); li.textContent = q; ol.appendChild(li); }
      $("#roomAskInput").value = ""; setTimeout(() => $("#roomAskInput").focus(), 50);
    }
    // итог
    const doneBox = $("#roomDone"), finished = job && job.status !== "running" && job.summary && !p;
    const sigD = finished ? job.finished + "" : "";
    if (doneBox.dataset.sig !== sigD) {
      doneBox.dataset.sig = sigD; doneBox.hidden = !finished || RM.hideDone === sigD;
      if (finished) {
        doneBox.classList.toggle("bad", job.status !== "done");
        $("#roomDoneTitle").textContent = job.status === "done" ? (job.title ? `«${job.title}» готово` : "Проект готов") : "Команда споткнулась";
        $("#roomDoneSum").textContent = job.summary;
        $("#roomOpenCode").hidden = !job.folder; $("#roomOpenWeb").hidden = !/\.html$/i.test(job.entry || "");
        if (job.status === "done") roomBurst();
      }
    }
    // роли и модели
    const box = $("#roomRoles");
    if (box.dataset.sig !== st.roles.map((r) => r.model).join("|")) {
      box.dataset.sig = st.roles.map((r) => r.model).join("|"); box.innerHTML = "";
      for (const r of st.roles) {
        const row = document.createElement("div"); row.className = "room-role";
        const dot = document.createElement("i"); const ps = provStyle(r.model, r.color); dot.style.background = ps.color; dot.style.color = ps.color;
        const name = document.createElement("b"); name.textContent = r.name; const sm = document.createElement("small"); sm.textContent = r.job; name.appendChild(sm);
        const inp = modelSelect(r.model, async (v) => { await saveSetting(r.setting, v); box.dataset.sig = ""; loadRoom(); });
        inp.setAttribute("aria-label", `Модель: ${r.name}`);
        row.append(dot, name, inp); box.appendChild(row);
      }
    }
    // ход работы
    const sig = st.events.map((e) => e.ts).join(",");
    if (sig !== RM.lastLog) {
      RM.lastLog = sig;
      const ol = $("#roomLog"); ol.innerHTML = "";
      for (const e of st.events) {
        const li = document.createElement("li"); li.className = e.kind;
        const role = st.roles.find((r) => r.key === e.role);
        if (role) { li.style.borderColor = provStyle(role.model, role.color).color; const w = document.createElement("span"); w.className = "who"; w.textContent = role.name; li.appendChild(w); }
        li.appendChild(document.createTextNode(e.text)); ol.appendChild(li);
      }
      ol.scrollTop = ol.scrollHeight;
    }
    const res = $("#roomResult");
    res.textContent = job && job.status !== "running" && job.folder ? `Файлы: ${job.folder}` : "";
  }

  // выпадающий список моделей OpenRouter: сначала бесплатные, потом платные
  const NOT_CHAT = /lyria|image|banana|omni|switchyard|toolcall|:batch|embed|tts|whisper/i;
  function modelSelect(current, onPick) {
    const sel = document.createElement("select");
    const fill = () => {
      sel.innerHTML = "";
      const list = (RM.models || []).filter((m) => !NOT_CHAT.test(m.id));
      if (current && !list.some((m) => m.id === current)) list.unshift({ id: current, name: current, free: /:free$/.test(current) });
      if (!list.length) { const o = document.createElement("option"); o.value = current; o.textContent = current || "загружаю список…"; sel.appendChild(o); return; }
      for (const [title, free] of [["Бесплатные", true], ["Платные", false]]) {
        const g = document.createElement("optgroup"); g.label = title;
        for (const m of list.filter((x) => !!x.free === free).sort((a, b) => a.name.localeCompare(b.name))) {
          const o = document.createElement("option"); o.value = m.id; o.textContent = m.name.replace(/\s*\(free\)$/i, "");
          g.appendChild(o);
        }
        if (g.children.length) sel.appendChild(g);
      }
      sel.value = current;
    };
    fill();
    loadOrModels().then(fill);
    sel.onchange = () => { current = sel.value; onPick(sel.value); };
    return sel;
  }

  function loadOrModels() {
    if (RM.loading) return RM.loading;
    RM.loading = (async () => {
      try { const d = await getJSON("/room/models"); RM.models = d.models || []; }
      catch (e) { RM.models = []; RM.loading = null; }
    })();
    return RM.loading;
  }

  // ---------- сцена: фон рисуется один раз на размер окна, живое — каждый кадр
  function rgba(hex, a) {
    if (!hex || hex[0] !== "#") return `rgba(120,200,255,${a})`;
    const n = parseInt(hex.length === 4 ? hex.slice(1).split("").map((c) => c + c).join("") : hex.slice(1, 7), 16);
    return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a})`;
  }
  function accentHex() { return getComputedStyle(document.body).getPropertyValue("--accent").trim() || "#2fc8ff"; }

  function roomBackground(W, H, sc, dpr) {
    const key = [W, H, dpr, accentHex()].join("x");
    if (RM.bgKey === key) return RM.bg;
    const cv = RM.bg || document.createElement("canvas");
    cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
    const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const acc = accentHex(), wallH = H * 0.38;
    // стена
    let gr = g.createLinearGradient(0, 0, 0, wallH);
    gr.addColorStop(0, "#050c1c"); gr.addColorStop(1, "#0a1a36");
    g.fillStyle = gr; g.fillRect(0, 0, W, wallH);
    g.strokeStyle = "rgba(90,160,255,.06)"; g.lineWidth = 1;
    for (let x = W * 0.25; x < W * 0.76; x += W / 22) { g.beginPath(); g.moveTo(x, 0); g.lineTo(x, wallH); g.stroke(); }
    // окна с ночным городом
    const rnd = (s) => { const v = Math.sin(s * 127.1) * 43758.5453; return v - Math.floor(v); };
    for (const [x0, x1] of [[0.025, 0.215], [0.785, 0.975]]) {
      const wx = W * x0, ww = W * (x1 - x0), wy = wallH * 0.12, wh = wallH * 0.72;
      gr = g.createLinearGradient(0, wy, 0, wy + wh); gr.addColorStop(0, "#081634"); gr.addColorStop(1, "#1b2f63");
      g.fillStyle = gr; roundRect(g, wx, wy, ww, wh, 6); g.fill();
      g.save(); roundRect(g, wx, wy, ww, wh, 6); g.clip();
      for (let k = 0; k < 26; k++) { g.fillStyle = `rgba(255,255,255,${0.3 + rnd(k + x0 * 9) * 0.6})`; g.fillRect(wx + rnd(k * 3.1 + x0) * ww, wy + rnd(k * 7.7 + x0) * wh * 0.45, 1.2, 1.2); }
      g.fillStyle = rgba(acc, 0.18); g.beginPath(); g.arc(wx + ww * 0.75, wy + wh * 0.22, ww * 0.09, 0, Math.PI * 2); g.fill();
      let bx = wx - 4;
      for (let k = 0; bx < wx + ww; k++) {
        const bw = ww * (0.08 + rnd(k + x0 * 31) * 0.12), bh = wh * (0.22 + rnd(k * 1.7 + x0 * 13) * 0.5);
        g.fillStyle = k % 2 ? "#0a1633" : "#0d1d42"; g.fillRect(bx, wy + wh - bh, bw, bh);
        for (let yy = wy + wh - bh + 5; yy < wy + wh - 4; yy += 6) for (let xx = bx + 3; xx < bx + bw - 3; xx += 5)
          if (rnd(xx * 0.37 + yy * 0.91) > 0.62) { g.fillStyle = rnd(xx + yy) > 0.5 ? "rgba(255,210,120,.55)" : rgba(acc, 0.5); g.fillRect(xx, yy, 2, 2.5); }
        bx += bw + 1;
      }
      g.restore();
      g.strokeStyle = "rgba(120,190,255,.35)"; g.lineWidth = 2; roundRect(g, wx, wy, ww, wh, 6); g.stroke();
      g.strokeStyle = "rgba(120,190,255,.18)"; g.lineWidth = 1; g.beginPath(); g.moveTo(wx + ww / 2, wy); g.lineTo(wx + ww / 2, wy + wh); g.stroke();
    }
    // неоновая полоса и плинтус
    gr = g.createLinearGradient(0, 0, W, 0); gr.addColorStop(0, "transparent"); gr.addColorStop(0.5, rgba(acc, 0.55)); gr.addColorStop(1, "transparent");
    g.fillStyle = gr; g.fillRect(0, wallH * 0.05, W, 1.5);
    g.fillStyle = "#06101f"; g.fillRect(0, wallH - 6 * sc, W, 6 * sc);
    g.fillStyle = gr; g.fillRect(0, wallH - 1, W, 2);
    // пол: перспективная сетка
    gr = g.createLinearGradient(0, wallH, 0, H); gr.addColorStop(0, "#071326"); gr.addColorStop(1, "#030914");
    g.fillStyle = gr; g.fillRect(0, wallH, W, H - wallH);
    const vx = W / 2, vy = wallH - H * 0.9;
    for (let k = -14; k <= 14; k++) {
      const xb = W / 2 + k * W / 12;
      const t = (wallH - vy) / (H - vy), xt = vx + (xb - vx) * t;
      gr = g.createLinearGradient(0, wallH, 0, H); gr.addColorStop(0, rgba(acc, 0.02)); gr.addColorStop(1, rgba(acc, 0.13));
      g.strokeStyle = gr; g.beginPath(); g.moveTo(xt, wallH); g.lineTo(xb, H); g.stroke();
    }
    for (let k = 1; k < 12; k++) {
      const y = wallH + (H - wallH) * Math.pow(k / 12, 1.8);
      g.strokeStyle = rgba(acc, 0.02 + 0.1 * (k / 12)); g.beginPath(); g.moveTo(0, y); g.lineTo(W, y); g.stroke();
    }
    // свет на полу под площадкой Ультрона
    const ux = W / 2, uy = H * 0.86;
    gr = g.createRadialGradient(ux, uy, 0, ux, uy, W * 0.22); gr.addColorStop(0, rgba(acc, 0.16)); gr.addColorStop(1, "transparent");
    g.fillStyle = gr; g.beginPath(); g.ellipse(ux, uy, W * 0.22, H * 0.1, 0, 0, Math.PI * 2); g.fill();
    RM.bg = cv; RM.bgKey = key;
    return cv;
  }

  function roomBurst(x, y, color) {
    RM.parts = RM.parts || [];
    const cv = $("#roomCanvas"), W = cv.clientWidth, H = cv.clientHeight;
    x = x ?? W / 2; y = y ?? H * 0.8;
    const cols = color ? [color, "#ffffff"] : ["#38f0b0", "#ffd24a", "#2fc8ff", "#ff6bd6", "#ffffff"];
    for (let k = 0; k < (color ? 18 : 70); k++) {
      const a = Math.random() * Math.PI * 2, v = (color ? 60 : 140) + Math.random() * 160;
      RM.parts.push({ x, y, vx: Math.cos(a) * v, vy: Math.sin(a) * v - (color ? 40 : 120), life: 1, dec: 0.6 + Math.random() * 0.6,
        c: cols[k % cols.length], r: 1.5 + Math.random() * 2.5, g: 260 });
    }
  }

  function roomLoop(ts) {
    if (S.page !== "room") { RM.raf = 0; return; }
    RM.raf = requestAnimationFrame(roomLoop);
    const cv = $("#roomCanvas"), dpr = window.devicePixelRatio || 1;
    const W = cv.clientWidth, H = cv.clientHeight;
    if (!W || !H) return;
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); }
    const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const now = ts / 1000, dt = Math.min(0.05, now - (RM.last || now)); RM.last = now;
    const st = RM.st, sc = Math.max(0.75, Math.min(1.5, Math.min(H / 420, W / 900)));
    const wallH = H * 0.38, acc = accentHex();
    g.drawImage(roomBackground(W, H, sc, dpr), 0, 0, W, H);
    const job = st && st.job, running = job && job.status === "running";
    drawWallScreen(g, W, H, wallH, sc, now, st);
    // пылинки в воздухе
    RM.dust = RM.dust || Array.from({ length: 34 }, () => ({ x: Math.random(), y: Math.random(), s: 0.3 + Math.random() * 0.7, p: Math.random() * 6 }));
    for (const d of RM.dust) {
      d.y -= dt * 0.012 * d.s; if (d.y < 0) { d.y = 1; d.x = Math.random(); }
      g.fillStyle = rgba(acc, 0.12 + 0.18 * Math.abs(Math.sin(now * 0.8 + d.p)));
      g.fillRect(d.x * W + Math.sin(now * 0.5 + d.p) * 8, d.y * H, 1.6 * d.s + 0.4, 1.6 * d.s + 0.4);
    }
    if (!st) return;
    const deskY = wallH + 8 * sc;
    st.roles.forEach((r, i) => {
      const ag = st.agents[r.key] || {}, ps = provStyle(r.model, r.color);
      drawDesk(g, ROOM_DESK_X[i] * W, deskY, sc, ps.color, ag.state === "working", now, r, ag.state);
    });
    // персонажи: цель движения
    const bots = st.roles.map((r, i) => roomBot(r, i));
    const workY = (deskY + 92 * sc) / H, yMin = Math.min(0.7, (deskY + 150 * sc) / H), yMax = 0.79;
    for (const b of bots) {
      const ag = st.agents[b.role.key] || { state: "idle" };
      if (ag.state !== b.prev) {
        if (ag.state === "done") roomBurst(b.x * W, b.y * H - 50 * sc, provStyle(b.role.model, b.role.color).color);
        b.prev = ag.state;
      }
      if (ag.state === "working") { b.tx = ROOM_DESK_X[b.i]; b.ty = workY; b.wait = 0; }
      else if (b.ty < yMin - 0.01) { b.ty = yMin + Math.random() * (yMax - yMin) * 0.6; b.tx = Math.max(0.08, Math.min(0.92, b.x + (Math.random() - 0.5) * 0.2)); }
      else if (Math.hypot(b.tx - b.x, b.ty - b.y) < 0.01) {
        b.wait -= dt;
        if (b.wait <= 0 && ag.state !== "talking") {
          b.tx = 0.08 + 0.84 * ((b.i + Math.random()) / 5); b.ty = yMin + Math.random() * (yMax - yMin);
          if (Math.abs(b.tx - 0.5) < 0.1 && b.ty > 0.7) b.ty = yMin;
          b.wait = 2 + Math.random() * 4;
        }
      }
      const vx = b.tx - b.x, vy = b.ty - b.y, d = Math.hypot(vx, vy), sp = (ag.state === "working" ? 0.32 : 0.09) * dt;
      if (d > 0.004) { b.x += vx / d * Math.min(sp, d); b.y += vy / d * Math.min(sp, d) * 1.3; b.walk += dt * 8; if (Math.abs(vx) > 0.002) b.face = vx > 0 ? 1 : -1; }
      else b.walk = 0;
      b.tilt += ((d > 0.004 ? Math.sign(vx) * 0.12 : 0) - b.tilt) * Math.min(1, dt * 6);
      b.look += (((ag.state === "working" ? Math.sin(now * 1.7 + b.i) : b.face * 0.6)) - b.look) * Math.min(1, dt * 4);
    }
    for (const a of bots) for (const o of bots) {
      if (a === o) continue;
      const dx = (a.x - o.x) * W, dy = (a.y - o.y) * H, dd = Math.hypot(dx, dy), need = 115 * sc;
      if (dd < need) {
        const push = (need - dd) / need * 0.4 * dt, ux = dd ? dx / dd : (a.i < o.i ? -1 : 1);
        a.x = Math.max(0.05, Math.min(0.95, a.x + ux * push)); a.y += (dd ? dy / dd : 0) * push * 0.5;
        if ((st.agents[a.role.key] || {}).state !== "working") { a.tx = a.x; a.ty = Math.max(yMin, Math.min(yMax, a.y)); }
      }
    }
    // Ультрон: голограмма на площадке, лучи к тому, кто работает
    const ux = W * 0.5, uy = H * 0.86;
    for (const b of bots) {
      const ag = st.agents[b.role.key];
      if (running && ag && ag.state === "working") drawBeam(g, ux, uy - 40 * sc, b.x * W, b.y * H - 40 * sc, provStyle(b.role.model, b.role.color).color, now, sc);
    }
    drawUltron(g, ux, uy, sc, now, running, acc);
    bots.sort((a, b) => a.y - b.y).forEach((b) => drawBot(g, b, st.agents[b.role.key] || {}, W, H, sc, now));
    // реплики — поверх всех
    // реплики — без наложения: каждая следующая поднимается над уже занятым местом
    const placed = [];
    bots.slice().sort((a, b) => b.y - a.y).forEach((b) => {
      const ag = st.agents[b.role.key] || {};
      if (!ag.bubble || !["talking", "working", "done", "error"].includes(ag.state) || (st.pending && b.role.key !== "creator")) return;
      const r = drawBubble(g, b.x * W, b.y * H - 122 * sc, ag.bubble, provStyle(b.role.model, b.role.color).color, sc, W, placed, true);
      placed.push(r);
    });
    placed.forEach((r) => drawBubble(g, r.ax, r.y, r.text, r.c, sc, W, null, false, r));
    // частицы
    if (RM.parts && RM.parts.length) {
      for (const p of RM.parts) { p.x += p.vx * dt; p.y += p.vy * dt; p.vy += p.g * dt; p.vx *= 1 - dt * 0.8; p.life -= p.dec * dt; }
      RM.parts = RM.parts.filter((p) => p.life > 0);
      for (const p of RM.parts) { g.globalAlpha = Math.max(0, p.life); g.fillStyle = p.c; g.beginPath(); g.arc(p.x, p.y, p.r, 0, Math.PI * 2); g.fill(); }
      g.globalAlpha = 1;
    }
  }

  function drawWallScreen(g, W, H, wallH, sc, now, st) {
    const acc = accentHex(), w = Math.min(W * 0.36, 420 * sc), h = wallH * 0.66, x = W / 2 - w / 2, y = wallH * 0.14;
    const job = st && st.job, running = job && job.status === "running";
    g.save();
    g.shadowColor = rgba(acc, 0.45); g.shadowBlur = 24;
    g.fillStyle = "#030a18"; roundRect(g, x, y, w, h, 8 * sc); g.fill();
    g.shadowBlur = 0;
    const gr = g.createLinearGradient(x, y, x, y + h); gr.addColorStop(0, rgba(acc, 0.13)); gr.addColorStop(1, rgba(acc, 0.03));
    g.fillStyle = gr; roundRect(g, x, y, w, h, 8 * sc); g.fill();
    g.strokeStyle = rgba(acc, 0.55); g.lineWidth = 1.2; roundRect(g, x, y, w, h, 8 * sc); g.stroke();
    g.save(); roundRect(g, x, y, w, h, 8 * sc); g.clip();
    g.fillStyle = rgba(acc, 0.05); for (let yy = y + ((now * 20) % 4); yy < y + h; yy += 4) g.fillRect(x, yy, w, 1);   // строки развёртки
    const pad = 12 * sc;
    g.textAlign = "left"; g.fillStyle = rgba(acc, 0.85); g.font = `700 ${9 * sc}px var(--font-hd, sans-serif)`;
    g.fillText("U.L.T.R.O.N. · AGENT ROOM", x + pad, y + pad + 6 * sc);
    g.textAlign = "right"; g.fillStyle = running ? "#ffc24a" : st && st.pending ? "#ff9f43" : "#38f0b0";
    g.fillText(running ? "● В РАБОТЕ" : st && st.pending ? "● ВОПРОСЫ" : job && job.status === "done" ? "● ГОТОВО" : "● ОЖИДАНИЕ", x + w - pad, y + pad + 6 * sc);
    g.textAlign = "left"; g.fillStyle = "#e6f4ff"; g.font = `600 ${15 * sc}px var(--font, sans-serif)`;
    const title = st && st.pending ? "Креатор задаёт вопросы" : job ? (job.title || job.task || "Задача") : "Готовы к задаче";
    g.fillText(fitText(g, title, w - pad * 2), x + pad, y + pad + 28 * sc);
    g.font = `${10.5 * sc}px var(--font, sans-serif)`; g.fillStyle = "#9fc6ee";
    const sub = st && st.pending ? "Ответьте в окне ниже — команда начнёт" : running ? (STAGE_TEXT[job.stage] || "Команда работает") + "…" : job && job.status === "done" ? "Проект собран и проверен" : "Скажите «Ультрон, через агентов сделай …»";
    g.fillText(fitText(g, sub, w - pad * 2), x + pad, y + pad + 44 * sc);
    // палитра проекта от креатора
    const pal = (job && job.palette) || [];
    if (pal.length) {
      const sw = Math.min(26 * sc, (w - pad * 2) / pal.length - 4);
      pal.forEach((c, k) => { g.fillStyle = /^#[0-9a-f]{3,8}$/i.test(c) ? c : "#333"; roundRect(g, x + pad + k * (sw + 4), y + h - pad - 14 * sc, sw, 12 * sc, 3); g.fill(); g.strokeStyle = "rgba(255,255,255,.25)"; g.stroke(); });
    } else {
      // бегущий «эквалайзер» активности
      const n = 26, bw = (w - pad * 2) / n;
      for (let k = 0; k < n; k++) {
        const v = running ? 0.25 + 0.75 * Math.abs(Math.sin(now * 3 + k * 0.6) * Math.cos(now * 1.3 + k)) : 0.12 + 0.08 * Math.sin(now + k);
        g.fillStyle = rgba(acc, 0.25 + v * 0.5); g.fillRect(x + pad + k * bw, y + h - pad - v * 18 * sc, bw - 2, v * 18 * sc);
      }
    }
    // прогресс по этапам
    if (job && st.roles) {
      const order = st.roles.map((r) => r.key), i = job.status === "running" ? order.indexOf(job.stage) : job.status === "done" ? order.length : 0;
      const pw = w - pad * 2, py = y + h - 5 * sc;
      g.fillStyle = "rgba(255,255,255,.08)"; g.fillRect(x + pad, py, pw, 2.5 * sc);
      g.fillStyle = acc; g.fillRect(x + pad, py, pw * Math.max(0, i + (running ? 0.5 : 0)) / order.length, 2.5 * sc);
    }
    g.restore(); g.restore();
  }

  function fitText(g, t, max) {
    t = String(t || "");
    if (g.measureText(t).width <= max) return t;
    while (t.length > 1 && g.measureText(t + "…").width > max) t = t.slice(0, -1);
    return t + "…";
  }

  function drawDesk(g, x, y, sc, color, active, now, role, state) {
    const w = 104 * sc, d = 16 * sc, fh = 26 * sc;
    // свет от монитора на полу
    if (active) {
      const gr = g.createRadialGradient(x, y + 60 * sc, 0, x, y + 60 * sc, 90 * sc); gr.addColorStop(0, rgba(color, 0.22)); gr.addColorStop(1, "transparent");
      g.fillStyle = gr; g.beginPath(); g.ellipse(x, y + 60 * sc, 95 * sc, 34 * sc, 0, 0, Math.PI * 2); g.fill();
    }
    // монитор
    const mw = 62 * sc, mh = 38 * sc, my = y - 26 * sc;
    g.fillStyle = "#0a1730"; g.fillRect(x - 3 * sc, my + mh / 2, 6 * sc, 22 * sc);
    g.fillStyle = "#0e2142"; g.beginPath(); g.ellipse(x, y + 12 * sc, 14 * sc, 3 * sc, 0, 0, Math.PI * 2); g.fill();
    g.fillStyle = "#061024"; roundRect(g, x - mw / 2 - 3 * sc, my - mh / 2 - 3 * sc, mw + 6 * sc, mh + 6 * sc, 5 * sc); g.fill();
    if (active) { g.shadowColor = color; g.shadowBlur = 18; }
    const sg = g.createLinearGradient(0, my - mh / 2, 0, my + mh / 2);
    sg.addColorStop(0, active ? rgba(color, 0.5) : "#0d2346"); sg.addColorStop(1, active ? rgba(color, 0.15) : "#081a36");
    g.fillStyle = sg; roundRect(g, x - mw / 2, my - mh / 2, mw, mh, 3 * sc); g.fill(); g.shadowBlur = 0;
    g.save(); roundRect(g, x - mw / 2, my - mh / 2, mw, mh, 3 * sc); g.clip();
    if (active) {   // бегущие строки кода
      for (let k = 0; k < 7; k++) {
        const yy = my - mh / 2 + 4 * sc + ((k * 5 * sc + now * 14 * sc) % (mh - 4 * sc));
        const ind = (k * 7 % 3) * 5 * sc, len = (mw - 14 * sc - ind) * (0.3 + 0.6 * Math.abs(Math.sin(k * 1.9 + Math.floor(now * 2 + k))));
        g.fillStyle = k % 3 ? "rgba(230,244,255,.75)" : color; g.fillRect(x - mw / 2 + 5 * sc + ind, yy, len, 1.8 * sc);
      }
    } else {
      g.fillStyle = "rgba(120,190,255,.25)"; g.font = `${14 * sc}px var(--font, sans-serif)`; g.textAlign = "center";
      g.fillText(ROLE_ICON[role.key] || "•", x, my + 5 * sc);
    }
    g.fillStyle = "rgba(255,255,255,.06)"; g.beginPath(); g.moveTo(x - mw / 2, my - mh / 2); g.lineTo(x - mw / 2 + mw * 0.4, my - mh / 2); g.lineTo(x - mw / 2, my + mh / 2); g.fill();
    g.restore();
    // стол: столешница и передняя панель
    const ty = y + 14 * sc;
    g.fillStyle = "#13294f"; g.beginPath(); g.moveTo(x - w / 2 + 8 * sc, ty); g.lineTo(x + w / 2 - 8 * sc, ty); g.lineTo(x + w / 2, ty + d); g.lineTo(x - w / 2, ty + d); g.closePath(); g.fill();
    g.strokeStyle = rgba(color, active ? 0.8 : 0.3); g.lineWidth = 1; g.beginPath(); g.moveTo(x - w / 2, ty + d); g.lineTo(x + w / 2, ty + d); g.stroke();
    const fg = g.createLinearGradient(0, ty + d, 0, ty + d + fh); fg.addColorStop(0, "#0d1f3e"); fg.addColorStop(1, "#071328");
    g.fillStyle = fg; g.fillRect(x - w / 2, ty + d, w, fh);
    // клавиатура
    g.fillStyle = active ? rgba(color, 0.35) : "#1b3563"; roundRect(g, x - 18 * sc, ty + 5 * sc, 36 * sc, 6 * sc, 2); g.fill();
    // табличка с ролью
    g.textAlign = "center"; g.font = `700 ${8.5 * sc}px var(--font-hd, sans-serif)`;
    g.fillStyle = state === "working" ? color : "rgba(160,200,240,.55)";
    g.fillText(role.name.toUpperCase(), x, ty + d + fh * 0.62);
    g.fillStyle = rgba(color, state === "working" ? 0.9 : 0.35); g.fillRect(x - w / 2, ty + d + fh - 2, w, 2);
  }

  function drawBeam(g, x0, y0, x1, y1, color, now, sc) {
    g.save();
    const gr = g.createLinearGradient(x0, y0, x1, y1); gr.addColorStop(0, rgba(color, 0.05)); gr.addColorStop(1, rgba(color, 0.45));
    g.strokeStyle = gr; g.lineWidth = 2 * sc; g.setLineDash([2 * sc, 6 * sc]); g.lineDashOffset = -now * 40;
    g.beginPath(); g.moveTo(x0, y0); g.quadraticCurveTo((x0 + x1) / 2, Math.min(y0, y1) - 40 * sc, x1, y1); g.stroke(); g.setLineDash([]);
    for (let k = 0; k < 3; k++) {   // пакеты данных бегут к агенту
      const t = (now * 0.6 + k / 3) % 1, mx = (x0 + x1) / 2, my = Math.min(y0, y1) - 40 * sc;
      const px = (1 - t) * (1 - t) * x0 + 2 * (1 - t) * t * mx + t * t * x1, py = (1 - t) * (1 - t) * y0 + 2 * (1 - t) * t * my + t * t * y1;
      g.fillStyle = color; g.shadowColor = color; g.shadowBlur = 10; g.beginPath(); g.arc(px, py, 2.6 * sc, 0, Math.PI * 2); g.fill();
    }
    g.restore();
  }

  function drawUltron(g, x, y, sc, now, busy, acc) {
    // площадка-проектор
    g.save();
    for (let k = 0; k < 3; k++) {
      g.strokeStyle = rgba(acc, 0.5 - k * 0.14); g.lineWidth = 1.4;
      g.beginPath(); g.ellipse(x, y, (40 + k * 14) * sc, (10 + k * 3.5) * sc, 0, 0, Math.PI * 2); g.stroke();
    }
    g.fillStyle = "#0a1a36"; g.beginPath(); g.ellipse(x, y, 36 * sc, 9 * sc, 0, 0, Math.PI * 2); g.fill();
    g.strokeStyle = acc; g.lineWidth = 2; g.setLineDash([5 * sc, 4 * sc]); g.lineDashOffset = now * 12;
    g.beginPath(); g.ellipse(x, y, 32 * sc, 7.5 * sc, 0, 0, Math.PI * 2); g.stroke(); g.setLineDash([]);
    // световой столб
    const cy = y - 46 * sc;
    let gr = g.createLinearGradient(0, y, 0, cy - 30 * sc); gr.addColorStop(0, rgba(acc, 0.28)); gr.addColorStop(1, "transparent");
    g.fillStyle = gr; g.beginPath(); g.moveTo(x - 30 * sc, y); g.lineTo(x + 30 * sc, y); g.lineTo(x + 16 * sc, cy - 30 * sc); g.lineTo(x - 16 * sc, cy - 30 * sc); g.closePath(); g.fill();
    // ядро
    const pulse = 1 + 0.07 * Math.sin(now * (busy ? 5 : 2)), r = 13 * sc * pulse;
    gr = g.createRadialGradient(x, cy, 0, x, cy, r * 3); gr.addColorStop(0, rgba(acc, 0.9)); gr.addColorStop(0.3, rgba(acc, 0.35)); gr.addColorStop(1, "transparent");
    g.fillStyle = gr; g.beginPath(); g.arc(x, cy, r * 3, 0, Math.PI * 2); g.fill();
    g.strokeStyle = acc; g.lineWidth = 1.5;
    for (let k = 0; k < 3; k++) {
      g.beginPath(); g.ellipse(x, cy, r * (1.9 + k * 0.45), r * (0.55 + k * 0.18), now * (k % 2 ? -0.9 : 1.2) + k, 0, Math.PI * 2); g.stroke();
      const a = now * (1.6 + k * 0.4) + k * 2, ex = r * (1.9 + k * 0.45), ey = r * (0.55 + k * 0.18), rot = now * (k % 2 ? -0.9 : 1.2) + k;
      const px = Math.cos(a) * ex, py = Math.sin(a) * ey;
      g.fillStyle = "#fff"; g.beginPath(); g.arc(x + px * Math.cos(rot) - py * Math.sin(rot), cy + px * Math.sin(rot) + py * Math.cos(rot), 2 * sc, 0, Math.PI * 2); g.fill();
    }
    gr = g.createRadialGradient(x - r * 0.2, cy - r * 0.2, 0, x, cy, r * 0.7); gr.addColorStop(0, "#fff"); gr.addColorStop(1, acc);
    g.fillStyle = gr; g.beginPath(); g.arc(x, cy, r * 0.62, 0, Math.PI * 2); g.fill();
    g.font = `700 ${9 * sc}px var(--font-hd, sans-serif)`; g.textAlign = "center"; g.fillStyle = acc;
    g.fillText("U.L.T.R.O.N.", x, y + 26 * sc);
    g.restore();
  }

  function drawBot(g, b, ag, W, H, sc, now) {
    const ps = provStyle(b.role.model, b.role.color), c = ps.color, st = ag.state || "idle", key = b.role.key;
    const fx = b.x * W, fy = b.y * H, u = sc * 1.3;
    const moving = b.walk > 0, hover = Math.sin(now * 2.2 + b.i * 1.3) * 2.2 * u + (moving ? Math.abs(Math.sin(b.walk)) * 1.5 * u : 0);
    // площадка-тень и кольцо под ногами
    g.fillStyle = "rgba(0,0,0,.4)"; g.beginPath(); g.ellipse(fx, fy, 22 * u, 5.5 * u, 0, 0, Math.PI * 2); g.fill();
    g.strokeStyle = rgba(c, st === "working" ? 0.6 + 0.3 * Math.sin(now * 6) : 0.35); g.lineWidth = 1.4;
    g.beginPath(); g.ellipse(fx, fy, 18 * u, 4.5 * u, 0, 0, Math.PI * 2); g.stroke();
    const jet = g.createRadialGradient(fx, fy - 6 * u, 0, fx, fy - 6 * u, 14 * u); jet.addColorStop(0, rgba(c, 0.45)); jet.addColorStop(1, "transparent");
    g.fillStyle = jet; g.beginPath(); g.ellipse(fx, fy - 5 * u, 10 * u, 8 * u, 0, 0, Math.PI * 2); g.fill();
    g.save();
    g.translate(fx, fy - 12 * u - hover); g.rotate(b.tilt);
    // тело
    const bw = 30 * u, bh = 26 * u, by = -bh;
    let gr = g.createLinearGradient(-bw / 2, by, bw / 2, 0); gr.addColorStop(0, shade(c, 0.15)); gr.addColorStop(1, shade(c, -0.4));
    g.fillStyle = gr; roundRect(g, -bw / 2, by, bw, bh, 11 * u); g.fill();
    g.fillStyle = "rgba(255,255,255,.18)"; roundRect(g, -bw / 2 + 4 * u, by + 3 * u, bw * 0.35, 4 * u, 2 * u); g.fill();
    // индикатор на груди
    const led = { working: "#ffc24a", done: "#38f0b0", error: "#ff5a6e", talking: "#bff3ff" }[st] || rgba("#bff3ff", 0.5);
    g.fillStyle = "#06122a"; roundRect(g, -8 * u, by + 10 * u, 16 * u, 9 * u, 3 * u); g.fill();
    g.fillStyle = led; g.shadowColor = led; g.shadowBlur = st === "idle" ? 0 : 8;
    g.beginPath(); g.arc(0, by + 14.5 * u, 2.3 * u, 0, Math.PI * 2); g.fill(); g.shadowBlur = 0;
    // руки
    const sw = moving ? Math.sin(b.walk) * 4 * u : Math.sin(now * 1.5 + b.i) * 1.2 * u;
    let hl = [-bw / 2 - 4 * u, by + 12 * u + sw], hr = [bw / 2 + 4 * u, by + 12 * u - sw];
    if (st === "working") { hl = [-10 * u, by + 17 * u + Math.abs(Math.sin(now * 14)) * 2.5 * u]; hr = [10 * u, by + 17 * u + Math.abs(Math.cos(now * 14)) * 2.5 * u]; }
    if (st === "working") drawHoloPad(g, 0, by + 20 * u, u, c, now);
    for (const [hx, hy] of [hl, hr]) {
      g.fillStyle = shade(c, -0.15); g.beginPath(); g.arc(hx, hy, 4.2 * u, 0, Math.PI * 2); g.fill();
      g.fillStyle = "rgba(255,255,255,.25)"; g.beginPath(); g.arc(hx - 1.2 * u, hy - 1.2 * u, 1.4 * u, 0, Math.PI * 2); g.fill();
    }
    if (key === "researcher" && st !== "working") drawLens(g, hr[0] + 6 * u, hr[1] - 6 * u, u, now);
    if (key === "tester" && st !== "working") drawClipboard(g, hl[0] - 5 * u, hl[1] - 4 * u, u, c);
    // голова
    const hw = 42 * u, hh = 32 * u, hy = by - hh + 4 * u;
    gr = g.createLinearGradient(0, hy, 0, hy + hh); gr.addColorStop(0, shade(c, 0.3)); gr.addColorStop(1, shade(c, -0.25));
    g.fillStyle = gr; roundRect(g, -hw / 2, hy, hw, hh, 13 * u); g.fill();
    if (st === "working") { g.strokeStyle = rgba(c, 0.9); g.lineWidth = 1.3; g.shadowColor = c; g.shadowBlur = 12; roundRect(g, -hw / 2, hy, hw, hh, 13 * u); g.stroke(); g.shadowBlur = 0; }
    g.fillStyle = "rgba(255,255,255,.32)"; g.beginPath(); g.ellipse(-hw * 0.22, hy + 5 * u, 9 * u, 3 * u, -0.2, 0, Math.PI * 2); g.fill();
    // боковые «уши»
    g.fillStyle = shade(c, -0.45);
    for (const s of [-1, 1]) { roundRect(g, s * hw / 2 - (s > 0 ? 0 : 4 * u), hy + 10 * u, 4 * u, 12 * u, 2 * u); g.fill(); }
    // визор
    const vw = 33 * u, vh = 19 * u, vy = hy + 7 * u;
    gr = g.createLinearGradient(0, vy, 0, vy + vh); gr.addColorStop(0, "#030915"); gr.addColorStop(1, "#0c2244");
    g.fillStyle = gr; roundRect(g, -vw / 2, vy, vw, vh, 8 * u); g.fill();
    g.strokeStyle = "rgba(255,255,255,.08)"; g.lineWidth = 1; roundRect(g, -vw / 2, vy, vw, vh, 8 * u); g.stroke();
    // глаза
    b.blink -= 1 / 60; const closed = b.blink < 0.12; if (b.blink < 0) b.blink = 2.5 + Math.random() * 3;
    const eye = st === "error" ? "#ff5a6e" : "#c8f6ff", ex = b.look * 3 * u, ey = vy + vh * 0.5;
    g.strokeStyle = eye; g.fillStyle = eye; g.shadowColor = eye; g.shadowBlur = 8; g.lineWidth = 2 * u; g.lineCap = "round";
    for (const s of [-1, 1]) {
      const cx = s * 7.5 * u + ex;
      if (st === "done") { g.beginPath(); g.arc(cx, ey + 2 * u, 3.6 * u, Math.PI * 1.1, Math.PI * 1.9); g.stroke(); }
      else if (st === "error") { g.beginPath(); g.moveTo(cx - 3 * u, ey - 3 * u); g.lineTo(cx + 3 * u, ey + 3 * u); g.moveTo(cx + 3 * u, ey - 3 * u); g.lineTo(cx - 3 * u, ey + 3 * u); g.stroke(); }
      else if (closed) { g.beginPath(); g.moveTo(cx - 3 * u, ey); g.lineTo(cx + 3 * u, ey); g.stroke(); }
      else { const eh = st === "working" ? 3.4 * u : 7 * u; roundRect(g, cx - 2.6 * u, ey - eh / 2, 5.2 * u, eh, 2.6 * u); g.fill(); }
    }
    if (st === "talking") {
      for (let k = -2; k <= 2; k++) { const hgt = (1 + Math.abs(Math.sin(now * 16 + k * 1.3)) * 2.6) * u; g.fillRect(ex + k * 2.4 * u - 0.7 * u, ey + 6 * u - hgt / 2, 1.4 * u, hgt); }
    }
    g.shadowBlur = 0;
    g.fillStyle = "rgba(255,255,255,.07)"; g.beginPath(); g.moveTo(-vw / 2 + 4 * u, vy); g.lineTo(-vw / 2 + 14 * u, vy); g.lineTo(-vw / 2 + 4 * u, vy + vh); g.fill();
    // аксессуары ролей
    if (key === "coder") {   // наушники
      g.strokeStyle = "#141c2c"; g.lineWidth = 3.2 * u; g.beginPath(); g.arc(0, hy + 8 * u, hw * 0.56, Math.PI * 1.08, Math.PI * 1.92); g.stroke();
      for (const s of [-1, 1]) { g.fillStyle = "#141c2c"; roundRect(g, s * hw / 2 - 4 * u, hy + 8 * u, 8 * u, 15 * u, 4 * u); g.fill(); g.fillStyle = c; g.fillRect(s * hw / 2 - 1 * u, hy + 11 * u, 2 * u, 9 * u); }
    }
    if (key === "analyst") {   // круглые очки
      g.strokeStyle = "rgba(255,255,255,.75)"; g.lineWidth = 1.3 * u;
      for (const s of [-1, 1]) { g.beginPath(); g.arc(s * 7.5 * u + ex, ey, 5.6 * u, 0, Math.PI * 2); g.stroke(); }
      g.beginPath(); g.moveTo(-2 * u + ex, ey); g.lineTo(2 * u + ex, ey); g.stroke();
      if (st === "working") drawChart(g, hw / 2 + 14 * u, hy + 4 * u, u, c, now);
    }
    if (key === "creator") drawBulb(g, hw / 2 - 2 * u, hy - 10 * u, u, st === "working" || st === "talking", now);
    // антенна — по компании модели
    drawAntenna(g, ps.ant, 0, hy, u, c, now);
    g.restore();
    // галочка «готово»
    if (st === "done") {
      const cx = fx + 22 * u, cy = fy - 70 * u - hover;
      g.fillStyle = "#0a2a22"; g.beginPath(); g.arc(cx, cy, 7 * u, 0, Math.PI * 2); g.fill();
      g.strokeStyle = "#38f0b0"; g.lineWidth = 2 * u; g.beginPath(); g.moveTo(cx - 3 * u, cy); g.lineTo(cx - 0.5 * u, cy + 2.6 * u); g.lineTo(cx + 3.5 * u, cy - 2.8 * u); g.stroke();
    }
    // подпись
    g.font = `600 ${10 * u}px var(--font, sans-serif)`; const nm = b.role.name, mm = shortModel(b.role.model);
    g.font = `${8.5 * u}px var(--font, sans-serif)`; const mw2 = g.measureText(mm).width;
    g.font = `600 ${10 * u}px var(--font, sans-serif)`; const tw = Math.max(g.measureText(nm).width, mw2) + 14 * u;
    g.fillStyle = "rgba(3,10,24,.82)"; roundRect(g, fx - tw / 2, fy + 8 * u, tw, 25 * u, 6 * u); g.fill();
    g.strokeStyle = rgba(c, 0.55); g.lineWidth = 1; roundRect(g, fx - tw / 2, fy + 8 * u, tw, 25 * u, 6 * u); g.stroke();
    g.textAlign = "center"; g.fillStyle = "#e6f4ff"; g.fillText(nm, fx, fy + 18.5 * u);
    g.font = `${8.5 * u}px var(--font, sans-serif)`; g.fillStyle = c; g.fillText(mm, fx, fy + 29 * u);
  }

  function drawHoloPad(g, x, y, u, c, now) {
    const w = 34 * u, h = 14 * u, y0 = y - h - 2 * u;
    g.save(); g.globalAlpha = 0.85;
    g.fillStyle = rgba(c, 0.16); g.strokeStyle = rgba(c, 0.8); g.lineWidth = 1;
    g.beginPath(); g.moveTo(x - w / 2, y0); g.lineTo(x + w / 2, y0); g.lineTo(x + w / 2 + 3 * u, y0 + h); g.lineTo(x - w / 2 - 3 * u, y0 + h); g.closePath(); g.fill(); g.stroke();
    for (let k = 0; k < 4; k++) { g.fillStyle = rgba(k % 2 ? "#ffffff" : c, 0.8); g.fillRect(x - w / 2 + 4 * u, y0 + 4 * u + k * 4 * u, (w - 10 * u) * (0.35 + 0.55 * Math.abs(Math.sin(now * 2 + k * 1.7))), 1.5 * u); }
    g.restore();
  }
  function drawLens(g, x, y, u, now) {
    g.strokeStyle = "#cfd8e6"; g.lineWidth = 2 * u; g.beginPath(); g.moveTo(x - 4 * u, y + 4 * u); g.lineTo(x - 9 * u, y + 9 * u); g.stroke();
    g.fillStyle = "rgba(160,220,255,.25)"; g.beginPath(); g.arc(x, y, 5.5 * u, 0, Math.PI * 2); g.fill();
    g.strokeStyle = "#e8eef8"; g.lineWidth = 1.6 * u; g.stroke();
    g.fillStyle = "rgba(255,255,255,.7)"; g.beginPath(); g.arc(x - 1.8 * u, y - 1.8 * u, 1.2 * u + 0.4 * u * Math.sin(now * 3), 0, Math.PI * 2); g.fill();
  }
  function drawClipboard(g, x, y, u, c) {
    g.fillStyle = "#d9c7a0"; roundRect(g, x - 6 * u, y - 8 * u, 12 * u, 15 * u, 1.5 * u); g.fill();
    g.fillStyle = "#f5f8ff"; g.fillRect(x - 4.5 * u, y - 5.5 * u, 9 * u, 11 * u);
    g.fillStyle = "#6b7280"; g.fillRect(x - 3 * u, y - 9 * u, 6 * u, 2.5 * u);
    g.strokeStyle = "#16a34a"; g.lineWidth = 1 * u;
    for (let k = 0; k < 3; k++) { g.beginPath(); g.moveTo(x - 3.5 * u, y - 3 * u + k * 3.3 * u); g.lineTo(x - 2.5 * u, y - 2 * u + k * 3.3 * u); g.lineTo(x - 0.8 * u, y - 4 * u + k * 3.3 * u); g.stroke(); g.fillStyle = "#94a3b8"; g.fillRect(x + 0.2 * u, y - 3.4 * u + k * 3.3 * u, 3.4 * u, 0.9 * u); }
  }
  function drawBulb(g, x, y, u, on, now) {
    const glow = on ? 0.6 + 0.4 * Math.sin(now * 5) : 0.15;
    if (on) { const gr = g.createRadialGradient(x, y, 0, x, y, 16 * u); gr.addColorStop(0, `rgba(255,214,90,${0.55 * glow})`); gr.addColorStop(1, "transparent"); g.fillStyle = gr; g.beginPath(); g.arc(x, y, 16 * u, 0, Math.PI * 2); g.fill(); }
    g.fillStyle = on ? `rgba(255,226,120,${0.7 + 0.3 * glow})` : "rgba(230,240,255,.35)";
    g.beginPath(); g.arc(x, y, 5.2 * u, 0, Math.PI * 2); g.fill();
    g.fillStyle = "#9aa6b8"; g.fillRect(x - 2.4 * u, y + 4.4 * u, 4.8 * u, 3.4 * u);
    if (on) { g.strokeStyle = "rgba(255,214,90,.8)"; g.lineWidth = 1.2 * u; for (let k = 0; k < 5; k++) { const a = -Math.PI / 2 + (k - 2) * 0.55; g.beginPath(); g.moveTo(x + Math.cos(a) * 8 * u, y + Math.sin(a) * 8 * u); g.lineTo(x + Math.cos(a) * 11 * u, y + Math.sin(a) * 11 * u); g.stroke(); } }
  }
  function drawChart(g, x, y, u, c, now) {
    g.fillStyle = rgba(c, 0.12); g.strokeStyle = rgba(c, 0.7); g.lineWidth = 1;
    roundRect(g, x - 10 * u, y - 10 * u, 22 * u, 18 * u, 3 * u); g.fill(); g.stroke();
    for (let k = 0; k < 4; k++) { const h = (4 + 8 * Math.abs(Math.sin(now * 2 + k))) * u; g.fillStyle = k === 3 ? "#38f0b0" : rgba(c, 0.9); g.fillRect(x - 7 * u + k * 5 * u, y + 5 * u - h, 3 * u, h); }
  }

  function drawAntenna(g, kind, x, top, sc, c, now) {
    g.strokeStyle = shade(c, -0.3); g.fillStyle = c; g.lineWidth = 2 * sc;
    g.beginPath(); g.moveTo(x, top); g.lineTo(x, top - 7 * sc); g.stroke();
    const ay = top - 11 * sc, r = 4 * sc;
    g.save(); g.translate(x, ay); g.shadowColor = c; g.shadowBlur = 8; g.strokeStyle = c;
    if (kind === "spark") { g.rotate(now * 0.8); for (let k = 0; k < 4; k++) { g.rotate(Math.PI / 4); g.fillRect(-r * 1.2, -0.9 * sc, r * 2.4, 1.8 * sc); } }
    else if (kind === "gem") { g.rotate(Math.PI / 4 + Math.sin(now) * 0.2); g.fillRect(-r * 0.8, -r * 0.8, r * 1.6, r * 1.6); }
    else if (kind === "wave") { g.beginPath(); g.arc(0, 0, r, Math.PI, 0); g.quadraticCurveTo(r * 1.6, r * 0.8, r * 1.8, -r * 0.6); g.stroke(); }
    else if (kind === "eye") { g.beginPath(); g.ellipse(0, 0, r * 1.3, r * 0.8, 0, 0, Math.PI * 2); g.stroke(); g.beginPath(); g.arc(Math.sin(now * 1.5) * r * 0.4, 0, r * 0.4, 0, Math.PI * 2); g.fill(); }
    else if (kind === "loop") { g.beginPath(); g.ellipse(-r * 0.6, 0, r * 0.7, r * 0.5, 0, 0, Math.PI * 2); g.ellipse(r * 0.6, 0, r * 0.7, r * 0.5, 0, 0, Math.PI * 2); g.stroke(); }
    else if (kind === "hex") { g.beginPath(); for (let k = 0; k < 6; k++) { const a = k * Math.PI / 3 + now * 0.5; g.lineTo(Math.cos(a) * r, Math.sin(a) * r); } g.closePath(); g.stroke(); }
    else { g.beginPath(); g.arc(0, 0, r * 0.8, 0, Math.PI * 2); g.fill(); }
    g.restore();
  }

  function drawBubble(g, x, y, text, c, sc, W, placed, measureOnly, pre) {
    g.font = `${10.5 * sc}px var(--font, sans-serif)`;
    if (pre) { x = pre.ax; y = pre.y; }
    const maxW = Math.min(230 * sc, W * 0.28), words = String(text).replace(/\s+/g, " ").split(" "), lines = [];
    let cur = "";
    for (const w of words) { const t = cur ? cur + " " + w : w; if (g.measureText(t).width > maxW && cur) { lines.push(cur); cur = w; if (lines.length === 2) break; } else cur = t; }
    if (lines.length < 2 && cur) lines.push(cur); else if (cur && lines.length === 2) lines[1] = lines[1].replace(/.{0,2}$/, "…");
    const bw = Math.max(...lines.map((l) => g.measureText(l).width)) + 18 * sc, bh = lines.length * 13 * sc + 10 * sc;
    let bx = Math.max(4, Math.min(W - bw - 4, x - bw / 2)), by = y - bh;
    if (placed) {   // поднимаем, пока пересекается с уже поставленными
      for (let k = 0; k < 8; k++) {
        const hit = placed.find((r) => bx < r.bx + r.bw + 6 && bx + bw + 6 > r.bx && by < r.by + r.bh + 10 && by + bh + 10 > r.by);
        if (!hit) break;
        by = hit.by - bh - 10;
      }
      if (measureOnly) return { ax: x, y: by + bh, bx, by, bw, bh, text, c, tail: y };
    }
    if (pre) { bx = pre.bx; by = pre.by; }
    g.save();
    g.shadowColor = rgba(c, 0.35); g.shadowBlur = 12;
    g.fillStyle = "rgba(5,14,32,.94)"; roundRect(g, bx, by, bw, bh, 8 * sc); g.fill(); g.shadowBlur = 0;
    g.strokeStyle = rgba(c, 0.7); g.lineWidth = 1; roundRect(g, bx, by, bw, bh, 8 * sc); g.stroke();
    g.fillStyle = c; roundRect(g, bx + 1, by + 5 * sc, 3 * sc, bh - 10 * sc, 1.5 * sc); g.fill();
    g.fillStyle = "rgba(5,14,32,.94)"; g.beginPath(); g.moveTo(x - 5 * sc, by + bh - 0.5); g.lineTo(x, by + bh + 7 * sc); g.lineTo(x + 5 * sc, by + bh - 0.5); g.fill();
    g.strokeStyle = rgba(c, 0.7); g.beginPath(); g.moveTo(x - 5 * sc, by + bh); g.lineTo(x, by + bh + 7 * sc); g.lineTo(x + 5 * sc, by + bh); g.stroke();
    if (pre && pre.tail > by + bh + 14 * sc) { g.setLineDash([2, 4]); g.beginPath(); g.moveTo(x, by + bh + 7 * sc); g.lineTo(x, pre.tail); g.stroke(); g.setLineDash([]); }
    g.fillStyle = "#e6f4ff"; g.textAlign = "left";
    lines.forEach((l, k) => g.fillText(l, bx + 10 * sc, by + 15 * sc + k * 13 * sc));
    g.restore();
  }

  function roundRect(g, x, y, w, h, r) {
    r = Math.max(0, Math.min(r, w / 2, h / 2));
    g.beginPath(); g.moveTo(x + r, y); g.arcTo(x + w, y, x + w, y + h, r); g.arcTo(x + w, y + h, x, y + h, r);
    g.arcTo(x, y + h, x, y, r); g.arcTo(x, y, x + w, y, r); g.closePath();
  }
  function shade(hex, k) {
    if (!hex || hex[0] !== "#") return hex;
    const n = parseInt(hex.slice(1, 7), 16), f = (v) => Math.max(0, Math.min(255, Math.round(v + (k < 0 ? v * k : (255 - v) * k))));
    return `rgb(${f(n >> 16)},${f((n >> 8) & 255)},${f(n & 255)})`;
  }

  async function roomPost(path, body) {
    const r = await fetch(S.server + path, { method: "POST", body: JSON.stringify(body || {}),
      headers: { Authorization: "Bearer " + S.token, "Content-Type": "application/json" } });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || r.status);
    return d;
  }

  function startRoom() {
    loadRoom();
    if (!RM.raf) RM.raf = requestAnimationFrame(roomLoop);
    const form = $("#roomForm");
    if (!form.dataset.bound) {
      form.dataset.bound = "1";
      form.onsubmit = async (ev) => {
        ev.preventDefault();
        const task = $("#roomInput").value.trim(); if (!task) return;
        $("#roomRun").disabled = true; $("#roomStatus").textContent = "креатор читает задачу…";
        try {
          const d = await roomPost("/room/run", { task });
          $("#roomInput").value = "";
          toast(d.questions ? "Креатор задал пару вопросов" : "Команда взялась за задачу", 2500); loadRoom();
        } catch (e) { toast("Не запустилось: " + e.message, 5000); $("#roomRun").disabled = false; }
      };
      const send = async (text) => {
        try { const d = await roomPost("/room/answer", { answers: text }); toast(d.text || "Команда начала работу", 4000); RM.hideDone = ""; loadRoom(); }
        catch (e) { toast("Не запустилось: " + e.message, 5000); }
      };
      $("#roomAskGo").onclick = () => send($("#roomAskInput").value.trim() || "на твой вкус");
      $("#roomAskSkip").onclick = () => send("на твой вкус — удиви меня");
      $("#roomAskCancel").onclick = async () => { await roomPost("/room/cancel"); loadRoom(); };
      $("#roomAskInput").onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || !e.shiftKey)) { e.preventDefault(); $("#roomAskGo").click(); } };
      $("#roomOpenCode").onclick = async () => { try { const d = await roomPost("/room/open", { what: "vscode" }); toast(d.text, 3000); } catch (e) { toast("Не открылось: " + e.message); } };
      $("#roomOpenWeb").onclick = async () => { try { const d = await roomPost("/room/open", { what: "browser" }); toast(d.text, 3000); } catch (e) { toast("Не открылось: " + e.message); } };
      $("#roomDoneClose").onclick = () => { RM.hideDone = $("#roomDone").dataset.sig; $("#roomDone").hidden = true; };
    }
  }

  // ---------------------------------------------------------------- расположение панелей
  const PANEL_NAMES = { system: "Системный монитор", router: "Model Router", actions: "Быстрые действия", clock: "Часы и погода", agents: "Сеть агентов", repos: "Проекты и репозитории", perfmini: "Производительность", events: "Лента: действия, новости, план" };
  function applyLayout() {
    const L = LS.get("layout", {});
    if (!L.v5) { L.v5 = 1; L.hidden = []; L.order = {}; LS.set("layout", L); }
    document.body.classList.toggle("swap", !!L.swap);
    for (const [col, order] of Object.entries(L.order || {})) {
      const c = $(`.col[data-col="${col}"]`); if (!c) continue;
      for (const key of order) { const p = $(`[data-panel="${key}"]`, c); if (p) c.appendChild(p); }
    }
    $$("[data-panel]").forEach((p) => (p.hidden = (L.hidden || []).includes(p.dataset.panel)));
  }
  function saveOrder() {
    const L = LS.get("layout", {}); L.order = {};
    $$(".col[data-col]").forEach((c) => (L.order[c.dataset.col] = $$("[data-panel]", c).map((p) => p.dataset.panel)));
    LS.set("layout", L);
  }
  function openLayout() {
    const L = LS.get("layout", {}), box = $("#layoutList"); box.innerHTML = "";
    for (const [k, name] of Object.entries(PANEL_NAMES)) {
      const lab = document.createElement("label"); const cb = document.createElement("input"); cb.type = "checkbox"; cb.checked = !(L.hidden || []).includes(k);
      cb.onchange = () => { const L2 = LS.get("layout", {}); L2.hidden = (L2.hidden || []).filter((x) => x !== k); if (!cb.checked) L2.hidden.push(k); LS.set("layout", L2); applyLayout(); };
      lab.append(cb, document.createTextNode(name)); box.appendChild(lab);
    }
    $("#layout").hidden = false;
  }
  function bindDrag() {
    let dragged = null;
    $$("[data-panel]").forEach((p) => {
      const h = $("h2", p) || p; h.draggable = true;
      h.addEventListener("dragstart", (e) => { dragged = p; e.dataTransfer.effectAllowed = "move"; });
      p.addEventListener("dragover", (e) => { if (dragged && dragged !== p && dragged.parentNode === p.parentNode) { e.preventDefault(); p.classList.add("drag-over"); } });
      p.addEventListener("dragleave", () => p.classList.remove("drag-over"));
      p.addEventListener("drop", (e) => { e.preventDefault(); p.classList.remove("drag-over"); if (dragged && dragged.parentNode === p.parentNode) { p.parentNode.insertBefore(dragged, p); saveOrder(); } dragged = null; });
    });
  }

  // ---------------------------------------------------------------- данные (опрос только пока окно видно)
  async function loadWeather(force) { try { renderWeather((await getJSON("/weather" + (force ? "?force=1" : ""))).weather); } catch {} }
  async function refresh() {
    try {
      const d = await getJSON("/dashboard"); setOnline(true);
      renderWeather(d.weather); renderSystem(d.system); renderPlan(d.plan, d.reminders); renderDevices(S.desktop ? await S.api.devices() : d.devices);
      renderCustomModes(d.modes); S.dash = d;
    } catch { setOnline(false); }
  }
  function refreshSoon() { clearTimeout(refreshSoon.t); refreshSoon.t = setTimeout(refresh, 600); }
  async function refreshDevices() { if (S.desktop) renderDevices(await S.api.devices()); }
  async function loadCustomModes() { try { renderCustomModes((await getJSON("/modes")).modes); } catch {} }
  function renderCustomModes(list) {
    const box = $("#customModes"); box.innerHTML = "";
    for (const m of (list || []).filter((x) => x.custom)) {
      const b = document.createElement("button"); b.type = "button"; b.textContent = "◆ " + m.name; b.title = m.steps;
      b.onclick = () => say("включи режим " + m.key); box.appendChild(b);
    }
  }
  setInterval(async () => {
    if (!S.visible || document.hidden || S.page !== "home") return;
    try { renderSystem(await getJSON("/system")); setOnline(true); } catch { setOnline(false); }
  }, 2000);
  setInterval(() => { if (S.visible && !document.hidden) refresh(); }, 60000);

  // ---------------------------------------------------------------- кнопки
  function bind() {
    $$(".pages button").forEach((b) => (b.onclick = () => showPage(b.dataset.page)));
    $$(".actions button").forEach((b) => (b.onclick = () => {
      if (b.dataset.goto) { showPage(b.dataset.goto); return; }
      b.classList.add("busy"); setTimeout(() => b.classList.remove("busy"), 2500);
      if (b.dataset.mode) say({ programming: "включи режим программирования", english: "хочу заниматься английским", focus: "включи режим фокуса",
        gaming: "включи игровой режим", movie: "включи режим кино" }[b.dataset.mode]);
      else say(b.dataset.say);
    }));
    $("#askForm").onsubmit = (e) => { e.preventDefault(); const v = $("#askInput").value; $("#askInput").value = ""; say(v); };
    $$(".ai-chip").forEach((b) => (b.onclick = async () => {
      const k = b.dataset.ai, inp = $("#askInput");
      if (k === "pilot") { inp.value = "Автопилот: "; inp.focus(); toast("Опиши задачу — например: «создай репозиторий ultron-test на GitHub». Стоп — Ctrl+Alt+S", 6000); }
      else if (k === "read") say("Перескажи эту страницу");
      else if (k === "math") say("Включи помощника по математике");
      else if (k === "bot") { try { await sendJSON("/mascot/go", "POST", {}); } catch (e) { toast("Робот есть только в приложении для ПК", 4000); } }
    }));
    $("#btnMic").onclick = () => { if (S.desktop) S.api.listen(); else toast("Голос — в приложении на ПК; здесь можно писать"); };
    $("#btnStop").onclick = () => { if (S.desktop) S.api.stop(); };
    $("#cYes").onclick = () => answer("да"); $("#cNo").onclick = () => answer("нет");
    $("#planForm").onsubmit = async (e) => { e.preventDefault(); const v = $("#planInput").value.trim(); if (!v) return; $("#planInput").value = ""; const r = await sendJSON("/plan", "POST", { text: v }); renderPlan(r.plan, S.rems || []); };
    $("#factForm").onsubmit = async (e) => { e.preventDefault(); const v = $("#factInput").value.trim(); if (!v) return; $("#factInput").value = ""; const r = await sendJSON("/memory", "PUT", { add: v }); renderFacts(r.facts); };
    $("#btnClearHistory").onclick = async () => { if (!confirm("Забыть текущий разговор? То, что я знаю о тебе, останется.")) return; await api("/history", { method: "DELETE" }); toast("Разговор забыт"); };
    $("#wxRefresh").onclick = () => loadWeather(true);
    const dev = async (name, on) => { try { renderDevices(S.desktop ? await S.api.device(name, on) : await sendJSON("/device/" + name, "POST", { on })); } catch { toast("Доступно только в приложении на ПК"); } };
    $("#btnCam").onclick = async () => {
      if (!S.desktop) { toast("Камера управляется только в приложении на ПК"); return; }
      const d = await S.api.device("camera", !S.camOn); if (d.error) toast(d.error, 5000); renderDevices(d);
    };
    $("#tgClap").onchange = (e) => dev("clap", e.target.checked);
    $("#tgMic").onchange = (e) => dev("mic", e.target.checked);
    $("#tgWake").onchange = (e) => saveSetting("WAKE_ENABLED", e.target.checked ? "1" : "0");
    $("#brainChip").onclick = openBrains; $("#brainClose").onclick = () => ($("#brainModal").hidden = true);
    $("#brainModal").onclick = (e) => { if (e.target.id === "brainModal") $("#brainModal").hidden = true; };
    $("#brainCheck").onclick = async () => {
      toast("Проверяю мозг…", 2000);
      try { const c = await sendJSON("/claude/check", "POST"); toast((c.ok ? "✔ " : "✖ ") + c.text, 7000); } catch (e) { toast("Проверка не удалась: " + e.message, 5000); }
    };
    $("#btnLayout").onclick = openLayout; $("#lClose").onclick = () => ($("#layout").hidden = true);
    $("#lSwap").onclick = () => { const L = LS.get("layout", {}); L.swap = !L.swap; LS.set("layout", L); applyLayout(); };
    $("#lReset").onclick = () => { LS.set("layout", {}); location.reload(); };
    $("#btnCompact").onclick = () => S.desktop ? S.api.compact() : (location.href = "./" + location.search);
    $("#btnMin").onclick = () => S.api && S.api.hud_minimize();
    $("#btnFull").onclick = () => S.api && S.api.hud_toggle_fullscreen();
    $("#btnClose").onclick = () => S.api && S.api.hud_hide();
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !$("#brainModal").hidden) { $("#brainModal").hidden = true; return; }
      if (e.key === "Escape" && !$("#improve").hidden) { $("#improve").hidden = true; return; }
      if (e.key === "Escape") { if (!$("#confirm").hidden) answer("нет"); else if (!$("#layout").hidden) $("#layout").hidden = true; else if (!$("#gesture").hidden) closeGestureMenu(); else if (S.desktop) S.api.stop(); }
      if (e.ctrlKey && e.key >= "1" && e.key <= "4") showPage(PAGES[+e.key - 1]);
    });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) { refresh(); loadNews(); } });
    // тронул панель мышью или клавиатурой — не прятать её автоматически после разговора
    for (const ev of ["pointerdown", "keydown", "wheel"]) addEventListener(ev, () => { if (S.desktop && S.api.touch) S.api.touch(); }, { passive: true });
    addEventListener("resize", () => { clearTimeout(drawStars.t); drawStars.t = setTimeout(drawStars, 200); });
  }


  // ---------------------------------------------------------------- ALTRON Vision: всегда-включённое зрение
  const VIS = { st: null, timer: 0 };
  async function loadVision() {
    try { VIS.st = await getJSON("/vision/state"); renderVision(); } catch {}
  }
  function renderVision(st) {
    st = st || VIS.st; if (!st) return; VIS.st = st;
    const chip = $("#visionChip"), txt = $("#visionText");
    if (chip) {
      chip.classList.toggle("on", !!st.active);
      chip.classList.toggle("paused", st.enabled && st.paused);
      chip.classList.toggle("off", !st.enabled);
      if (txt) txt.textContent = st.active ? "Зрение" : st.enabled ? "Пауза" : "Зрение";
      chip.title = st.active ? "Зрение ALTRON активно — понимает, что на экране. Нажми, чтобы выключить."
        : "Зрение ALTRON выключено. Нажми, чтобы включить.";
    }
    if (!$("#visState")) return;
    $("#visDot").className = "vis-dot" + (st.active ? " on" : st.enabled ? " paused" : "");
    $("#visState").textContent = st.active ? "Зрение активно" : st.enabled ? "На паузе" : "Зрение выключено";
    $("#visToggle").textContent = st.enabled ? "Выключить" : "Включить";
    const now = $("#visNow");
    if (st.active && st.app) now.innerHTML = `<b>Сейчас на экране:</b> ${esc(st.app)}${st.hidden ? ' <i>(скрыто для приватности)</i>' : st.title ? ' — «' + esc(st.title) + '»' : ''}`;
    else now.textContent = st.active ? "Смотрю…" : "Включи зрение, и ALTRON будет понимать, что происходит на экране — без снимков в облако.";
    $$("#visModes button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.vm === st.mode)));
    const ev = $("#visEvents"); ev.innerHTML = "";
    for (const e of st.events || []) {
      const li = document.createElement("li");
      li.innerHTML = `<span class="ve-app">${esc(e.app)}</span><span class="ve-t">${e.hidden ? "— скрыто —" : esc(e.title || "")}</span><time>${esc(e.ago)}</time>`;
      ev.appendChild(li);
    }
    if (!(st.events || []).length && st.active) ev.innerHTML = '<li class="empty-note">Пока тихо — жду смены окна.</li>';
  }
  function esc(s) { const d = document.createElement("span"); d.textContent = s == null ? "" : s; return d.innerHTML; }
  async function visionSet(body) {
    try { renderVision(await sendJSON("/vision", "POST", body)); } catch (e) { toast("Не удалось: " + e.message); }
  }
  function bindVision() {
    const chip = $("#visionChip");
    if (chip) chip.onclick = () => visionSet({ enabled: !(VIS.st && VIS.st.enabled) });
    const tg = $("#visToggle"); if (tg) tg.onclick = () => visionSet({ enabled: !(VIS.st && VIS.st.enabled) });
    $$("#visModes button").forEach((b) => (b.onclick = () => visionSet({ mode: b.dataset.vm, enabled: true })));
  }

  // ---------------------------------------------------------------- v5: панели главного экрана (как на макете)
  const V5 = { cat: null, rsOff: 0, last: null, botT: 0, botLast: 0 };
  const PERF_COL = { cpu: null, gpu: "122,139,255", ram: "62,240,192" };
  function sizeCanvas(c) {
    const dpr = Math.min(2, window.devicePixelRatio || 1), W = c.clientWidth, H = c.clientHeight;
    if (!W || !H) return null;
    if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
    const g = c.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
    return { g, W, H };
  }
  function lines(c, keys, fill) {
    const z = c && sizeCanvas(c); if (!z) return;
    const { g, W, H } = z, rgbA = accentRGB();
    g.strokeStyle = `rgba(${rgbA},.08)`; g.lineWidth = 1;
    for (let i = 1; i < 4; i++) { const y = Math.round(H * i / 4) + 0.5; g.beginPath(); g.moveTo(0, y); g.lineTo(W, y); g.stroke(); }
    for (const k of keys) {
      const d = hist[k], rgb = PERF_COL[k] || rgbA; if (d.length < 2) continue;
      g.beginPath();
      d.forEach((v, i) => { const x = (i + 60 - d.length) / 59 * W, y = H - 2 - v / 100 * (H - 4); i ? g.lineTo(x, y) : g.moveTo(x, y); });
      g.strokeStyle = `rgba(${rgb},.95)`; g.lineWidth = 1.6; g.shadowColor = `rgba(${rgb},.8)`; g.shadowBlur = 6; g.stroke(); g.shadowBlur = 0;
      if (fill) {
        g.lineTo(W, H); g.lineTo((60 - d.length) / 59 * W, H); g.closePath();
        const gr = g.createLinearGradient(0, 0, 0, H); gr.addColorStop(0, `rgba(${rgb},.22)`); gr.addColorStop(1, `rgba(${rgb},0)`); g.fillStyle = gr; g.fill();
      }
    }
  }
  function gauge(key, pct, main, sub) {
    const el = $(`.gauge[data-g="${key}"]`); if (!el) return;
    const v = Math.max(0, Math.min(100, pct || 0)), len = 2 * Math.PI * 42;
    $(".gv", el).style.strokeDasharray = `${(v / 100 * len).toFixed(1)} ${len.toFixed(1)}`;
    el.classList.toggle("hot", v >= 75 && v < 90); el.classList.toggle("crit", v >= 90);
    $("b", el).textContent = main; $("em", el).textContent = sub || "";
  }
  function v5System(s) {
    if (!s || !$("#gCpu")) return;
    gauge("cpu", s.cpu, Math.round(s.cpu) + "%", "процессор");
    if (s.gpu) gauge("gpu", s.gpu.util, s.gpu.util + "%", s.gpu.temp ? s.gpu.temp + "°C" : ""); else gauge("gpu", 0, "—", "нет данных");
    gauge("ram", s.ram_pct, Math.round(s.ram_pct) + "%", `${s.ram_used}/${s.ram_total} ГБ`);
    $("#pkCpu").textContent = Math.round(s.cpu) + "%";
    $("#pkGpu").textContent = s.gpu ? s.gpu.util + "%" : "—";
    $("#pkRam").textContent = `${s.ram_used}/${s.ram_total} ГБ`;
    const n = s.net || {};
    $("#pkNet").textContent = n.online ? "↓" + fmtRate(n.down_kbps) : "нет сети";
    $("#pkDisk").textContent = s.disk ? `своб. ${s.disk.free} ГБ` : "—";
    lines($("#monChart"), ["cpu"], true);
    lines($("#perfChart"), ["cpu", "gpu", "ram"], false);
  }

  // Model Router: текущий мозг и лента моделей (клик — переключить)
  const PROV_ICO = { anthropic: "✺", openrouter: "◈", groq: "⚡", gemini: "✦" };
  async function loadRouter() {
    try { V5.cat = await getJSON("/brain/catalog"); } catch { $("#rcNote").textContent = "ядро недоступно"; return; }
    renderRouter();
  }
  function renderRouter() {
    const d = V5.cat; if (!d) return;
    const cur = d.current || {}, grp = (d.groups || []).find((g) => g.provider === cur.provider) || {};
    const m = (grp.models || []).find((x) => x.id === cur.model) || {};
    $("#rcIco").textContent = PROV_ICO[cur.provider] || "◆";
    $("#rcIco").style.color = BRAIN_COLORS[cur.provider] || "var(--accent)";
    $("#rcName").textContent = brainLabel(cur);
    $("#rcModel").textContent = (grp.name || cur.provider || "").split(" ·")[0];
    $("#rcNote").textContent = m.note || (cur.provider === "anthropic" ? "облачный мозг по вашему ключу" : "бесплатная модель");
    const ok = grp.has_key !== false;
    $("#rcBadge").textContent = ok ? "Активна" : "Нет ключа"; $("#rcBadge").classList.toggle("off", !ok);
    const items = [];
    for (const g of d.groups || []) for (const x of (g.models || []).slice(0, g.provider === "anthropic" ? 3 : 4)) items.push({ g, x });
    const box = $("#rsList"); box.innerHTML = "";
    items.forEach(({ g, x }) => {
      const b = document.createElement("button"); b.type = "button"; b.className = "rs-item";
      if (g.provider === cur.provider && x.id === cur.model) b.classList.add("on");
      if (!g.has_key) { b.classList.add("na"); b.disabled = true; }
      b.title = `${g.name.split(" ·")[0]}: ${x.name}`;
      const i = document.createElement("i"); i.textContent = PROV_ICO[g.provider] || "◆"; i.style.color = BRAIN_COLORS[g.provider] || "var(--accent)";
      const sp = document.createElement("span"); sp.textContent = x.name.replace(/^Claude /, "").replace(/ \(free\)| · free/i, "");
      b.append(i, sp);
      b.onclick = async () => {
        const r = await sendJSON("/brain/select", "POST", { provider: g.provider, model: x.id }).catch(() => null);
        if (!r || !r.ok) { toast((r && r.text) || "Не переключилось", 5000); return; }
        renderBrainChip(r.current); toast("Мозг: " + brainLabel(r.current), 2500); v5Log({ type: "_", icon: "🧠", text: "Мозг: " + brainLabel(r.current) }); loadRouter();
      };
      box.appendChild(b);
    });
    const on = $(".rs-item.on", box);
    if (on) box.scrollLeft = Math.max(0, on.offsetLeft - box.offsetLeft - 40);
  }

  // сеть агентов: Ультрон + команда Agent Room
  const AG_ICO = { creator: "💡", researcher: "🔎", coder: "⌨", tester: "🧪", analyst: "📊" };
  const AG_TEXT = { idle: "Ожидает", working: "Работает", done: "Готово", error: "Ошибка", thinking: "Думает" };
  async function loadAgents() {
    if (S.page !== "home" || !S.visible || document.hidden) return;
    let st; try { st = await getJSON("/room/state"); } catch { return; }
    const box = $("#agents"); if (!box) return;
    const job = st.job, running = job && job.status === "running";
    const list = [{ key: "ultron", name: "Ultron", color: "#2fc8ff", job: STATE_TEXT[S.state] || "Онлайн", state: S.state === "idle" || S.state === "sleeping" ? "idle" : "working" }];
    const pick = ["coder", "researcher", "creator", "tester", "analyst"].map((k) => st.roles.find((r) => r.key === k)).filter(Boolean);
    const active = pick.filter((r) => (st.agents[r.key] || {}).state === "working");
    const roomy = !!$(".v5-right > .v5-agents:last-child");   // колонка свободна — показываем всю команду
    for (const r of [...active, ...pick.filter((r) => !active.includes(r))].slice(0, roomy ? 5 : 2)) list.push({ ...r, state: (st.agents[r.key] || {}).state || "idle", bubble: (st.agents[r.key] || {}).bubble });
    box.innerHTML = "";
    let n = 1;
    for (const a of list) {
      const busy = a.state === "working"; if (busy && a.key !== "ultron") n++;
      const el = document.createElement("div"); el.className = "agent" + (busy ? " busy" : ""); el.style.setProperty("--ac", a.color);
      el.title = a.bubble || a.job || "";
      const av = document.createElement("span"); av.className = "av"; av.textContent = a.key === "ultron" ? "◉" : AG_ICO[a.key] || "◆";
      const b = document.createElement("b"); b.textContent = a.name;
      const sm = document.createElement("small"); sm.textContent = a.key === "ultron" ? (STATE_TEXT[S.state] || "Онлайн") : (AG_TEXT[a.state] || a.state);
      const pb = document.createElement("span"); pb.className = "pb"; const pi = document.createElement("i");
      pi.style.width = (a.state === "done" ? 100 : busy ? 45 + Math.round(Math.random() * 40) : a.key === "ultron" ? 100 : 8) + "%";
      pb.appendChild(pi); el.append(av, b, sm, pb); box.appendChild(el);
    }
    $("#agCount").lastChild.textContent = running ? `Активные агенты: ${n}` : "Команда ждёт задачу";
  }

  // GitHub
  async function loadRepos(force) {
    let d; try { d = await getJSON("/github/summary" + (force ? "?force=1" : "")); } catch { return; }
    $("#ghRepos").textContent = d.login ? d.repos : "—";
    $("#ghPub").textContent = d.published ? `опубликовано: ${d.published}` : "";
    const lg = $("#ghLogin"); lg.textContent = d.login ? "@" + d.login : d.cli ? "GitHub: войдите в аккаунт" : "GitHub CLI не найден";
    lg.style.cursor = d.login ? "" : "pointer";
    lg.onclick = d.login ? null : async () => { try { await sendJSON("/github/login", "POST", {}); toast("Открыл вход в GitHub", 4000); } catch { toast("Не получилось открыть вход", 4000); } };
    const rc = $("#ghRecent"); rc.innerHTML = "";
    for (const r of (d.recent || []).slice(0, 4)) {
      const b = document.createElement("button"); b.type = "button"; b.textContent = r.name; b.title = r.url + (r.lang ? " · " + r.lang : "");
      b.onclick = () => sendJSON("/github/open", "POST", { url: r.url }).catch(() => toast("Не открылось"));
      rc.appendChild(b);
    }
    V5.weeks = d.weeks || []; drawRepos();
  }
  function drawRepos() {
    const z = sizeCanvas($("#ghChart")); if (!z || !V5.weeks) return;
    const { g, W, H } = z, rgb = accentRGB(), w = V5.weeks, mx = Math.max(1, ...w), bw = W / w.length;
    w.forEach((v, i) => {
      const h = Math.max(2, v / mx * (H - 14)), x = i * bw + bw * 0.2;
      const gr = g.createLinearGradient(0, H - h, 0, H); gr.addColorStop(0, `rgba(${rgb},.95)`); gr.addColorStop(1, `rgba(${rgb},.15)`);
      g.fillStyle = gr; g.shadowColor = `rgba(${rgb},.7)`; g.shadowBlur = v ? 6 : 0; g.fillRect(x, H - h, bw * 0.6, h);
    });
    g.shadowBlur = 0; g.fillStyle = "rgba(127,166,204,.8)"; g.font = "10px 'Exo 2', sans-serif"; g.textAlign = "right"; g.fillText("12 недель", W - 2, 10);
  }

  // лента «Последние действия» (хранится в браузере)
  const ACT_ICO = { user: "🗣", publish: "🚀", room: "🤖", sys: "ℹ", mode: "◆", brain: "🧠" };
  function v5Log(ev) {
    let icon = ACT_ICO[ev.type], text = "";
    if (ev.type === "user") text = ev.text;
    else if (ev.type === "publish" && (ev.state === "done" || ev.state === "error")) text = (ev.state === "done" ? "Опубликовано: " : "Ошибка публикации: ") + (ev.url || ev.text || "");
    else if (ev.type === "sys") text = ev.text;
    else if (ev.type === "mode" && ev.mode) text = "Режим: " + (MODE_NAMES[ev.mode] || ev.mode);
    else if (ev.type === "_") { icon = ev.icon; text = ev.text; }
    if (!text) return;
    const L = LS.get("acts", []); L.unshift({ i: icon || "•", t: String(text).slice(0, 160), ts: Date.now() }); LS.set("acts", L.slice(0, 40));
    renderActs();
  }
  function renderActs() {
    const ul = $("#actList"); if (!ul) return;
    const L = LS.get("acts", []); ul.innerHTML = "";
    if (!L.length) { ul.innerHTML = '<li class="empty-note">Здесь появятся твои команды и события.</li>'; return; }
    for (const a of L.slice(0, 20)) {
      const li = document.createElement("li"), i = document.createElement("i"), sp = document.createElement("span"), tm = document.createElement("time");
      const d = new Date(a.ts); i.textContent = a.i; sp.textContent = a.t; sp.title = a.t;
      tm.textContent = (d.toDateString() === new Date().toDateString() ? "" : d.getDate() + "." + String(d.getMonth() + 1).padStart(2, "0") + " ") + String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
      li.append(i, sp, tm); ul.appendChild(li);
    }
  }
  function evTab(k) {
    $$(".ev-tabs button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.ev === k ? "true" : "false"));
    $$(".ev-pane").forEach((p) => (p.hidden = p.dataset.pane !== k));
    LS.set("evtab", k);
  }

  // голографический робот в углу
  function drawHoloBot(now) {
    requestAnimationFrame(drawHoloBot);
    if (!S.visible || document.hidden || S.page !== "home" || S.anim === "off" && V5.botDrawn) return;
    if (now - V5.botLast < 1000 / (S.anim === "low" ? 10 : 24)) return;
    V5.botT += (now - V5.botLast || 40) / 1000; V5.botLast = now; V5.botDrawn = true;
    const z = sizeCanvas($("#holoBotCv")); if (!z) return;
    const { g, W, H } = z, t = V5.botT, rgb = accentRGB(), cx = W / 2, s = Math.min(W / 120, H / 150);
    const fy = Math.sin(t * 2) * 4 * s, by = H * 0.86;
    // пьедестал и луч
    const beam = g.createLinearGradient(0, by, 0, by - 110 * s); beam.addColorStop(0, `rgba(${rgb},.32)`); beam.addColorStop(1, `rgba(${rgb},0)`);
    g.fillStyle = beam; g.beginPath(); g.moveTo(cx - 26 * s, by); g.lineTo(cx - 46 * s, by - 110 * s); g.lineTo(cx + 46 * s, by - 110 * s); g.lineTo(cx + 26 * s, by); g.fill();
    g.strokeStyle = `rgba(${rgb},.9)`; g.lineWidth = 2; g.shadowColor = `rgba(${rgb},1)`; g.shadowBlur = 12;
    g.beginPath(); g.ellipse(cx, by, 34 * s, 7 * s, 0, 0, 7); g.stroke();
    g.lineWidth = 1; g.beginPath(); g.ellipse(cx, by + 4 * s, 44 * s, 9 * s, 0, 0, 7); g.stroke();
    g.save(); g.translate(cx, by - 70 * s + fy);
    // тело
    g.fillStyle = `rgba(${rgb},.16)`; g.strokeStyle = `rgba(${rgb},.95)`; g.lineWidth = 1.6;
    g.beginPath(); g.roundRect(-20 * s, 4 * s, 40 * s, 34 * s, 10 * s); g.fill(); g.stroke();
    g.beginPath(); g.arc(0, 20 * s, 5 * s, 0, 7); g.stroke();
    // голова
    g.beginPath(); g.roundRect(-24 * s, -32 * s, 48 * s, 32 * s, 12 * s); g.fill(); g.stroke();
    g.fillStyle = "rgba(2,14,34,.9)"; g.beginPath(); g.roundRect(-18 * s, -26 * s, 36 * s, 20 * s, 8 * s); g.fill();
    const blink = (t % 4) > 3.85 ? 0.2 : 1;
    g.fillStyle = `rgba(${rgb},1)`; g.beginPath(); g.ellipse(-8 * s, -16 * s, 4 * s, 4.5 * s * blink, 0, 0, 7); g.ellipse(8 * s, -16 * s, 4 * s, 4.5 * s * blink, 0, 0, 7); g.fill();
    // антенна
    g.beginPath(); g.moveTo(0, -32 * s); g.lineTo(0, -42 * s); g.stroke();
    g.fillStyle = `rgba(255,93,115,${0.5 + Math.sin(t * 5) * 0.5})`; g.beginPath(); g.arc(0, -44 * s, 3 * s, 0, 7); g.fill();
    // руки: правая машет
    g.strokeStyle = `rgba(${rgb},.95)`; g.lineWidth = 3 * s; g.lineCap = "round";
    g.beginPath(); g.moveTo(-20 * s, 12 * s); g.lineTo(-30 * s, 30 * s); g.stroke();
    const wa = -1.1 + Math.sin(t * 4) * 0.45;
    g.beginPath(); g.moveTo(20 * s, 12 * s); g.lineTo(20 * s + Math.cos(wa) * 18 * s, 12 * s + Math.sin(wa) * 18 * s); g.stroke();
    g.restore(); g.shadowBlur = 0;
    // строки развёртки
    g.globalCompositeOperation = "destination-out"; g.fillStyle = "rgba(0,0,0,.25)";
    for (let y = (t * 30) % 4; y < H; y += 4) g.fillRect(0, y, W, 1.2);
    g.globalCompositeOperation = "source-over";
  }

  function flashPanel(sel) {
    const p = $(sel); if (!p) return;
    p.hidden = false; p.scrollIntoView({ block: "nearest" });
    p.classList.remove("v5-flash"); void p.offsetWidth; p.classList.add("v5-flash");
  }
  function v5Bind() {
    $$("[data-side]").forEach((b) => (b.onclick = () => {
      const k = b.dataset.side;
      if (k === "models") { openBrains(); return; }
      if (k === "settings") { showPage("settings"); return; }
      if (k === "perf-go") { showPage("perf"); return; }
      if (k === "room-go") { showPage("room"); return; }
      if (k === "portfolio-go") { showPage("portfolio"); return; }
      showPage("home");
      flashPanel({ system: ".v5-mon", weather: ".v5-clockwx", actions: ".v5-actions" }[k]);
    }));
    $$(".ev-tabs button").forEach((b) => (b.onclick = () => evTab(b.dataset.ev)));
    evTab(LS.get("evtab", "act"));
    $("#btnSend").onclick = () => $("#askForm").requestSubmit ? $("#askForm").requestSubmit() : $("#askForm").onsubmit(new Event("submit"));
    $("#rsPrev").onclick = () => ($("#rsList").scrollLeft -= $("#rsList").clientWidth * 0.8);
    $("#rsNext").onclick = () => ($("#rsList").scrollLeft += $("#rsList").clientWidth * 0.8);
    const bot = $("#holoBot");
    const go = async () => { try { await sendJSON("/mascot/go", "POST", {}); } catch { toast("Робот есть только в приложении для ПК", 4000); } };
    bot.onclick = go; bot.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go(); } };
    addEventListener("resize", () => { clearTimeout(v5Bind.t); v5Bind.t = setTimeout(() => { drawRepos(); lines($("#monChart"), ["cpu"], true); lines($("#perfChart"), ["cpu", "gpu", "ram"], false); }, 150); });
  }
  function v5Start() {
    if (!document.body.classList.contains("v5")) return;
    v5Bind(); bindVision(); renderActs(); loadRouter(); loadAgents(); loadRepos(); loadVision();
    requestAnimationFrame(drawHoloBot);
    setInterval(loadAgents, 5000);
    setInterval(() => { if (S.visible && !document.hidden) loadVision(); }, 4000);
    setInterval(() => { if (S.visible && !document.hidden) loadRepos(); }, 600000);
  }

  // ---------------------------------------------------------------- старт
  async function eventLoop() {
    const timeout = () => new Promise((r) => setTimeout(() => r([]), 4000));
    for (;;) {
      try { for (const ev of (await Promise.race([S.api.poll(), timeout()])) || []) { try { onEvent(ev); } catch (e) { console.error(e); } } }
      catch { await new Promise((r) => setTimeout(r, 500)); }
    }
  }
  async function greet() { try { const g = await getJSON("/greeting"); if (!S.bot) { $("#dlgText").textContent = g.text; } } catch {} }

  async function start(desktop) {
    applyTheme(); applyLayout(); bind(); bindDrag(); tick(); drawStars();
    for (const id of ["stageMouse", "stageMin", "stageOff", "holoPrev", "holoNext"]) $("#" + id).onclick = () => stagePress($("#" + id));
    $("#camView").onclick = () => { if (S.camOn) { ST.min = false; updateStage(); } };
    document.body.classList.toggle("no-anim", S.anim === "off");
    if (desktop) {
      S.desktop = true; S.api = window.pywebview.api; document.body.classList.add("desktop");
      const info = await S.api.info(); S.token = info.token; S.server = info.server;
      eventLoop();
    } else {
      const q = new URLSearchParams(location.search), h = new URLSearchParams(location.hash.slice(1));
      S.token = q.get("token") || h.get("token") || (() => { try { return localStorage.getItem("altron.token") || ""; } catch { return ""; } })();
      S.server = location.origin;
    }
    requestAnimationFrame(drawCore);
    const p0 = new URLSearchParams(location.search).get("page");
    if (PAGES.includes(p0)) showPage(p0);
    bootSequence();
    await refresh(); greet(); loadBrainChip(); loadNews(); loadQuota(); bindPortfolio(); v5Start();
    setInterval(() => { if (S.visible && !document.hidden) loadQuota(); }, 120000);
    $("#newsRefresh").onclick = () => { toast("Обновляю ленту…", 1500); loadNews(true); };
    if (new URLSearchParams(location.search).get("brain")) openBrains();   // для проверки окна выбора мозга
    if (new URLSearchParams(location.search).get("gesture")) openGestureMenu();   // для проверки панели жестов без камеры
    if (new URLSearchParams(location.search).get("stage")) {   // для проверки сцены без камеры
      ST.on = true; updateStage();
      window.__holoInject = (apps, wins, page) => { ST.apps = apps; ST.wins = wins; ST.page = page || 0; renderHolo(); };
    }
  }
  let started = false;
  window.addEventListener("pywebviewready", () => { if (!started) { started = true; start(true); } });
  setTimeout(() => { if (!started) { started = true; start(!!window.pywebview && !!window.pywebview.api); } }, new URLSearchParams(location.search).get("desktop") ? 1500 : 50);
})();
