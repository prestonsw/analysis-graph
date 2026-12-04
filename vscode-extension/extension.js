// VS Code: open .graph.json files as the analysis-graph canvas in their own editor tab.
//
// Each open graph file gets a Python process (`python -m analysis_graph serve`) that runs
// its steps, using the interpreter picked in the Python extension (or the
// analysisGraph.python setting). The tab is a webview that frames the canvas page that
// process serves on 127.0.0.1; asExternalUri makes that work over Remote-SSH and in
// code-server too.

const vscode = require("vscode");
const cp = require("child_process");
const path = require("path");
const crypto = require("crypto");

const VIEW_TYPE = "analysisGraph.canvas";
let output;

/** One Python process per graph file, shared by every tab showing it. */
const sessions = new Map(); // fsPath -> Session

class Session {
  constructor(file, python) {
    this.file = file;
    this.python = python;
    this.token = crypto.randomBytes(24).toString("base64url");
    this.panels = new Set();
    this.proc = null;
    this.ready = null;
  }

  start() {
    this.ready = new Promise((resolve, reject) => {
      const proc = cp.spawn(this.python, ["-m", "analysis_graph", "serve", this.file,
        "--port", "0", "--exit-on-stdin-close"], {
        cwd: path.dirname(this.file),
        env: { ...process.env, PYTHONUNBUFFERED: "1", ANALYSIS_GRAPH_TOKEN: this.token },
      });
      this.proc = proc;
      const errLines = [];
      let buf = "";
      let settled = false;
      const name = path.basename(this.file);
      proc.stdout.on("data", (chunk) => {
        buf += chunk.toString();
        let i;
        while ((i = buf.indexOf("\n")) >= 0) {
          const line = buf.slice(0, i).trim();
          buf = buf.slice(i + 1);
          let msg = null;
          try { msg = JSON.parse(line); } catch { /* not ours */ }
          if (msg && msg.ready && !settled) { settled = true; this.info = msg; resolve(msg); }
          else if (line) output.appendLine(`[${name}] ${line}`);
        }
      });
      proc.stderr.on("data", (chunk) => {
        for (const line of chunk.toString().split(/\r?\n/)) {
          if (!line) continue;
          errLines.push(line); errLines.splice(0, Math.max(0, errLines.length - 40));
          output.appendLine(`[${name}] ${line}`);
        }
      });
      proc.on("error", (err) => { if (!settled) { settled = true; reject(new Error(`Couldn't run ${this.python}: ${err.message}`)); } });
      proc.on("exit", (code) => {
        if (!settled) {
          settled = true;
          const text = errLines.slice(-12).join("\n");
          reject(new Error(/No module named '?analysis_graph/.test(text)
            ? `analysis-graph isn't installed in ${this.python}.\nInstall it there (pip install analysis-graph), or pick another interpreter with "Python: Select Interpreter".`
            : `Python (${this.python}) stopped before the graph opened (exit ${code}).\n${text}`));
        }
        if (this.proc === proc) this.proc = null;
      });
    });
    return this.ready;
  }

  stop() {
    if (this.proc) { try { this.proc.stdin.end(); this.proc.kill(); } catch { /* gone */ } }
    this.proc = null;
  }
}

async function pythonFor(uri) {
  const configured = vscode.workspace.getConfiguration("analysisGraph", uri).get("python");
  if (configured) return configured;
  const ext = vscode.extensions.getExtension("ms-python.python");
  if (ext) {
    try {
      const api = ext.isActive ? ext.exports : await ext.activate();
      const env = api?.environments?.getActiveEnvironmentPath?.(uri);
      if (env?.path) return env.path;
      const legacy = api?.settings?.getExecutionDetails?.(uri)?.execCommand?.[0];
      if (legacy) return legacy;
    } catch (err) { output.appendLine(`Python extension: ${err.message}`); }
  }
  return process.platform === "win32" ? "python" : "python3";
}

async function sessionFor(uri, restart = false) {
  let s = sessions.get(uri.fsPath);
  if (s && (restart || !s.proc)) { s.stop(); }
  if (!s || restart || !s.proc) {
    const panels = s ? s.panels : new Set();
    s = new Session(uri.fsPath, await pythonFor(uri));
    s.panels = panels;
    sessions.set(uri.fsPath, s);
    output.appendLine(`Starting ${s.python} for ${uri.fsPath}`);
    s.start().catch(() => {});
  }
  return s;
}

function nonce() { return crypto.randomBytes(16).toString("base64"); }

function shellHtml(webview, frameUrl, n, dark) {
  const csp = [
    "default-src 'none'",
    `style-src ${webview.cspSource} 'unsafe-inline'`,
    `script-src 'nonce-${n}'`,
    "frame-src http: https:",
  ].join("; ");
  return `<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<style>html,body{margin:0;padding:0;height:100%;overflow:hidden}iframe{position:absolute;inset:0;width:100%;height:100%;border:0}
#msg{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;padding:24px;white-space:pre-wrap;text-align:center;font:13px var(--vscode-font-family);color:var(--vscode-descriptionForeground)}
#msg.err{color:var(--vscode-errorForeground)}</style></head>
<body><div id="msg">${frameUrl ? "" : "Starting Python…"}</div>
${frameUrl ? `<iframe id="f" src="${frameUrl}&theme=${dark ? "dark" : "light"}" allow="clipboard-read; clipboard-write"></iframe>` : ""}
<script nonce="${n}">
const vscode = acquireVsCodeApi();
const f = document.getElementById("f");
const isDark = () => document.body.classList.contains("vscode-dark") || document.body.classList.contains("vscode-high-contrast");
function sendTheme() { f?.contentWindow?.postMessage({ type: "ag-theme", dark: isDark() }, "*"); }
new MutationObserver(sendTheme).observe(document.body, { attributes: true, attributeFilter: ["class"] });
f?.addEventListener("load", () => { document.getElementById("msg").textContent = ""; sendTheme(); });
window.addEventListener("message", (e) => {
  if (f && e.source === f.contentWindow && e.data?.source === "analysis-graph") vscode.postMessage(e.data);
});
</script></body></html>`;
}

function errorHtml(webview, text) {
  const n = nonce();
  const esc = text.replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c]));
  return `<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-${n}'">
<style>body{display:flex;align-items:center;justify-content:center;height:100vh;margin:0;font:13px var(--vscode-font-family);color:var(--vscode-errorForeground)}
div{max-width:560px;white-space:pre-wrap;text-align:center}button{margin-top:14px;color:var(--vscode-button-foreground);background:var(--vscode-button-background);border:0;padding:6px 14px;cursor:pointer}</style></head>
<body><div>Couldn't open the graph.\n\n${esc}<br><button id="r">Try again</button></div>
<script nonce="${n}">const v=acquireVsCodeApi();document.getElementById("r").onclick=()=>v.postMessage({type:"ag-retry"});</script></body></html>`;
}

class GraphEditorProvider {
  constructor(context) { this.context = context; this.active = null; }

  openCustomDocument(uri) { return { uri, dispose() {} }; }

  async resolveCustomEditor(document, panel) {
    const uri = document.uri;
    panel.webview.options = { enableScripts: true };
    panel.webview.html = shellHtml(panel.webview, null, nonce(), false);
    const entry = { panel, uri };

    const load = async (restart = false) => {
      const s = await sessionFor(uri, restart);
      s.panels.add(panel);
      try {
        const info = await s.ready;
        const local = vscode.Uri.parse(`http://127.0.0.1:${info.port}/`);
        const external = await vscode.env.asExternalUri(local);
        const base = external.toString(true).replace(/\/?$/, "/");
        const dark = [vscode.ColorThemeKind.Dark, vscode.ColorThemeKind.HighContrast].includes(vscode.window.activeColorTheme.kind);
        panel.webview.html = shellHtml(panel.webview, `${base}?token=${encodeURIComponent(s.token)}&host=vscode`, nonce(), dark);
      } catch (err) {
        panel.webview.html = errorHtml(panel.webview, err.message);
      }
    };
    entry.load = load;

    panel.webview.onDidReceiveMessage(async (msg) => {
      if (msg.type === "ag-retry") return load(true);
      if (msg.type === "ag-open" && msg.path) {
        await vscode.commands.executeCommand("vscode.open", vscode.Uri.file(msg.path), { viewColumn: vscode.ViewColumn.Beside, preview: false });
      } else if (msg.type === "ag-reveal" && msg.path) {
        await vscode.commands.executeCommand("revealInExplorer", vscode.Uri.file(msg.path));
      }
    });
    panel.onDidChangeViewState(() => { if (panel.active) this.active = entry; });
    panel.onDidDispose(() => {
      if (this.active === entry) this.active = null;
      const s = sessions.get(uri.fsPath);
      if (s) {
        s.panels.delete(panel);
        if (!s.panels.size) { s.stop(); sessions.delete(uri.fsPath); }
      }
    });
    this.active = entry;
    await load();
  }
}

function activate(context) {
  output = vscode.window.createOutputChannel("Analysis Graph");
  const provider = new GraphEditorProvider(context);
  context.subscriptions.push(
    output,
    vscode.window.registerCustomEditorProvider(VIEW_TYPE, provider, {
      webviewOptions: { retainContextWhenHidden: true },
      supportsMultipleEditorsPerDocument: true,
    }),
    vscode.commands.registerCommand("analysisGraph.restart", () => provider.active?.load(true)),
    vscode.commands.registerCommand("analysisGraph.openAsText", () => {
      if (provider.active) vscode.commands.executeCommand("vscode.openWith", provider.active.uri, "default");
    }),
    vscode.commands.registerCommand("analysisGraph.new", async (folder) => {
      const dir = folder?.fsPath || vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
      if (!dir) return vscode.window.showErrorMessage("Open a folder first.");
      const name = await vscode.window.showInputBox({ prompt: "Name of the new graph", value: "analysis" });
      if (!name) return;
      const uri = vscode.Uri.file(path.join(dir, name.replace(/(\.graph)?\.json$/, "") + ".graph.json"));
      try { await vscode.workspace.fs.stat(uri); }
      catch { await vscode.workspace.fs.writeFile(uri, Buffer.from(JSON.stringify({ version: 1, nodes: [], edges: [] }, null, 2) + "\n")); }
      await vscode.commands.executeCommand("vscode.openWith", uri, VIEW_TYPE);
    }),
    { dispose() { for (const s of sessions.values()) s.stop(); sessions.clear(); } },
  );
}

function deactivate() { for (const s of sessions.values()) s.stop(); }

module.exports = { activate, deactivate };
