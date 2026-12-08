"""Steps whose database work is done somewhere else.

Sometimes the process running the graph can't reach the database, but someone (or
something) else can: Claude at work, say, can run SQL through its own connection but not
from the graph's Python. Two pieces make that work:

``sql(graph, step)`` (``analysis-graph sql``)
    Runs the step's Python with a stand-in for ``sf`` that records each statement instead of
    sending it, and returns them numbered, exactly as they would reach Snowflake, with
    their parameters filled in. Nothing touches the database. Linked ``.sql`` files and
    ``.format()``/f-string substitutions come out already resolved, because the step's own
    code built them.

``record(graph, step, ...)`` (``analysis-graph record``)
    Attaches the results of running those statements elsewhere. Give the rows a query
    returned (a CSV, Parquet or JSON file per statement) and the step's Python runs again
    with them in place of the database, so whatever it does with them (cleaning, a chart)
    still happens, and its outputs are what a normal run would have produced. Statements
    that return nothing the step reads, like ``create_table``, just count as done. Or give
    the outputs themselves, for steps that open their own connection instead of using ``sf``.

Either way the result is saved like any run: with the current cache key (code, values,
linked SQL and inputs), so the card shows as done, the steps below can use it, and the
next real run skips it unless something changes. ``meta.json`` notes that it was recorded,
and from what.
"""

from __future__ import annotations

import datetime as _dt
import decimal
import json
import textwrap
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import snowflake_session as _sf


class OfflineError(Exception):
    pass


class MissingRows(OfflineError):
    """The step reads the rows of a statement whose result wasn't given."""


@dataclass
class Statement:
    n: int  # 1-based, in the order the step sends them
    sql: str  # as sent, with placeholders
    params: Any = None
    #: the step reads rows from it (``sf.query``/``sf.table``/``sf.execute``)
    returns_rows: bool = False
    kind: str = "statement"  # query | execute | statement

    @property
    def resolved(self) -> str:
        """The statement with its parameters filled in, ready to paste and run."""
        return render(self.sql, self.params)

    def to_dict(self) -> dict:
        return {"n": self.n, "kind": self.kind, "returns_rows": self.returns_rows,
                "sql": self.resolved, "template": self.sql if self.params is not None else None,
                "params": self.params}


@dataclass
class Capture:
    step: str
    statements: list[Statement] = field(default_factory=list)
    error: str | None = None  # the step's own error, if its Python failed
    stdout: str = ""
    linked: list[tuple[str, str]] = field(default_factory=list)  # (input, file)


# ------------------------------------------------------------ the stand-in
class _Cursor:
    def __init__(self, session: "OfflineSnowflake"):
        self.session = session
        self.description = None
        self.statement: Statement | None = None
        self.sfqid = None

    def execute(self, sql, params=None):
        st = Statement(len(self.session.statements) + 1, sql, params)
        self.session.statements.append(st)
        self.statement = st
        data = self.session.data.get(st.n)
        cols = list(data.columns) if data is not None and hasattr(data, "columns") else ["?"]
        # always "has rows": whether the step reads them is what tells a query apart
        self.description = [(str(c), None, None, None, None, None, None) for c in cols]
        return self

    def _rows(self, kind: str):
        st = self.statement
        st.returns_rows, st.kind = True, kind
        data = self.session.data.get(st.n)
        if data is None and self.session.strict and kind == "query":
            raise MissingRows(
                f"statement {st.n} returns rows that this step uses, and none were given for "
                f"it. Run it yourself and pass the result: --rows {st.n}=FILE.csv")
        return data

    def fetch_pandas_all(self):
        data = self._rows("query")
        import pandas as pd
        return data.copy() if data is not None else pd.DataFrame()

    def fetchall(self):
        data = self._rows("execute")
        if data is None:
            return []
        return [tuple(r) for r in data.itertuples(index=False, name=None)]

    def fetchone(self):
        rows = self.fetchall()
        return rows[0] if rows else None

    def close(self):
        pass


class _Connection:
    def __init__(self, session):
        self.session = session

    def cursor(self):
        return _Cursor(self.session)

    def is_closed(self):
        return False

    def close(self):
        pass


class OfflineSnowflake(_sf.Snowflake):
    """Stands in for the graph's Snowflake session: records statements, sends nothing.

    ``data`` maps a statement's number to the rows it returned elsewhere (a DataFrame).
    With ``strict``, a query whose rows the step reads but weren't given is an error;
    otherwise it returns no rows (enough to see which statements a step sends).
    """

    def __init__(self, settings=None, data: dict[int, Any] | None = None, strict: bool = False):
        self.statements: list[Statement] = []
        self.data = dict(data or {})
        self.strict = strict
        super().__init__(settings or {}, connect=lambda **_kw: _Connection(self))

    def cursor(self):
        return _Cursor(self)

    def cancel_running(self) -> int:
        return 0

    def __repr__(self) -> str:
        return f"<offline Snowflake stand-in, {len(self.statements)} statements recorded>"


# ------------------------------------------------------------- rendering
def _literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float, decimal.Decimal)):
        return repr(value) if not isinstance(value, decimal.Decimal) else str(value)
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return "'" + value.isoformat() + "'"
    if isinstance(value, (list, tuple, set)):
        return "(" + ", ".join(_literal(v) for v in value) + ")"
    return "'" + str(value).replace("'", "''") + "'"


def render(sql: str, params: Any) -> str:
    """Fill in parameters the way the Snowflake connector does by default (``pyformat``:
    ``%s`` with a sequence, ``%(name)s`` with a dict; ``?``/``:1`` placeholders too)."""
    if params is None:
        return sql
    try:
        if isinstance(params, dict):
            return sql % {k: _literal(v) for k, v in params.items()}
        seq = list(params) if isinstance(params, (list, tuple)) else [params]
        if "%s" in sql:
            return sql % tuple(_literal(v) for v in seq)
        out = sql
        for i, v in enumerate(seq, 1):
            out = out.replace(f":{i}", _literal(v))
        for v in seq:
            out = out.replace("?", _literal(v), 1)
        return out
    except (TypeError, ValueError, KeyError):
        return f"{sql}\n-- parameters: {params!r}"


# ------------------------------------------------------------ running it
def _run_offline(graph, nid: str, session: OfflineSnowflake):
    """Run one step's code against ``session``; returns (job, outcome)."""
    from .graph import _execute, _Job, _run_environment

    node = graph.nodes[nid]
    graph.refresh(nid)
    kwargs, cache_key, problem = graph._prepare(nid)
    if problem:
        state, why = problem
        raise OfflineError(f"{nid} can't run yet: {why}" if state == "blocked" else why)
    if node.spec.uses_snowflake:
        kwargs = {**kwargs, _sf.PARAM: session}
    job = _Job(nid, graph.resolve(node.file), graph.source(nid), kwargs, cache_key,
               list(node.spec.outputs), session)
    with _run_environment(graph.workspace, {str(graph.resolve(node.file).parent)}):
        outcome = _execute(job)
    return job, outcome


def sql(graph, nid: str) -> Capture:
    """The statements step ``nid`` would send to Snowflake, without sending any.

    The steps it depends on must have results (run, recorded, or saved earlier).
    """
    with graph.lock:
        node = graph.nodes[nid]
        cap = Capture(nid, linked=graph.linked_files(nid))
        if not node.spec.uses_snowflake:
            if node.spec.uses_database:
                cap.error = (f"{nid} opens its own database connection (it doesn't take `sf`), so "
                             "its statements can't be listed. Read its code and linked files.")
            return cap
        session = OfflineSnowflake(graph.snowflake_settings, strict=False)
        _job, outcome = _run_offline(graph, nid, session)
        cap.statements, cap.stdout = session.statements, outcome.stdout
        if outcome.error:
            cap.error = outcome.error
        return cap


def read_table(path: str | Path):
    """A DataFrame from a CSV, TSV, Parquet, JSON (records or columns), Excel or pickle file."""
    import pandas as pd

    p = Path(path)
    if not p.is_file():
        raise OfflineError(f"File not found: {path}")
    suffix = p.suffix.lower()
    if suffix == ".csv":
        return pd.read_csv(p)
    if suffix in (".tsv", ".tab"):
        return pd.read_csv(p, sep="\t")
    if suffix in (".parquet", ".pq"):
        return pd.read_parquet(p)
    if suffix == ".json":
        return pd.read_json(p)
    if suffix in (".jsonl", ".ndjson"):
        return pd.read_json(p, lines=True)
    if suffix in (".xlsx", ".xls"):
        return pd.read_excel(p)
    if suffix in (".pkl", ".pickle"):
        return pd.read_pickle(p)
    raise OfflineError(f"Don't know how to read {p.name}: use .csv, .tsv, .parquet, .json or .jsonl")


def read_value(path: str | Path) -> Any:
    """An output value from a file: tables as DataFrames, ``.json`` as data, ``.txt`` as text,
    ``.npy`` as an array, ``.pkl`` unpickled."""
    p = Path(path)
    if not p.is_file():
        raise OfflineError(f"File not found: {path}")
    suffix = p.suffix.lower()
    if suffix == ".json":
        return json.loads(p.read_text(encoding="utf-8"))
    if suffix in (".txt", ".sql", ".md"):
        return p.read_text(encoding="utf-8")
    if suffix == ".npy":
        import numpy as np
        return np.load(p, allow_pickle=False)
    if suffix in (".pkl", ".pickle"):
        import pickle
        with p.open("rb") as f:
            return pickle.load(f)
    return read_table(p)


def record(graph, nid: str, rows: dict[int, Any] | None = None,
           outputs: dict[str, Any] | None = None, sources: dict | None = None,
           note: str | None = None) -> list[str]:
    """Attach a result produced elsewhere to step ``nid`` and save it like a normal run.

    ``rows`` maps statement numbers (from :func:`sql`) to the rows they returned (DataFrames,
    or paths of files holding them). The step's code runs with those in place of the
    database, and its outputs are recorded. Statements whose rows the step doesn't read
    (``create_table`` and the like) are taken as done.

    ``outputs`` sets the step's outputs directly instead (values, or paths of files): for
    steps that open their own connection. Every output must be given.

    Returns the steps below ``nid`` whose results are now out of date.
    """
    with graph.lock:
        node = graph.nodes[nid]
        sources = dict(sources or {})
        start = time.perf_counter()
        if outputs is not None:
            if rows:
                raise OfflineError("Give either the rows of statements or the outputs, not both")
            missing = [o for o in node.spec.outputs if o not in outputs]
            extra = [o for o in outputs if o not in node.spec.outputs]
            if extra:
                raise OfflineError(f"{nid} has no output {extra[0]!r}. Its outputs: "
                                   f"{', '.join(node.spec.outputs)}")
            if missing:
                raise OfflineError(f"Give every output of {nid}; missing: {', '.join(missing)}")
            graph.refresh(nid)
            _kwargs, cache_key, problem = graph._prepare(nid)
            if problem:
                raise OfflineError(f"{nid} can't be recorded yet: {problem[1]}")
            values = {}
            for name, v in outputs.items():
                if isinstance(v, (str, Path)) and Path(v).suffix and Path(v).is_file():
                    sources.setdefault(f"output {name}", str(v))
                    v = read_value(v)
                values[name] = v
            how, stdout = "outputs", ""
            statements: list[Statement] = []
        else:
            data = {}
            for n, v in (rows or {}).items():
                if isinstance(v, (str, Path)):
                    sources.setdefault(f"statement {n}", str(v))
                    v = read_table(v)
                data[int(n)] = v
            if not node.spec.uses_snowflake:
                raise OfflineError(
                    f"{nid} doesn't take `sf`, so its statements can't be replayed. Give its "
                    f"outputs instead: --output NAME=FILE (outputs: {', '.join(node.spec.outputs)})")
            session = OfflineSnowflake(graph.snowflake_settings, data=data, strict=True)
            job, outcome = _run_offline(graph, nid, session)
            if outcome.error:
                raise OfflineError(f"{nid}'s code failed while replaying the results:\n{outcome.error}")
            unknown = sorted(set(data) - {s.n for s in session.statements})
            if unknown:
                raise OfflineError(f"{nid} sends {len(session.statements)} statements; there is no "
                                   f"statement {unknown[0]}")
            cache_key, values, stdout = job.cache_key, outcome.outputs, outcome.stdout
            how, statements = "rows", session.statements
        node.outputs = values
        node.cache_key = cache_key
        node.recorded = {
            "how": how,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "from": sources,
            "statements": [{"n": s.n, "sql": textwrap.dedent(s.resolved).strip(),
                            "returns_rows": s.returns_rows}
                           for s in statements],
            **({"note": note} if note else {}),
        }
        what = ", ".join(f"{k}: {v}" for k, v in sources.items()) or "values given directly"
        node.stdout = (f"[analysis-graph] recorded: run outside the graph ({what})"
                       + (f". {note}" if note else "") + "\n" + (stdout or ""))
        graph._finish(node, "done", start=start)
        # the steps below are out of date only if what they were computed from changed
        stale = []
        for d in graph.topological_order(graph.descendants(nid)):
            dn = graph.nodes[d]
            if dn.state != "done":
                continue
            _kw, key, problem = graph._prepare(d)
            if problem is not None or key != dn.cache_key:
                dn.state = "stale"
                stale.append(d)
        graph._emit(None)
        return stale
