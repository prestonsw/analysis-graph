"""Links from canvas previews to the saved image files.

In JupyterLab / Notebook the canvas opens ``<base_url>files/<path>`` in a new tab, which
needs the image's path relative to the Jupyter server's root folder. The kernel finds the
running servers' roots here. Where there is no Jupyter server page (VS Code, for one) the
canvas asks the kernel to open the file with the computer's default image viewer instead.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


def jupyter_servers() -> list[dict]:
    """Running Jupyter servers on this machine: ``[{"root": Path, "base_url": str, "port": int}]``."""
    found = []
    for modname in ("jupyter_server.serverapp", "notebook.notebookapp"):
        try:
            mod = __import__(modname, fromlist=["list_running_servers"])
            servers = list(mod.list_running_servers())
        except Exception:
            continue
        for s in servers:
            root = s.get("root_dir") or s.get("notebook_dir")
            if root:
                found.append({"root": Path(root).resolve(), "base_url": s.get("base_url") or "/",
                              "port": s.get("port")})
    return found


def server_paths(path: Path, servers: list[dict]) -> list[dict]:
    """For each server whose root folder holds ``path``: its base URL, port and the relative path."""
    out = []
    for s in servers:
        try:
            rel = path.resolve().relative_to(s["root"]).as_posix()
        except ValueError:
            continue
        out.append({"base_url": s["base_url"], "port": s["port"], "rel": rel})
    return out


def open_with_default_app(path: Path) -> None:
    """Open a file in the computer's default viewer (for kernels running locally)."""
    if sys.platform.startswith("win"):
        os.startfile(str(path))  # type: ignore[attr-defined]
        return
    cmd = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.Popen([cmd, str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def temp_png(data: bytes, name: str) -> Path:
    folder = Path(tempfile.gettempdir()) / "analysis-graph"
    folder.mkdir(exist_ok=True)
    path = folder / f"{name}.png"
    path.write_bytes(data)
    return path
