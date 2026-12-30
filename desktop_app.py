"""Native Windows Desktop App host for ChronoCut using WebView2 (pywebview)."""
from __future__ import annotations

import ctypes
import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

# Set explicit AppUserModelID so Windows taskbar uses ChronoCut's icon instead of pythonw.exe
if os.name == "nt":
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ChronoCut.CS2ClipStudio.1")
    except Exception:
        pass


import json
import traceback

PREFERRED_PORT = 18765


def _find_free_port(preferred: int = PREFERRED_PORT) -> int:
    # Reuse preferred port only if it is completely free
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _is_chronocut_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=1.0) as resp:
            if resp.status != 200:
                return False
            ct = resp.headers.get("Content-Type", "")
            if "application/json" not in ct:
                return False
            data = json.loads(resp.read().decode("utf-8"))
            return isinstance(data, dict) and "cs2_found" in data and "ffmpeg" in data
    except Exception:
        return False


def _wait_for_server(port: int, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _is_chronocut_running(port):
            return True
        time.sleep(0.15)
    return False


def _apply_windows_dark_titlebar() -> None:
    """Apply dark immersive titlebar + icon on Windows 10/11 native window."""
    if os.name != "nt":
        return
    try:
        hwnd = ctypes.windll.user32.FindWindowW(None, "ChronoCut — CS2 600–900 FPS Clip Studio")
        if not hwnd:
            return
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        val = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
        # Set window small/big icon explicitly
        ico = str(BASE_DIR / "assets" / "chronocut.ico")
        if Path(ico).is_file():
            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x0010
            WM_SETICON = 0x0080
            hicon_big = ctypes.windll.user32.LoadImageW(None, ico, IMAGE_ICON, 256, 256, LR_LOADFROMFILE)
            hicon_small = ctypes.windll.user32.LoadImageW(None, ico, IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
            if hicon_big:
                ctypes.windll.user32.SendMessageW(hwnd, WM_SETICON, 1, hicon_big)
            if hicon_small:
                ctypes.windll.user32.SendMessageW(hwnd, WM_SETICON, 0, hicon_small)
    except Exception:
        pass


def main() -> None:
    log_path = BASE_DIR / "cache" / "desktop_app.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = open(log_path, "a", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = log_file
    if sys.stderr is None:
        sys.stderr = log_file

    try:
        import uvicorn
        import webview
        from backend.main import app

        server_obj = None
        port = _find_free_port(PREFERRED_PORT)
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        server_obj = uvicorn.Server(config)
        t = threading.Thread(target=server_obj.run, daemon=True)
        t.start()
        ready = _wait_for_server(port, timeout=20.0)
        log_file.write(f"[ChronoCut] Embedded server port={port} ready={ready}\n")
        log_file.flush()

        url = f"http://127.0.0.1:{port}/"
        ico_path = str(BASE_DIR / "assets" / "chronocut.ico")

        window = webview.create_window(
            title="ChronoCut — CS2 600–900 FPS Clip Studio",
            url=url,
            width=1420,
            height=880,
            min_size=(960, 640),
            background_color="#080a0f",
            text_select=True,
            confirm_close=False,
        )

        def on_shown() -> None:
            time.sleep(0.2)
            _apply_windows_dark_titlebar()

        def on_closed() -> None:
            if server_obj is not None:
                server_obj.should_exit = True

        window.events.shown += on_shown
        window.events.closed += on_closed

        storage_dir = str(BASE_DIR / "cache" / "webview2")
        Path(storage_dir).mkdir(parents=True, exist_ok=True)
        try:
            webview.settings["ALLOW_DOWNLOADS"] = True
        except Exception:
            pass
        webview.start(
            gui="edgechromium",
            debug=False,
            private_mode=False,
            storage_path=storage_dir,
            icon=ico_path if Path(ico_path).is_file() else None,
        )
    except Exception:
        log_file.write(traceback.format_exc() + "\n")
        log_file.flush()
        raise


if __name__ == "__main__":
    main()
