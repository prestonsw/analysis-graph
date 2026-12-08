"""Read a Python file's interface (its inputs and outputs) without running it.

A node file is an ordinary Python file that defines a ``run`` function:

    OUTPUTS = ["df"]            # optional: names of the values it produces

    def run(path="data.csv"):   # parameters are the node's inputs
        import pandas as pd
        return {"df": pd.read_csv(path)}

Inputs are the parameters of ``run``. Outputs come from, in order:
1. a module-level ``OUTPUTS`` list/tuple of strings,
2. the string keys of dict literals returned from ``run``,
3. a single output named ``result``.

Steps run in parallel when they can. A file that uses ``matplotlib.pyplot`` (or seaborn /
pylab, which use it) runs on the kernel's main thread instead, one at a time, because pyplot
is not thread-safe. ``PARALLEL = False`` at the top of a file forces that for any step, and
``PARALLEL = True`` opts a pyplot file back in.

A parameter named ``sf`` is not an input port: the graph passes in its shared Snowflake
session there (see :mod:`analysis_graph.snowflake_session`).
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

ENTRYPOINT = "run"
DEFAULT_OUTPUT = "result"
#: modules whose use means a step must not run on a worker thread
MAIN_THREAD_MODULES = ("matplotlib.pyplot", "pylab", "seaborn")
#: modules whose import means a step talks to a database (see ``NodeSpec.uses_database``)
DATABASE_MODULES = ("snowflake.connector", "snowflake.snowpark", "psycopg", "psycopg2",
                    "pyodbc", "pymysql", "MySQLdb", "mysql.connector", "sqlalchemy",
                    "oracledb", "cx_Oracle", "databricks", "google.cloud.bigquery",
                    "redshift_connector", "teradatasql", "pymssql", "trino", "duckdb_remote")
#: ``run`` parameters the graph fills in itself; they don't appear as input ports
INJECTED_PARAMS = ("sf",)


@dataclass
class Port:
    name: str
    has_default: bool = False
    default_repr: str | None = None

    def to_dict(self) -> dict:
        return {"name": self.name, "has_default": self.has_default, "default": self.default_repr}


@dataclass
class NodeSpec:
    inputs: list[Port] = field(default_factory=list)
    outputs: list[str] = field(default_factory=lambda: [DEFAULT_OUTPUT])
    doc: str = ""
    error: str | None = None
    #: run on the kernel's main thread, never alongside another main-thread step
    main_thread: bool = False
    #: injected parameters ``run`` asks for, e.g. ``["sf"]`` for the Snowflake session
    injected: list[str] = field(default_factory=list)
    #: imports a database client, or says ``USES_DATABASE = True`` (``False`` overrides)
    database: bool = False

    @property
    def uses_database(self) -> bool:
        """True for steps that need a database: they take ``sf``, import a database client
        (``snowflake.connector``, ``sqlalchemy``, ...), or set ``USES_DATABASE = True``.
        Sessions without database access (``ANALYSIS_GRAPH_NO_DB=1``) hold these back."""
        return self.database or self.uses_snowflake

    @property
    def uses_snowflake(self) -> bool:
        return "sf" in self.injected

    @property
    def input_names(self) -> list[str]:
        return [p.name for p in self.inputs]


def parse_source(source: str) -> NodeSpec:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return NodeSpec(inputs=[], outputs=[], error=f"SyntaxError line {exc.lineno}: {exc.msg}")

    doc = ast.get_docstring(tree) or ""
    declared: list[str] | None = None
    parallel: bool | None = None
    database: bool | None = None
    run_fn: ast.FunctionDef | ast.AsyncFunctionDef | None = None

    for stmt in tree.body:
        if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            if any(isinstance(t, ast.Name) and t.id == "OUTPUTS" for t in targets):
                try:
                    value = ast.literal_eval(stmt.value)
                    if isinstance(value, str):
                        value = [value]
                    declared = [str(v) for v in value]
                except Exception:
                    pass
            if any(isinstance(t, ast.Name) and t.id == "USES_DATABASE" for t in targets):
                try:
                    database = bool(ast.literal_eval(stmt.value))
                except Exception:
                    pass
            if any(isinstance(t, ast.Name) and t.id == "PARALLEL" for t in targets):
                try:
                    parallel = bool(ast.literal_eval(stmt.value))
                except Exception:
                    pass
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name == ENTRYPOINT:
            run_fn = stmt

    main_thread = not parallel if parallel is not None else _uses_main_thread_module(tree)
    uses_db = database if database is not None else _imports_any(tree, DATABASE_MODULES)
    if run_fn is None:
        return NodeSpec(inputs=[], outputs=declared or [], doc=doc,
                        error=f"No `def {ENTRYPOINT}(...)` function found", main_thread=main_thread)

    inputs: list[Port] = []
    injected: list[str] = []
    args = run_fn.args
    positional = list(args.posonlyargs) + list(args.args)
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    for arg, default in list(zip(positional, defaults)) + list(zip(args.kwonlyargs, args.kw_defaults)):
        if arg.arg in INJECTED_PARAMS:
            injected.append(arg.arg)
        else:
            inputs.append(_port(arg.arg, default))

    outputs = declared if declared is not None else _returned_keys(run_fn)
    return NodeSpec(inputs=inputs, outputs=outputs or [DEFAULT_OUTPUT],
                    doc=doc or (ast.get_docstring(run_fn) or ""), main_thread=main_thread,
                    injected=injected, database=uses_db)


def parse_file(path: str | Path) -> NodeSpec:
    return parse_source(Path(path).read_text(encoding="utf-8"))


def _port(name: str, default: ast.expr | None) -> Port:
    if default is None:
        return Port(name)
    return Port(name, has_default=True, default_repr=ast.unparse(default))


def _uses_main_thread_module(tree: ast.AST) -> bool:
    """True if the file imports pyplot (or a library built on it) anywhere."""
    return _imports_any(tree, MAIN_THREAD_MODULES)


def _imports_any(tree: ast.AST, modules: tuple[str, ...]) -> bool:
    """True if the file imports any of ``modules`` (or something inside one) anywhere."""
    def hit(name: str) -> bool:
        return any(name == m or name.startswith(m + ".") for m in modules)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if any(hit(a.name) for a in node.names):
                return True
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            if hit(node.module) or any(hit(f"{node.module}.{a.name}") for a in node.names):
                return True
    return False


def _returned_keys(fn: ast.AST) -> list[str]:
    keys: list[str] = []
    for node in _walk_own_body(fn):
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Dict):
            for k in node.value.keys:
                if isinstance(k, ast.Constant) and isinstance(k.value, str) and k.value not in keys:
                    keys.append(k.value)
    return keys


def _walk_own_body(fn: ast.AST):
    """Walk a function body without descending into nested functions/classes."""
    stack = list(ast.iter_child_nodes(fn))
    while stack:
        node = stack.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            stack.extend(ast.iter_child_nodes(node))
