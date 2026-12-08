# Working with analysis graphs (analysis-graph)

This folder holds analysis graphs: `.py` files wired together in a `*.graph.json` file.
Each step is one Python file; wires carry what one step returns into another step's
inputs. The person you're working with watches the graph on a graph-paper canvas
(JupyterLab, VS Code or a browser tab). **Do the analysis as steps in the graph, not as
loose scripts**, so they can see each step appear, how it's wired, and what it produced.
The canvas picks up your changes within a second or two, including while it's open.

## A step is a .py file with a `run` function

```python
"""Moving-average smoothing."""          # first docstring line is shown on the card

def run(values, window: int = 10):       # inputs: values (required), window (default 10)
    out = []
    for i in range(len(values)):
        chunk = values[max(0, i - window + 1): i + 1]
        out.append(sum(chunk) / len(chunk))
    print(f"smoothed {len(out)} points")  # printed text is saved with the result
    return {"smoothed": out}             # outputs: the dict's string keys
```

- **Inputs** are the parameters of `run`. Each one is either wired from another step's
  output or given a value; parameters with defaults can be left alone.
- **Outputs** are the keys of the dict literal that `run` returns. Return anything else
  and the single output is called `result`. With a tuple or a dict built at runtime, name
  them at the top of the file: `OUTPUTS = ["train", "test"]`.
- Inputs and outputs are read from the source with `ast`, without running it. Write the
  `return {...}` as a literal dict so the keys can be seen, or use `OUTPUTS`.
- Steps run with the graph file's folder as the working directory, so paths like
  `"data/sales.csv"` are relative to it, and a step can import helper modules that sit
  beside it.
- Keep a step small and named for what it does (`load_sales.py`, `clean.py`,
  `monthly_totals.py`, `plot_trend.py`). One step = one idea the person can look at.
- Return plain data, pandas DataFrames, NumPy arrays or matplotlib figures: they are
  saved in readable formats (JSON, Parquet, `.npy`, PNG). A figure: `import matplotlib;
  matplotlib.use("Agg")`, build `fig`, `plt.close(fig)`, return `{"figure": fig}`.
- Don't return lambdas or instances of classes defined in the step file (they can't be
  saved, so the step re-runs every time).
- A `run` parameter named `sf` is not an input: it receives a shared Snowflake session
  (`sf.query(sql)` returns a DataFrame; `sf.create_table(name, sql)` returns the name).
- `PARALLEL = False` at the top of a file stops it running alongside other steps.

The same file can be used by several steps (each with its own id and values), e.g. two
smoothers with different windows.

## The command line

Run these from the folder that holds the graph (paths are relative to where you run).
Every command reads and writes the same files the canvas does.

```bash
analysis-graph show   analysis.graph.json            # every step: file, inputs (wired from / value), outputs, state
analysis-graph spec   steps/clean.py                 # inputs/outputs a file would have, before adding it
analysis-graph add    analysis.graph.json steps/clean.py --in df=load.df --set min_rows=10
analysis-graph connect analysis.graph.json load.df clean.df      # STEP.OUTPUT  STEP.INPUT
analysis-graph set    analysis.graph.json clean min_rows=20 cols='["a", "b"]'
analysis-graph run    analysis.graph.json            # run everything that changed
analysis-graph run    analysis.graph.json clean      # run clean and what it depends on
analysis-graph output analysis.graph.json clean      # what it returned and printed
analysis-graph output analysis.graph.json clean.df --full
```

Also: `new` (empty graph), `disconnect GRAPH STEP.INPUT`, `remove GRAPH STEP...`,
`skip`/`unskip GRAPH STEP...`, `move GRAPH STEP X Y`, `mermaid GRAPH` and `sql`/`record` (see below),
`run --force` (ignore the cache),
`show --json` and `run --json` (machine-readable). `analysis-graph COMMAND -h` for details.
Exit code is non-zero when a step fails or a command is refused, with the reason on stderr.

`add` gives the step an id from the file name (`clean`; `clean_2` if taken), places its
card to the right of the steps that feed it, and tells you which required inputs still
need a wire or a value. Values for `--set` and `set` are Python literals (`30`, `"a.csv"`,
`[1, 2]`, `None`); anything that isn't a literal is taken as a string. `INPUT=` with no
value goes back to the default.

If `analysis-graph` isn't on PATH, use `python -m analysis_graph ...` with the Python that
has it installed.

## Running and results

- A step re-runs only when its code, its values or an upstream result changed; the rest
  reuse their saved result. `run STEP` runs only what STEP needs.
- A failing step stops only the steps below it (they show as blocked). `run` prints each
  step's printed output and, on failure, its traceback. Fix the file and run again.
- Results are saved next to the graph file, one folder per step id:

  ```
  analysis.graph.json
  analysis.results/
    clean/meta.json        cache key, when it ran, duration, the list of outputs (or the error)
    clean/stdout.txt       what it printed
    clean/df.parquet       one file per output (.json, .txt, .npy, .parquet, .png + .pkl, .pkl)
  ```

  Read them with `analysis-graph output`, or open the files directly (e.g. look at a
  saved `.png` to check a plot). Don't edit or delete them by hand.
- Skipped steps (`skip`) aren't run; the steps below them use their last saved result.
  Use this for slow or costly steps (e.g. rebuilding a Snowflake table). Don't unskip
  a step the person skipped without asking.

## When you can't reach the database

Steps that need a database (they take `sf`, import a client like `snowflake.connector` or
`sqlalchemy`, or set `USES_DATABASE = True`) may be off limits from this session, even if
you can run SQL through a connection of your own. If `ANALYSIS_GRAPH_NO_DB=1` is set, or
running such a step fails to connect, don't try to work around it: run the SQL yourself and
attach the result, so the card shows as done and the person can still run it normally.

```bash
analysis-graph run    GRAPH --no-db            # runs everything else; database steps show as blocked
analysis-graph sql    GRAPH orders             # the exact SQL it would send, numbered, nothing sent
#   ...run each statement with your own connection, in order...
#   ...save the rows of every statement marked "the step reads the rows" to a .csv/.parquet...
analysis-graph record GRAPH orders --rows 1=orders.csv
analysis-graph run    GRAPH --no-db            # the steps below it now run on that result
```

- `sql` runs the step's own Python with a stand-in for `sf`, so linked `.sql` files,
  `.format()`/f-string values and upstream table names are already filled in. The steps
  it depends on need results first (record those first, top to bottom).
- Statements that only change the database (`CREATE TABLE ... AS`) just need running:
  `record GRAPH STEP` with no `--rows` says they're done, and the step's output (the table
  name) is filled in from its code.
- If `sql` says the code stopped after statement N, it needs those rows to build the next
  statement: run N, then `sql GRAPH STEP --rows N=FILE` shows the rest.
- A step that opens its own connection (not `sf`) can't be replayed: run what its code and
  linked files would, then `record GRAPH STEP --output df=rows.csv --value n=3` with every
  output.
- `record` checks nothing against the database: only record what you actually ran, with
  the exact SQL `sql` printed. Add `--note "..."` to say where it ran. If the SQL or code
  changes later, the card goes stale again.
- Recorded results are saved like any run (`meta.json` notes `"recorded"`), so the person's
  next normal run reuses them; they can always re-run the card themselves to replace them.

## The graph file

`*.graph.json` is plain JSON. **Use the commands above to change it** (`add`, `connect`,
`set`, `remove`, ...): they check file, input and output names and cycles, and place new
cards so they don't overlap. Hand-editing works too, and an open canvas picks it up, but a
typo in a port name only shows up later as a broken wire. This is the format:

```json
{
  "version": 1,
  "nodes": [
    {"id": "load",  "file": "steps/load.py",  "x": 40,  "y": 40, "params": {"path": "data/sales.csv"}},
    {"id": "clean", "file": "steps/clean.py", "x": 380, "y": 40, "params": {}, "label": "Clean rows", "skip": false}
  ],
  "edges": [
    {"source": "load", "source_port": "df", "target": "clean", "target_port": "df"}
  ]
}
```

A step can be a generic runner that executes a script named by an input, e.g.
`def run(sql_path="sql/rollup.sql")`. Any unwired input whose value names an existing
`.sql` (or `.yaml`, `.json`, `.sh`, …) file, and any such path written in the step's code,
counts as a linked file: the canvas shows it on the card, and its contents are part of the
step's cache key, so changing the SQL marks the step stale.

`file` is relative to the graph file. `params` holds values for unwired inputs. Each input
takes at most one wire; an output can feed any number of inputs. No cycles. `x`/`y` place
the card (about 300 px wide, and up to 340 px tall with a plot showing). Optional `w`/`h`
hold a card size set by dragging its corner on the canvas; leave them out to fit the content. Lay cards out left
to right in data-flow order, with space between them.

## The diagram in README.md

Every save also keeps a Mermaid flowchart of the graph in `README.md` beside the graph file
(one block per graph, between `<!-- analysis-graph:start ... -->` and `<!-- analysis-graph:end
... -->`), so the steps and their wiring show up on GitHub. It's regenerated on each save:
never edit inside the block, and write anything else in the README outside it.
`analysis-graph mermaid GRAPH` rewrites it, `--print` prints it, `--off`/`--on` turn it off
or on (saved in the graph file as `"mermaid": false`). Give steps clear titles (`--label`),
since those label the boxes.

## Working so the person can follow along

1. `analysis-graph show GRAPH` first, to see what's there and what has run.
2. For each new piece of analysis: write a small step file, `spec` it, `add` it with its
   inputs wired, `run` it, check its `output`. Fix and re-run until it's right.
3. Build on existing steps (wire into their outputs) rather than re-loading data.
4. Branch instead of overwriting: to try an alternative, add a second step beside the
   first rather than replacing it, so both are on the canvas to compare.
5. Don't rewrite a step the person wrote without saying so. Don't remove steps or results
   unless asked.
6. When you report back, name the step ids so the person can click those cards.
