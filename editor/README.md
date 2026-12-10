# The side panel's code editor

[CodeMirror 6](https://codemirror.net/) with Python and SQL, bundled into one offline file,
`src/analysis_graph/static/codemirror.js`, which is committed so the Python package needs no
JavaScript build. To change it, edit `index.js` here, then:

```sh
cd editor
npm ci
npm run build
```

`widget.py` puts `codemirror.js` in front of `widget.js` for notebooks, and `tab.js` loads it
before `widget.js` in the canvas tab (JupyterLab, VS Code, browser). If it is missing,
`widget.js` falls back to its simple built-in editor.
