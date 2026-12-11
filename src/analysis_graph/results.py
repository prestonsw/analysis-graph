"""Saving node results to disk so they survive a kernel restart.

Layout, next to ``my_analysis.graph.json``::

    my_analysis.results/
      summarize/                 one folder per node (named by node id)
        meta.json                cache key, run time, duration, and an index of the outputs
        stdout.txt               anything the step printed (only if it printed something)
        stats.json               one file per output, in a format that suits its type
      plot/
        meta.json
        figure.png               a picture you can open directly ...
        figure.pkl               ... and the object itself, used to reload it

Formats: JSON for plain data (dicts, lists, numbers, strings), ``.txt`` for long text,
``.npy`` for NumPy arrays, ``.parquet`` for pandas tables (``.pkl`` if pyarrow is missing),
PNG + pickle for matplotlib figures, and pickle for everything else.
"""

from __future__ import annotations

import json
import pickle
import shutil
import time
from pathlib import Path
from typing import Any

META = "meta.json"
#: written by ``analysis-graph run`` while it runs: which steps are running and waiting
LIVE = ".run.json"
RESULTS_VERSION = 1


def results_dir_for(graph_path: Path) -> Path:
    """``analysis.graph.json`` -> ``analysis.results`` in the same folder."""
    name = graph_path.name
    for suffix in (".graph.json", ".json"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    return graph_path.parent / f"{name}.results"


# ------------------------------------------------------------------ writing
def write_node(folder: Path, node_id: str, file: str, cache_key: str, outputs: dict[str, Any],
               stdout: str, duration: float | None,
               titles: dict[str, dict] | None = None) -> list[str]:
    """Write a node's results into ``folder`` (replacing what was there).

    ``titles`` (``{port: {"title", "subtitle"}}``, from ``ag.titled``) go in each output's
    entry in ``meta.json``.

    Returns the names of outputs that could not be saved (they stay in memory only).
    """
    tmp = folder.with_name(folder.name + ".tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    index, skipped = {}, []
    for name, value in outputs.items():
        try:
            index[name] = _write_value(tmp, name, value)
        except Exception as exc:  # unpicklable objects, missing writers, ...
            skipped.append(name)
            index[name] = {"saved": False, "type": _type_name(value), "reason": f"{type(exc).__name__}: {exc}"}
        index[name].update((titles or {}).get(name) or {})
        items = {k[len(name) + 1:-1]: v for k, v in (titles or {}).items() if k.startswith(name + "[")}
        if items:
            index[name]["item_titles"] = items
    if stdout:
        (tmp / "stdout.txt").write_text(stdout, encoding="utf-8")
    meta = {
        "version": RESULTS_VERSION,
        "node": node_id,
        "file": file,
        "cache_key": cache_key,
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "duration": duration,
        "outputs": index,
    }
    (tmp / META).write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    remove_node(folder)
    tmp.replace(folder)
    return skipped


def write_error(folder: Path, node_id: str, file: str, error: str, stdout: str,
                duration: float | None, trace: str | None = None) -> None:
    """Record that a step failed: its error and what it printed, with no outputs."""
    tmp = folder.with_name(folder.name + ".tmp")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    if stdout:
        (tmp / "stdout.txt").write_text(stdout, encoding="utf-8")
    meta = {"version": RESULTS_VERSION, "node": node_id, "file": file, "cache_key": None,
            "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "duration": duration,
            "error": error, "outputs": {}}
    if trace:
        meta["trace"] = trace
    (tmp / META).write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    remove_node(folder)
    tmp.replace(folder)


def read_stdout(folder: Path) -> str:
    f = folder / "stdout.txt"
    try:
        return f.read_text(encoding="utf-8")
    except OSError:
        return ""


def remove_node(folder: Path) -> None:
    if folder.exists():
        shutil.rmtree(folder)


def _write_value(folder: Path, name: str, value: Any) -> dict:
    kind = _type_name(value)
    entry: dict[str, Any] = {"saved": True, "type": kind}
    summary = describe(value)
    if summary:
        entry["summary"] = summary

    # matplotlib figure: PNG for people, pickle for reloading
    if _is_instance(value, "matplotlib.figure", "Figure"):
        value.savefig(folder / f"{name}.png", dpi=110, bbox_inches="tight")
        _pickle(folder / f"{name}.pkl", value)
        entry.update(format="figure", file=f"{name}.pkl", view=f"{name}.png")
        return entry

    # pandas
    if _is_instance(value, "pandas", "DataFrame"):
        _csv_copy(folder, name, value, entry)
        try:
            value.to_parquet(folder / f"{name}.parquet")
            entry.update(format="parquet", file=f"{name}.parquet")
            return entry
        except Exception:
            pass  # no pyarrow/fastparquet, or columns parquet can't hold
    # numpy
    if _is_instance(value, "numpy", "ndarray") and value.dtype != object:
        import numpy as np

        np.save(folder / f"{name}.npy", value, allow_pickle=False)
        entry.update(format="npy", file=f"{name}.npy")
        return entry

    # plain text
    if isinstance(value, str) and ("\n" in value or len(value) > 200):
        (folder / f"{name}.txt").write_text(value, encoding="utf-8")
        entry.update(format="text", file=f"{name}.txt")
        return entry

    # plain data that survives a JSON round trip exactly
    if _json_roundtrips(value):
        (folder / f"{name}.json").write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
        entry.update(format="json", file=f"{name}.json")
        return entry

    _pickle(folder / f"{name}.pkl", value)
    entry.update(format="pickle", file=f"{name}.pkl")
    return entry


def describe(value: Any) -> dict:
    """A few facts about a value for listings (the README's results, say), so they can be
    shown without loading the file again: a table's size and columns, an array's shape, a
    collection's length, a number itself. Never the data."""
    try:
        if _is_instance(value, "pandas", "DataFrame"):
            cols = [str(c) for c in list(value.columns)[:30]]
            return {"rows": int(value.shape[0]), "columns": int(value.shape[1]), "names": cols}
        if _is_instance(value, "pandas", "Series"):
            return {"rows": int(value.shape[0])}
        shape = getattr(value, "shape", None)
        if isinstance(shape, tuple) and all(isinstance(d, int) for d in shape):
            return {"shape": list(shape)}
        if isinstance(value, bool) or value is None:
            return {"value": value}
        if isinstance(value, (int, float)) and type(value) in (int, float):
            if isinstance(value, float) and value != value:
                return {}
            return {"value": value}
        if isinstance(value, (str, bytes, list, tuple, dict, set)):
            return {"length": len(value)}
    except Exception:
        pass
    return {}


#: tables up to this many cells also get a CSV copy, which GitHub shows as a table and the
#: README links to; bigger ones are kept only in their compact format
CSV_MAX_CELLS = 2_000_000


def _csv_copy(folder: Path, name: str, df: Any, entry: dict) -> None:
    """Also save a table as ``<name>.csv``, for people (and GitHub) to read."""
    try:
        if int(df.shape[0]) * max(1, int(df.shape[1])) > CSV_MAX_CELLS:
            return
        df.to_csv(folder / f"{name}.csv", index=_has_named_index(df))
        entry["csv"] = f"{name}.csv"
    except Exception:
        pass


def _has_named_index(df: Any) -> bool:
    """Keep the index in the CSV unless it's just 0, 1, 2, ..."""
    try:
        idx = df.index
        return not (type(idx).__name__ == "RangeIndex" and idx.start == 0 and idx.step == 1
                    and idx.name is None)
    except Exception:
        return True


# ------------------------------------------------------------------ reading
def read_meta(folder: Path) -> dict | None:
    try:
        meta = json.loads((folder / META).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) and meta.get("version") == RESULTS_VERSION else None


def read_node(folder: Path, meta: dict) -> tuple[dict[str, Any], str] | None:
    """Load outputs and stdout. Returns None if any output is missing or unreadable."""
    outputs = {}
    for name, entry in meta.get("outputs", {}).items():
        if not entry.get("saved"):
            return None
        try:
            outputs[name] = _read_value(folder / entry["file"], entry["format"])
        except Exception:
            return None
    stdout_file = folder / "stdout.txt"
    stdout = stdout_file.read_text(encoding="utf-8") if stdout_file.exists() else ""
    return outputs, stdout


def read_titles(meta: dict) -> dict[str, dict]:
    """The titles the code gave each output (``ag.titled``), from ``meta.json``."""
    out = {}
    for name, entry in (meta.get("outputs") or {}).items():
        if isinstance(entry, dict):
            t = {k: entry[k] for k in ("title", "subtitle") if isinstance(entry.get(k), str) and entry[k]}
            if t:
                out[name] = t
            for key, t in (entry.get("item_titles") or {}).items():
                if isinstance(t, dict):
                    t = {k: t[k] for k in ("title", "subtitle") if isinstance(t.get(k), str) and t[k]}
                    if t:
                        out[f"{name}[{key}]"] = t
    return out


def _read_value(path: Path, fmt: str) -> Any:
    if fmt == "json":
        return json.loads(path.read_text(encoding="utf-8"))
    if fmt == "text":
        return path.read_text(encoding="utf-8")
    if fmt == "npy":
        import numpy as np

        return np.load(path, allow_pickle=False)
    if fmt == "parquet":
        import pandas as pd

        return pd.read_parquet(path)
    if fmt in ("pickle", "figure"):
        with path.open("rb") as f:
            return pickle.load(f)
    raise ValueError(f"Unknown format {fmt!r}")


# ------------------------------------------------------------------ helpers
def _pickle(path: Path, value: Any) -> None:
    data = pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL)
    path.write_bytes(data)


def _type_name(value: Any) -> str:
    t = type(value)
    return t.__name__ if t.__module__ == "builtins" else f"{t.__module__}.{t.__qualname__}"


def _is_instance(value: Any, module_prefix: str, cls_name: str) -> bool:
    return any(c.__name__ == cls_name and c.__module__.startswith(module_prefix)
               for c in type(value).__mro__)


def _json_roundtrips(value: Any) -> bool:
    try:
        return _strict_types(value)
    except RecursionError:
        return False


def _strict_types(value: Any) -> bool:
    """True only for exact JSON types (no tuples, no int/float subclasses, no NaN)."""
    if value is None or type(value) in (bool, int, str):
        return True
    if type(value) is float:
        return value == value and value not in (float("inf"), float("-inf"))
    if type(value) is list:
        return all(_strict_types(v) for v in value)
    if type(value) is dict:
        return all(type(k) is str and _strict_types(v) for k, v in value.items())
    return False
