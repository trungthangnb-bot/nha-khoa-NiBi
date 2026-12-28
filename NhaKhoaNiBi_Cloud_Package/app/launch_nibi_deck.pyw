"""Open NiBi Deck on this PC via local loopback (instant, IP-independent, EzDent-i ready)."""
import ctypes
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.error import URLError

BASE = Path(__file__).resolve().parent.parent
LOCAL_URL = "http://127.0.0.1:8000"
DECK_URL = LOCAL_URL + "/static/nibi-desk.html"
VBS_STARTER = BASE / "KhoiDong_An_NhaKhoaNiBi.vbs"

BROWSERS = [
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
]


def message(text: str) -> None:
    ctypes.windll.user32.MessageBoxW(None, text, "Nha Khoa NiBi Deck", 0x10)


def server_alive() -> bool:
    try:
        req = urllib.request.Request(LOCAL_URL + "/", headers={"User-Agent": "NiBi-Deck-Launcher/1.0"})
        with urllib.request.urlopen(req, timeout=1.5) as r:
            return r.status == 200
    except (OSError, URLError):
        return False


def ensure_local_server() -> bool:
    if server_alive():
        return True
    if VBS_STARTER.is_file():
        subprocess.Popen(
            ["wscript.exe", str(VBS_STARTER)],
            cwd=str(BASE),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        py = Path(sys.executable).with_name("python.exe")
        subprocess.Popen(
            [str(py), str(BASE / "start_remote.py")],
            cwd=str(BASE),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    for _ in range(20):
        time.sleep(0.5)
        if server_alive():
            return True
    return False


def main() -> None:
    browser = next((b for b in BROWSERS if b.is_file()), None)
    if browser is None:
        return message("Chưa cài đặt Microsoft Edge hoặc Google Chrome.")
    if not ensure_local_server():
        return message("Không khởi động được máy chủ Nha Khoa NiBi cục bộ (127.0.0.1:8000).")
    subprocess.Popen(
        [str(browser), "--app=" + DECK_URL, "--window-size=1200,850"],
        cwd=str(browser.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


if __name__ == "__main__":
    try:
        main()
    except Exception:
        message("Không mở được NiBi Deck. Vui lòng thử lại.")
