// Drives the real extension.js against a stand-in `vscode` module: open a graph whose
// interpreter lacks the package, see the setup page, press Install, see the canvas.
// Needs the wheel in python/ and network for dependencies: AG_TEST_INSTALL=1.

const test = require("node:test");
const assert = require("node:assert");
const Module = require("module");
const fs = require("fs");
const os = require("os");
const path = require("path");
const cp = require("child_process");

const ext = path.resolve(__dirname, "..");
const PY = process.env.PYTHON || "python3";

function fakeVscode(settings) {
  const commands = new Map();
  const shown = [];
  let provider;
  return {
    shown, commands, get provider() { return provider; },
    api: {
      Uri: { file: (p) => ({ fsPath: p, toString: () => `file://${p}` }), parse: (s) => ({ toString: () => s }) },
      ViewColumn: { Beside: 2 }, ColorThemeKind: { Dark: 2, HighContrast: 3 }, ProgressLocation: { Notification: 15 },
      ConfigurationTarget: { Global: 1, Workspace: 2, WorkspaceFolder: 3 },
      window: {
        createOutputChannel: () => ({ appendLine: (l) => process.env.AG_VERBOSE && console.log("  out:", l), show() {}, dispose() {} }),
        registerCustomEditorProvider: (_t, p) => { provider = p; return { dispose() {} }; },
        withProgress: (_o, fn) => fn({ report() {} }),
        showInformationMessage: (m) => shown.push(m), showErrorMessage: (m) => shown.push(m),
        activeColorTheme: { kind: 1 },
      },
      workspace: {
        getConfiguration: () => ({ get: (k) => settings[k], update: async (k, v) => { settings[k] = v; } }),
        getWorkspaceFolder: () => undefined, fs: {},
      },
      extensions: { getExtension: () => undefined },
      commands: { registerCommand: (n, f) => { commands.set(n, f); return { dispose() {} }; }, executeCommand: async () => {} },
      env: { asExternalUri: async (u) => u, openExternal: async () => true },
    },
  };
}

function fakePanel() {
  const listeners = { msg: [], dispose: [] };
  const panel = {
    active: true, posted: [], htmls: [],
    webview: {
      options: {}, cspSource: "vscode-resource:",
      set html(h) { panel.htmls.push(h); }, get html() { return panel.htmls.at(-1); },
      onDidReceiveMessage: (f) => listeners.msg.push(f),
      postMessage: (m) => { panel.posted.push(m); return Promise.resolve(true); },
    },
    onDidChangeViewState() {}, onDidDispose: (f) => listeners.dispose.push(f),
    send: (m) => Promise.all(listeners.msg.map((f) => f(m))),
    dispose: () => listeners.dispose.forEach((f) => f()),
  };
  return panel;
}

test("open graph -> Install -> canvas", { skip: !process.env.AG_TEST_INSTALL }, async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ag-ext-"));
  cp.execFileSync(PY, ["-m", "venv", path.join(dir, "venv")]);
  const python = path.join(dir, "venv", "bin", "python");
  const graph = path.join(dir, "demo.graph.json");
  fs.writeFileSync(graph, JSON.stringify({ version: 1, nodes: [], edges: [] }));

  const vs = fakeVscode({ python });
  const orig = Module._load;
  Module._load = function (req, ...rest) { return req === "vscode" ? vs.api : orig.call(this, req, ...rest); };
  const extension = require(path.join(ext, "extension.js"));
  Module._load = orig;
  extension.activate({ extensionPath: ext, subscriptions: [] });

  const panel = fakePanel();
  await vs.provider.resolveCustomEditor({ uri: vs.api.Uri.file(graph) }, panel);
  assert.match(panel.webview.html, /One more step: install Analysis Graph/);
  assert.match(panel.webview.html, /data-a="install"/);
  assert.ok(panel.webview.html.includes(fs.realpathSync(path.join(dir, "venv"))) || panel.webview.html.includes(path.join(dir, "venv")));

  await panel.send({ type: "ag-setup", action: "install" });
  assert.ok(panel.htmls.some((h) => h.includes("Installing…")), "shows progress");
  assert.ok(panel.posted.some((m) => m.type === "ag-setup-log" && /pip install/.test(m.line)), "streams pip output");
  // load(true) after install runs asynchronously; wait for the canvas frame.
  for (let i = 0; i < 100 && !/<iframe id="f" src="http:\/\/127\.0\.0\.1:\d+/.test(panel.webview.html); i++) await new Promise((r) => setTimeout(r, 100));
  assert.match(panel.webview.html, /<iframe id="f" src="http:\/\/127\.0\.0\.1:\d+\/\?token=/);
  assert.ok(vs.shown.some((m) => /Analysis Graph is ready/.test(m)));

  // Restart re-checks and goes straight to the canvas now.
  await vs.commands.get("analysisGraph.restart")();
  assert.match(panel.webview.html, /<iframe id="f"/);
  panel.dispose();
  extension.deactivate();
});

test("missing Python shows a fix, not a crash", async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ag-ext-"));
  const graph = path.join(dir, "x.graph.json");
  fs.writeFileSync(graph, "{}");
  const vs = fakeVscode({ python: "/nonexistent/python3" });
  const orig = Module._load;
  Module._load = function (req, ...rest) { return req === "vscode" ? vs.api : orig.call(this, req, ...rest); };
  delete require.cache[path.join(ext, "extension.js")];
  const extension = require(path.join(ext, "extension.js"));
  Module._load = orig;
  extension.activate({ extensionPath: ext, subscriptions: [] });
  const panel = fakePanel();
  await vs.provider.resolveCustomEditor({ uri: vs.api.Uri.file(graph) }, panel);
  assert.match(panel.webview.html, /Python not found/);
  assert.match(panel.webview.html, /data-a="pick"/);
  panel.dispose();
});

test("Create .venv here still opens the canvas when the setting can't be saved", { skip: !process.env.AG_TEST_INSTALL }, async () => {
  // VS Code refuses some settings writes (e.g. a setting without folder scope written to
  // folder settings). That used to leave the tab on "Installing…" forever.
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ag-ext-"));
  const graph = path.join(dir, "demo.graph.json");
  fs.writeFileSync(graph, JSON.stringify({ version: 1, nodes: [], edges: [] }));
  const vs = fakeVscode({});
  vs.api.workspace.getConfiguration = () => ({ get: () => undefined, update: async () => { throw new Error("Unable to write to Folder Settings"); } });
  vs.api.workspace.getWorkspaceFolder = () => ({ uri: { fsPath: dir } });
  const orig = Module._load;
  Module._load = function (req, ...rest) { return req === "vscode" ? vs.api : orig.call(this, req, ...rest); };
  delete require.cache[path.join(ext, "extension.js")];
  const extension = require(path.join(ext, "extension.js"));
  Module._load = orig;
  extension.activate({ extensionPath: ext, subscriptions: [] });

  const panel = fakePanel();
  await vs.provider.resolveCustomEditor({ uri: vs.api.Uri.file(graph) }, panel);
  await panel.send({ type: "ag-setup", action: "venv" });
  for (let i = 0; i < 100 && !/<iframe id="f" src="http:\/\/127\.0\.0\.1:\d+/.test(panel.webview.html); i++) await new Promise((r) => setTimeout(r, 100));
  assert.match(panel.webview.html, /<iframe id="f" src="http:\/\/127\.0\.0\.1:\d+\/\?token=/);
  assert.ok(fs.existsSync(path.join(dir, ".venv")));
  assert.ok(vs.shown.some((m) => m.includes(path.join(dir, ".venv"))));
  panel.dispose();
  extension.deactivate();
});
