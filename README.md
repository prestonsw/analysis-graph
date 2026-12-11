# analysis-graph

Wire Python files together on a graph-paper canvas: in its own JupyterLab or VS Code tab,
or right inside a notebook.

Each node on the grid is an ordinary `.py` file. Its `run(...)` parameters become input
ports, and whatever it returns becomes output ports. Connect an output to an input and the
value flows downstream. Branch freely: one result can feed many steps, and only the parts
of the graph you changed re-run. Think of it as a notebook that can fork, laid out so you
can see how the analysis fits together.

Open a `.graph.json` file and the canvas fills its own tab in **JupyterLab** or
**VS Code**, with a Python process behind it running the steps (see
[Its own tab](#its-own-tab)). It also works as the output of a notebook cell anywhere
Jupyter widgets do (JupyterLab, Notebook, VS Code notebooks, Colab).

![canvas](docs/canvas.png)

## Install

**1. The Python package** (Python 3.9+), into the environment that will run your steps:

```bash
pip install git+https://github.com/prestonsw/analysis-graph
```

To work on the code itself, clone the repository and `pip install -e ".[dev,examples]"`.

**2. The VS Code extension** (optional, for opening `.graph.json` files in their own tab):
download [`analysis-graph.vsix`](https://github.com/prestonsw/analysis-graph/releases/latest/download/analysis-graph.vsix) (always the newest
[release](https://github.com/prestonsw/analysis-graph/releases/latest)), then in VS Code
open **Extensions ▸ ⋯ ▸ Install from VSIX…** and pick the file. Or from a terminal:

```bash
code --install-extension analysis-graph.vsix
```

The extension carries its own copy of the Python package, so if you skip step 1 the tab
offers a one-click **Install** into your selected interpreter.

**3. JupyterLab** needs nothing extra: after step 1, restart JupyterLab and `.graph.json`
files open in their own tab.

**Try it:** `analysis-graph open examples/demo.graph.json` (from a clone) opens the demo
graph in your browser.

VS Code notebooks need only the Python and Jupyter extensions. Open a `.ipynb`, pick a kernel that
has `analysis-graph` installed, and run the cell. To drop a `.py` file from VS Code's
Explorer (or from your computer) onto the grid, hold **Shift** as you drop: without it,
VS Code catches the drop and opens the file in an editor tab instead.

## Its own tab

Double-click a `.graph.json` file and it opens as a canvas in a tab of its own, like a
notebook does. No notebook or kernel to set up: a Python process starts with the tab and
runs the steps, and stops when you close the last tab showing that graph.

**JupyterLab.** `pip install analysis-graph` into the environment that runs JupyterLab,
then restart JupyterLab. Double-click any `*.graph.json` file, or use
**File ▸ New Launcher ▸ Analysis Graph** to start one. The tab's toolbar has
**Restart Python** and shows the Python version in use. Right-click a card for
**Open in JupyterLab editor** and **Show in file browser**.
Steps run with the Python that runs JupyterLab. To use another environment (one with
your Snowflake packages, say), set `ANALYSIS_GRAPH_PYTHON=/path/to/python` before
starting JupyterLab, or `c.AnalysisGraph.python = "/path/to/python"` in
`jupyter_server_config.py`. That environment needs `analysis-graph` installed too.
To see the file as JSON, right-click it ▸ **Open With ▸ Editor**.

**VS Code.** Install the extension ([`analysis-graph.vsix`](https://github.com/prestonsw/analysis-graph/releases/latest/download/analysis-graph.vsix):
**Extensions ▸ ⋯ ▸ Install from VSIX…**) and double-click a `*.graph.json` file in the
Explorer. Steps run in the interpreter picked with **Python: Select Interpreter** (or the
`analysisGraph.python` setting). If that interpreter doesn't have the `analysis-graph`
package yet, or has an older one, the tab says so and offers **Install**: one click
installs it there from a copy inside the extension (pip still downloads tornado and
anywidget if they're missing). If the interpreter is a system Python that won't take
packages (Homebrew, apt), it offers **Create .venv here and install** instead, and uses
that `.venv` from then on. The tab's title bar has **Restart Python** and **Open Graph
File as Text**; right-click a folder ▸ **New Analysis Graph** to start one. Right-click a
card for **Open in editor** (opens the `.py` beside the canvas). Python's output and
errors are in the **Analysis Graph** output panel. As with notebooks, hold **Shift**
while dropping files from the Explorer onto the grid.

**Anywhere else.** `analysis-graph open my_analysis.graph.json` serves the canvas on
`127.0.0.1` and opens it in your browser.

The tab and the notebook widget are the same canvas and write the same `.graph.json` and
saved results, so you can switch between them. One graph file should be open in one
place at a time, or the two will overwrite each other's layout.

## In a notebook

```python
import analysis_graph as ag

canvas = ag.canvas("my_analysis.graph.json")  # creates it, or reopens it
canvas
```

The sidebar lists the `.py` files in the folder that holds the graph file.

* **Add a step:** drag a file from the sidebar onto the grid, double-click it, or drop
  `.py` files from your computer (they are copied into the folder).
* **Connect:** drag from an output dot (right side) to an input dot (left side). Drag a
  connected input away to disconnect, or double-click a wire.
* **Set a value:** click the chip next to an unconnected input and type a Python literal
  (`30`, `"sales.csv"`, `[1, 2]`). Leave it empty to go back to the default.
* **Run:** **Run all**, or ▶ on one node to run it plus everything it depends on.
  Nodes whose code, values and inputs haven't changed are skipped. **Re-run all** ignores
  that cache.
* **Run only one card:** ⌥/Alt-click ▶, or right-click the card ▸ **Run only this card**.
  It runs that card alone, even if it is unchanged, using the last results of the cards
  above it instead of running them again (`graph.run_only("id")` in Python). If a card it
  reads from has no result yet, it is blocked and says which one.
* **Stop:** while a run is going, a red **■ Stop** button appears next to Run all, and
  each running card's ▶ turns into ■. The toolbar button stops the whole run; a card's ■
  stops just that card (the rest of the run goes on, and the cards below it wait).
  Snowflake queries the stopped steps are waiting on are cancelled. Python code stops at
  its next line; a long call into a library finishes in the background, and its result is
  thrown away (`graph.stop()` / `graph.stop("id")` from another thread in Python). In a
  notebook, use the kernel's stop button instead: the kernel can't hear the canvas mid-run.
* **Clear results:** right-click a card ▸ **Clear results** (or select several first) to
  forget its outputs, printed output or error. The cards below it are marked stale. **⌫
  Clear all** in the toolbar clears every card, after a second click to confirm. Ctrl/⌘+Z
  brings cleared results back: the saved files wait in `<name>.results/.trash/` and are
  deleted when the canvas closes (`graph.clear_results(...)` / `graph.restore_results(token)`
  in Python).
* **Errors:** a failed card shows the traceback lines from its own file. **Show full
  traceback** adds the lines inside the libraries it called, and **⧉ Copy** copies it.
* **Skip steps:** ⏭ on a card, or select cards (click, Shift-click for more) and press
  **S**, to leave them out of runs (see [Skipping steps](#skipping-steps)).
* **Read and edit the code:** double-click a card (or click its `</>` button), or click a
  file in the sidebar, to open it in the side panel, ready to edit, like any code editor:
  Python and SQL highlighting, autocomplete (keywords, built-ins and names already in the
  file), auto-closing brackets and quotes, bracket matching, code folding, several cursors
  (Alt/⌥-click, or Ctrl/⌘+D to add the next match), find and replace (Ctrl/⌘+F), toggle
  comment (Ctrl/⌘+/), and Tab / Shift+Tab to indent. A card that runs a `.sql` file gets a
  tab for it beside the `.py`. **Save** (Ctrl/⌘+S) writes the file, updates the inputs and
  outputs of every card that uses it, and marks them to re-run. **Revert** goes back to the
  file on disk (Ctrl/⌘+Z brings your edits back). With no unsaved edits, the panel picks up
  changes made to the file elsewhere; with unsaved edits it warns you instead, and Save
  refuses if the file changed since you last loaded it. **Copy** copies the code, ↻
  re-reads it from disk, × or Esc closes it (press Esc twice if there are unsaved edits).
* **Title an output:** a card with several plots or tables can name each one. In the step's
  code, wrap the value: `return {"by_region": ag.titled(fig, "Revenue by region", "Q3 2026,
  USD")}` (after `import analysis_graph as ag`); the steps below still get the figure
  itself. Or on the canvas, double-click an output's name (or right-click it ▸ **Add
  title…**, or **✎ Title** on hover) and type a title and an optional subtitle. Enter
  saves, Esc cancels. A title typed on the canvas is saved in the `.graph.json` and wins
  over the one in the code; clear both boxes to go back to the code's. Titles are labels
  only, so nothing re-runs (`graph.set_title("step.output", "Title", "Subtitle")` in
  Python, `analysis-graph title GRAPH step.output "Title" --subtitle "…"` from a terminal).
  An output that is a list or dict of plots or tables (say a chart and its legend as two
  images) shows each one on its own under the output's title. Each can also have a title of
  its own: `[ag.titled(fig1, "North"), ag.titled(fig2, "South")]` in the code, or the same
  double-click on the item (`step.charts[0]`, `step.tables[north]` from Python or a terminal).
* **View a plot:** click a plot on a card to see it full size in the same panel. It
  updates when the step re-runs.
* **Copy a plot:** right-click a plot on a card (or in the side panel) and pick
  **Copy image**, then paste it into Slack, a doc, an email or a slide. Where the page
  isn't allowed to put images on the clipboard, Python copies it on your computer instead
  (on Linux that needs `wl-clipboard` or `xclip`).
* **Copy a table to Google Sheets:** a table output (a pandas DataFrame, such as a CSV
  you loaded) has **⤢ Open** and **⧉ Copy** next to its name. Open shows every row in the
  side panel (the first 2,000). Copy, or right-click the table ▸ **Copy table (all rows)**,
  puts every row on the clipboard as tab-separated text and as an HTML table, so pasting
  into Google Sheets or Excel fills one cell per value, with commas and quotes intact.
  Each table is saved as Parquet plus a CSV copy; right-click it ▸ **Reveal CSV in Finder**
  (File Explorer on Windows) to find the CSV. In VS Code the menu also has **Open CSV in
  editor** and **Reveal CSV in Explorer view**.
* **Find a file:** right-click a card, a sidebar file, or a saved output for
  **Show in Jupyter file browser** (opens a browser tab with the file selected),
  **Show in Finder / File Explorer** (when the kernel runs on your computer, as it does in
  VS Code), **Open image in new browser tab**, or **Copy path**.
* **Move around:** swipe with two fingers on a trackpad (or drag the paper, or use the
  mouse wheel) to pan in any direction. Pinch to zoom toward your fingers, or use
  Ctrl/⌘ + scroll or the − / + buttons. **Fit** frames everything. Double-click a node
  title to rename it.
* **Card size:** drag a card's bottom corner to resize it; its outputs fill the space and
  scroll. Double-click the corner to fit the content again. Cards never overlap: when one
  grows (its outputs appear or open) or is dropped on another, the cards in the way move aside.
* **Select:** click a card to select it; it glows green. The cards that feed it glow purple and the cards
  that use its outputs glow orange, wires included; cards it doesn't touch fade to grey. Double-click a card to read its code;
  double-click its name to rename it.
* **Input values:** click a value to edit it in a box that shows all of it and grows as you
  type; drag the box's corner to make it bigger. Enter saves, Shift+Enter adds a line, Esc
  cancels. Widening the card shows more of each value.
* **Keep data flowing left to right:** drag a card past the cards that use its outputs and
  they (and everything after them) move along to stay to its right. **Tidy up** lays the
  graph out in layers: columns by data flow, each card lined up with the cards it connects
  to so chains of steps read as straight rows, columns ordered so as few wires cross as
  possible, a clear channel for wires that skip ahead, and even spacing. Separate groups of
  cards stack one above the other and unwired cards go underneath; **Collapse / Expand outputs** opens or closes every
  card's outputs at once. **⤡ Reset sizes** (shown once any card has been resized) puts
  every card back to its default size, like double-clicking each corner; Ctrl/⌘+Z undoes it.
* **Wires:** straight wires (the default) find their way around cards instead of passing
  behind them, and spread out over the free gaps. Wires that run through the same gap sit side
  by side in their own lanes, never on top of each other. **⌐ Straight wires / ∿ Curvy wires**
  switches between these routed wires and the classic S-curves drawn straight from output to
  input.
  The choice is remembered.
* **SQL behind a runner:** when a step is a generic runner whose input names a `.sql` file
  (say `sql_path='sql/rollup.sql'`), or its code mentions one, the card lists that file
  (several files are fine). Double-click the card or click the file to open it, with tabs
  for each linked file and the `.py`, and edit and save it there. Editing it, here or in any
  other editor, marks the step to re-run. Other script-like files (`.yaml`, `.json`,
  `.toml`, `.sh`, `.j2`, …) work the same way.
* **Side panel width:** drag the panel's left edge; double-click it to reset.
* **More room:** click **Python files** to fold the file list away.
* **Undo:** Ctrl/⌘ + Z undoes the last change on the canvas (adding, removing, moving or
  resizing cards, wires, values, renames, skips); Ctrl/⌘ + Shift + Z redoes it. A change
  made outside the canvas (the terminal, Claude) starts the history again.
* **Parallel:** steps that don't depend on each other run at the same time. The
  **Parallel** menu caps how many (see [Running in parallel](#running-in-parallel)).

The layout, connections and values autosave to the `.graph.json` file as you work (the
toolbar shows **Saved ✓** beside its name; there is no Save button to remember), with paths
relative to it, so it can be committed next to your code. Results go in a separate
folder (see [Saved results](#saved-results)).

Results are normal Python objects in the kernel:

```python
canvas.output("summarize.stats")   # "node.output"
canvas["summarize"].stdout         # anything the step printed
```

### Saved results

Every step's outputs are also written to disk, in a folder next to the graph file, so
they survive a kernel restart:

```
my_analysis.graph.json
my_analysis.results/
  summarize/            one folder per node, named by its id
    meta.json           cache key, when it ran, how long it took, and a list of the outputs
    stdout.txt          what the step printed
    stats.json          one file per output
  plot/
    meta.json
    figure.png          open it directly ...
    figure.pkl          ... the figure object itself, used to reload it
```

Each output gets a format that suits it: `.json` for plain data, `.txt` for long text,
`.npy` for NumPy arrays, `.parquet` for pandas tables (pickle if `pyarrow` isn't
installed), PNG + pickle for matplotlib figures, and pickle for anything else.

When you reopen the graph, saved results are loaded back. Steps whose code, values and
inputs haven't changed show as done and are skipped by the next run. Steps that did change
load as stale: their old outputs are still readable, and the next run recomputes them.
A step that errors keeps only its error and printed output (`meta.json` has an `error`
field), so it reopens showing why it failed. A node you delete has its folder removed.

Outputs that can't be saved (a lambda, or an instance of a class defined inside the step
file) stay in memory only, and a note is added to the step's printed output. That step
runs again after a restart. Pass `save_results=False` to `ag.canvas(...)` or
`Graph(...)` to keep everything in memory. Add `*.results/` to `.gitignore` if you don't
want results committed.

### Running in parallel

A step starts as soon as every step it depends on has finished, so separate branches run
side by side. While a run is going, running steps pulse and show a live timer, and steps
still waiting for their inputs have a dashed outline. If a step fails, only the steps
downstream of it are blocked; the rest of the graph keeps going.

The **Parallel** menu in the toolbar sets how many steps can run at once: *auto* (the
number of CPUs, up to 8), a fixed number, or *off* to run one step at a time. It is saved
in the `.graph.json` file. From Python:

```python
canvas.graph.max_workers = 4     # or None for auto, 1 for one at a time
g.run(max_workers=1)             # just for this run
```

Steps run on threads inside the notebook's kernel, so their results stay ordinary Python
objects you can use straight away. That means:

* Steps that spend their time in NumPy, pandas, file or network I/O, `time.sleep`, or
  compiled libraries overlap well. Pure-Python loops don't get faster, because Python
  runs only one thread of Python code at a time.
* Files that use `matplotlib.pyplot` (or seaborn) run on the kernel's main thread, one at
  a time, because pyplot isn't thread-safe. Other steps keep running meanwhile. Add
  `PARALLEL = False` at the top of any file that must not run alongside other steps (for
  example, one that changes global state), or `PARALLEL = True` to let a pyplot file run
  on a thread anyway.
* Each step's `print` output is still captured separately.
* Interrupting the kernel, or **■ Stop**, stops the run. A step busy inside a library call
  finishes that call in the background, and its result is thrown away.

### Skipping steps

Mark a step as skipped when you don't want it to run, for example a step that rebuilds a
Snowflake table you already have. Click ⏭ on its card, or select several cards (click one,
Shift-click more) and press **S**. Press **S** again, or ⏭, to include them again. The
toolbar shows how many steps are skipped, with a button to include them all again.

* A skipped card is greyed out with a dashed border, and the setting is saved in the
  `.graph.json` file, so it stays skipped until you change it.
* **Run all** and ▶ leave skipped steps out. The steps below a skipped step use its last
  result (from this session, or reloaded from disk), even if its code or values have
  changed since. If it has no result yet, the card says *no result yet* and the steps
  below it are blocked with a message saying why.
* ▶ on a card doesn't run anything above a skipped step either, since nothing there is
  needed.
* ▶ on a skipped card itself does run it (it stays marked as skipped).

From Python:

```python
g.skip("build_driver_table")              # saved on the graph, like ⏭
g.unskip("build_driver_table")            # or g.unskip() for all of them
g.skipped                                 # ["build_driver_table", ...]
g.run(skip=["build_driver_table"])        # just for this run
```

## Writing a node

A node is any Python file with a `run` function:

```python
"""Moving-average smoothing."""        # shown on the card


def run(values, window: int = 10):     # inputs: values (required), window (default 10)
    out = [...]
    return {"smoothed": out}           # outputs: smoothed
```

* **Inputs** are the parameters of `run`. Parameters with defaults can be left unconnected.
* **Outputs** are the string keys of the dict that `run` returns. If you return something
  other than a dict you get one output called `result`. To name outputs explicitly (for
  example when returning a tuple), add `OUTPUTS = ["a", "b"]` at the top of the file.
* Steps run in the notebook's kernel, with the working directory set to the graph's
  folder, so relative paths such as `"data/sales.csv"` work and you can import helper
  modules that sit next to the file.
* Edit the file in any editor, then press **Run**. Ports update when the file changes
  (or press **Reload files**).

The same file can be dropped on the grid more than once, for example to compare two
window sizes side by side.

## Snowflake

Steps can share **one Snowflake connection**. Add a parameter called `sf` to `run`, and
the graph passes in its session (it is not an input port, so nothing needs wiring):

```python
"""Driver table: orders from the last N days."""

def run(sf, days: int = 90):
    return {"orders": sf.create_table("analytics.drivers.recent_orders", f"""
        SELECT order_id, customer_id, amount
        FROM raw.sales.orders
        WHERE order_date >= DATEADD(day, -{int(days)}, CURRENT_DATE)
    """)}
```

`create_table` runs `CREATE OR REPLACE TABLE ... AS <query>` and returns the table's name.
Wire that name into the next step and use it in its SQL. The data stays in Snowflake and
only the name travels along the graph, so driver tables can be built on other driver
tables without pulling anything down:

```python
def run(sf, orders):                       # orders = "analytics.drivers.recent_orders"
    return {"customers": sf.create_table("analytics.drivers.customers", f"""
        SELECT customer_id, COUNT(*) AS orders, SUM(amount) AS revenue
        FROM {orders} GROUP BY 1
    """)}
```

Bring data down only at the end, with `sf.query(...)`, which returns a pandas DataFrame
for a chart step to plot.

| `sf.` | does |
| --- | --- |
| `create_table(name, sql, kind="table")` | `CREATE OR REPLACE [TRANSIENT\|TEMPORARY] TABLE name AS sql`, returns `name` |
| `create_view(name, sql)` | the same for a view |
| `query(sql, params=None)` | runs a query, returns a DataFrame |
| `table(name, limit=None)` | downloads a table as a DataFrame |
| `execute(sql, params=None)` | runs any statement, returns its rows as tuples |
| `cursor()` | a plain cursor on the shared connection |

`ag.snowflake()` returns the same session from anywhere inside a running step, for
example in a helper module the step imports.

**Connecting.** The connection opens the first time a step needs it and stays open for
the rest of the kernel's life, so later runs don't sign in again. It uses the
`connections.toml` file that the Snowflake connector and CLI already read
(`~/.snowflake/connections.toml`), so no credentials go in your code or the graph file:

```toml
[analytics]
account = "myorg-myaccount"
user = "me@example.com"
authenticator = "externalbrowser"   # SSO in the browser, once per kernel
warehouse = "ANALYTICS_WH"
role = "ANALYST"
```

```python
canvas = ag.canvas("drivers.graph.json", snowflake="analytics")   # a named connection
canvas.graph.configure_snowflake("analytics", warehouse="BIG_WH")  # or change it later
```

Without a name, the default connection is used (`[default]`, `default_connection_name`
in `config.toml`, or the `SNOWFLAKE_DEFAULT_CONNECTION_NAME` environment variable). The
choice and any overrides (warehouse, role, database, schema, authenticator) are saved in
the `.graph.json` file. Passwords, keys and tokens are refused there.

If the session expires (say the kernel sat idle overnight), the next statement signs in
again and is retried once. The connection also asks Snowflake to keep the session alive.
`canvas.graph.snowflake.close()` closes it, and the next step opens a new one.

**Running side by side.** Steps that don't depend on each other run at the same time,
each on its own cursor over the shared connection, so independent driver tables are built
in parallel. They also share one *session*, which means:

* Use fully qualified names (`db.schema.table`). `sf.execute("USE SCHEMA ...")` and
  `ALTER SESSION` are refused, because they would change things under every other step;
  set warehouse, role, database and schema in the connection settings instead.
* Temporary tables are visible to every step, but vanish if the session reconnects.
  Prefer normal or `kind="transient"` tables for driver tables.
* Snowflake [recommends caution](https://docs.snowflake.com/en/developer-guide/driver-connections)
  with concurrent statements in one session, mainly about the session state above and
  multi-statement transactions. `CREATE TABLE ... AS` commits on its own, so the
  driver-table pattern is fine. Set the **Parallel** menu to *off* if you run explicit
  transactions.
* Interrupting the kernel asks Snowflake to cancel the queries that are still running.

**When the data in Snowflake changes.** A step is skipped when its code, values and inputs
haven't changed, and the graph can't see new rows arrive in Snowflake. Press **Re-run
all** (or `canvas.graph.run(force=True)`) to rebuild the driver tables from fresh data.

`examples/snowflake/` has a full pipeline: a driver table of recent orders, customer and
product driver tables built on it, a final query that joins them, and a chart.

```bash
pip install "analysis-graph[snowflake]"
```

## Without the canvas

The graph is a plain Python object, which is handy for scripts, tests and CI:

```python
from analysis_graph import Graph

g = Graph.load("my_analysis.graph.json")
g.set_param("smooth", "window", 60)
g.run("report")                     # report and what it depends on
print(g.output("report.summary"))

# or build one in code
g = Graph("analysis/")
g.add("load.py")
g.add("clean.py")
g.connect("load.df", "clean.df")
g.save("pipeline.graph.json")
```

## From the terminal, and with Claude

The `analysis-graph` command builds, runs and inspects a graph without the canvas. It reads
and writes the same `.graph.json` file and `.results/` folder, and an open canvas (tab or
notebook) checks them every second, so steps added or run from a terminal appear on it as
they happen: new cards, running steps pulsing, then their results.

```bash
analysis-graph new    sales.graph.json
analysis-graph spec   steps/clean.py                      # the inputs/outputs it would have
analysis-graph add    sales.graph.json steps/load.py --set path='"data/sales.csv"'
analysis-graph add    sales.graph.json steps/clean.py --in df=load.df
analysis-graph run    sales.graph.json                    # or: run sales.graph.json clean
analysis-graph show   sales.graph.json                    # steps, wiring, values, state
analysis-graph output sales.graph.json clean.df           # a saved result, readable
```

Also `connect`, `disconnect`, `set`, `remove`, `skip`/`unskip`, `move`, `run --force`, and
`--json` on `show` and `run`. `run` prints what each step printed, a traceback for any step
that fails, and exits non-zero if one did. A failed step's error is saved with its results
too, so a canvas opened later (or `show`) says why it failed.

**When both change the graph at once.** The canvas never runs anything because a file
changed: edited code only marks that step (and the ones below it) stale, and a small notice
says what came in (*Updated from disk: added mean; 2 new results*). The graph file is
always written to a temporary file and renamed into place, so nothing reads it half-written.
Each edit, from the canvas or the command, holds a short lock (`.<name>.graph.json.lock`),
reads the latest file, applies just that edit and saves, so neither undoes the other.

**Letting Claude do the analysis.** `analysis-graph guide` prints a short guide to the
graph format, how steps declare inputs and outputs, these commands, and saved results,
written so Claude (or a new teammate) can work with a graph straight away.
`analysis-graph init-claude` puts that guide in the folder's `CLAUDE.md` (adding to one
that's there, or updating its earlier copy), so Claude Code reads it when it starts in that
folder. Ask Claude for an analysis with the canvas open and you can watch it build the
graph step by step, then click any card to read its code and results.

## On GitHub

Every save also keeps a [Mermaid](https://mermaid.js.org) flowchart of the graph in the
`README.md` beside the graph file, so anyone browsing the repository on GitHub sees the
steps and how they connect, with no install. Each box is a step (its title and file), each
arrow is labelled with the value it carries, and skipped steps are dashed. Under the
diagram, a table lists each step with links to its `.py` file (and any `.sql` it runs),
where its inputs come from, its outputs, and the first line of its docstring.

Then **Results** maps the steps to what they produced: plots are shown (the saved PNG),
and tables are linked as CSV files, which GitHub displays as tables, with their size and
column names. A step that writes its own `.csv` or `.png` and returns its path gets the
same. Other outputs are left out, and no data is copied into the README. Tables are saved
as CSV next to their usual format (up to 2 million cells; bigger ones aren't listed). The
section is refreshed at the end of every run, single cards and "Run only this card"
included, and after clearing results; it's only rewritten when something changed. For the
plots and CSVs to show on GitHub, commit the results folder (`my.results/`), or the parts
you want to share; if git ignores it, the section says so.

The diagram sits between `<!-- analysis-graph:start my.graph.json ... -->` and
`<!-- analysis-graph:end my.graph.json -->`; the rest of the README is yours and is left
alone (the README is created if missing). Several graphs in one folder each get a block.
Moving cards doesn't change the diagram, so it doesn't touch the README.

VS Code's built-in Markdown preview shows Mermaid blocks as plain text. To see the diagram
there too, install the
[Markdown Preview Mermaid Support](https://marketplace.visualstudio.com/items?itemName=bierner.markdown-mermaid)
extension.

The boxes themselves aren't links: GitHub draws Mermaid diagrams in a sandboxed frame on
another site, which blocks links inside them ("This content is blocked"). Use the table's
links, which are ordinary relative links and work on GitHub, GitLab and in editors.

```bash
analysis-graph mermaid my.graph.json           # rewrite it now
analysis-graph mermaid my.graph.json --print   # just print it
analysis-graph mermaid my.graph.json --off     # stop, and take it out of README.md (--on undoes)
```

From Python: `Graph(..., mermaid=False)` or `g.mermaid = False`. The setting is saved in
the graph file.

## Example

`examples/demo.ipynb` opens `examples/demo.graph.json`: a simulated signal that branches
into two smoothers, a summary and a comparison, joined again in a plot
(the plot needs `matplotlib`).

```bash
pip install -e ".[examples]" jupyterlab
jupyter lab examples/demo.ipynb
```

## How it is built

```
src/analysis_graph/
  cli.py         the `analysis-graph` command (show, add, connect, run, output, guide, ...)
  guide.md       how graphs work, for Claude: `analysis-graph guide` / `init-claude`
  mermaid.py     the Mermaid diagram kept in README.md beside each graph
  spec.py        reads a file's inputs/outputs with `ast` (no code is run)
  graph.py       nodes, edges, cycle checks, cached parallel execution, save/load
  snowflake_session.py
                 the shared Snowflake connection that steps get as `sf`
  results.py     writes each node's outputs to <name>.results/ and reads them back
  links.py       Jupyter file-browser links and "show in Finder/Explorer" for files
  preview.py     small previews of results (text, HTML tables, PNG figures)
  widget.py      the anywidget: syncs the graph to the canvas and handles its actions
  server.py      the canvas in its own tab: the same widget over a WebSocket, served on
                 127.0.0.1 (`analysis-graph open`, and behind the JupyterLab/VS Code tabs)
  jupyter_ext.py Jupyter server extension: one `server.py` process per open graph file,
                 proxied through Jupyter so it shares its login and works remotely
  labextension/  the built JupyterLab extension (source in jupyterlab-ext/)
  static/        the canvas itself: plain ES module + CSS, no build step;
                 tab.html/tab.js host it as a whole page
jupyterlab-ext/  JupyterLab: opens *.graph.json in a tab that frames the canvas page
vscode-extension/ VS Code: a custom editor for *.graph.json that does the same
```

Rebuild the JupyterLab extension after changing `jupyterlab-ext/src/index.js`:

```bash
cd jupyterlab-ext && npm install
node node_modules/@jupyterlab/builder/lib/build-labextension.js \
  --core-path "$(python -c 'import jupyterlab, os; print(os.path.dirname(jupyterlab.__file__))')/staging" .
```

Package the VS Code extension with `cd vscode-extension && npm install && npx vsce package`.
That builds the Python wheel and puts it inside the `.vsix` first
(`scripts/bundle-wheel.js`; set `PYTHON=` to pick the Python that builds it). The versions
in `pyproject.toml` and `vscode-extension/package.json` must match. Its setup tests run
with `node --test vscode-extension/test/*.test.js` (`AG_TEST_INSTALL=1` also installs the
wheel into a fresh venv). Releases are automatic: when a version bump lands on `main`,
[`.github/workflows/release.yml`](.github/workflows/release.yml) builds the `.vsix`, tags
the commit and creates the GitHub release. See [PUBLISHING.md](PUBLISHING.md) for the
Marketplace and PyPI.

## Development

```bash
pip install -e ".[dev,examples]"
pytest
```

## Ideas for next steps

* Watch files for changes and refresh cards automatically.
* Drag `.py` files from JupyterLab's file browser onto the tab's grid.
* Run long steps in the background (without blocking the kernel) and stream their progress.
* Optionally run CPU-heavy pure-Python steps in separate processes.
* Export a graph as a plain script or a linear notebook.

## License

MIT
