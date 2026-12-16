/* U.L.T.R.O.N. — маленькое окошко в углу (режим «в углу»). Те же события, что и у большой панели. */
(function () {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const S = { api: null, desktop: false, state: "idle", level: 0, bot: "", steps: "", confirm: null, visible: true };
  const STATE = { idle: "Онлайн", sleeping: "Не слушаю", listening: "Слушаю", thinking: "Думаю", speaking: "Говорю" };

  function toast(t, ms = 2500) { const el = $("#toast"); el.textContent = t; el.hidden = false; clearTimeout(toast.t); toast.t = setTimeout(() => (el.hidden = true), ms); }
  function setState(s) { S.state = s || "idle"; document.body.dataset.state = S.state; $("#state").textContent = STATE[S.state] || S.state; }
  function scroll() { const t = $("#talk"); t.scrollTop = t.scrollHeight; }
  function start(user) {
    if (user !== undefined) $("#user").textContent = user ? "Ты: " + user : "";
    S.bot = ""; S.steps = ""; $("#reply").textContent = ""; $("#reply").classList.add("typing"); $("#steps").textContent = ""; $("#files").innerHTML = "";
  }
  function files(items) {
    const box = $("#files"); box.innerHTML = "";
    for (const it of (items || []).slice(0, 6)) {
      const b = document.createElement("button"); b.type = "button"; b.title = it.path + "\n" + it.where;
      b.innerHTML = '<span class="n"></span><span class="nm"></span>'; b.querySelector(".n").textContent = it.n; b.querySelector(".nm").textContent = it.name;
      b.onclick = () => S.api && S.api.ask("открой " + ["первый", "второй", "третий", "четвёртый", "пятый", "шестой"][it.n - 1]);
      box.appendChild(b);
    }
    scroll();
  }

  // крошечное ядро в заголовке (≤20 кадров/с, стоит, когда окно спрятано)
  let t = 0, last = 0, energy = 0;
  function core(now) {
    requestAnimationFrame(core);
    if (!S.visible || document.hidden || now - last < 50) return;
    last = now; t += S.state === "thinking" ? 0.12 : S.state === "idle" ? 0.03 : 0.07;
    const target = S.state === "speaking" || S.state === "listening" ? 0.3 + S.level * 2 : S.state === "thinking" ? 0.3 : 0.08;
    energy += (Math.min(1, target) - energy) * 0.2; S.level *= 0.85;
    const c = $("#core"), g = c.getContext("2d"), cx = 44, cy = 44;
    g.clearRect(0, 0, 88, 88); g.lineCap = "round";
    g.shadowColor = "rgba(47,200,255,1)"; g.shadowBlur = 8 + energy * 10;
    const arc = (r, w, a, len, al, n, gap) => { g.strokeStyle = `rgba(47,200,255,${al})`; g.lineWidth = w; for (let k = 0; k < n; k++) { g.beginPath(); g.arc(cx, cy, r, a + k * (len + gap), a + k * (len + gap) + len); g.stroke(); } };
    arc(40, 2, t, 1.6, 0.6, 3, 0.5);
    arc(32, 4 + energy * 3, -t * 1.6, 0.9, 0.95, 4, 0.67);
    g.beginPath(); g.arc(cx, cy, 10 + energy * 6, 0, 7); g.fillStyle = `rgba(47,200,255,${0.35 + energy * 0.5})`; g.fill();
    g.shadowBlur = 0;
    // волна в поле ввода
    const w = $("#wave"), wg = w.getContext("2d"); wg.clearRect(0, 0, w.width, w.height);
    if ($("#text").value || document.activeElement === $("#text") || S.state === "idle" || S.state === "sleeping") return;
    const n = 40;
    for (let i = 0; i < n; i++) {
      const v = Math.max(0.05, energy * (0.5 + 0.5 * Math.sin(i * 0.7 + t * 9)));
      const h = v * 30; wg.fillStyle = `rgba(47,200,255,${0.3 + v * 0.6})`; wg.fillRect(20 + i * 9, (36 - h) / 2, 4, h);
    }
  }

  function onEvent(ev) {
    switch (ev.type) {
      case "state": setState(ev.state); break;
      case "level": S.level = Math.max(S.level, ev.v || 0); break;
      case "user": start(ev.text); break;
      case "start": start(); break;
      case "status": if (!S.bot) $("#reply").textContent = ev.text; break;
      case "delta": S.bot += ev.text; $("#reply").textContent = S.bot; scroll(); break;
      case "files": files(ev.items); break;
      case "done": $("#reply").classList.remove("typing"); if (ev.replace) $("#reply").textContent = ev.replace; else if (ev.text && !S.bot) $("#reply").textContent = ev.text; break;
      case "confirm": S.confirm = ev; $("#confirmText").textContent = ev.question; $("#confirm").hidden = false; break;
      case "confirm_done": S.confirm = null; $("#confirm").hidden = true; break;
      case "toast": toast(ev.text, ev.ms || 3000); break;
      case "sys": toast(ev.text, 5000); break;
      case "appear": S.visible = true; break;
      case "mouse": setMouse(!!ev.on); break;
      case "hand_action": $("#mouseLast").textContent = ev.label; break;
      case "gesture": if (S.mouse) $("#mouseLast").textContent = { click: "Клик", double: "Двойной клик", right: "Правая кнопка" }[ev.action]
        || (ev.hold > 0.05 ? `Держи — правая кнопка ${Math.round(ev.hold * 100)}%` : { point: "☝ курсор", pinch: "☝ курсор", palm: "✋ ладонь — держи 1 с, чтобы вернуться", fist: "✊ кулак — держи 1 с, чтобы выключить" }[ev.gesture] || $("#mouseLast").textContent); break;
      case "hidden": S.visible = false; break;
    }
  }
  async function setMouse(on) {
    S.mouse = on; $("#mouse").hidden = !on;
    while (S.mouse && S.api) {
      try { const b = await S.api.camera_frame(); if (b) $("#mouseImg").src = "data:image/jpeg;base64," + b; } catch {}
      await new Promise((r) => setTimeout(r, 200));
    }
  }
  function answer(w) { const c = S.confirm; if (!c) return; S.confirm = null; $("#confirm").hidden = true; S.api.ask(w, c.id); }

  async function loop() {
    const timeout = () => new Promise((r) => setTimeout(() => r([]), 4000));
    for (;;) {
      try { for (const ev of (await Promise.race([S.api.poll(), timeout()])) || []) { try { onEvent(ev); } catch (e) { console.error(e); } } }
      catch { await new Promise((r) => setTimeout(r, 500)); }
    }
  }

  async function init() {
    S.api = window.pywebview && window.pywebview.api; S.desktop = !!S.api;
    $("#btnFull").onclick = () => S.api && S.api.open_hud();
    $("#btnHide").onclick = () => S.api && S.api.hide();
    $("#btnMic").onclick = () => S.api && S.api.listen();
    $("#btnStop").onclick = () => S.api && S.api.stop();
    $("#mouseStop").onclick = () => S.api && S.api.mouse_mode(false);
    $("#cYes").onclick = () => answer("да"); $("#cNo").onclick = () => answer("нет");
    $("#form").onsubmit = (e) => { e.preventDefault(); const v = $("#text").value.trim(); if (!v || !S.api) return; $("#text").value = ""; S.api.ask(v, null); };
    // тронул окно — не прятать его автоматически
    for (const ev of ["pointerdown", "keydown", "wheel"]) addEventListener(ev, () => S.api && S.api.touch && S.api.touch(), { passive: true });
    addEventListener("keydown", (e) => { if (e.key === "Escape") { if (S.confirm) answer("нет"); else S.api && S.api.stop(); } });
    requestAnimationFrame(core);
    if (S.api) loop(); else $("#reply").textContent = "Это окошко работает внутри приложения U.L.T.R.O.N. на ПК.";
  }
  let started = false;
  addEventListener("pywebviewready", () => { if (!started) { started = true; init(); } });
  setTimeout(() => { if (!started) { started = true; init(); } }, 1500);
})();
