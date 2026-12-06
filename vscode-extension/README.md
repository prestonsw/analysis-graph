# Analysis Graph for VS Code

Wire Python files together on a graph-paper canvas. Each card is a `.py` file whose
`run(...)` function is a step; drag a wire from one card's output to another's input and
the data flows along it. Think of it as a notebook that branches, laid out so you can see
how the pieces connect.

## Getting started

1. Open a folder and double-click any `*.graph.json` file, or right-click a folder ▸
   **New Analysis Graph**.
2. The first time, the tab asks to install Analysis Graph's Python package into your
   interpreter. Click **Install**. That's it.
3. Drag `.py` files from the Explorer onto the grid (hold **Shift** while dropping), wire
   them up, and press **Run all**.

Steps run in the interpreter picked with **Python: Select Interpreter**, or the
`analysisGraph.python` setting. The package installs from a copy inside the extension,
so it doesn't need PyPI; pip still downloads its dependencies (tornado, anywidget) if
they're missing. For a system Python that won't accept packages (Homebrew, apt), the tab
offers **Create .venv here and install**, and uses that `.venv` from then on.

## In the tab

- **Restart Python** and **Open Graph File as Text** are in the tab's title bar.
- Right-click a card for **Open in editor** (opens the `.py` beside the canvas).
- Python's output and errors are in the **Analysis Graph** output panel.

The same canvas also runs in JupyterLab and in notebooks (`pip install analysis-graph`).
