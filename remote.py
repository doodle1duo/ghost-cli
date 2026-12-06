import json
import queue
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse


def local_ips() -> List[str]:
    """Devuelve las IPv4 locales, priorizando la ruta por defecto (Wi-Fi/LAN)."""
    ips = set()
    primary: Optional[str] = None

    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        primary = s.getsockname()[0]
        if primary:
            ips.add(primary)
        s.close()
    except Exception:
        pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                ips.add(ip)
    except Exception:
        pass

    def _score(ip: str) -> Tuple[int, int, str]:
        private = (
            ip.startswith("192.168.")
            or ip.startswith("10.")
            or any(ip.startswith(f"172.{n}.") for n in range(16, 32))
        )
        # 1) la IP de la ruta por defecto, 2) redes privadas, 3) orden estable
        return (0 if ip == primary else 1, 0 if private else 1, ip)

    return sorted(ips, key=_score)


# ---------------------------------------------------------------------------
# INTERFAZ WEB MÓVIL
# ---------------------------------------------------------------------------

REMOTE_HTML = r"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="theme-color" content="#0D1117">
<title>Ghost Remote</title>
<style>
:root{--bg:#0D1117;--panel:#161B22;--input:#1C2128;--hover:#262C36;--text:#E6EDF3;--muted:#8B949E;--cyan:#00F5FF;--purple:#A855F7;--green:#2EA043;--red:#F85149;--yellow:#D29922}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;height:100%;background:var(--bg);color:var(--text);font-family:ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
body{display:flex;flex-direction:column;min-height:100dvh}
header{position:sticky;top:0;z-index:5;display:flex;align-items:center;gap:10px;padding:12px 14px;background:rgba(22,27,34,.94);backdrop-filter:blur(10px);border-bottom:1px solid #262C36}
.logo{width:36px;height:36px;border-radius:12px;background:linear-gradient(135deg,#00F5FF,#A855F7);display:grid;place-items:center;box-shadow:0 0 18px rgba(0,245,255,.35)}
.brand{font-weight:800;letter-spacing:.5px;font-size:14px}
.brand small{display:block;color:var(--muted);font-weight:500;font-size:10.5px;letter-spacing:0}
.status{margin-left:auto;text-align:right;font-size:10.5px;color:var(--muted);line-height:1.5;max-width:48%}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--red);margin-right:5px}
.dot.on{background:var(--green);box-shadow:0 0 8px var(--green)}
main{flex:1;overflow-y:auto;padding:16px 14px 140px;display:flex;flex-direction:column;gap:10px;scroll-behavior:smooth}
.msg{max-width:92%;padding:10px 12px;border-radius:16px;white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.45;font-size:14px;animation:in .18s ease-out}
@keyframes in{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
.msg.user{align-self:flex-end;background:linear-gradient(135deg,#7C3AED,#A855F7);color:#fff;border-bottom-right-radius:5px}
.msg.assistant{align-self:flex-start;background:var(--panel);border:1px solid #26303a;border-left:3px solid var(--cyan);border-bottom-left-radius:5px}
.msg.system{align-self:center;background:transparent;color:var(--muted);font-size:12px;font-style:italic;text-align:center;max-width:100%;padding:2px 8px}
.msg.tool,.msg.toolresult{align-self:flex-start;background:#12161d;border:1px dashed #3a4656;color:var(--yellow);font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;border-radius:10px;white-space:pre-wrap}
.msg.error{align-self:flex-start;background:#2a1215;border:1px solid #5c2027;color:#ffb3ba;font-size:13px}
.msg.success{align-self:flex-start;background:#0f2417;border:1px solid #1f5133;color:#8be9a8;font-size:13px}
.msg .who{display:block;font-size:10px;font-weight:800;letter-spacing:.6px;text-transform:uppercase;color:var(--cyan);margin-bottom:4px}
.msg.user .who{color:#f3e8ff}
.msg pre{background:#010409;border:1px solid #26303a;border-radius:10px;padding:10px;overflow-x:auto;margin:8px 0;font-family:ui-monospace,Menlo,monospace;font-size:12px;white-space:pre}
.msg code{background:#010409;border-radius:5px;padding:1px 5px;font-family:ui-monospace,Menlo,monospace;font-size:12.5px;color:#ffd479}
.msg pre code{padding:0;color:var(--text)}
.msg a{color:var(--cyan)}
.typing{align-self:flex-start;color:var(--muted);font-size:13px;padding:4px 10px;display:none}
.typing.on{display:block}
.composer{position:fixed;left:0;right:0;bottom:0;z-index:10;padding:10px 12px calc(10px + env(safe-area-inset-bottom));background:linear-gradient(to top,rgba(13,17,23,.99) 60%,rgba(13,17,23,.86));border-top:1px solid #262C36}
.composer .row{display:flex;align-items:flex-end;gap:8px;max-width:760px;margin:0 auto}
textarea{flex:1;resize:none;max-height:120px;min-height:46px;padding:11px 12px;border-radius:14px;border:1px solid #2b3542;background:var(--input);color:var(--text);font:inherit;font-size:16px;line-height:1.35;outline:none}
textarea:focus{border-color:var(--cyan);box-shadow:0 0 0 3px rgba(0,245,255,.12)}
button{border:0;border-radius:14px;font:inherit;font-weight:700;cursor:pointer;touch-action:manipulation}
.send{width:50px;height:48px;background:var(--cyan);color:#000;font-size:20px;display:grid;place-items:center}
.send:active{transform:scale(.96)}
.tools{display:flex;gap:8px;margin:8px auto 0;max-width:760px}
.tools button{flex:1;padding:9px 8px;background:var(--input);color:var(--muted);font-size:11.5px;border:1px solid #2b3542;white-space:nowrap}
.tools button.active{color:var(--green);border-color:#1f5133}
.tools button.danger{color:var(--red);border-color:#5c2027}
.tools button:active{background:var(--hover)}
.banner{position:fixed;left:12px;right:12px;top:12px;z-index:30;background:#2a1215;border:1px solid #5c2027;color:#ffb3ba;padding:10px 14px;border-radius:12px;font-size:13px;display:none}
.banner.on{display:block}
.confirm-wrap{position:fixed;inset:0;z-index:40;background:rgba(0,0,0,.62);backdrop-filter:blur(4px);display:none;align-items:center;justify-content:center;padding:20px}
.confirm-wrap.on{display:flex}
.confirm{width:100%;max-width:430px;background:var(--panel);border:1px solid #3a4656;border-radius:18px;padding:18px;box-shadow:0 20px 60px rgba(0,0,0,.55)}
.confirm h3{margin:0 0 8px;color:var(--yellow);font-size:16px}
.confirm p{margin:0 0 16px;color:var(--text);font-size:14px;line-height:1.45;white-space:pre-wrap;overflow-wrap:anywhere}
.confirm .actions{display:flex;gap:10px}
.confirm .actions button{flex:1;padding:13px}
.allow{background:var(--green);color:#fff}
.deny{background:var(--input);color:var(--red);border:1px solid #5c2027}
@media (min-width:720px){main{max-width:760px;margin:0 auto;width:100%}}
</style>
</head>
<body>
<header>
  <div class="logo" aria-hidden="true">
    <svg viewBox="0 0 24 24" width="22" height="22" fill="#FFFFFF">
      <path d="M12 2.4a6.6 6.6 0 0 0-6.6 6.6v9.2c0 .5.6.8 1 .5l1.8-1.3 1.8 1.4c.3.2.7.2 1 0l1.9-1.5 1.9 1.5c.3.2.7.2 1 0l1.8-1.4 1.8 1.3c.4.3 1 0 1-.5V9A6.6 6.6 0 0 0 12 2.4Z"/>
      <circle cx="9.6" cy="9.5" r="1.15" fill="#0D1117"/>
      <circle cx="14.4" cy="9.5" r="1.15" fill="#0D1117"/>
    </svg>
  </div>
  <div class="brand">GHOST REMOTE<small>Control desde tu celular</small></div>
  <div class="status"><span class="dot" id="dot"></span><span id="conn">conectando…</span><br><span id="meta">—</span></div>
</header>
<div class="banner" id="banner"></div>
<main id="chat">
  <div class="msg system">Conectado a Ghost en el PC. Escribe, dicta o pulsa Detener cuando quieras.</div>
  <div class="typing" id="typing">Ghost está pensando…</div>
</main>
<div class="composer">
  <div class="row">
    <textarea id="input" rows="1" placeholder="Escribe una instrucción…"></textarea>
    <button class="send" id="send" aria-label="Enviar">➤</button>
  </div>
  <div class="tools">
    <button id="mic" style="display:none">Dictar</button>
    <button id="speak">Leer</button>
    <button class="danger" id="stop">Detener</button>
    <button id="new">Nueva</button>
  </div>
</div>

<div class="confirm-wrap" id="confirmWrap">
  <div class="confirm">
    <h3>Confirmación de Ghost</h3>
    <p id="confirmMsg"></p>
    <div class="actions">
      <button class="deny" id="confirmDeny">Denegar</button>
      <button class="allow" id="confirmAllow">Permitir</button>
    </div>
  </div>
</div>

<script>
const params = new URLSearchParams(location.search);
let token = params.get('token') || localStorage.getItem('ghost_token') || '';
if (params.get('token')) localStorage.setItem('ghost_token', params.get('token'));
const enc = () => encodeURIComponent(token);
const $ = (id) => document.getElementById(id);
const chat = $('chat');
const input = $('input');
const typing = $('typing');
let currentAssistant = null;
let assistantBuffer = '';
let speaking = localStorage.getItem('ghost_speak') === '1';
let confirmCurrent = null;
let es = null;
let failures = 0;

function setConn(ok, text) {
  $('dot').classList.toggle('on', !!ok);
  $('conn').textContent = text;
}
function showBanner(text) {
  const b = $('banner');
  b.textContent = text;
  b.classList.add('on');
  clearTimeout(showBanner._t);
  showBanner._t = setTimeout(() => b.classList.remove('on'), 6000);
}
function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function renderMarkdown(text) {
  if (!text) return '';
  const parts = String(text).split(/```/);
  let html = '';
  for (let i = 0; i < parts.length; i++) {
    if (i % 2 === 1) {
      let code = parts[i].replace(/^[a-zA-Z0-9_+.-]*\n/, '');
      html += '<pre><code>' + escapeHtml(code) + '</code></pre>';
    } else {
      let t = escapeHtml(parts[i]);
      t = t.replace(/`([^`]+)`/g, '<code>$1</code>');
      t = t.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
      t = t.replace(/\*([^*]+)\*/g, '<em>$1</em>');
      t = t.replace(/\[([^\]]+)\]\((https?:\/\/[^)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
      t = t.replace(/\n/g, '<br>');
      html += t;
    }
  }
  return html;
}
function stripMarkdown(text) {
  return String(text || '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/`([^`]*)`/g, '$1')
    .replace(/[*_#>|]/g, ' ')
    .replace(/https?:\/\/\S+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}
function nearBottom() {
  return chat.scrollHeight - chat.scrollTop - chat.clientHeight < 140;
}
function scroll() {
  requestAnimationFrame(() => { chat.scrollTop = chat.scrollHeight; });
}
function addMessage(kind, text, who) {
  const stick = nearBottom();
  const div = document.createElement('div');
  const cls = kind === 'toolresult' ? 'tool' : kind;
  div.className = 'msg ' + cls;
  let html = '';
  if (who) html += '<span class="who">' + escapeHtml(who) + '</span>';
  if (kind === 'assistant' || kind === 'user') {
    html += renderMarkdown(text);
  } else {
    html += escapeHtml(text).replace(/\n/g, '<br>');
  }
  div.innerHTML = html;
  chat.insertBefore(div, typing);
  if (stick) scroll();
  return div;
}
function ensureAssistant() {
  if (!currentAssistant) {
    currentAssistant = addMessage('assistant', '', 'Ghost AI');
    assistantBuffer = '';
  }
  return currentAssistant;
}
function finalizeAssistant(text, speak = true) {
  const finalText = text || assistantBuffer;
  if (!currentAssistant) {
    if (finalText) {
      addMessage('assistant', finalText, 'Ghost AI');
      if (speak) {
        speakIfEnabled(finalText);
        notifyDone(finalText);
      }
    }
  } else {
    currentAssistant.innerHTML = '<span class="who">Ghost AI</span>' + renderMarkdown(finalText);
    if (speak) {
      speakIfEnabled(finalText);
      notifyDone(finalText);
    }
  }
  currentAssistant = null;
  assistantBuffer = '';
}
function notifyDone(text) {
  if (!document.hidden) return;
  try {
    if ('Notification' in window && Notification.permission === 'granted') {
      new Notification('Ghost AI', {body: stripMarkdown(text).slice(0, 120) || 'Tarea completada'});
    }
  } catch (e) {}
}
function speakIfEnabled(text) {
  if (!speaking || !text) return;
  try {
    speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(stripMarkdown(text));
    u.lang = navigator.language || 'es-ES';
    u.rate = 1.02;
    speechSynthesis.speak(u);
  } catch (e) {}
}
function handleEvent(ev) {
  switch (ev.type) {
    case 'user':
      addMessage('user', ev.text, 'Tú');
      typing.classList.remove('on');
      break;
    case 'assistant_delta':
      ensureAssistant();
      assistantBuffer += ev.text || '';
      currentAssistant.innerHTML = '<span class="who">Ghost AI</span>' + escapeHtml(assistantBuffer).replace(/\n/g, '<br>');
      typing.classList.add('on');
      scroll();
      break;
    case 'assistant_end':
      typing.classList.remove('on');
      finalizeAssistant(ev.text || '', ev.speak !== false);
      break;
    case 'assistant':
      typing.classList.remove('on');
      addMessage('assistant', ev.text, 'Ghost AI');
      speakIfEnabled(ev.text);
      break;
    case 'chat':
      addMessage(ev.tag || 'system', ev.text || '', ev.name || '');
      break;
    case 'clear':
      closeConfirm();
      chat.querySelectorAll('.msg').forEach(el => el.remove());
      typing.classList.remove('on');
      currentAssistant = null;
      assistantBuffer = '';
      break;
    case 'confirm':
      confirmCurrent = ev;
      $('confirmMsg').textContent = ev.message || '';
      $('confirmWrap').classList.add('on');
      break;
    case 'confirm_cancel':
      if (confirmCurrent && confirmCurrent.id === ev.id) closeConfirm();
      break;
    case 'server_stop':
      setConn(false, 'servidor detenido');
      showBanner('El servidor remoto se detuvo en el PC.');
      break;
  }
}
function closeConfirm() {
  confirmCurrent = null;
  $('confirmWrap').classList.remove('on');
}
async function answerConfirm(approved) {
  const c = confirmCurrent;
  if (!c) return;
  closeConfirm();
  try {
    await fetch('/api/confirm?token=' + enc(), {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({id: c.id, approved: !!approved})
    });
  } catch (e) {
    showBanner('No se pudo enviar la confirmación.');
  }
}
async function send() {
  const text = input.value.trim();
  if (!text) return;
  input.value = '';
  input.style.height = 'auto';
  if ('Notification' in window && Notification.permission === 'default') {
    try { Notification.requestPermission(); } catch (e) {}
  }
  try {
    const r = await fetch('/api/message?token=' + enc(), {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({text})
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
  } catch (e) {
    showBanner('No se pudo enviar. Revisa la conexión con el PC.');
  }
}
async function postAction(path) {
  try {
    const r = await fetch(path + '?token=' + enc(), {method: 'POST'});
    if (!r.ok) throw new Error('HTTP ' + r.status);
  } catch (e) {
    showBanner('No se pudo completar la acción.');
  }
}
async function refreshState() {
  if (!token) return;
  try {
    const r = await fetch('/api/state?token=' + enc(), {cache: 'no-store'});
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const s = await r.json();
    failures = 0;
    $('meta').textContent = (s.model || 'sin modelo') + (s.busy ? ' · trabajando' : '') + (s.pc ? ' · PC activo' : '');
    typing.classList.toggle('on', !!s.busy);
    setConn(true, 'en línea');
  } catch (e) {
    failures += 1;
    setConn(false, failures > 2 ? 'sin conexión' : 'reconectando…');
  }
}
function connect() {
  if (!token) {
    showBanner('Falta el token. Escanea de nuevo el QR que muestra Ghost en el PC.');
    return;
  }
  if (es) es.close();
  es = new EventSource('/api/events?token=' + enc());
  es.onopen = () => { failures = 0; setConn(true, 'en línea'); };
  es.onerror = () => { failures += 1; setConn(false, 'reconectando…'); };
  es.onmessage = (e) => {
    try { handleEvent(JSON.parse(e.data)); } catch (_) {}
  };
}
function autoGrow() {
  input.style.height = 'auto';
  input.style.height = Math.min(input.scrollHeight, 120) + 'px';
}
function updateSpeakBtn() {
  const b = $('speak');
  b.classList.toggle('active', speaking);
  b.textContent = speaking ? 'Leyendo' : 'Leer';
}
$('send').addEventListener('click', send);
input.addEventListener('input', autoGrow);
input.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    send();
  }
});
$('stop').addEventListener('click', () => postAction('/api/stop'));
$('new').addEventListener('click', () => postAction('/api/new'));
$('confirmAllow').addEventListener('click', () => answerConfirm(true));
$('confirmDeny').addEventListener('click', () => answerConfirm(false));
$('speak').addEventListener('click', () => {
  speaking = !speaking;
  localStorage.setItem('ghost_speak', speaking ? '1' : '0');
  updateSpeakBtn();
  if (!speaking) { try { speechSynthesis.cancel(); } catch (e) {} }
});
updateSpeakBtn();

const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
if (SR && token) {
  const mic = $('mic');
  mic.style.display = 'block';
  const rec = new SR();
  rec.lang = navigator.language || 'es-ES';
  rec.interimResults = false;
  rec.maxAlternatives = 1;
  let listening = false;
  mic.addEventListener('click', () => {
    if (listening) {
      try { rec.stop(); } catch (e) {}
      return;
    }
    try {
      rec.start();
      listening = true;
      mic.classList.add('active');
      mic.textContent = 'Escuchando';
    } catch (e) {
      showBanner('Micrófono no disponible en este navegador.');
    }
  });
  rec.onresult = (e) => {
    const text = e.results[0][0].transcript;
    input.value += (input.value ? ' ' : '') + text;
    autoGrow();
    input.focus();
  };
  rec.onend = () => {
    listening = false;
    mic.classList.remove('active');
    mic.textContent = 'Dictar';
  };
  rec.onerror = () => {
    showBanner('No se pudo usar el micrófono. Algunos móviles requieren HTTPS.');
  };
}

connect();
refreshState();
setInterval(refreshState, 2000);
</script>
</body>
</html>
"""


class RemoteHub:
    """Servidor HTTP/SSE para controlar Ghost App desde el celular."""

    def __init__(self):
        self.token = secrets.token_urlsafe(14)
        self._lock = threading.Lock()
        self._subscribers: set = set()
        self._incoming: "queue.Queue[Tuple[str, object]]" = queue.Queue()
        self._history: List[Tuple[int, dict]] = []
        self._seq = 0
        self._server: Optional[ThreadingHTTPServer] = None
        self.port: int = 0
        self.host: str = "0.0.0.0"
        self.state_provider: Optional[Callable[[], Dict[str, object]]] = None
        self._confirm_waiters: Dict[str, object] = {}
        self._confirm_counter = 0

    @property
    def running(self) -> bool:
        return self._server is not None

    @property
    def client_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    # ----------------------------------------------
    # EVENTOS HACIA LOS CELULARES
    # ----------------------------------------------

    def publish(self, event: dict):
        with self._lock:
            self._seq += 1
            entry = (self._seq, event)
            self._history.append(entry)
            if len(self._history) > 300:
                self._history = self._history[-300:]
            subscribers = list(self._subscribers)
        for q in subscribers:
            try:
                q.put_nowait(entry)
            except Exception:
                pass

    def subscribe(self, since: Optional[int] = None) -> "queue.Queue[tuple]":
        q: "queue.Queue[tuple]" = queue.Queue()
        with self._lock:
            self._subscribers.add(q)
            if since is None:
                history = list(self._history[-120:])
            else:
                history = [item for item in self._history if item[0] > since]
        for item in history:
            q.put_nowait(item)
        return q

    def unsubscribe(self, q: "queue.Queue[tuple]"):
        with self._lock:
            self._subscribers.discard(q)

    # ----------------------------------------------
    # ACCIONES DESDE EL CELULAR
    # ----------------------------------------------

    def submit_message(self, text: str):
        self._incoming.put(("message", text))

    def submit_stop(self):
        self._incoming.put(("stop", None))

    def submit_new(self):
        self._incoming.put(("new", None))

    def drain_incoming(self) -> List[Tuple[str, object]]:
        items: List[Tuple[str, object]] = []
        while True:
            try:
                items.append(self._incoming.get_nowait())
            except queue.Empty:
                break
        return items

    def _clear_incoming(self):
        while True:
            try:
                self._incoming.get_nowait()
            except queue.Empty:
                break

    # ----------------------------------------------
    # CONFIRMACIONES REMOTAS
    # ----------------------------------------------

    def request_confirmation(self, message: str, loop):
        fut = loop.create_future()
        with self._lock:
            self._confirm_counter += 1
            cid = str(self._confirm_counter)
            self._confirm_waiters[cid] = fut
        self.publish({"type": "confirm", "id": cid, "message": message})
        return cid, fut

    def resolve_confirmation(self, cid: str, approved: bool) -> bool:
        with self._lock:
            fut = self._confirm_waiters.pop(cid, None)
        if fut is None or fut.done():
            return False
        try:
            fut.get_loop().call_soon_threadsafe(fut.set_result, bool(approved))
            return True
        except Exception:
            return False

    def cancel_confirmation(self, cid: str):
        with self._lock:
            self._confirm_waiters.pop(cid, None)

    # ----------------------------------------------
    # CICLO DE VIDA DEL SERVIDOR
    # ----------------------------------------------

    def start(self, host: str = "0.0.0.0", start_port: int = 8766, tries: int = 20) -> int:
        if self._server is not None:
            return self.port
        # Un token nuevo en cada inicio: si alguien vio el enlace anterior, deja de servir.
        self.token = secrets.token_urlsafe(14)
        last_error: Optional[Exception] = None
        for port in range(start_port, start_port + tries):
            try:
                server = ThreadingHTTPServer((host, port), _make_handler(self))
                server.daemon_threads = True
                self._server = server
                self.host = host
                self.port = port
                with self._lock:
                    self._history = []
                self._clear_incoming()
                threading.Thread(target=server.serve_forever, daemon=True).start()
                return port
            except OSError as exc:
                last_error = exc
                continue
        raise RuntimeError(f"No se pudo abrir el puerto remoto: {last_error}")

    def stop(self):
        server = self._server
        self._server = None
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        with self._lock:
            subscribers = list(self._subscribers)
            self._subscribers.clear()
            seq = self._seq
        for q in subscribers:
            try:
                q.put_nowait((seq, {"type": "server_stop"}))
            except Exception:
                pass
        self._clear_incoming()

    def url(self, host: Optional[str] = None) -> str:
        if host is None:
            ips = local_ips()
            host = ips[0] if ips else "127.0.0.1"
        return f"http://{host}:{self.port}/?token={self.token}"


def _make_handler(hub: RemoteHub):
    class Handler(BaseHTTPRequestHandler):
        server_version = "GhostRemote/1.0"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        # ------------------------------------------
        # UTILIDADES
        # ------------------------------------------

        def _send_json(self, data: dict, status: int = 200):
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(body)
            except Exception:
                pass

        def _send_text(self, text: str, status: int = 200, content_type: str = "text/plain; charset=utf-8"):
            body = text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                self.wfile.write(body)
            except Exception:
                pass

        def _token_ok(self) -> bool:
            parsed = urlparse(self.path)
            token = (parse_qs(parsed.query).get("token") or [""])[0]
            if not token:
                auth = self.headers.get("Authorization", "")
                if auth.startswith("Bearer "):
                    token = auth[7:].strip()
            return bool(token) and secrets.compare_digest(token, hub.token)

        def _read_json(self) -> Optional[dict]:
            try:
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0 or length > 2_000_000:
                    return None
                raw = self.rfile.read(length)
                data = json.loads(raw.decode("utf-8", errors="replace"))
                return data if isinstance(data, dict) else None
            except Exception:
                return None

        def _path(self) -> str:
            return urlparse(self.path).path

        # ------------------------------------------
        # GET
        # ------------------------------------------

        def do_GET(self):
            path = self._path()

            if path in ("/", "/index.html"):
                self._send_text(REMOTE_HTML, content_type="text/html; charset=utf-8")
                return

            if path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return

            if path == "/api/state":
                if not self._token_ok():
                    self._send_json({"ok": False, "error": "token inválido"}, 403)
                    return
                state = {}
                if hub.state_provider:
                    try:
                        state = hub.state_provider() or {}
                    except Exception:
                        state = {}
                state["clients"] = hub.client_count
                self._send_json(state)
                return

            if path == "/api/events":
                if not self._token_ok():
                    self._send_json({"ok": False, "error": "token inválido"}, 403)
                    return
                self._serve_events()
                return

            self._send_json({"ok": False, "error": "no encontrado"}, 404)

        # ------------------------------------------
        # POST
        # ------------------------------------------

        def do_POST(self):
            path = self._path()
            if not self._token_ok():
                self._send_json({"ok": False, "error": "token inválido"}, 403)
                return

            if path == "/api/message":
                data = self._read_json() or {}
                text = str(data.get("text") or "").strip()
                if not text:
                    self._send_json({"ok": False, "error": "mensaje vacío"}, 400)
                    return
                if len(text) > 12000:
                    self._send_json({"ok": False, "error": "mensaje demasiado largo"}, 413)
                    return
                hub.submit_message(text)
                self._send_json({"ok": True})
                return

            if path == "/api/stop":
                hub.submit_stop()
                self._send_json({"ok": True})
                return

            if path == "/api/new":
                hub.submit_new()
                self._send_json({"ok": True})
                return

            if path == "/api/confirm":
                data = self._read_json() or {}
                cid = str(data.get("id") or "")
                approved = bool(data.get("approved"))
                if not cid:
                    self._send_json({"ok": False, "error": "id inválido"}, 400)
                    return
                ok = hub.resolve_confirmation(cid, approved)
                self._send_json({"ok": ok})
                return

            self._send_json({"ok": False, "error": "no encontrado"}, 404)

        # ------------------------------------------
        # SSE
        # ------------------------------------------

        def _serve_events(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            # Reanudación: EventSource reenvía Last-Event-ID al reconectar.
            since: Optional[int] = None
            last_id = self.headers.get("Last-Event-ID")
            if last_id:
                try:
                    since = int(last_id)
                except ValueError:
                    since = None
            if since is None:
                raw_since = (parse_qs(urlparse(self.path).query).get("since") or [None])[0]
                if raw_since is not None:
                    try:
                        since = int(raw_since)
                    except ValueError:
                        since = None

            q = hub.subscribe(since)
            try:
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
                while True:
                    try:
                        seq, event = q.get(timeout=15)
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        continue
                    if event.get("type") == "server_stop":
                        break
                    payload = json.dumps(event, ensure_ascii=False)
                    self.wfile.write(f"id: {seq}\ndata: {payload}\n\n".encode("utf-8"))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                hub.unsubscribe(q)
                self.close_connection = True

    return Handler
