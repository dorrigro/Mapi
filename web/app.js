/* PWA do Infinite — cliente do PC, do celular ou do relógio.
   O cérebro fica neste computador. Nenhuma chave de terceiro: o token
   nasce no pareamento local. */

const $ = (id) => document.getElementById(id);

function detectDevice() {
  const forced = document.body.dataset.device;
  if (forced === "pc" || forced === "phone" || forced === "watch") return forced;
  const path = (location.pathname.replace(/\/+$/, "") || "/");
  if (path === "/watch") return "watch";
  if (path === "/pc") return "pc";
  const ua = navigator.userAgent.toLowerCase();
  if (ua.includes("watch") || ua.includes("wear")) return "watch";
  if (window.matchMedia("(max-width: 280px), (max-height: 320px)").matches) return "watch";
  if (window.matchMedia("(pointer: coarse)").matches && window.matchMedia("(max-width: 900px)").matches) {
    return "phone";
  }
  return "pc";
}

const DEVICE = detectDevice();
document.body.classList.add(DEVICE);
document.body.dataset.device = DEVICE;

const TOKEN_KEY = `mapi.token.${DEVICE}`;

const state = {
  token: localStorage.getItem(TOKEN_KEY),
  ws: null,
  recorder: null,
  chunks: [],
  camStream: null,
  speaking: localStorage.getItem("mapi.speak") !== "0",
  timer: null,
  retries: 0,
};

/* ------------------------------------------------------------------ util */

function addMsg(role, text) {
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.textContent = text;
  const log = $("log");
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
  return div;
}

function addChip(text) {
  const div = document.createElement("div");
  div.className = "chip";
  div.textContent = text;
  const log = $("log");
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
}

function setStatus(text, cls = "") {
  const el = $("status");
  el.textContent = text;
  el.className = `status ${cls}`;
}

function send(payload) {
  if (state.ws && state.ws.readyState === WebSocket.OPEN) {
    state.ws.send(JSON.stringify(payload));
  } else {
    addMsg("sys", "sem conexão com o Infinite");
  }
}

function toBase64(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
    reader.onerror = reject;
    reader.readAsDataURL(blob);
  });
}

/* -------------------------------------------------------------- conexão */

function connect() {
  if (!state.token) {
    showPairing();
    return;
  }
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws`);
  state.ws = ws;
  setStatus("conectando…");

  ws.onopen = () => ws.send(JSON.stringify({ type: "auth", token: state.token, device: DEVICE }));

  ws.onmessage = (event) => {
    try {
      handle(JSON.parse(event.data));
    } catch (err) {
      console.error("mensagem inválida", err);
    }
  };

  ws.onclose = (event) => {
    if (event.code === 4401) {
      localStorage.removeItem(TOKEN_KEY);
      state.token = null;
      showPairing("Sessão inválida. Pareie novamente.");
      return;
    }
    setStatus("offline");
    state.retries += 1;
    setTimeout(connect, Math.min(1000 * 2 ** state.retries, 8000));
  };

  ws.onerror = () => ws.close();
}

function handle(msg) {
  switch (msg.type) {
    case "ready":
      state.retries = 0;
      setStatus("online", "online");
      hidePairing();
      const label = { pc: "computador", phone: "celular", watch: "relógio" }[msg.device || DEVICE] || DEVICE;
      addMsg("sys", `${msg.name} neste ${label}`);
      enablePush();
      break;

    case "status": {
      const labels = { thinking: "pensando…", transcribing: "transcrevendo…", queued: "na fila" };
      setStatus(labels[msg.state] || msg.state, "thinking");
      break;
    }

    case "transcript":
      addMsg("user", msg.text);
      break;

    case "answer":
      addMsg("assistant", msg.text);
      setStatus("online", "online");
      speak(msg.text);
      break;

    case "error":
      addMsg("sys", `⚠️ ${msg.text}`);
      setStatus("online", "online");
      break;

    case "event":
      if (msg.kind === "tool") {
        const args = Object.entries(msg.args || {})
          .map(([key, value]) => `${key}=${String(value).slice(0, 48)}`)
          .join(", ");
        addChip(`${msg.name}(${args})`);
      } else if (msg.kind === "denied") {
        addMsg("sys", `⛔ ${msg.name}: ${msg.reason}`);
      }
      break;

    case "approval_request":
      showApproval(msg);
      break;

    case "need_frame":
      sendFrame(msg.id);
      break;
  }
}

/* ----------------------------------------------------------- pareamento */

function showPairing(message = "") {
  $("pairing").classList.remove("hidden");
  $("pair-error").textContent = message;
}

function hidePairing() {
  $("pairing").classList.add("hidden");
}

async function doPair() {
  const code = $("pair-code").value.trim();
  if (code.length < 4) {
    $("pair-error").textContent = "digite o código de 6 dígitos";
    return;
  }
  try {
    const response = await fetch("/api/pair", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, device: DEVICE }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "não foi possível parear");
    state.token = data.token;
    state.retries = 0;
    localStorage.setItem(TOKEN_KEY, data.token);
    hidePairing();
    connect();
  } catch (err) {
    $("pair-error").textContent = err.message;
  }
}

/* ------------------------------------------------------------ aprovação */

function showApproval(request) {
  const box = $("approval");
  box.textContent = "";

  const title = document.createElement("h3");
  title.textContent = `Autorizar: ${request.tool} (nível ${request.level})`;

  const pre = document.createElement("pre");
  pre.textContent = JSON.stringify(request.args, null, 2);

  const actions = document.createElement("div");
  actions.className = "actions";

  const decide = (value) => {
    send({ type: "approval", id: request.id, decision: value });
    box.classList.add("hidden");
    box.textContent = "";
  };

  const ok = document.createElement("button");
  ok.className = "ok";
  ok.textContent = "Autorizar";
  ok.onclick = () => decide(true);

  const no = document.createElement("button");
  no.className = "no";
  no.textContent = "Negar";
  no.onclick = () => decide(false);

  actions.append(ok, no);
  box.append(title, pre, actions);
  box.classList.remove("hidden");
  if (navigator.vibrate) navigator.vibrate(80);
}

/* ------------------------------------------------------------------ voz */

async function toggleMic() {
  if (state.recorder) {
    state.recorder.stop();
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const candidates = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"];
    const mime = candidates.find((type) => MediaRecorder.isTypeSupported(type)) || "";
    const recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
    state.chunks = [];

    recorder.ondataavailable = (event) => {
      if (event.data.size) state.chunks.push(event.data);
    };

    recorder.onstop = async () => {
      clearTimeout(state.timer);
      stream.getTracks().forEach((track) => track.stop());
      state.recorder = null;
      $("mic").classList.remove("recording");
      const blob = new Blob(state.chunks, { type: recorder.mimeType || "audio/webm" });
      if (!blob.size) return;
      setStatus("enviando…", "thinking");
      send({ type: "audio", audio: await toBase64(blob), mime: blob.type });
    };

    recorder.start();
    state.recorder = recorder;
    $("mic").classList.add("recording");
    setStatus("gravando…", "thinking");
    state.timer = setTimeout(() => {
      if (state.recorder) state.recorder.stop();
    }, 15000);
  } catch (err) {
    addMsg("sys", `microfone indisponível: ${err.message}`);
  }
}

function pickVoice() {
  const voices = speechSynthesis.getVoices();
  const pt = voices.filter((item) => (item.lang || "").toLowerCase().startsWith("pt"));
  const male = pt.find((item) => /male|daniel|helio|felipe|google português do brasil/i.test(item.name));
  return male || pt.find((item) => (item.lang || "").toLowerCase() === "pt-br") || pt[0] || null;
}

function speak(text) {
  if (!state.speaking || !window.speechSynthesis) return;
  speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(text);
  utterance.lang = "pt-BR";
  utterance.rate = 0.86;
  utterance.pitch = 0.68;
  utterance.volume = 0.92;
  const voice = pickVoice();
  if (voice) utterance.voice = voice;
  speechSynthesis.speak(utterance);
}

/* --------------------------------------------------------------- câmera */

async function ensureCamera() {
  if (!state.camStream) {
    state.camStream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "environment" },
      audio: false,
    });
    const video = $("video");
    video.srcObject = state.camStream;
    await video.play();
  }
  return state.camStream;
}

async function snapshot() {
  try {
    await ensureCamera();
  } catch (err) {
    addMsg("sys", `câmera indisponível: ${err.message}`);
    return null;
  }
  const video = $("video");
  const canvas = $("canvas");
  const width = video.videoWidth || 640;
  const height = video.videoHeight || 480;
  canvas.width = width;
  canvas.height = height;
  canvas.getContext("2d").drawImage(video, 0, 0, width, height);
  return canvas.toDataURL("image/jpeg", 0.82).split(",")[1];
}

async function sendFrame(requestId) {
  const image = await snapshot();
  if (image) send({ type: "frame", id: requestId, image });
}

/* ----------------------------------------------------------------- boot */

$("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = $("text");
  const text = input.value.trim();
  if (!text) return;
  addMsg("user", text);
  input.value = "";
  send({ type: "ask", text });
  setStatus("pensando…", "thinking");
});

$("mic").addEventListener("click", toggleMic);

$("camera").addEventListener("click", () => {
  addMsg("user", "Olhe pela câmera e me diga o que você vê.");
  send({ type: "ask", text: "Use a câmera do celular para olhar e descreva o que você vê." });
  setStatus("pensando…", "thinking");
});

$("speak-toggle").addEventListener("click", () => {
  state.speaking = !state.speaking;
  localStorage.setItem("mapi.speak", state.speaking ? "1" : "0");
  $("speak-toggle").classList.toggle("off", !state.speaking);
  if (!state.speaking) speechSynthesis.cancel();
});

$("pair-btn").addEventListener("click", doPair);
$("pair-code").addEventListener("keydown", (event) => {
  if (event.key === "Enter") doPair();
});

$("speak-toggle").classList.toggle("off", !state.speaking);

function openSearch() {
  const overlay = $("search-overlay");
  if (!overlay) return;
  overlay.classList.remove("hidden");
  const input = $("search-q");
  input.value = "";
  runLocalSearch("");
  input.focus();
}

function closeSearch() {
  const overlay = $("search-overlay");
  if (overlay) overlay.classList.add("hidden");
}

async function runLocalSearch(query) {
  const box = $("search-hits");
  if (!box) return;
  box.textContent = "buscando…";
  try {
    const params = new URLSearchParams({ q: query || "", limit: "8" });
    const response = await fetch(`/api/search?${params}`, {
      headers: { Authorization: `Bearer ${state.token}` },
    });
    const data = await response.json();
    const hits = data.hits || [];
    if (!hits.length) {
      box.textContent = query ? "Nada encontrado neste PC." : "Ainda não há conversas gravadas.";
      return;
    }
    box.innerHTML = "";
    hits.forEach((hit) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "search-hit";
      const kind = document.createElement("div");
      kind.className = "kind";
      kind.textContent = `${hit.label || hit.kind} ${hit.when || ""}`;
      const title = document.createElement("div");
      title.textContent = hit.title || "";
      const excerpt = document.createElement("div");
      excerpt.className = "excerpt";
      excerpt.textContent = hit.excerpt || "";
      btn.append(kind, title, excerpt);
      btn.addEventListener("click", () => {
        closeSearch();
        const topic = (hit.excerpt || hit.title || "").slice(0, 80);
        if (topic) {
          $("text").value = `o que a gente discutiu sobre ${topic}`;
          $("text").focus();
        }
      });
      box.appendChild(btn);
    });
  } catch (err) {
    box.textContent = "Não consegui buscar neste PC.";
  }
}

const searchBtn = $("search-toggle");
if (searchBtn) {
  searchBtn.addEventListener("click", openSearch);
  $("search-close").addEventListener("click", closeSearch);
  let searchTimer = 0;
  $("search-q").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => runLocalSearch($("search-q").value.trim()), 220);
  });
  $("search-q").addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeSearch();
    if (event.key === "Enter") {
      event.preventDefault();
      runLocalSearch($("search-q").value.trim());
    }
  });
  document.addEventListener("keydown", (event) => {
    if (DEVICE === "watch") return;
    if ((event.ctrlKey || event.metaKey) && (event.key === "k" || event.key === "K")) {
      event.preventDefault();
      openSearch();
    }
  });
}

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
  navigator.serviceWorker.addEventListener("message", (event) => {
    const msg = event.data || {};
    if (msg.type === "approval") {
      send({ type: "approval", id: msg.id, decision: !!msg.decision });
    }
  });
}

async function enablePush() {
  if (!state.token || !("PushManager" in window) || !navigator.serviceWorker) return;
  if (typeof Notification === "undefined") return;
  try {
    if (Notification.permission === "default") {
      await Notification.requestPermission();
    }
    if (Notification.permission !== "granted") return;
    const keyRes = await fetch("/api/push/key");
    if (!keyRes.ok) return;
    const { publicKey } = await keyRes.json();
    if (!publicKey) return;
    const registration = await navigator.serviceWorker.ready;
    let subscription = await registration.pushManager.getSubscription();
    if (!subscription) {
      const padding = "=".repeat((4 - (publicKey.length % 4)) % 4);
      const raw = atob((publicKey + padding).replace(/-/g, "+").replace(/_/g, "/"));
      const bytes = Uint8Array.from(raw, (ch) => ch.charCodeAt(0));
      subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: bytes,
      });
    }
    await fetch("/api/push/subscribe", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${state.token}`,
      },
      body: JSON.stringify(subscription.toJSON()),
    });
  } catch (err) {
    console.warn("push indisponível", err);
  }
}

async function tryLocalPair() {
  if (state.token || DEVICE !== "pc") return false;
  if (!["127.0.0.1", "localhost"].includes(location.hostname)) return false;
  try {
    const response = await fetch("/api/pair", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ device: "pc", code: "" }),
    });
    const data = await response.json();
    if (!response.ok || !data.token) return false;
    state.token = data.token;
    localStorage.setItem(TOKEN_KEY, data.token);
    return true;
  } catch (err) {
    return false;
  }
}

const params = new URLSearchParams(location.search);
const code = params.get("code");
(async () => {
  if (code) {
    $("pair-code").value = code;
    history.replaceState({}, "", location.pathname);
    showPairing();
    await doPair();
    return;
  }
  if (!state.token && (await tryLocalPair())) {
    connect();
    return;
  }
  if (state.token) connect();
  else showPairing();
})();
