// Tests for the first-run setup (no VS Code needed): node --test test/*.test.js
// Set AG_TEST_INSTALL=1 to also create a fresh venv and install the bundled wheel into it
// (needs the wheel in python/ and network access for tornado/anywidget).

const test = require("node:test");
const assert = require("node:assert");
const fs = require("fs");
const os = require("os");
const path = require("path");
const cp = require("child_process");
const setup = require("../setup");

const PY = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");
const ext = path.resolve(__dirname, "..");

test("compareVersions", () => {
  assert.equal(setup.compareVersions("0.2.0", "0.1.9"), 1);
  assert.equal(setup.compareVersions("0.1.0", "0.2.0"), -1);
  assert.equal(setup.compareVersions("0.2", "0.2.0"), 0);
  assert.equal(setup.compareVersions("3.10.1", "3.9"), 1);
});

test("explainPipFailure picks the right fix", () => {
  assert.equal(setup.explainPipFailure("error: externally-managed-environment\n...").kind, "managed");
  assert.equal(setup.explainPipFailure("ERROR: Could not install packages due to an OSError: [Errno 13] Permission denied").kind, "managed");
  assert.equal(setup.explainPipFailure("ERROR: Could not find a version that satisfies the requirement tornado>=6.1").kind, "network");
  const other = setup.explainPipFailure("line1\nERROR: something odd happened");
  assert.equal(other.kind, "other");
  assert.match(other.message, /something odd/);
});

test("probe: no such python", async () => {
  const st = await setup.probe("/nonexistent/python3", os.tmpdir(), "0.2.0");
  assert.equal(st.ok, false);
  assert.equal(st.reason, "no-python");
  assert.match(st.message, /Couldn't find Python/);
});

test("probe: python without the package", async () => {
  // -I-like isolation: a PYTHONPATH that can't see analysis_graph, run in an empty dir.
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ag-probe-"));
  const r = cp.spawnSync(PY, ["-c", "import importlib.util,sys;sys.exit(0 if importlib.util.find_spec('analysis_graph') else 1)"], { cwd: dir });
  if (r.status === 0) return; // installed in this interpreter; covered by the venv test
  const st = await setup.probe(PY, dir, "0.2.0");
  assert.equal(st.ok, false);
  assert.equal(st.reason, "missing");
});

test("bundledWheel reads the version from the file name", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ag-ext-"));
  assert.equal(setup.bundledWheel(dir), null);
  fs.mkdirSync(path.join(dir, "python"));
  fs.writeFileSync(path.join(dir, "python", "analysis_graph-1.2.3-py3-none-any.whl"), "");
  assert.deepEqual(setup.bundledWheel(dir).version, "1.2.3");
});

test("fresh venv: missing -> install bundled wheel -> ok; older version -> outdated", { skip: !process.env.AG_TEST_INSTALL }, async () => {
  const wheel = setup.bundledWheel(ext);
  assert.ok(wheel, "run node scripts/bundle-wheel.js first");
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ag-venv-"));
  const lines = [];
  const v = await setup.createVenv(PY, dir, (l) => lines.push(l));
  assert.ok(v.ok, v.message);

  let st = await setup.probe(v.python, dir, wheel.version);
  assert.equal(st.reason, "missing");

  const r = await setup.install(v.python, { wheel, cwd: dir, log: (l) => lines.push(l) });
  assert.ok(r.ok, r.message);
  st = await setup.probe(v.python, dir, wheel.version);
  assert.ok(st.ok, st.message);
  assert.equal(st.info.version, wheel.version);

  // The installed package actually serves a graph.
  const graph = path.join(dir, "t.graph.json");
  const proc = cp.spawn(v.python, ["-m", "analysis_graph", "serve", graph, "--port", "0", "--exit-on-stdin-close"], { cwd: dir });
  let timer;
  const ready = await new Promise((resolve, reject) => {
    let buf = "";
    proc.stdout.on("data", (c) => { buf += c; const m = buf.split("\n").find((l) => l.includes('"ready"')); if (m) resolve(JSON.parse(m)); });
    proc.on("exit", (code) => reject(new Error(`serve exited ${code}`)));
    timer = setTimeout(() => reject(new Error("serve timed out")), 30000);
  }).finally(() => clearTimeout(timer));
  assert.ok(ready.port > 0);
  proc.removeAllListeners("exit"); proc.stdin.end(); proc.kill();

  // A newer extension than the installed package asks for an update.
  st = await setup.probe(v.python, dir, "99.0.0");
  assert.equal(st.reason, "outdated");
});

test("system-managed Python: install fails with the venv fix offered", { skip: process.platform === "win32" }, async () => {
  // A stand-in interpreter that answers like Homebrew/Debian Python's pip does.
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ag-fake-"));
  const fake = path.join(dir, "python");
  fs.writeFileSync(fake, `#!/bin/sh
echo "error: externally-managed-environment" >&2
echo "This environment is externally managed" >&2
exit 1
`, { mode: 0o755 });
  const r = await setup.install(fake, { wheel: null, cwd: dir, log: () => {} });
  assert.equal(r.ok, false);
  assert.equal(r.kind, "managed");
  assert.match(r.message, /virtual environment/);
});

test("Python without pip: tries ensurepip, then offers a venv", { skip: process.platform === "win32" }, async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ag-fake-"));
  const fake = path.join(dir, "python");
  fs.writeFileSync(fake, `#!/bin/sh
echo "$@" >> "${dir}/calls"
if [ "$2" = "pip" ]; then echo "/usr/bin/python: No module named pip" >&2; fi
exit 1
`, { mode: 0o755 });
  const r = await setup.install(fake, { wheel: null, cwd: dir, log: () => {} });
  assert.equal(r.kind, "managed");
  assert.match(fs.readFileSync(path.join(dir, "calls"), "utf8"), /-m ensurepip --upgrade/);
});
