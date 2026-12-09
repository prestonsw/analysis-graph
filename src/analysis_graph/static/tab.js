// The canvas as a whole tab. Gives widget.js the small model object anywidget would,
// backed by a WebSocket to the Python process that runs the graph (server.py).

const params = new URLSearchParams(location.search);
const token = params.get("token") || "";
const host = ["jupyterlab", "vscode"].includes(params.get("host")) ? params.get("host") : "browser";
const embedded = window.parent !== window;

// widget.js reads these to adapt hints and right-click menus to the app around the tab.
globalThis.__agHost = host;
globalThis.__agPost = embedded ? (msg) => window.parent.postMessage({ source: "analysis-graph", ...msg }, "*") : null;

// ------------------------------------------------------------------ theme
function setDark(dark) { document.body.dataset.jpThemeLight = dark ? "false" : "true"; }
function followTheme() {
  if (host === "jupyterlab") {
    // Served through the Jupyter server, so the page around us is the same origin.
    try {
      const pb = window.parent.document.body;
      const sync = () => setDark(pb.dataset.jpThemeLight === "false");
      sync();
      new MutationObserver(sync).observe(pb, { attributes: true, attributeFilter: ["data-jp-theme-light"] });
      return;
    } catch { /* fall through */ }
  }
  if (params.get("theme")) { setDark(params.get("theme") === "dark"); return; }
  const mq = matchMedia("(prefers-color-scheme: dark)");
  setDark(mq.matches);
  mq.addEventListener("change", () => setDark(mq.matches));
}
followTheme();
window.addEventListener("message", (e) => {
  if (e.source === window.parent && e.data?.type === "ag-theme") setDark(!!e.data.dark);
});

// ------------------------------------------------------------------ model
class Model {
  constructor() { this.state = {}; this.pending = {}; this.listeners = new Map(); this.ws = null; }
  get(name) { return this.state[name]; }
  set(name, value) { this.state[name] = value; this.pending[name] = value; this.emit(`change:${name}`); }
  save_changes() {
    if (!Object.keys(this.pending).length) return;
    this.write({ type: "set", state: this.pending });
    this.pending = {};
  }
  send(content) { this.write({ type: "custom", content }); }
  write(msg) {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(msg));
    else showConn("Not connected to Python", "Your last change was not sent. Waiting for the connection to come back…");
  }
  on(event, fn) { if (!this.listeners.has(event)) this.listeners.set(event, new Set()); this.listeners.get(event).add(fn); }
  off(event, fn) { this.listeners.get(event)?.delete(fn); }
  emit(event, ...args) { for (const fn of [...(this.listeners.get(event) || [])]) fn(...args); }
  apply(state) {
    for (const [k, v] of Object.entries(state)) this.state[k] = v;
    for (const k of Object.keys(state)) this.emit(`change:${k}`);
  }
}

// ------------------------------------------------------------------ connection
const conn = document.getElementById("ag-conn");
function showConn(title, text = "") {
  conn.querySelector(".ag-conn-title").textContent = title;
  conn.querySelector(".ag-conn-text").textContent = text;
  conn.hidden = false;
}
function hideConn() { conn.hidden = true; }

const app = document.getElementById("app");
let model = null;
let cleanup = null;
let widget = null;
let retry = 0;
let everConnected = false;

async function connect() {
  // The code editor first (it sets globalThis.__agCM); widget.js falls back to a plain one without it.
  if (!widget) await import("./codemirror.js").catch((err) => console.warn("analysis-graph: code editor not loaded", err));
  widget ||= (await import("./widget.js")).default;
  const url = new URL(`ws?token=${encodeURIComponent(token)}`, location.href);
  url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(url);
  let rendered = false;
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "state" && msg.full) {
      // (Re)connected: start from the server's state, in a fresh canvas.
      if (cleanup) { try { cleanup(); } catch { /* ignore */ } }
      app.replaceChildren();
      model = new Model();
      model.ws = ws;
      model.state = msg.state;
      cleanup = widget.render({ model, el: app });
      rendered = true;
      everConnected = true;
      retry = 0;
      hideConn();
      if (msg.info) globalThis.__agPost?.({ type: "ag-info", info: msg.info });
    } else if (msg.type === "state" && rendered) {
      model.apply(msg.state);
    } else if (msg.type === "custom" && rendered) {
      model.emit("msg:custom", msg.content, []);
    }
  };
  ws.onclose = () => {
    if (model?.ws === ws) model.ws = null;
    retry++;
    showConn(everConnected ? "Lost the connection to Python" : "Connecting to Python…",
      everConnected ? "The process running this graph stopped or restarted. Reconnecting…" : "");
    setTimeout(connect, Math.min(5000, 300 * retry));
  };
}

showConn("Connecting to Python…");
connect();
