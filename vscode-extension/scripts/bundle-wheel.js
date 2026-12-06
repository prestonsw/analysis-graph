// Build the analysis-graph wheel from this repository and put it in python/, so the
// .vsix can install the package without PyPI. Runs automatically before `vsce package`
// and `vsce publish` (the vscode:prepublish script).
//
//   PYTHON=/path/to/python node scripts/bundle-wheel.js

const cp = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");

const ext = path.resolve(__dirname, "..");
const repo = path.resolve(ext, "..");
const outDir = path.join(ext, "python");
const python = process.env.PYTHON || (process.platform === "win32" ? "python" : "python3");

const extVersion = require(path.join(ext, "package.json")).version;
const pyVersion = /^version\s*=\s*"([^"]+)"/m.exec(fs.readFileSync(path.join(repo, "pyproject.toml"), "utf8"))?.[1];
if (pyVersion !== extVersion) {
  console.error(`Version mismatch: pyproject.toml has ${pyVersion}, vscode-extension/package.json has ${extVersion}. Keep them the same.`);
  process.exit(1);
}

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "ag-wheel-"));
const r = cp.spawnSync(python, ["-m", "pip", "wheel", repo, "--no-deps", "--quiet", "-w", tmp], { stdio: "inherit" });
if (r.status !== 0) { console.error(`Building the wheel with ${python} failed.`); process.exit(1); }
const whl = fs.readdirSync(tmp).find((f) => /^analysis_graph-.+\.whl$/.test(f));
if (!whl || whl.split("-")[1] !== extVersion) { console.error(`Expected analysis_graph-${extVersion}-*.whl, got ${whl}`); process.exit(1); }

fs.mkdirSync(outDir, { recursive: true });
for (const f of fs.readdirSync(outDir)) if (f.endsWith(".whl")) fs.rmSync(path.join(outDir, f));
fs.copyFileSync(path.join(tmp, whl), path.join(outDir, whl));
fs.rmSync(tmp, { recursive: true, force: true });
console.log(`Bundled python/${whl}`);
