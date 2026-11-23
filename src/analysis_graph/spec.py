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
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

ENTRYPOINT = "run"
DEFAULT_OUTPUT = "result"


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
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)) and stmt.name == ENTRYPOINT:
            run_fn = stmt

    if run_fn is None:
        return NodeSpec(inputs=[], outputs=declared or [], doc=doc,
                        error=f"No `def {ENTRYPOINT}(...)` function found")

    inputs: list[Port] = []
    args = run_fn.args
    positional = list(args.posonlyargs) + list(args.args)
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
    for arg, default in zip(positional, defaults):
        inputs.append(_port(arg.arg, default))
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        inputs.append(_port(arg.arg, default))

    outputs = declared if declared is not None else _returned_keys(run_fn)
    return NodeSpec(inputs=inputs, outputs=outputs or [DEFAULT_OUTPUT],
                    doc=doc or (ast.get_docstring(run_fn) or ""))


def parse_file(path: str | Path) -> NodeSpec:
    return parse_source(Path(path).read_text(encoding="utf-8"))


def _port(name: str, default: ast.expr | None) -> Port:
    if default is None:
        return Port(name)
    return Port(name, has_default=True, default_repr=ast.unparse(default))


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
