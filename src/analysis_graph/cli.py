"""The ``analysis-graph`` command: build, run and inspect a graph from a terminal.

    analysis-graph show   my.graph.json                 # steps, wiring, state of each
    analysis-graph run    my.graph.json [STEP ...]      # run all, or STEP and what it needs
    analysis-graph output my.graph.json STEP[.OUTPUT]   # what a step returned and printed
    analysis-graph add    my.graph.json nodes/clean.py --in df=load.df --set limit=10
    analysis-graph guide                                # how it all works (for Claude, too)

Everything goes through the same ``.graph.json`` file and ``.results/`` folder as the
canvas, so a canvas that is open on the graph shows these changes and results as they
happen. ``open`` and ``serve`` start the canvas itself (see :mod:`analysis_graph.server`).
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
import time
from pathlib import Path
from typing import Any

from . import results as _results
from .graph import Graph, GraphError, _split_port, edit_lock
from .spec import parse_source

GUIDE = Path(__file__).with_name("guide.md")
CLAUDE_START = "<!-- analysis-graph guide: start (regenerate with `analysis-graph init-claude`) -->"
CLAUDE_END = "<!-- analysis-graph guide: end -->"

#: room a card takes on the grid, for placing new steps without overlapping others
CARD_W, CARD_H = 300, 300


#: commands that change the graph file
EDITS = {"add", "connect", "disconnect", "set", "remove", "skip", "unskip", "move", "mermaid"}


class CLIError(Exception):
    pass


# ------------------------------------------------------------------ helpers
def _load(path: str, results: bool = True) -> Graph:
    p = Path(path).resolve()
    if not p.exists():
        raise CLIError(f"{path} does not exist. Create it with: analysis-graph new {path}")
    return Graph.load(p, save_results=results)


def _parse_value(text: str) -> Any:
    """A Python literal (``30``, ``"a.csv"``, ``[1, 2]``); anything else is taken as a string."""
    try:
        return ast.literal_eval(text.strip())
    except (ValueError, SyntaxError):
        return text


def _assignment(text: str) -> tuple[str, str]:
    if "=" not in text:
        raise CLIError(f"Expected NAME=VALUE, got {text!r}")
    name, value = text.split("=", 1)
    return name.strip(), value


def _node(g: Graph, nid: str):
    if nid not in g.nodes:
        raise CLIError(f"No step {nid!r}. Steps: {', '.join(g.nodes) or '(none)'}")
    return g.nodes[nid]


def _check_edge(g: Graph, source: str, target: str) -> tuple[str, str, str, str]:
    s, sp = _split_port(source)
    t, tp = _split_port(target)
    src, dst = _node(g, s), _node(g, t)
    if sp not in src.spec.outputs:
        raise CLIError(f"{s} has no output {sp!r}. Its outputs: {', '.join(src.spec.outputs) or '(none)'}")
    if tp not in dst.spec.input_names:
        raise CLIError(f"{t} has no input {tp!r}. Its inputs: {', '.join(dst.spec.input_names) or '(none)'}")
    return s, sp, t, tp


def _set_params(g: Graph, nid: str, assignments: list[str]) -> None:
    node = _node(g, nid)
    for a in assignments:
        name, value = _assignment(a)
        if name not in node.spec.input_names:
            raise CLIError(f"{nid} has no input {name!r}. Its inputs: "
                           f"{', '.join(node.spec.input_names) or '(none)'}")
        if value.strip() == "":
            node.params.pop(name, None)
        else:
            node.params[name] = _parse_value(value)
    g._mark_stale(nid)


def _free_spot(g: Graph, parents: list[str], skip: str | None = None) -> tuple[float, float]:
    """Right of the steps feeding it, or below everything; then down until nothing overlaps."""
    others = [n for nid, n in g.nodes.items() if nid != skip]
    if parents:
        ps = [g.nodes[p] for p in parents]
        x = max(p.x for p in ps) + CARD_W + 40
        y = min(p.y for p in ps)
    elif others:
        x = min(n.x for n in others)
        y = max(n.y for n in others) + CARD_H + 40
    else:
        x, y = 40, 40
    while any(abs(n.x - x) < CARD_W and abs(n.y - y) < CARD_H for n in others):
        y += CARD_H + 40
    return float(x), float(y)


def _state_word(g: Graph, nid: str) -> str:
    node = g.nodes[nid]
    word = {"idle": "not run", "stale": "stale (changed since its last run)",
            "done": "done", "error": "error", "blocked": "blocked",
            "running": "running"}.get(node.state, node.state)
    if node.state == "done" and node.recorded:
        word += ", recorded from outside the graph"
    elif node.state == "done" and node.duration is not None:
        word += f" in {node.duration:.2f}s"
    if node.spec.uses_database:
        word += ", uses the database"
    if node.skip:
        word += ", skipped" + ("" if g.has_result(nid) else " (no result yet)")
    return word


def _short(value: Any, limit: int = 300) -> str:
    shape = getattr(value, "shape", None)
    if isinstance(shape, tuple) and not isinstance(value, type):
        dims = "×".join(map(str, shape))
        cols = getattr(value, "columns", None)
        if cols is not None:
            names = ", ".join(map(str, list(cols)[:8])) + (", …" if len(cols) > 8 else "")
            return f"{type(value).__name__} {dims} ({names})"
        return f"{type(value).__name__} {dims} {getattr(value, 'dtype', '')}".rstrip()
    try:
        text = repr(value)
    except Exception as exc:
        text = f"<repr failed: {exc}>"
    text = " ".join(text.split()) if len(text) > limit else text
    return text if len(text) <= limit else text[:limit] + " …"


def _describe_value(value: Any, full: bool = False) -> str:
    """A readable text view of an output: tables as text, figures by size, the rest by repr."""
    mod = type(value).__module__ or ""
    kind = type(value).__name__
    shape = getattr(value, "shape", None)
    head = f"{kind}" + (f" {'×'.join(map(str, shape))}" if isinstance(shape, tuple) else "")
    if isinstance(value, (list, tuple, dict, set, str)):
        head += f" (len {len(value)})"
    if mod.startswith("matplotlib") and hasattr(value, "savefig"):
        return head + " (a figure: open the saved PNG above)"
    if mod.startswith("pandas") and hasattr(value, "to_string"):
        body = value.to_string() if full else value.to_string(max_rows=20, max_cols=12)
        return f"{head}\n{body}"
    text = repr(value)
    if not full and len(text) > 2000:
        text = text[:2000] + f" … ({len(text) - 2000} more characters; --full shows all)"
    return f"{head}\n{text}"


def _indent(text: str, prefix: str = "    ", max_lines: int | None = None) -> str:
    lines = text.rstrip("\n").splitlines()
    if max_lines is not None and len(lines) > max_lines:
        lines = lines[: max_lines // 2] + [f"… {len(lines) - max_lines} lines …"] + lines[-max_lines // 2:]
    return "\n".join(prefix + line for line in lines)


def _rel(g: Graph, path: Path | None) -> str:
    if path is None:
        return ""
    try:
        return path.relative_to(Path.cwd()).as_posix()
    except ValueError:
        return str(path)


# ---------------------------------------------------------------- commands
def cmd_guide(args) -> int:
    print(GUIDE.read_text(encoding="utf-8"))
    return 0


def cmd_init_claude(args) -> int:
    folder = Path(args.folder).resolve()
    target = folder / "CLAUDE.md"
    block = f"{CLAUDE_START}\n{GUIDE.read_text(encoding='utf-8').rstrip()}\n{CLAUDE_END}\n"
    if target.exists():
        text = target.read_text(encoding="utf-8")
        if CLAUDE_START in text and CLAUDE_END in text:
            before = text[: text.index(CLAUDE_START)]
            after = text[text.index(CLAUDE_END) + len(CLAUDE_END):].lstrip("\n")
            text = before + block + ("\n" + after if after else "")
            verb = "Updated the analysis-graph guide in"
        else:
            text = text.rstrip("\n") + "\n\n" + block
            verb = "Added the analysis-graph guide to"
    else:
        text = block
        verb = "Wrote"
    target.write_text(text, encoding="utf-8")
    print(f"{verb} {target}")
    return 0


def cmd_new(args) -> int:
    path = Path(args.graph).resolve()
    if path.exists() and path.read_text(encoding="utf-8").strip():
        raise CLIError(f"{args.graph} already exists")
    path.parent.mkdir(parents=True, exist_ok=True)
    Graph(path.parent, path=path).save()
    print(f"Created {args.graph}. Add steps with: analysis-graph add {args.graph} FILE.py")
    return 0


def cmd_spec(args) -> int:
    path = Path(args.file)
    spec = parse_source(path.read_text(encoding="utf-8"))
    if args.json:
        print(json.dumps({"file": args.file, "doc": spec.doc, "error": spec.error,
                          "inputs": [p.to_dict() for p in spec.inputs],
                          "outputs": spec.outputs}, indent=2))
        return 1 if spec.error else 0
    print(args.file)
    if spec.doc:
        print(f'  "{spec.doc.strip().splitlines()[0]}"')
    if spec.error:
        print(f"  problem: {spec.error}")
        return 1
    ins = [p.name + (f" = {p.default_repr}" if p.has_default else " (required)") for p in spec.inputs]
    print(f"  inputs:  {', '.join(ins) or '(none)'}")
    print(f"  outputs: {', '.join(spec.outputs) or '(none)'}")
    return 0


def _summary(g: Graph) -> dict:
    nodes = []
    for nid in _order(g):
        n = g.nodes[nid]
        inputs = []
        for p in n.spec.inputs:
            edge = next((e for e in g.incoming(nid) if e.target_port == p.name), None)
            item = {"name": p.name}
            if edge:
                item["from"] = f"{edge.source}.{edge.source_port}"
            elif p.name in n.params:
                item["value"] = n.params[p.name]
            elif p.has_default:
                item["default"] = p.default_repr
            else:
                item["missing"] = True
            inputs.append(item)
        outputs = []
        for port in n.spec.outputs:
            to = [f"{e.target}.{e.target_port}" for e in g.edges
                  if e.source == nid and e.source_port == port]
            item = {"name": port, "to": to}
            saved = g.saved_file(nid, port) if n.state == "done" else None
            if saved:
                item["saved"] = _rel(g, saved)
            outputs.append(item)
        entry = {"id": nid, "file": n.file, "label": n.label, "doc": n.spec.doc.strip(),
                 "state": n.state, "skip": n.skip, "duration": n.duration,
                 "inputs": inputs, "outputs": outputs}
        if n.spec.error:
            entry["problem"] = n.spec.error
        if n.error:
            entry["error"] = n.error
        nodes.append(entry)
    return {"graph": str(g.path), "results": str(g.results_dir) if g.results_dir else None,
            "nodes": nodes,
            "edges": [e.to_dict() for e in g.edges]}


def _order(g: Graph) -> list[str]:
    try:
        return g.topological_order()
    except GraphError:
        return list(g.nodes)


def cmd_show(args) -> int:
    g = _load(args.graph)
    if args.json:
        print(json.dumps(_summary(g), indent=2, default=repr))
        return 0
    print(f"{Path(args.graph).name}: {len(g.nodes)} steps, {len(g.edges)} wires. "
          f"Results in {_rel(g, g.results_dir)}/")
    if not g.nodes:
        print("  (empty) Add a step with: analysis-graph add GRAPH FILE.py")
    for item in _summary(g)["nodes"]:
        nid = item["id"]
        label = f" ({item['label']})" if item["label"] and item["label"] != nid else ""
        print(f"\n{nid}{label}  {item['file']}  [{_state_word(g, nid)}]")
        if item["doc"]:
            print(f'  "{item["doc"].splitlines()[0]}"')
        if "problem" in item:
            print(f"  problem in file: {item['problem']}")
        ins = []
        for p in item["inputs"]:
            if "from" in p:
                ins.append(f"{p['name']} <- {p['from']}")
            elif "value" in p:
                ins.append(f"{p['name']} = {p['value']!r}")
            elif "default" in p:
                ins.append(f"{p['name']} = {p['default']} (default)")
            else:
                ins.append(f"{p['name']} MISSING (connect it or --set it)")
        print(f"  in:  {', '.join(ins) or '(none)'}")
        outs = []
        for p in item["outputs"]:
            s = p["name"] + (f" -> {', '.join(p['to'])}" if p["to"] else "")
            outs.append(s)
        print(f"  out: {', '.join(outs) or '(none)'}")
        if "error" in item:
            print(_indent(item["error"], "  ! ", max_lines=12))
    return 0


def cmd_add(args) -> int:
    g = _load(args.graph, results=False)
    file = Path(args.file)
    if not file.is_absolute():
        file = (Path.cwd() / file)
    if not file.exists():
        raise CLIError(f"File not found: {args.file}")
    node = g.add(file, id=args.id, label=args.label)
    try:
        if node.spec.error:
            raise CLIError(f"{args.file} can't be used as a step: {node.spec.error}")
        parents = []
        for a in args.inputs or []:
            name, src = _assignment(a)
            if "." not in src:
                raise CLIError(f"--in {a}: expected INPUT=STEP.OUTPUT")
            s, sp, t, tp = _check_edge(g, src, f"{node.id}.{name}")
            g.add_edge(s, sp, t, tp)
            parents.append(s)
        _set_params(g, node.id, args.set or [])
        if args.x is not None and args.y is not None:
            node.x, node.y = args.x, args.y
        else:
            node.x, node.y = _free_spot(g, parents, skip=node.id)
    except (CLIError, GraphError):
        g.nodes.pop(node.id, None)
        g.edges = [e for e in g.edges if node.id not in (e.source, e.target)]
        raise
    g.save()
    print(f"Added step {node.id!r} ({node.file}) at x={node.x:.0f}, y={node.y:.0f}")
    _print_ports(g, node.id)
    return 0


def _print_ports(g: Graph, nid: str) -> None:
    n = g.nodes[nid]
    missing = []
    for p in n.spec.inputs:
        wired = any(e.target_port == p.name for e in g.incoming(nid))
        if not wired and p.name not in n.params and not p.has_default:
            missing.append(p.name)
    print(f"  inputs:  {', '.join(n.spec.input_names) or '(none)'}")
    print(f"  outputs: {', '.join(n.spec.outputs) or '(none)'}")
    if missing:
        print(f"  still needs: {', '.join(missing)} "
              f"(analysis-graph connect GRAPH STEP.OUTPUT {nid}.INPUT, or set {nid} NAME=VALUE)")


def cmd_connect(args) -> int:
    g = _load(args.graph, results=False)
    s, sp, t, tp = _check_edge(g, args.source, args.target)
    g.add_edge(s, sp, t, tp)
    g.save()
    print(f"Connected {s}.{sp} -> {t}.{tp}")
    return 0


def cmd_disconnect(args) -> int:
    g = _load(args.graph, results=False)
    t, tp = _split_port(args.target)
    _node(g, t)
    before = len(g.edges)
    g.disconnect(args.target)
    g.save()
    print(f"Disconnected {args.target}" if len(g.edges) < before else f"{args.target} was not connected")
    return 0


def cmd_set(args) -> int:
    g = _load(args.graph, results=False)
    _set_params(g, args.step, args.values)
    g.save()
    print(f"{args.step}: " + ", ".join(f"{k} = {v!r}" for k, v in g.nodes[args.step].params.items())
          if g.nodes[args.step].params else f"{args.step}: every input back to its default")
    return 0


def cmd_remove(args) -> int:
    g = _load(args.graph, results=False)
    g.save_results = True  # so its saved results go too
    for nid in args.steps:
        _node(g, nid)
        g.remove(nid)
    g.save()
    print(f"Removed {', '.join(args.steps)}")
    return 0


def cmd_skip(args, skip: bool = True) -> int:
    g = _load(args.graph, results=False)
    for nid in args.steps:
        _node(g, nid)
    if skip:
        g.skip(*args.steps)
    else:
        g.unskip(*args.steps)
    g.save()
    print(f"Skipped: {', '.join(g.skipped) or '(none)'}")
    return 0


def cmd_move(args) -> int:
    g = _load(args.graph, results=False)
    node = _node(g, args.step)
    node.x, node.y = args.x, args.y
    g.save()
    print(f"Moved {args.step} to x={args.x:.0f}, y={args.y:.0f}")
    return 0


def cmd_mermaid(args) -> int:
    from . import mermaid

    g = _load(args.graph, results=False)
    if args.print:
        print("```mermaid\n" + mermaid.flowchart(g) + "\n```")
        return 0
    if args.off or args.on:
        g.mermaid = bool(args.on)
        g.save()  # saves the setting; adds or removes the README block
        readme = g.path.parent / mermaid.README
        print(f"Diagram {'on' if g.mermaid else 'off'}: "
              f"{'kept up to date in' if g.mermaid else 'removed from'} {_rel(g, readme)}")
        return 0
    if not g.mermaid:
        print("The diagram is off for this graph. Turn it on with --on, or use --print.")
        return 0
    written = g.update_readme()
    readme = g.path.parent / mermaid.README
    print(f"{'Updated' if written else 'Already up to date:'} {_rel(g, readme)}")
    return 0


def cmd_run(args) -> int:
    g = _load(args.graph)
    for nid in list(args.steps) + list(args.skip or []):
        _node(g, nid)
    if args.no_db:
        g.no_database = True
    g.publish_progress = True
    ran: list[str] = []
    g.on_change(lambda nid: nid and g.nodes.get(nid) and g.nodes[nid].state == "running"
                and nid not in ran and ran.append(nid))
    needed = (set().union(*(g._needed_for(t, set(g.skipped) - set(args.steps)) for t in args.steps))
              if args.steps else set(g.nodes))
    t0 = time.perf_counter()
    if not args.json:
        what = (" and what it needs" if len(args.steps) == 1 else " and what they need") if args.steps else ""
        print(f"Running {', '.join(args.steps) or 'all steps'}{what} in {Path(args.graph).name} …",
              flush=True)
    g.run(*args.steps, force=args.force, skip=args.skip or (),
          max_workers=args.workers)
    elapsed = time.perf_counter() - t0
    order = [n for n in _order(g) if n in needed]
    failed = [n for n in order if g.nodes[n].state == "error"]
    blocked = [n for n in order if g.nodes[n].state == "blocked"]
    if args.json:
        print(json.dumps({
            "ok": not failed and not blocked, "seconds": round(elapsed, 3),
            "steps": [{"id": n, "state": g.nodes[n].state, "ran": n in ran,
                       "skipped": g.is_skipped(n) or n in (args.skip or []),
                       "duration": g.nodes[n].duration if n in ran else None,
                       "error": g.nodes[n].error, "stdout": g.nodes[n].stdout if n in ran else "",
                       "outputs": {k: _short(v) for k, v in g.nodes[n].outputs.items()}}
                      for n in order]}, indent=2, default=repr))
        return 1 if failed or blocked else 0
    width = max((len(n) for n in order), default=4)
    for n in order:
        node = g.nodes[n]
        if node.state == "error":
            mark, what = "✗", "error"
        elif node.state == "blocked":
            mark, what = "!", f"blocked: {node.error}"
        elif n in ran:
            mark, what = "✓", f"ran in {node.duration:.2f}s" if node.duration is not None else "ran"
        elif g.is_skipped(n) or n in (args.skip or []):
            mark, what = "⏭", "skipped" + ("" if g.has_result(n) else " (no result yet)")
        else:
            mark, what = "=", "unchanged, reused saved result"
        print(f"  {mark} {n:<{width}}  {what}")
        if node.state == "done" and n in ran and node.outputs:
            for k, v in node.outputs.items():
                saved = g.saved_file(n, k)
                if saved is not None and saved.suffix == ".png":
                    print(f"      {k}: figure, saved as {_rel(g, saved)}")
                else:
                    print(f"      {k}: {_short(v, 160)}")
        if n in ran and node.stdout.strip():
            print("      printed:")
            print(_indent(node.stdout, "      | ", max_lines=args.lines))
        if node.state == "error" and node.error:
            print(_indent(node.error, "      ", max_lines=40))
    ok = [n for n in ran if n not in failed]
    reused = len(order) - len(ok) - len(failed) - len(blocked)
    print(f"\n{len(ok)} ran, {reused} reused or skipped, {len(failed)} failed, "
          f"{len(blocked)} blocked in {elapsed:.2f}s. Results in {_rel(g, g.results_dir)}/")
    return 1 if failed or blocked else 0


def _rows_args(items: list[str] | None) -> dict[int, str]:
    rows = {}
    for item in items or []:
        n, path = _assignment(item)
        if not n.isdigit():
            raise CLIError(f"--rows {item}: expected STATEMENT_NUMBER=FILE, e.g. --rows 1=result.csv")
        rows[int(n)] = path
    return rows


def _sql_note(st) -> str:
    head = st.sql.lstrip().upper()
    if head.startswith(("CREATE", "INSERT", "MERGE", "UPDATE", "DELETE", "DROP", "ALTER",
                        "TRUNCATE", "COPY", "GRANT")):
        what = "changes the database"
    else:
        what = "statement"
    if st.returns_rows:
        return (f"-- [{st.n}] the step reads the rows this returns: save them to a file "
                f"(.csv or .parquet) and pass --rows {st.n}=FILE")
    return f"-- [{st.n}] {what}; the step doesn't read its rows, so just run it"


def _tidy_sql(sql: str) -> str:
    """Even out the indentation a step's triple-quoted SQL brings with it."""
    import textwrap
    lines = sql.strip().rstrip(";").rstrip().split("\n")
    if len(lines) > 1:
        lines = lines[:1] + textwrap.dedent("\n".join(lines[1:])).split("\n")
    return "\n".join(lines)


def cmd_sql(args) -> int:
    from . import offline

    g = _load(args.graph)
    node = _node(g, args.step)
    data = {n: offline.read_table(p) for n, p in _rows_args(args.rows).items()}
    if data:
        session = offline.OfflineSnowflake(g.snowflake_settings, data=data, strict=False)
        _job, outcome = offline._run_offline(g, args.step, session)
        cap = offline.Capture(args.step, session.statements, outcome.error, outcome.stdout,
                              g.linked_files(args.step))
    else:
        cap = g.sql(args.step)
    if args.json:
        print(json.dumps({"step": args.step, "file": node.file,
                          "linked": [{"input": i, "file": f} for i, f in cap.linked],
                          "statements": [st.to_dict() for st in cap.statements],
                          "error": cap.error}, indent=2, default=repr))
        return 1 if cap.error and not cap.statements else 0
    n = len(cap.statements)
    print(f"-- {args.step} ({node.file}): {n} statement{'s' if n != 1 else ''}, "
          f"in the order the step sends them. Nothing was sent to the database.")
    for inp, f in cap.linked:
        print(f"-- linked file: {f}" + (f" (input {inp})" if inp else ""))
    for st in cap.statements:
        print()
        print(_sql_note(st))
        print(_tidy_sql(st.resolved) + ";")
    print()
    if cap.error and cap.statements:
        last = cap.statements[-1]
        print(f"-- The step's code stopped after statement {last.n}, probably because it needs "
              f"rows it didn't get:")
        print(_indent(cap.error, "--   ", max_lines=12))
        print(f"-- Run the statements above, then see what comes next with: "
              f"analysis-graph sql {args.graph} {args.step} --rows {last.n}=FILE")
        return 0
    if cap.error:
        print(_indent(cap.error, "-- ", max_lines=20), file=sys.stderr)
        return 1
    if not cap.statements:
        print("-- (it sends no SQL through `sf`)")
        return 0
    rows = [st.n for st in cap.statements if st.returns_rows]
    flags = " ".join(f"--rows {k}=FILE" for k in rows)
    print(f"-- Then attach the result: analysis-graph record {args.graph} {args.step}"
          + (f" {flags}" if flags else ""))
    return 0


def cmd_record(args) -> int:
    g = _load(args.graph)
    node = _node(g, args.step)
    rows = _rows_args(args.rows)
    outputs: dict[str, Any] | None = None
    if args.output or args.value:
        outputs = {}
        for item in args.output or []:
            name, path = _assignment(item)
            if not Path(path).is_file():
                raise CLIError(f"--output {item}: file not found")
            outputs[name] = path
        for item in args.value or []:
            name, value = _assignment(item)
            outputs[name] = _parse_value(value)
    from . import offline
    try:
        stale = g.record(args.step, rows=rows, outputs=outputs, note=args.note)
    except offline.OfflineError as exc:
        raise CLIError(str(exc)) from None
    print(f"Recorded {args.step}: it now shows as done, with the current code and values.")
    for k, v in node.outputs.items():
        saved = g.saved_file(args.step, k)
        print(f"  {k}: {_short(v, 160)}" + (f"  (saved: {_rel(g, saved)})" if saved else ""))
    if stale:
        print(f"Out of date below it: {', '.join(stale)}. "
              f"Update them with: analysis-graph run {args.graph} --no-db")
    return 0


def cmd_output(args) -> int:
    g = _load(args.graph)
    nid, port = (args.ref.rsplit(".", 1) if "." in args.ref and args.ref.rsplit(".", 1)[0] in g.nodes
                 else (args.ref, None))
    node = _node(g, nid)
    print(f"{nid}  {node.file}  [{_state_word(g, nid)}]")
    if node.error:
        print("error:")
        print(_indent(node.error))
    ports = [port] if port else list(node.outputs or node.spec.outputs)
    if port and port not in node.spec.outputs and port not in node.outputs:
        raise CLIError(f"{nid} has no output {port!r}. Its outputs: {', '.join(node.spec.outputs)}")
    for p in ports:
        print(f"\n{nid}.{p}:")
        if p not in node.outputs:
            print("    (no result yet: run it with analysis-graph run GRAPH " + nid + ")")
            continue
        folder = g.results_folder(nid)
        meta = _results.read_meta(folder) if folder else None
        entry = (meta or {}).get("outputs", {}).get(p, {})
        saved = entry.get("view") or entry.get("file")
        if saved and folder is not None and (folder / saved).exists():
            print(f"    saved: {_rel(g, folder / saved)}")
        print(_indent(_describe_value(node.outputs[p], full=args.full)))
    if node.stdout.strip() and not port:
        print("\nprinted:")
        print(_indent(node.stdout, "    | ", max_lines=None if args.full else 60))
    return 0


# -------------------------------------------------------------------- main
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="analysis-graph",
        description="Build, run and look at analysis graphs: Python files wired together. "
                    "Run `analysis-graph guide` for how it works.")
    sub = parser.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    def add(name, help_, func, graph=True):
        p = sub.add_parser(name, help=help_, description=help_)
        if graph:
            p.add_argument("graph", help="the .graph.json file")
        p.set_defaults(func=func)
        return p

    add("guide", "print how graphs, steps and results work (written for Claude and people)",
        cmd_guide, graph=False)
    p = add("init-claude", "write the guide into CLAUDE.md in a folder, so Claude reads it on start",
            cmd_init_claude, graph=False)
    p.add_argument("folder", nargs="?", default=".")

    add("new", "create an empty graph file", cmd_new)
    p = add("show", "list the steps: file, inputs and where they come from, outputs, state", cmd_show)
    p.add_argument("--json", action="store_true", help="machine-readable")
    p = add("spec", "show the inputs and outputs a .py file would have as a step", cmd_spec, graph=False)
    p.add_argument("file")
    p.add_argument("--json", action="store_true")

    p = add("add", "add a .py file as a step, optionally wiring its inputs", cmd_add)
    p.add_argument("file", help="the .py file (relative to the current folder)")
    p.add_argument("--id", help="step id (default: the file name)")
    p.add_argument("--label", help="title shown on the card (default: the id)")
    p.add_argument("--in", dest="inputs", action="append", metavar="INPUT=STEP.OUTPUT",
                   help="wire an input to another step's output (repeatable)")
    p.add_argument("--set", action="append", metavar="INPUT=VALUE",
                   help="give an input a value, as a Python literal (repeatable)")
    p.add_argument("--x", type=float)
    p.add_argument("--y", type=float)

    p = add("connect", "wire STEP.OUTPUT into STEP.INPUT (replaces what fed that input)", cmd_connect)
    p.add_argument("source", metavar="STEP.OUTPUT")
    p.add_argument("target", metavar="STEP.INPUT")
    p = add("disconnect", "remove the wire into STEP.INPUT", cmd_disconnect)
    p.add_argument("target", metavar="STEP.INPUT")
    p = add("set", "set input values: INPUT=VALUE (Python literal); INPUT= goes back to the default",
            cmd_set)
    p.add_argument("step")
    p.add_argument("values", nargs="+", metavar="INPUT=VALUE")
    p = add("remove", "remove steps, their wires and their saved results", cmd_remove)
    p.add_argument("steps", nargs="+")
    p = add("skip", "leave steps out of runs (later steps reuse their last result)", cmd_skip)
    p.add_argument("steps", nargs="+")
    p = add("unskip", "include skipped steps in runs again", lambda a: cmd_skip(a, skip=False))
    p.add_argument("steps", nargs="+")
    p = add("move", "move a step's card on the canvas", cmd_move)
    p.add_argument("step")
    p.add_argument("x", type=float)
    p.add_argument("y", type=float)

    p = add("mermaid", "write the graph as a Mermaid diagram into README.md beside it "
                       "(done on every save; shows on GitHub)", cmd_mermaid)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--print", action="store_true", help="print the diagram instead")
    g.add_argument("--off", action="store_true", help="stop keeping it in README.md, and remove it")
    g.add_argument("--on", action="store_true", help="keep it in README.md again")

    p = add("run", "run the graph, or the named steps and what they depend on", cmd_run)
    p.add_argument("steps", nargs="*", metavar="STEP")
    p.add_argument("--force", action="store_true", help="re-run even steps that haven't changed")
    p.add_argument("--skip", action="append", metavar="STEP", help="leave a step out of this run")
    p.add_argument("--workers", type=int, help="steps at once (1 = one at a time)")
    p.add_argument("--lines", type=int, default=30, help="most printed lines shown per step")
    p.add_argument("--json", action="store_true", help="machine-readable")
    p.add_argument("--no-db", action="store_true",
                   help="this session can't reach databases: hold back steps that need one "
                        "(keeping their saved results) instead of running them. Same as "
                        "ANALYSIS_GRAPH_NO_DB=1")

    p = add("sql", "print the SQL a step would send to Snowflake, ready to run elsewhere "
                   "(nothing is sent)", cmd_sql)
    p.add_argument("step")
    p.add_argument("--rows", action="append", metavar="N=FILE",
                   help="rows statement N returned, for steps that need them to build later "
                        "statements (repeatable)")
    p.add_argument("--json", action="store_true", help="machine-readable")

    p = add("record", "attach results produced outside the graph to a step; it then shows as "
                      "done and the steps below can use it", cmd_record)
    p.add_argument("step")
    p.add_argument("--rows", action="append", metavar="N=FILE",
                   help="the rows statement N (from `sql`) returned, as .csv/.parquet/.json; "
                        "the step's code runs on them (repeatable)")
    p.add_argument("--output", action="append", metavar="OUTPUT=FILE",
                   help="set an output from a file instead (.csv/.parquet table, .json, .txt, "
                        ".npy, .pkl), for steps that open their own connection (repeatable)")
    p.add_argument("--value", action="append", metavar="OUTPUT=VALUE",
                   help="set an output to a Python literal, e.g. a table name (repeatable)")
    p.add_argument("--note", help="a note saved with the result, e.g. where it was run")

    p = add("output", "show what a step returned (and printed), from its saved results", cmd_output)
    p.add_argument("ref", metavar="STEP[.OUTPUT]")
    p.add_argument("--full", action="store_true", help="don't shorten long values")

    for name, help_ in (("open", "open the canvas in a browser tab"),
                        ("serve", "serve the canvas for an editor tab (used by JupyterLab and VS Code)")):
        p = sub.add_parser(name, help=help_, add_help=False)
        p.add_argument("rest", nargs=argparse.REMAINDER)
        p.set_defaults(func=None)
    return parser


def main(argv: list[str] | None = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("open", "serve"):
        from .server import main as server_main
        server_main(argv)
        return
    args = build_parser().parse_args(argv)
    try:
        graph = getattr(args, "graph", None)
        if args.cmd in EDITS and graph:
            # read, change and save the file without the canvas saving in between
            with edit_lock(Path(graph).resolve()):
                code = args.func(args)
        else:
            code = args.func(args)
    except (CLIError, GraphError, KeyError) as exc:
        msg = exc.args[0] if isinstance(exc, KeyError) and exc.args else exc
        print(f"error: {msg}", file=sys.stderr)
        code = 2
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        code = 2
    sys.exit(code)


if __name__ == "__main__":
    main()
