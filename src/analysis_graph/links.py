"""Finding files on disk from the canvas: Jupyter file-browser links and "show in folder".

In JupyterLab / Notebook the canvas links to the Jupyter file browser, which needs paths
relative to the Jupyter server's root folder. The kernel finds the running servers' roots
here. "Show in folder" asks the kernel to open the computer's file manager instead, which
works wherever the kernel runs on your own machine (VS Code included).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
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


def jupyter_roots(workspace: Path, servers: list[dict]) -> list[dict]:
    """For each server whose root folder holds the workspace: base URL, port, and the
    workspace's path relative to that root (``""`` when they are the same folder)."""
    out = []
    for s in servers:
        try:
            rel = workspace.resolve().relative_to(s["root"]).as_posix()
        except ValueError:
            continue
        out.append({"base_url": s["base_url"], "port": s["port"], "prefix": "" if rel == "." else rel})
    return out


def file_manager_name() -> str:
    if sys.platform == "darwin":
        return "Finder"
    if sys.platform.startswith("win"):
        return "File Explorer"
    return "file manager"


def reveal_in_file_manager(path: Path) -> None:
    """Open the computer's file manager at ``path``, selecting it where the OS allows."""
    path = Path(path).resolve()
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)], **quiet)
    elif sys.platform.startswith("win"):
        subprocess.Popen(["explorer", f"/select,{path}"], **quiet)
    else:
        # freedesktop file managers (Nautilus, Dolphin, Nemo, ...) can select the file
        if shutil.which("dbus-send"):
            done = subprocess.run(
                ["dbus-send", "--session", "--print-reply", "--dest=org.freedesktop.FileManager1",
                 "/org/freedesktop/FileManager1", "org.freedesktop.FileManager1.ShowItems",
                 f"array:string:{path.as_uri()}", "string:"], **quiet, timeout=5)
            if done.returncode == 0:
                return
        target = path if path.is_dir() else path.parent
        opener = "xdg-open" if shutil.which("xdg-open") else None
        if opener is None:
            raise OSError("No file manager found (xdg-open is not installed)")
        subprocess.Popen([opener, str(target)], **quiet)


def display_path(path: Path, workspace: Path) -> str:
    """``path`` relative to the workspace when it is inside it, else absolute (posix)."""
    try:
        return path.resolve().relative_to(workspace).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def is_within(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except ValueError:
        return False
