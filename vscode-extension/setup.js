// First-run setup: make sure the chosen Python has the analysis-graph package, and
// install it with one click if it doesn't.
//
// The extension ships the package as a wheel in python/ (put there by
// scripts/bundle-wheel.js when the .vsix is built), so installing doesn't need PyPI.
// pip still fetches the package's own dependencies (tornado, anywidget) if they're
// missing. Without a bundled wheel (running from a checkout), it installs from PyPI.

const cp = require("child_process");
const fs = require("fs");
const path = require("path");

const MIN_PYTHON = [3, 9];

// Prints what we need to know about an interpreter, without importing the package
// (so a broken install still reports its version instead of crashing the probe).
const PROBE = `
import json, sys
info = {"python": list(sys.version_info[:3]), "executable": sys.executable,
        "found": False, "version": None, "pip": False}
try:
    import importlib.util
    info["found"] = importlib.util.find_spec("analysis_graph") is not None
    info["pip"] = importlib.util.find_spec("pip") is not None
except Exception:
    pass
try:
    from importlib.metadata import version
    info["version"] = version("analysis-graph")
except Exception:
    pass
print(json.dumps(info))
`;

/** The wheel bundled in the extension, or null when running from a checkout. */
function bundledWheel(extensionPath) {
  const dir = path.join(extensionPath, "python");
  let files = [];
  try { files = fs.readdirSync(dir); } catch { return null; }
  const whl = files.find((f) => /^analysis_graph-.+\.whl$/.test(f));
  if (!whl) return null;
  return { path: path.join(dir, whl), version: whl.split("-")[1] };
}

function parseVersion(v) {
  return String(v || "").split(/[.+-]/).map((p) => parseInt(p, 10)).filter((n) => !Number.isNaN(n));
}

/** -1, 0, 1 like a comparator; compares numeric parts only (0.2.0 > 0.1.9). */
function compareVersions(a, b) {
  const x = parseVersion(a), y = parseVersion(b);
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    const d = (x[i] || 0) - (y[i] || 0);
    if (d) return d < 0 ? -1 : 1;
  }
  return 0;
}

function run(cmd, args, { cwd, onLine, timeout = 0 } = {}) {
  return new Promise((resolve) => {
    let out = "";
    let proc;
    try {
      proc = cp.spawn(cmd, args, { cwd, env: { ...process.env, PYTHONUNBUFFERED: "1", PIP_DISABLE_PIP_VERSION_CHECK: "1" } });
    } catch (err) { return resolve({ code: null, out: "", error: err }); }
    let timer = timeout ? setTimeout(() => { try { proc.kill(); } catch { /* gone */ } }, timeout) : null;
    let partial = "";
    const onData = (chunk) => {
      const text = chunk.toString();
      out += text;
      if (!onLine) return;
      partial += text;
      const lines = partial.split(/\r?\n/);
      partial = lines.pop();
      for (const l of lines) if (l.trim()) onLine(l);
    };
    proc.stdout.on("data", onData);
    proc.stderr.on("data", onData);
    proc.on("error", (error) => { if (timer) clearTimeout(timer); timer = null; resolve({ code: null, out, error }); });
    proc.on("close", (code) => { if (timer) clearTimeout(timer); if (partial.trim() && onLine) onLine(partial); resolve({ code, out }); });
  });
}

/**
 * Check an interpreter. Returns {ok: true, info} when it can run graphs, otherwise
 * {ok: false, reason, message, info} where reason is one of
 * "no-python" | "old-python" | "missing" | "outdated".
 */
async function probe(python, cwd, wanted) {
  const r = await run(python, ["-c", PROBE], { cwd, timeout: 30000 });
  if (r.error || r.code !== 0) {
    const notFound = r.error && r.error.code === "ENOENT";
    return {
      ok: false, reason: "no-python", info: null,
      message: notFound
        ? `Couldn't find Python at "${python}".`
        : `Couldn't run Python at "${python}".\n${(r.error ? r.error.message : r.out).trim().split("\n").slice(-6).join("\n")}`,
    };
  }
  let info;
  try { info = JSON.parse(r.out.trim().split("\n").pop()); }
  catch { return { ok: false, reason: "no-python", info: null, message: `"${python}" didn't answer like Python does.\n${r.out.slice(-400)}` }; }
  const pv = info.python.join(".");
  if (compareVersions(pv, MIN_PYTHON.join(".")) < 0) {
    return { ok: false, reason: "old-python", info, message: `This is Python ${pv}. Analysis Graph needs Python ${MIN_PYTHON.join(".")} or newer.` };
  }
  if (!info.found) {
    return { ok: false, reason: "missing", info, message: `Analysis Graph needs its Python package in the interpreter that runs your steps:\n${info.executable} (Python ${pv})` };
  }
  if (wanted && info.version && compareVersions(info.version, wanted) < 0) {
    return { ok: false, reason: "outdated", info, message: `This interpreter has analysis-graph ${info.version}; this version of the extension needs ${wanted}.\n${info.executable} (Python ${pv})` };
  }
  return { ok: true, info };
}

/** Turn pip's output into a sentence a person can act on. `kind` drives which buttons to offer. */
function explainPipFailure(out) {
  if (/externally-managed-environment/i.test(out)) {
    return { kind: "managed", message: "This Python is managed by your system (Homebrew, apt, …), which doesn't allow installing packages into it. A virtual environment for this folder avoids that." };
  }
  if (/Permission denied|EACCES|access is denied|\[WinError 5\]/i.test(out)) {
    return { kind: "managed", message: "pip doesn't have permission to install into this Python. A virtual environment for this folder avoids that." };
  }
  if (/No matching distribution|Could not find a version|Failed to establish a new connection|ConnectionError|ProxyError|SSLError|Temporary failure in name resolution|getaddrinfo failed|timed out/i.test(out)) {
    return { kind: "network", message: "pip couldn't download what it needs (the package's dependencies, tornado and anywidget). Check the internet connection or proxy settings, then try again." };
  }
  if (/No module named pip/i.test(out)) {
    return { kind: "no-pip", message: "This Python doesn't have pip." };
  }
  const tail = out.trim().split(/\r?\n/).filter((l) => l.trim()).slice(-8).join("\n");
  return { kind: "other", message: `pip stopped with an error:\n${tail}` };
}

/**
 * Install (or upgrade) analysis-graph into `python`. `log(line)` gets pip's output as it
 * runs. Resolves {ok: true} or {ok: false, kind, message}.
 */
async function install(python, { wheel, cwd, log }) {
  const target = wheel ? wheel.path : "analysis-graph";
  log(`$ ${python} -m pip install --upgrade ${target}`);
  let r = await run(python, ["-m", "pip", "install", "--upgrade", target], { cwd, onLine: log });
  if (r.error) return { ok: false, kind: "other", message: `Couldn't run ${python}: ${r.error.message}` };
  if (r.code !== 0 && /No module named pip/i.test(r.out)) {
    log("pip is missing; trying to add it with ensurepip");
    const e = await run(python, ["-m", "ensurepip", "--upgrade"], { cwd, onLine: log });
    if (e.code !== 0) {
      return { ok: false, kind: "managed", message: "This Python doesn't have pip, and it couldn't be added. A virtual environment for this folder will have it." };
    }
    r = await run(python, ["-m", "pip", "install", "--upgrade", target], { cwd, onLine: log });
  }
  if (r.code === 0) return { ok: true };
  return { ok: false, ...explainPipFailure(r.out) };
}

function venvPython(dir) {
  return process.platform === "win32" ? path.join(dir, ".venv", "Scripts", "python.exe") : path.join(dir, ".venv", "bin", "python");
}

/** Create (or reuse) `<dir>/.venv` with `basePython`. Resolves {ok, python, message}. */
async function createVenv(basePython, dir, log) {
  const py = venvPython(dir);
  if (fs.existsSync(py)) { log(`Using the existing ${path.join(dir, ".venv")}`); return { ok: true, python: py }; }
  log(`$ ${basePython} -m venv ${path.join(dir, ".venv")}`);
  const r = await run(basePython, ["-m", "venv", ".venv"], { cwd: dir, onLine: log });
  if (r.code === 0 && fs.existsSync(py)) return { ok: true, python: py };
  const hint = /ensurepip is not available|python3-venv/i.test(r.out)
    ? "\nOn Debian/Ubuntu, install it with: sudo apt install python3-venv"
    : "";
  return { ok: false, message: `Couldn't create a virtual environment in ${dir}.${hint}\n${r.out.trim().split("\n").slice(-4).join("\n")}` };
}

module.exports = { probe, install, createVenv, bundledWheel, compareVersions, explainPipFailure, venvPython, PROBE };
