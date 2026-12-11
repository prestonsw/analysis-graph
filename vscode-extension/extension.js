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
const setup = require("./setup");

const VIEW_TYPE = "analysisGraph.canvas";
let output;
let extensionPath;
/** One install at a time per interpreter, however many tabs ask. */
const installs = new Map(); // python -> Promise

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

/** Interpreters set up from a tab this session (a new .venv), by graph folder, in case the setting couldn't be saved. */
const chosenPython = new Map(); // venv dir -> python

async function pythonFor(uri) {
  const configured = vscode.workspace.getConfiguration("analysisGraph", uri).get("python");
  if (configured) return configured;
  const chosen = chosenPython.get(venvDir(uri));
  if (chosen) return chosen;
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

/** Where "Create .venv here" puts it: the workspace folder holding the graph, else its folder. */
function venvDir(uri) {
  return vscode.workspace.getWorkspaceFolder(uri)?.uri.fsPath || path.dirname(uri.fsPath);
}

/**
 * Make `python` (a new .venv) the interpreter for graphs in this folder: our setting, which
 * wins over the Python extension's choice, plus the Python extension so editing the .py
 * files uses it too.
 */
async function usePython(uri, python) {
  const ext = vscode.extensions.getExtension("ms-python.python");
  if (ext) {
    try {
      const api = ext.isActive ? ext.exports : await ext.activate();
      await api?.environments?.updateActiveEnvironmentPath?.(python, vscode.workspace.getWorkspaceFolder(uri)?.uri);
    } catch (err) { output.appendLine(`Python extension: ${err.message}`); }
  }
  // Folder settings first (multi-root workspaces), then the workspace, then the user's
  // settings. A failed write mustn't stop the install: the tab remembers the interpreter
  // for this session anyway (entry.python).
  const config = vscode.workspace.getConfiguration("analysisGraph", uri);
  const targets = vscode.workspace.getWorkspaceFolder(uri)
    ? [vscode.ConfigurationTarget.WorkspaceFolder, vscode.ConfigurationTarget.Workspace]
    : [vscode.ConfigurationTarget.Global];
  for (const target of targets) {
    try { await config.update("python", python, target); return true; }
    catch (err) { output.appendLine(`Couldn't save analysisGraph.python (${err.message})`); }
  }
  return false;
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

function esc(text) {
  return String(text).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

/**
 * The tab's first-run page: what's missing, and buttons to fix it. `buttons` is a list of
 * [action, label]; the first is the primary one. Install progress arrives by postMessage.
 */
function setupHtml(webview, { title, message, buttons, busy = false, error = "" }) {
  const n = nonce();
  const btns = buttons.map(([action, label], i) =>
    `<button data-a="${action}" class="${i ? "sec" : ""}" ${busy ? "disabled" : ""}>${esc(label)}</button>`).join("");
  return `<!doctype html><html><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-${n}'">
<style>body{display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;font:13px var(--vscode-font-family);color:var(--vscode-foreground)}
.box{max-width:600px;padding:24px}h2{font-size:16px;font-weight:600;margin:0 0 10px}
p{white-space:pre-wrap;line-height:1.5;margin:0 0 6px;color:var(--vscode-descriptionForeground)}
.err{color:var(--vscode-errorForeground)}
.row{display:flex;gap:8px;flex-wrap:wrap;margin-top:16px}
button{color:var(--vscode-button-foreground);background:var(--vscode-button-background);border:0;padding:6px 14px;cursor:pointer;font:inherit}
button:hover{background:var(--vscode-button-hoverBackground)}
button.sec{color:var(--vscode-button-secondaryForeground);background:var(--vscode-button-secondaryBackground)}
button:disabled{opacity:.5;cursor:default}
#log{margin-top:14px;font:12px var(--vscode-editor-font-family);color:var(--vscode-descriptionForeground);white-space:pre-wrap;word-break:break-all;min-height:1.4em}</style></head>
<body><div class="box"><h2>${esc(title)}</h2><p>${esc(message)}</p>${error ? `<p class="err">${esc(error)}</p>` : ""}
<div class="row">${btns}</div><div id="log">${busy ? "Starting…" : ""}</div></div>
<script nonce="${n}">
const v = acquireVsCodeApi();
for (const b of document.querySelectorAll("button")) b.onclick = () => {
  for (const x of document.querySelectorAll("button")) x.disabled = true;
  v.postMessage({ type: "ag-setup", action: b.dataset.a });
};
window.addEventListener("message", (e) => {
  if (e.data?.type === "ag-setup-log") document.getElementById("log").textContent = e.data.line;
});
</script></body></html>`;
}

class GraphEditorProvider {
  constructor(context) { this.context = context; this.active = null; this.entries = new Set(); }

  openCustomDocument(uri) { return { uri, dispose() {} }; }

  async resolveCustomEditor(document, panel) {
    const uri = document.uri;
    panel.webview.options = { enableScripts: true };
    panel.webview.html = shellHtml(panel.webview, null, nonce(), false);
    const entry = { panel, uri };

    const load = async (restart = false) => {
      const running = sessions.get(uri.fsPath);
      if (restart || !running?.proc) {
        // Check the interpreter before starting Python, so a missing package shows a
        // one-click fix instead of an import error.
        const python = await pythonFor(uri);
        const wheel = setup.bundledWheel(extensionPath);
        const st = await setup.probe(python, path.dirname(uri.fsPath), wheel?.version);
        entry.python = python;
        entry.check = st;
        if (!st.ok) { output.appendLine(`Setup needed for ${python}: ${st.reason}`); return showSetup(); }
      }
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

    const showSetup = (error = "", errorKind = "") => {
      const st = entry.check;
      const pick = ["pick", "Pick another interpreter"];
      let title, buttons;
      if (st.reason === "no-python") {
        title = "Python not found";
        buttons = [pick, ["get-python", "Get Python"], ["log", "Show log"]];
      } else if (st.reason === "old-python") {
        title = "This Python is too old";
        buttons = [pick, ["get-python", "Get Python"]];
      } else {
        title = st.reason === "outdated" ? "Update Analysis Graph's Python package" : "One more step: install Analysis Graph's Python package";
        buttons = [["install", st.reason === "outdated" ? "Update" : "Install"], pick];
        if (errorKind === "managed") buttons.unshift(["venv", "Create .venv here and install"]);
        if (error) buttons.push(["log", "Show log"]);
      }
      panel.webview.html = setupHtml(panel.webview, { title, message: st.message, buttons, error });
    };

    const runInstall = async (action) => {
      const log = (line) => {
        output.appendLine(line);
        for (const e of this.entries) if (e.uri.fsPath === uri.fsPath || e.python === entry.python) {
          e.panel.webview.postMessage({ type: "ag-setup-log", line });
        }
      };
      const wheel = setup.bundledWheel(extensionPath);
      let python = entry.python;
      const key = action === "venv" ? `venv:${venvDir(uri)}` : python;
      // Show the progress page before pip starts, so its first lines aren't sent to the old page.
      panel.webview.html = setupHtml(panel.webview, { title: "Installing…", message: "Output is also in the Analysis Graph output panel.", buttons: [], busy: true });
      if (!installs.has(key)) {
        installs.set(key, vscode.window.withProgress(
          { location: vscode.ProgressLocation.Notification, title: "Analysis Graph" },
          async (progress) => {
            if (action === "venv") {
              progress.report({ message: "Creating a virtual environment…" });
              const v = await setup.createVenv(python, venvDir(uri), log);
              if (!v.ok) return { ok: false, kind: "other", message: v.message };
              python = v.python;
              chosenPython.set(venvDir(uri), python);
              await usePython(uri, python);
            }
            progress.report({ message: `Installing into ${python}…` });
            return { ...(await setup.install(python, { wheel, cwd: path.dirname(uri.fsPath), log })), python };
          }).finally(() => installs.delete(key)));
      }
      const result = await installs.get(key).catch((err) => ({ ok: false, kind: "other", message: err.message }));
      if (!result.ok) {
        output.appendLine(`Install failed: ${result.message}`);
        if (result.kind === "managed" && action !== "venv") return showSetup(result.message, "managed");
        return showSetup(result.message, result.kind);
      }
      output.appendLine(`Installed analysis-graph into ${result.python}`);
      vscode.window.showInformationMessage(`Analysis Graph is ready (installed into ${result.python}).`);
      // Every tab waiting on this interpreter can open now.
      for (const e of [...this.entries]) if (e === entry || (e.check && !e.check.ok)) e.load(true);
    };

    const onSetupAction = async (action) => {
      if (action === "install" || action === "venv") return runInstall(action);
      if (action === "pick") {
        const hasPython = vscode.extensions.getExtension("ms-python.python");
        if (hasPython) await vscode.commands.executeCommand("python.setInterpreter");
        else await vscode.commands.executeCommand("workbench.action.openSettings", "analysisGraph.python");
        return load(true);
      }
      if (action === "get-python") {
        await vscode.env.openExternal(vscode.Uri.parse("https://www.python.org/downloads/"));
        return showSetup();
      }
      if (action === "log") { output.show(true); return showSetup(); }
    };

    panel.webview.onDidReceiveMessage(async (msg) => {
      if (msg.type === "ag-retry") return load(true);
      if (msg.type === "ag-setup") return onSetupAction(msg.action);
      if (msg.type === "ag-open" && msg.path) {
        await vscode.commands.executeCommand("vscode.open", vscode.Uri.file(msg.path), { viewColumn: vscode.ViewColumn.Beside, preview: false });
      } else if (msg.type === "ag-reveal" && msg.path) {
        await vscode.commands.executeCommand("revealInExplorer", vscode.Uri.file(msg.path));
      } else if (msg.type === "ag-copy" && typeof msg.text === "string") {
        await vscode.env.clipboard.writeText(msg.text);
      }
    });
    panel.onDidChangeViewState(() => { if (panel.active) this.active = entry; });
    panel.onDidDispose(() => {
      this.entries.delete(entry);
      if (this.active === entry) this.active = null;
      const s = sessions.get(uri.fsPath);
      if (s) {
        s.panels.delete(panel);
        if (!s.panels.size) { s.stop(); sessions.delete(uri.fsPath); }
      }
    });
    this.active = entry;
    this.entries.add(entry);
    await load();
  }
}

function activate(context) {
  output = vscode.window.createOutputChannel("Analysis Graph");
  extensionPath = context.extensionPath;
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
