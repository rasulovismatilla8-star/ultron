/* ULTRON — интерфейс ассистента Альтрон. Один код для двух режимов:
   1) окно на ПК (pywebview): голос и микрофон работают в Python, сюда приходят события;
   2) телефон / браузер (PWA): микрофон через браузер, распознавание и голос — на ПК. */
(function () {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const chat = $("#chat");
  const LS = {
    get(k, d) { try { const v = localStorage.getItem("altron." + k); return v === null ? d : v; } catch { return d; } },
    set(k, v) { try { localStorage.setItem("altron." + k, v); } catch {} },
    del(k) { try { localStorage.removeItem("altron." + k); } catch {} },
  };

  const S = {
    desktop: false, api: null,
    server: "", token: "",
    online: false, busy: false,
    confirm: null,          // {id, question}
    bot: null,              // текущий пузырь ответа
    settings: {},
    persona: "ultron",      // кто сейчас говорит
    mood: null,             // текущая эмоция
  };
  const PERSONAS = { ultron: { name: "Альтрон", latin: "ULTRON" } };
  const MOOD_TEXT = { joy: "радость", amused: "веселье", surprised: "удивление", curious: "интерес", proud: "гордость",
    calm: "спокойствие", sad: "грусть", concern: "сочувствие", angry: "раздражение", cold: "холодность" };

  // ---------------------------------------------------------- адрес и токен
  function servedByCore() {
    return location.protocol.startsWith("http") && location.pathname.startsWith("/app") && !/vercel\.app$/.test(location.hostname);
  }
  function readPairing() {
    const h = new URLSearchParams(location.hash.slice(1));
    if (h.get("token")) {
      LS.set("token", h.get("token"));
      LS.set("server", (h.get("server") || (servedByCore() ? location.origin : "")).replace(/\/+$/, ""));
      history.replaceState(null, "", location.pathname + location.search);
      toast("ПК подключён");
    }
    S.token = LS.get("token", "");
    S.server = LS.get("server", "") || (servedByCore() ? location.origin : "");
  }
  const url = (p) => S.server + p;
  const headers = (extra) => ({ "Authorization": "Bearer " + S.token, ...extra });

  async function api(path, opts = {}) {
    const r = await fetch(url(path), { ...opts, headers: headers(opts.headers || {}) });
    if (r.status === 401) { setOnline(false, "неверный токен"); throw new Error("Неверный токен"); }
    if (!r.ok) {
      let msg = r.status + "";
      try { msg = (await r.json()).detail || (await r.json()).error || msg; } catch {}
      throw new Error(msg);
    }
    return r;
  }
  const getJSON = async (p) => (await api(p)).json();
  const postJSON = async (p, body) => (await api(p, { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } })).json();

  // ---------------------------------------------------------- вывод
  let toastT;
  function toast(text, ms = 2600) {
    const t = $("#toast"); t.textContent = text; t.hidden = false;
    clearTimeout(toastT); toastT = setTimeout(() => (t.hidden = true), ms);
  }
  function clearEmpty() { chat.querySelector(".empty")?.remove(); }
  // блоки кода ```…``` → отдельная вставка с кнопкой «копировать»
  function copyText(text, btn) {
    const done = () => { btn.textContent = "скопировано"; setTimeout(() => (btn.textContent = "копировать"), 1500); };
    const fallback = () => {
      const ta = document.createElement("textarea"); ta.value = text; document.body.appendChild(ta); ta.select();
      try { document.execCommand("copy"); done(); } catch {} ta.remove();
    };
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, fallback);
    else fallback();
  }
  function renderRich(el) {
    const text = el.textContent;
    if (!text.includes("```")) return;
    el.textContent = "";
    el.classList.add("has-code");
    const re = /```([\w+#.-]*)[ \t]*\n?([\s\S]*?)(?:```|$)/g;
    let last = 0, m;
    while ((m = re.exec(text)) && m[0].length) {
      if (m.index > last) el.appendChild(document.createTextNode(text.slice(last, m.index)));
      const pre = document.createElement("pre"); pre.className = "code";
      if (m[1]) pre.dataset.lang = m[1];
      const code = document.createElement("code"); code.textContent = m[2].replace(/\n+$/, "").split("\n").map((l) => l.replace(/\s+$/, "")).join("\n");
      const b = document.createElement("button"); b.type = "button"; b.className = "copy"; b.textContent = "копировать";
      b.onclick = () => copyText(code.textContent, b);
      pre.append(b, code); el.appendChild(pre);
      last = re.lastIndex;
    }
    if (last < text.length) el.appendChild(document.createTextNode(text.slice(last)));
  }

  function addMsg(role, text, meta, mood, who) {
    clearEmpty();
    const d = document.createElement("div");
    d.className = "msg " + role;
    d.textContent = text;
    if (role === "bot") renderRich(d);
    if (role === "bot") { d.dataset.who = (PERSONAS[who || S.persona] || PERSONAS.ultron).name; if (mood) d.dataset.mood = mood; }
    if (meta) { const m = document.createElement("span"); m.className = "meta"; m.textContent = meta; d.appendChild(m); }
    chat.appendChild(d);
    chat.scrollTop = chat.scrollHeight;
    return d;
  }
  // ---------------------------------------------------------- найденные файлы
  const FILE_ICON = { folder: "📁", pdf: "📕", word: "📘", excel: "📗", ppt: "📙", text: "📄", image: "🖼️",
    video: "🎬", audio: "🎵", archive: "🗜️", code: "💻", app: "⚙️", file: "📄" };

  async function openFile(item, reveal) {
    try {
      const res = await postJSON("/files/open", { path: item.path, reveal: !!reveal });
      if (!res.ok) toast("Не получилось открыть — файл переместили или удалили");
      else if (!S.desktop) toast(reveal ? "Показал в папке на ПК" : "Открыл на ПК");
    } catch (e) { toast("Нет связи с ПК: " + e.message); }
  }

  function renderFiles(items, after) {
    if (!items || !items.length) return;
    clearEmpty();
    const box = document.createElement("div");
    box.className = "files";
    box.setAttribute("role", "list");
    for (const it of items) {
      const row = document.createElement("div");
      row.className = "file"; row.setAttribute("role", "listitem"); row.tabIndex = 0;
      row.title = it.path;
      const n = document.createElement("span"); n.className = "file-n"; n.textContent = it.n;
      const ic = document.createElement("span"); ic.className = "file-ic"; ic.textContent = FILE_ICON[it.kind] || "📄";
      const body = document.createElement("div"); body.className = "file-body";
      const name = document.createElement("div"); name.className = "file-name"; name.textContent = it.name;
      const sub = document.createElement("div"); sub.className = "file-sub";
      sub.textContent = [it.where, it.size, it.date].filter(Boolean).join(" · ");
      body.append(name, sub);
      if (it.snippet) { const sn = document.createElement("div"); sn.className = "file-snip"; sn.textContent = it.snippet; body.appendChild(sn); }
      const acts = document.createElement("div"); acts.className = "file-acts";
      const bOpen = document.createElement("button"); bOpen.type = "button"; bOpen.textContent = "Открыть";
      bOpen.onclick = (e) => { e.stopPropagation(); openFile(it, false); };
      const bDir = document.createElement("button"); bDir.type = "button"; bDir.textContent = "В папке";
      bDir.onclick = (e) => { e.stopPropagation(); openFile(it, true); };
      acts.append(bOpen, bDir);
      row.append(n, ic, body, acts);
      row.onclick = () => openFile(it, false);
      row.onkeydown = (e) => { if (e.key === "Enter") openFile(it, false); };
      box.appendChild(row);
    }
    if (after && after.parentNode === chat) after.after(box); else chat.appendChild(box);
    chat.scrollTop = chat.scrollHeight;
  }

  function showEmpty() {
    if (chat.children.length) return;
    const n = (PERSONAS[S.persona] || PERSONAS.ultron).name;
    chat.innerHTML = `<div class="empty"><b>${n} на связи.</b><br>Скажи «${n}, открой браузер» или задай вопрос.
      ${S.desktop ? "" : "<br>Кнопки ниже управляют компьютером."}</div>`;
  }
  const STATE_TEXT = { idle: "ожидание", listening: "слушаю", thinking: "думаю", speaking: "говорю", sleeping: "не слушаю" };
  // ---------------------------------------------------------- персонаж и эмоции
  function setPersona(p) {
    const key = typeof p === "string" ? p : p && p.key;
    if (!key || !PERSONAS[key]) return;
    const changed = S.persona !== key;
    S.persona = key;
    document.body.dataset.persona = key;
    $("#logo").textContent = PERSONAS[key].latin;
    document.title = PERSONAS[key].latin;
    Orb.persona(key);
    showAvatar(key);
    renderPersonaPick();
    if (changed && !chat.querySelector(".msg")) { chat.innerHTML = ""; showEmpty(); }
  }
  function showAvatar(key) {
    const own = S.server && S.token ? url("/avatar/" + key + "?token=" + encodeURIComponent(S.token)) : null;
    if (window.Avatars) Avatars.show($("#avatar"), key, own);
  }
  let moodT;
  function setMood(m) {
    S.mood = m || null;
    document.body.dataset.mood = m || "";
    Orb.mood(m || "neutral");
    if (S.bot && m) S.bot.dataset.mood = m;
    clearTimeout(moodT);
    updateStateLabel();
  }
  function updateStateLabel() {
    const s = S.state || "idle";
    let t = STATE_TEXT[s] || s;
    if (S.mood && MOOD_TEXT[S.mood] && (s === "speaking" || s === "thinking" || s === "idle")) t += " · " + MOOD_TEXT[S.mood];
    $("#stateLabel").textContent = t;
  }
  function renderPersonaPick() {
    const box = $("#personaPick"); if (!box) return;
    if (!box.children.length) {
      for (const [k, p] of Object.entries(PERSONAS)) {
        const b = document.createElement("button");
        b.type = "button"; b.dataset.key = k; b.textContent = p.latin; b.setAttribute("role", "radio");
        b.title = p.name;
        b.onclick = () => choosePersona(k);
        box.appendChild(b);
      }
    }
    for (const b of box.children) b.setAttribute("aria-checked", String(b.dataset.key === S.persona));
  }
  async function choosePersona(k) {
    if (k === S.persona) return;
    setPersona(k);
    try { await postJSON("/settings", { PERSONA: k }); toast("Теперь говорит " + PERSONAS[k].name); }
    catch (e) { toast(e.message); }
  }

  function setState(s) {
    Orb.set(s);
    S.state = s;
    updateStateLabel();
    if (s === "idle" && S.mood) { clearTimeout(moodT); moodT = setTimeout(() => { S.mood = null; document.body.dataset.mood = ""; Orb.mood("neutral"); updateStateLabel(); }, 9000); }
    $("#mic").classList.toggle("rec", s === "listening");
    const talking = s === "speaking" || s === "thinking";
    S.talking = talking;
    $("#mic").classList.toggle("stop", talking);
    $("#mic").title = talking ? "Замолчать" : "Говорить";
    $("#mic").setAttribute("aria-label", $("#mic").title);
  }
  function setMicPaused(p) {
    S.micPaused = p;
    const b = $("#btnMicToggle"); if (!b) return;
    b.classList.toggle("off", !!p);
    const k = S.micKey || "кнопка ниже";
    b.title = (p ? "Включить прослушивание" : "Выключить прослушивание") + " (" + k + ")";
    b.setAttribute("aria-label", b.title);
    $("#hint").textContent = p ? "Не слушаю. " + k + " — включить" : "Скажи «" + PERSONAS[S.persona].name + "…» или нажми на микрофон";
  }
  function stopTalking() {
    // кнопка «стоп»: ассистент сразу замолкает
    if (S.desktop) S.api.stop();
    else {
      try { audioEl.pause(); audioEl.currentTime = 0; } catch {}
      S.stopRequested = true;
      if (S.server && S.token) postJSON("/command", { quick: "stop" }).catch(() => {});
    }
    Orb.level(0); setState("idle");
  }
  function setOnline(on, detail) {
    S.online = on;
    const p = $("#pcStatus");
    p.classList.toggle("online", on); p.classList.toggle("offline", !on);
    $("#pcStatusText").textContent = on ? "ПК онлайн" + (detail ? " · " + detail : "") : "ПК офлайн" + (detail ? " · " + detail : "");
  }

  // ---------------------------------------------------------- статус
  let statusTimer;
  async function pollStatus() {
    clearTimeout(statusTimer);
    if (!S.server || !S.token) { setOnline(false, "не настроен"); }
    else {
      try {
        const ctl = new AbortController(); const to = setTimeout(() => ctl.abort(), 6000);
        const r = await fetch(url("/status"), { headers: headers(), signal: ctl.signal });
        clearTimeout(to);
        if (r.status === 401) setOnline(false, "неверный токен");
        else {
          const st = await r.json();
          const brain = st.brain.model ? st.brain.model : (st.brain.ollama ? "нет модели" : "мозг спит");
          setOnline(true, brain + (st.brain.claude ? " + Claude" : ""));
          if (st.voice && st.voice.paused !== undefined) S.micPaused = st.voice.paused;
          if (st.persona) setPersona(st.persona);
          S.status = st;
          if (!S.desktop && S.wasOffline) { S.wasOffline = false; connectEvents(); }
        }
      } catch { setOnline(false); S.wasOffline = true; }
    }
    statusTimer = setTimeout(pollStatus, S.online ? 10000 : 5000);
  }

  // ---------------------------------------------------------- события ПК (напоминания)
  let es;
  function connectEvents() {
    if (S.desktop || !S.server || !S.token || !window.EventSource) return;
    try { es && es.close(); } catch {}
    es = new EventSource(url("/events?token=" + encodeURIComponent(S.token)));
    es.onmessage = (e) => {
      try {
        const evt = JSON.parse(e.data);
        if (evt.type === "reminder") {
          const t = (evt.timer ? "Таймер: " : "Напоминание: ") + evt.text;
          addMsg("bot", t); toast(t, 6000);
          if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
          if (speakEnabled()) speak(t);
        } else if (evt.type === "notice") {
          addMsg("sys", evt.text); toast(evt.text, 6000);
        }
      } catch {}
    };
  }

  // ---------------------------------------------------------- чат (телефон)
  async function sendWeb(text, confirmId) {
    if (!S.server || !S.token) { openSettings(); toast("Сначала укажи адрес ПК и токен"); return; }
    S.busy = true; setState("thinking");
    S.bot = addMsg("bot", ""); S.bot.classList.add("typing");
    let full = "", meta = "", firstMood = null, steps = "";
    try {
      const r = await api("/chat", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, confirm_id: confirmId || null, source: "mobile" }) });
      const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let i;
        while ((i = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1);
          if (!line) continue;
          const ev = JSON.parse(line);
          if (ev.type === "meta") meta = metaText(ev);
          else if (ev.type === "persona") { setPersona(ev); S.bot.dataset.who = PERSONAS[ev.key]?.name || ""; }
          else if (ev.type === "emotion") { firstMood = firstMood || ev.emotion; setMood(ev.emotion); }
          else if (ev.type === "status") { if (!full) S.bot.textContent = ev.text; }
          else if (ev.type === "step") { steps += ev.text; S.bot.firstChild ? (S.bot.firstChild.nodeValue = steps + full) : (S.bot.textContent = steps + full); chat.scrollTop = chat.scrollHeight; }
          else if (ev.type === "delta") { full += ev.text; S.bot.firstChild ? (S.bot.firstChild.nodeValue = steps + full) : (S.bot.textContent = steps + full); chat.scrollTop = chat.scrollHeight; }
          else if (ev.type === "confirm") showConfirm(ev);
          else if (ev.type === "files") renderFiles(ev.items, S.bot);
          else if (ev.type === "done" && ev.fixed && ev.text) { full = ev.text; S.bot.textContent = full; }
        }
      }
    } catch (e) {
      full = full || "Нет связи с ПК: " + e.message;
      S.bot.textContent = full;
    }
    S.bot.classList.remove("typing");
    renderRich(S.bot);
    if (meta) { const m = document.createElement("span"); m.className = "meta"; m.textContent = meta; S.bot.appendChild(m); }
    S.busy = false;
    if (full && speakEnabled() && !S.stopRequested) await speak(full, firstMood); else setState("idle");
    S.stopRequested = false;
  }

  function send(text, confirmId) {
    text = (text || "").trim();
    if (!text) return;
    addMsg("user", text);
    if (S.desktop) S.api.ask(text, confirmId || null);
    else sendWeb(text, confirmId);
  }

  function metaText(ev) {
    if (ev.brain === "claude") return "Claude";
    if (ev.brain === "web") return "интернет" + (ev.sources && ev.sources.length ? ": " + ev.sources.slice(0, 3).map((x) => x.site).join(", ") : "");
    if (ev.brain === "agent") return "агент: папка ULTRON";
    if (ev.brain === "vision") return "зрение: " + (ev.model || "");
    if (ev.brain === "docs") return "документация: " + (ev.sources || []).slice(0, 2).map((x) => x.site).join(", ");
    if (ev.brain === "wiki") return "Википедия: " + (ev.sources || []).slice(0, 2).map((x) => x.title).join(", ");
    if (ev.brain === "local") return ev.model || "";
    return "";
  }

  // ---------------------------------------------------------- голос (телефон)
  const audioEl = new Audio();
  let audioCtx, analyser, srcNode;
  function speakEnabled() { return S.desktop ? false : LS.get("speak", "1") === "1"; }
  function unlockAudio() {
    if (S.audioUnlocked) return; S.audioUnlocked = true;
    try { audioEl.src = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA="; audioEl.play().catch(() => {}); } catch {}
    try { audioCtx = new (window.AudioContext || window.webkitAudioContext)(); } catch {}
  }
  async function speak(text, mood) {
    try {
      setState("speaking");
      const r = await api("/tts?text=" + encodeURIComponent(text.slice(0, 1200)) +
        "&emotion=" + encodeURIComponent(mood || "") + "&persona=" + encodeURIComponent(S.persona || ""));
      const blob = await r.blob();
      audioEl.src = URL.createObjectURL(blob);
      if (audioCtx && !srcNode) {
        try { srcNode = audioCtx.createMediaElementSource(audioEl); analyser = audioCtx.createAnalyser(); analyser.fftSize = 512;
          srcNode.connect(analyser); analyser.connect(audioCtx.destination); } catch {}
      }
      audioCtx && audioCtx.state === "suspended" && audioCtx.resume();
      await audioEl.play();
      const data = new Uint8Array(256);
      await new Promise((res) => {
        const tick = () => {
          if (audioEl.ended || audioEl.paused) { Orb.level(0); return res(); }
          if (analyser) { analyser.getByteTimeDomainData(data); let s = 0; for (const v of data) s += (v - 128) ** 2; Orb.level(Math.sqrt(s / data.length) / 40); }
          requestAnimationFrame(tick);
        };
        tick();
      });
    } catch (e) { /* без голоса — не страшно */ }
    setState("idle");
  }

  let rec = null;
  async function startRecording(forConfirm) {
    if (S.desktop) { S.api.listen(); return; }
    if (rec) { rec.stop(); return; }
    if (!navigator.mediaDevices || !window.MediaRecorder) {
      toast("Микрофон в браузере работает только по HTTPS (через туннель). Дома — пиши текстом.", 5000); return;
    }
    if (!S.server || !S.token) { openSettings(); return; }
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); }
    catch { toast("Нет доступа к микрофону"); return; }
    unlockAudio();
    const chunks = [];
    const mime = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg"].find((m) => MediaRecorder.isTypeSupported?.(m)) || "";
    rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    rec.ondataavailable = (e) => e.data.size && chunks.push(e.data);
    setState("listening");
    // автостоп по тишине
    let ctx, an, raf, spoke = false, quietSince = performance.now(); const started = performance.now();
    try {
      ctx = new (window.AudioContext || window.webkitAudioContext)();
      an = ctx.createAnalyser(); an.fftSize = 1024; ctx.createMediaStreamSource(stream).connect(an);
      const buf = new Uint8Array(1024);
      const loop = () => {
        an.getByteTimeDomainData(buf); let s = 0; for (const v of buf) s += (v - 128) ** 2;
        const lvl = Math.sqrt(s / buf.length); Orb.level(lvl / 30);
        const now = performance.now();
        if (lvl > 6) { spoke = true; quietSince = now; }
        if ((spoke && now - quietSince > 1300) || now - started > 15000 || (!spoke && now - started > 6000)) { rec && rec.state === "recording" && rec.stop(); return; }
        raf = requestAnimationFrame(loop);
      };
      loop();
    } catch {}
    rec.onstop = async () => {
      cancelAnimationFrame(raf); try { ctx && ctx.close(); } catch {}
      stream.getTracks().forEach((t) => t.stop()); Orb.level(0);
      rec = null;
      const blob = new Blob(chunks, { type: mime || "audio/webm" });
      if (blob.size < 2000 || !spoke) { setState("idle"); toast("Ничего не услышал"); return; }
      setState("thinking");
      try {
        const fd = new FormData(); fd.append("file", blob, "voice." + (mime.includes("mp4") ? "m4a" : mime.includes("ogg") ? "ogg" : "webm"));
        const r = await api("/stt", { method: "POST", body: fd });
        const { text } = await r.json();
        if (!text) { setState("idle"); toast("Не разобрал. Повтори."); return; }
        if (forConfirm && S.confirm) { const c = S.confirm; hideConfirm(); addMsg("user", text); sendWeb(text, c.id); }
        else send(text);
      } catch (e) { setState("idle"); toast("Ошибка распознавания: " + e.message); }
    };
    rec.start(250);
  }

  // ---------------------------------------------------------- подтверждение
  function showConfirm(c) {
    S.confirm = c; $("#confirmText").textContent = c.question; $("#confirmSheet").hidden = false;
  }
  function hideConfirm() { S.confirm = null; $("#confirmSheet").hidden = true; }
  function answerConfirm(word) {
    const c = S.confirm; if (!c) return; hideConfirm();
    send(word, c.id);
  }

  // ---------------------------------------------------------- быстрые команды
  async function quick(name) {
    if (S.desktop && name === "mic_pause") { const p = await S.api.mic_pause(); toast(p ? "Микрофон на паузе" : "Микрофон слушает"); return; }
    try {
      const res = await postJSON("/command", { quick: name });
      if (res.confirm) { addMsg("bot", res.reply); showConfirm(res.confirm); }
      else toast(res.reply || "Готово");
    } catch (e) { toast("Не выполнено: " + e.message); }
  }

  // ---------------------------------------------------------- настройки
  function openSettings() { $("#settings").hidden = false; loadSettings(); }
  function closeSettings() { $("#settings").hidden = true; }
  let saveT;
  function saveSetting(key, val) {
    S.settings[key] = val;
    clearTimeout(saveT);
    saveT = setTimeout(() => postJSON("/settings", { [key]: val }).then(() => toast("Сохранено")).catch((e) => toast(e.message)), 350);
  }
  // модули и их разрешения (по умолчанию — как в altron-core/tools.py)
  const PERM_MODULES = [
    ["SYSTEM", "Состояние ПК и окна", "allow"], ["APPS", "Программы и окна", "allow"],
    ["FILES", "Файлы и папки", "allow"], ["WEB", "Браузер и интернет", "allow"],
    ["MEDIA", "Звук и музыка", "allow"], ["VSCODE", "VS Code и проекты", "allow"],
    ["REMINDERS", "Напоминания", "allow"], ["MESSAGES", "Сообщения", "ask"], ["POWER", "Питание ПК", "ask"],
  ];
  function renderPerms(s) {
    const box = $("#permList"); if (!box) return;
    box.innerHTML = "";
    for (const [key, name, def] of PERM_MODULES) {
      const lab = document.createElement("label"); lab.className = "perm";
      const span = document.createElement("span"); span.textContent = name;
      const sel = document.createElement("select");
      for (const [v, t] of [["allow", "можно"], ["ask", "спрашивать"], ["deny", "запрещено"]]) {
        const o = document.createElement("option"); o.value = v; o.textContent = t; sel.appendChild(o);
      }
      sel.value = s["PERM_" + key] || def;
      sel.onchange = () => saveSetting("PERM_" + key, sel.value);
      lab.append(span, sel); box.appendChild(lab);
    }
  }

  function fillSelect(sel, items, value) {
    sel.innerHTML = ""; for (const it of items) { const o = document.createElement("option"); o.value = it; o.textContent = it; sel.appendChild(o); }
    if (value && !items.includes(value)) { const o = document.createElement("option"); o.value = value; o.textContent = value + " (не скачана)"; sel.appendChild(o); }
    sel.value = value;
  }
  async function loadSettings() {
    $("#setServer").value = S.server; $("#setToken").value = S.token;
    $("#connBox").hidden = S.desktop;
    document.querySelectorAll(".needs-conn").forEach((f) => (f.hidden = !S.online));
    $("#connNote").textContent = servedByCore() ? "Адрес определён автоматически." :
      "Дома: http://IP-ПК:8765 (микрофон телефона только по HTTPS). Вне дома: адрес туннеля https://…";
    if (!S.online) return;
    try {
      const d = await getJSON("/settings"); const s = (S.settings = d.settings);
      $("#sSpeak").checked = S.desktop ? s.SPEAK_REPLIES === "1" : speakEnabled();
      fillSelect($("#sVoice"), d.voices, s.TTS_VOICE);
      $("#sEngine").value = s.TTS_ENGINE || "edge";
      $("#sStyle").value = s.VOICE_STYLE || "soft";
      $("#sThink").checked = (s.THINK_ANALYSIS ?? "1") === "1";
      $("#sBarge").checked = (s.BARGE_IN ?? "1") === "1";
      $("#sProactive").checked = (s.PROACTIVE ?? "1") === "1";
      renderPerms(s);
      $("#sRate").value = parseInt(s.TTS_RATE) || 0; $("#oRate").textContent = s.TTS_RATE;
      $("#sPitch").value = parseInt(s.TTS_PITCH) || 0; $("#oPitch").textContent = s.TTS_PITCH;
      $("#sWake").checked = s.WAKE_ENABLED === "1";
      $("#sSens").value = s.WAKE_SENSITIVITY; $("#oSens").textContent = s.WAKE_SENSITIVITY;
      $("#sHide").value = s.HIDE_AFTER_SECONDS; $("#oHide").textContent = s.HIDE_AFTER_SECONDS;
      fillSelect($("#sModel"), d.models, s.OLLAMA_MODEL);
      $("#sClaude").value = s.CLAUDE_MODE;
      $("#claudeNote").textContent = d.claude_key_set ? "Ключ Claude API найден." : "Ключ не задан — работает только локальная модель. Как добавить — раздел 8 инструкции.";
      $("#sTunnel").checked = s.REMOTE_TUNNEL === "cloudflare";
      if (S.desktop) {
        const m = await S.api.mics(); const sel = $("#sMic"); sel.innerHTML = "";
        const add = (v, t) => { const o = document.createElement("option"); o.value = v; o.textContent = t; sel.appendChild(o); };
        add("auto", "Авто (сам найдёт работающий)");
        for (const d of m.devices) add(d.name, d.name);
        sel.value = [...sel.options].some((o) => o.value === s.MIC_DEVICE) ? s.MIC_DEVICE : "auto";
        $("#micNote").textContent = m.error ? "⚠ " + m.error : (m.current ? "Сейчас слушаю: " + m.current : "");
      }
      $("#dataNote").textContent = "Папка данных на ПК: " + d.data_dir;
      if (s.PERSONA) setPersona(s.PERSONA);
      renderFacts(d.facts || []);
      showTunnel(S.status && S.status.tunnel);
      loadReminders();
    } catch (e) { toast(e.message); }
  }
  async function showTunnel(t) {
    const note = $("#tunnelNote");
    if (!t) return;
    if (t.status === "on" && t.url) {
      note.textContent = "Туннель работает: " + t.url;
      if (S.desktop) showQr(t.url + "/app/#token=" + encodeURIComponent(S.token));
    } else if (t.status === "starting") note.textContent = "Туннель запускается…";
    else if (t.status === "error") note.textContent = "Ошибка туннеля: " + t.error;
    else { note.textContent = "Создаёт адрес https://…trycloudflare.com. Он меняется при каждом запуске."; $("#qrWrap").hidden = true; }
  }
  async function showQr(link) {
    if (!S.desktop) return;
    const img = await S.api.qr(link);
    $("#qrImg").src = img; $("#qrLink").textContent = link; $("#qrWrap").hidden = false;
  }
  function renderFacts(facts) {
    const ul = $("#factList"); ul.innerHTML = "";
    if (!facts.length) { ul.innerHTML = "<li>Пока ничего. Расскажи о себе — запомню.</li>"; return; }
    for (const f of facts) {
      const li = document.createElement("li"); li.textContent = f;
      const b = document.createElement("button"); b.textContent = "забыть";
      b.onclick = async () => {
        try { const r = await (await api("/memory?q=" + encodeURIComponent(f), { method: "DELETE" })).json(); li.remove(); toast(r.removed?.length ? "Забыто" : "Не нашёл"); }
        catch (e) { toast(e.message); }
      };
      li.appendChild(b); ul.appendChild(li);
    }
  }
  async function loadReminders() {
    const ul = $("#remList"); ul.innerHTML = "";
    try {
      const d = await getJSON("/remind");
      if (!d.items.length) { ul.innerHTML = "<li>Нет активных напоминаний</li>"; return; }
      for (const it of d.items) {
        const li = document.createElement("li"); li.textContent = it.say;
        const b = document.createElement("button"); b.textContent = "удалить";
        b.onclick = async () => { await api("/remind/" + it.id, { method: "DELETE" }); loadReminders(); };
        li.appendChild(b); ul.appendChild(li);
      }
    } catch {}
  }
  function bindSettings() {
    $("#btnSettings").onclick = openSettings;
    $("#btnCloseSettings").onclick = closeSettings;
    $("#pcStatus").onclick = openSettings;
    $("#btnSaveConn").onclick = () => {
      S.server = $("#setServer").value.trim().replace(/\/+$/, ""); S.token = $("#setToken").value.trim();
      if (S.server && !/^https?:\/\//.test(S.server)) S.server = "http://" + S.server;
      LS.set("server", S.server); LS.set("token", S.token);
      toast("Проверяю…"); pollStatus().then(() => { if (S.online) { toast("Подключено"); connectEvents(); loadSettings(); loadHistory(); } else toast("ПК не отвечает"); });
    };
    $("#sSpeak").onchange = (e) => S.desktop ? saveSetting("SPEAK_REPLIES", e.target.checked ? "1" : "0") : LS.set("speak", e.target.checked ? "1" : "0");
    $("#sVoice").onchange = (e) => saveSetting("TTS_VOICE", e.target.value);
    $("#sEngine").onchange = (e) => saveSetting("TTS_ENGINE", e.target.value);
    $("#sStyle").onchange = (e) => saveSetting("VOICE_STYLE", e.target.value);
    $("#sThink").onchange = (e) => saveSetting("THINK_ANALYSIS", e.target.checked ? "1" : "0");
    $("#sBarge").onchange = (e) => saveSetting("BARGE_IN", e.target.checked ? "1" : "0");
    $("#sProactive").onchange = (e) => saveSetting("PROACTIVE", e.target.checked ? "1" : "0");
    $("#sRate").oninput = (e) => { const v = (e.target.value >= 0 ? "+" : "") + e.target.value + "%"; $("#oRate").textContent = v; saveSetting("TTS_RATE", v); };
    $("#sPitch").oninput = (e) => { const v = (e.target.value >= 0 ? "+" : "") + e.target.value + "Hz"; $("#oPitch").textContent = v; saveSetting("TTS_PITCH", v); };
    $("#sMic").onchange = (e) => { saveSetting("MIC_DEVICE", e.target.value); setTimeout(loadSettings, 2500); };
    $("#sWake").onchange = (e) => saveSetting("WAKE_ENABLED", e.target.checked ? "1" : "0");
    $("#sSens").oninput = (e) => { $("#oSens").textContent = e.target.value; saveSetting("WAKE_SENSITIVITY", e.target.value); };
    $("#sHide").oninput = (e) => { $("#oHide").textContent = e.target.value; saveSetting("HIDE_AFTER_SECONDS", e.target.value); };
    $("#sModel").onchange = (e) => saveSetting("OLLAMA_MODEL", e.target.value);
    $("#sClaude").onchange = (e) => saveSetting("CLAUDE_MODE", e.target.value);
    $("#sTunnel").onchange = async (e) => {
      $("#tunnelNote").textContent = e.target.checked ? "Запускаю туннель… (до 20 секунд)" : "Выключаю…";
      try { const t = await postJSON("/tunnel", { on: e.target.checked }); showTunnel(t); if (S.status) S.status.tunnel = t; }
      catch (err) { toast(err.message); }
    };
    $("#btnLanQr").onclick = async () => {
      const ips = await S.api.lan_ips();
      if (!ips.length) { toast("Не нашёл адрес в домашней сети"); return; }
      showQr(`http://${ips[0]}:${S.status?.port || 8765}/app/#token=${encodeURIComponent(S.token)}`);
    };
    $("#btnClearHistory").onclick = async () => { await api("/history", { method: "DELETE" }); chat.innerHTML = ""; showEmpty(); toast("Память очищена"); };
    $("#btnOpenData").onclick = () => S.api.open_data_dir();
    $("#btnForgetFacts").onclick = async () => {
      if (!confirm("Стереть всё, что ассистент знает о тебе?")) return;
      try { await api("/memory", { method: "DELETE" }); renderFacts([]); toast("Память о тебе стёрта"); } catch (e) { toast(e.message); }
    };
    $("#btnForget").onclick = () => { LS.del("server"); LS.del("token"); S.server = servedByCore() ? location.origin : ""; S.token = ""; pollStatus(); loadSettings(); toast("Забыто"); };
  }

  async function loadHistory() {
    if (!S.online) { showEmpty(); return; }
    try {
      const h = await getJSON("/history");
      chat.innerHTML = "";
      for (const m of h.messages.slice(-20)) addMsg(m.role === "user" ? "user" : "bot", m.content, null, m.emotion, m.persona);
    } catch {}
    showEmpty();
  }

  // ---------------------------------------------------------- мост с Python (десктоп)
  window.ALTRON = {
    onEvent(ev) {
      switch (ev.type) {
        case "state": setState(ev.state); break;
        case "mic": if (ev.key) S.micKey = ev.key; setMicPaused(ev.paused); break;
        case "level": Orb.level(ev.v); break;
        case "user": addMsg("user", ev.text); break;
        case "start": S.bot = addMsg("bot", ""); S.bot.classList.add("typing"); break;
        case "persona": setPersona(ev); if (S.bot && PERSONAS[ev.key]) S.bot.dataset.who = PERSONAS[ev.key].name; break;
        case "emotion": setMood(ev.emotion); break;
        case "status":
          if (!S.bot) { S.bot = addMsg("bot", ""); S.bot.classList.add("typing"); }
          if (!S.bot.textContent) { S.bot.textContent = ev.text; S.bot.dataset.status = "1"; }
          $("#stateLabel").textContent = "ищу в интернете"; break;
        case "delta":
          if (!S.bot) { S.bot = addMsg("bot", ""); S.bot.classList.add("typing"); }
          if (S.bot.dataset.status) { S.bot.textContent = ""; delete S.bot.dataset.status; }
          S.bot.textContent += ev.text; chat.scrollTop = chat.scrollHeight; break;
        case "done":
          if (S.bot) { S.bot.classList.remove("typing"); if (ev.text && !S.bot.textContent) S.bot.textContent = ev.text;
            if (ev.replace) S.bot.textContent = ev.replace;   // исправленный код
            renderRich(S.bot);
            if (ev.meta) { const m = document.createElement("span"); m.className = "meta"; m.textContent = ev.meta; S.bot.appendChild(m); } }
          S.bot = null; break;
        case "confirm": showConfirm(ev); break;
        case "files": renderFiles(ev.items, S.bot); break;
        case "confirm_done": hideConfirm(); break;
        case "toast": toast(ev.text, ev.ms || 3000); break;
        case "sys": addMsg("sys", ev.text); break;
        case "appear":
          document.body.classList.remove("appear"); void document.body.offsetWidth; document.body.classList.add("appear");
          Orb.pause(false); pollStatus(); break;
        case "hidden": Orb.pause(true); break;
        case "settings": openSettings(); break;
      }
    },
  };

  async function initDesktop() {
    S.desktop = true; S.api = window.pywebview.api;
    document.body.classList.add("desktop");
    const info = await S.api.info();
    S.token = info.token; S.server = info.server;
    $("#btnHide").onclick = () => S.api.hide();
    $("#btnMicToggle").onclick = async () => setMicPaused(await S.api.mic_pause());
    S.micKey = info.mic_key; setMicPaused(!!info.mic_paused);
    $("#hint").textContent = "Скажи «Альтрон» или нажми на микрофон";
    eventLoop();
    await pollStatus(); loadHistory();
    if (info.open_settings) openSettings();
  }

  // Страница сама забирает события у Python — так голосовой модуль никогда не ждёт окно
  async function eventLoop() {
    // Ответ Python иногда теряется — тогда не ждём вечно, а через 4 с спрашиваем снова (иначе окно «замирает»)
    const timeout = () => new Promise((r) => setTimeout(() => r([]), 4000));
    for (;;) {
      try {
        const evs = await Promise.race([S.api.poll(), timeout()]);
        for (const ev of evs || []) { try { window.ALTRON.onEvent(ev); } catch (e) { console.error(e); } }
      } catch (e) { await new Promise((r) => setTimeout(r, 500)); }
    }
  }

  // ---------------------------------------------------------- старт
  function init() {
    bindSettings();
    $("#composer").onsubmit = (e) => { e.preventDefault(); unlockAudio(); const v = $("#input").value; $("#input").value = ""; send(v); };
    $("#mic").onclick = () => { unlockAudio(); if (S.talking) { stopTalking(); return; } startRecording(false); };
    $("#quick").onclick = (e) => { const b = e.target.closest("button[data-quick]"); if (b) quick(b.dataset.quick); };
    $("#confirmYes").onclick = () => answerConfirm("да");
    $("#confirmNo").onclick = () => answerConfirm("нет");
    $("#confirmVoice").onclick = () => { if (S.desktop) S.api.listen_confirm(S.confirm.id); else startRecording(true); };
    addEventListener("keydown", (e) => {
      if (e.key !== "Escape") return;
      if (S.talking) { stopTalking(); return; }          // 1-е нажатие — замолчать
      if (!$("#settings").hidden) closeSettings(); else if (S.desktop) S.api.hide();  // 2-е — спрятать
    });
    setState("idle");
    renderPersonaPick();
    showAvatar(S.persona);

    if (window.pywebview && window.pywebview.api && window.pywebview.api.info) { initDesktop(); return; }
    let started = false;
    window.addEventListener("pywebviewready", () => { if (!started) { started = true; initDesktop(); } });
    // если через полсекунды pywebview не появился — это браузер/телефон
    setTimeout(() => {
      if (started || S.desktop) return; started = true;
      $("#hint").textContent = "Нажми на микрофон или напиши ниже";
      readPairing();
      pollStatus().then(() => { loadHistory(); connectEvents(); if (!S.server || !S.token) openSettings(); });
      if ("serviceWorker" in navigator && location.protocol !== "file:") navigator.serviceWorker.register("sw.js").catch(() => {});
    }, window.pywebview ? 1500 : 400);
  }
  init();
})();
