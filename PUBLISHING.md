# Publishing

Both pieces are ready to publish; what's missing is accounts only you can create. Once
they're up, setup for anyone is: search "Analysis Graph" in VS Code's Extensions view,
click **Install**, open a graph, click **Install** once more in the tab.

Keep the version the same in `pyproject.toml`, `src/analysis_graph/__init__.py` and
`vscode-extension/package.json` (the packaging script refuses to build if the first and
last differ). The extension installs the Python package it carries, and asks people to
update when their installed package is older than it.

## Before the first release

- **README images.** `README.md` points at `docs/*.png` with relative paths, which PyPI
  can't show. Once there's a public repository, change them to full
  `https://raw.githubusercontent.com/...` links.
- **Author.** Add `authors = [{ name = "Your Name" }]` under `[project]` in
  `pyproject.toml` if you want your name on PyPI.

## VS Code Marketplace

1. Sign in at <https://marketplace.visualstudio.com/manage> with a Microsoft account and
   create a publisher. Its ID must match `"publisher"` in `vscode-extension/package.json`
   (now `prestonsw`; change one or the other).
2. Create a Personal Access Token in Azure DevOps (<https://dev.azure.com>, User settings ▸
   Personal access tokens) with **Organization: All accessible organizations** and scope
   **Marketplace ▸ Manage**.
3. Package and publish:

   ```bash
   cd vscode-extension
   npm install
   npx vsce login prestonsw          # paste the token
   npx vsce publish                  # builds the wheel, bundles it, uploads
   ```

   Or upload the `.vsix` from `npx vsce package` by hand on the publisher page.

Optionally publish to Open VSX too (used by VSCodium, Cursor, code-server):
`npx ovsx publish analysis-graph-<version>.vsix -p <token>` with a token from
<https://open-vsx.org>.

## PyPI

1. Create accounts on <https://pypi.org> and (to practice) <https://test.pypi.org>, turn
   on two-factor auth, and make an API token.
2. Build and upload:

   ```bash
   pip install build twine
   python -m build                   # dist/analysis_graph-<version>.tar.gz and .whl
   twine upload --repository testpypi dist/*    # try it first
   twine upload dist/*
   ```

3. Check it: `pip install analysis-graph` in a fresh venv, then
   `analysis-graph open examples/demo.graph.json`.

The name `analysis-graph` must still be free on PyPI when you publish; if it's taken,
change `name` in `pyproject.toml` (the import name `analysis_graph` can stay) and the
fallback in `vscode-extension/setup.js`, which installs `analysis-graph` from PyPI when
no wheel is bundled.

## Each release

1. Bump the version in the three places above and merge to `main`.
2. Once the tests pass there, `.github/workflows/release.yml` builds the `.vsix`, tags the
   commit `vX.Y.Z` and creates a GitHub release with the `.vsix` attached (also as
   `analysis-graph.vsix`, which the README's download link points at). If the
   `VSCE_PAT` secret exists it publishes the same `.vsix` to the Marketplace too.
3. PyPI is still by hand: `python -m build && twine upload dist/*`.

To have the workflow publish to the Marketplace, after creating the publisher and token
above add the token as a repository secret named `VSCE_PAT` (Settings ▸ Secrets and
variables ▸ Actions). If your publisher ID isn't `prestonsw`, either change `"publisher"`
in `vscode-extension/package.json` or add a repository variable `VSCE_PUBLISHER` with the
ID. Run it again for an existing version from Actions ▸ release ▸ Run workflow after
deleting that version's release and tag.
