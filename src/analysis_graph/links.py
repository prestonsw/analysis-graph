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


def copy_png_to_clipboard(png: bytes) -> None:
    """Put a PNG image on this computer's clipboard, so it can be pasted into other apps."""
    import tempfile

    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.PIPE}
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        f.write(png)
        tmp = Path(f.name)
    try:
        if sys.platform == "darwin":
            script = f'set the clipboard to (read (POSIX file "{tmp}") as «class PNGf»)'
            cmd = ["osascript", "-e", script]
        elif sys.platform.startswith("win"):
            ps = ("Add-Type -AssemblyName System.Windows.Forms, System.Drawing; "
                  f"$img = [System.Drawing.Image]::FromFile('{tmp}'); "
                  "[System.Windows.Forms.Clipboard]::SetImage($img); $img.Dispose()")
            cmd = ["powershell", "-NoProfile", "-STA", "-Command", ps]
        elif shutil.which("wl-copy"):
            cmd = ["wl-copy", "--type", "image/png"]
        elif shutil.which("xclip"):
            cmd = ["xclip", "-selection", "clipboard", "-t", "image/png", "-i", str(tmp)]
        else:
            raise OSError("No clipboard tool found (install wl-clipboard or xclip)")
        if cmd[0] in ("wl-copy", "xclip"):
            # these keep running to serve the clipboard, so don't wait for them to exit
            with open(tmp, "rb") as src:
                subprocess.Popen(cmd, stdin=src, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
            return
        done = subprocess.run(cmd, **quiet, timeout=20)
        if done.returncode != 0:
            raise OSError(f"Copying the image failed: {done.stderr.decode(errors='replace').strip()[:200]}")
    finally:
        if not sys.platform.startswith("linux"):
            tmp.unlink(missing_ok=True)
        else:
            # xclip reads the file after we return; clean up a moment later
            import threading
            threading.Timer(10, lambda: tmp.unlink(missing_ok=True)).start()


def copy_text_to_clipboard(text: str) -> None:
    """Put text on this computer's clipboard (for "Copy table" when the page can't)."""
    data = text.encode("utf-8")
    if sys.platform == "darwin":
        cmd = ["pbcopy"]
    elif sys.platform.startswith("win"):
        # clip.exe mangles non-ASCII text; PowerShell reads UTF-8 from stdin
        cmd = ["powershell", "-NoProfile", "-Command",
               "[Console]::InputEncoding=[Text.Encoding]::UTF8; Set-Clipboard -Value ([Console]::In.ReadToEnd())"]
    elif shutil.which("wl-copy"):
        cmd = ["wl-copy", "--type", "text/plain;charset=utf-8"]
    elif shutil.which("xclip"):
        cmd = ["xclip", "-selection", "clipboard"]
    else:
        raise OSError("No clipboard tool found (install wl-clipboard or xclip)")
    if cmd[0] in ("wl-copy", "xclip"):  # they keep running to serve the clipboard
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        proc.stdin.write(data)
        proc.stdin.close()
        return
    done = subprocess.run(cmd, input=data, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30)
    if done.returncode != 0:
        raise OSError(f"Copying failed: {done.stderr.decode(errors='replace').strip()[:200]}")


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
