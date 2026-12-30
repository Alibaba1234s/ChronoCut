"""Standalone CLI runner for ChronoCut All-in-One Toolchain Installer."""
from __future__ import annotations

import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

from backend.toolchain import get_toolchain_status, start_install_all_missing  # noqa: E402


def main() -> None:
    st = get_toolchain_status()
    print("\n=== MEVCUT DURUM ===")
    for t in st["tools"]:
        mark = "OK" if t["installed"] else "--"
        print(f"  [{mark}] {t['name']} ({t['size_hint']})")

    res = start_install_all_missing()
    started = res.get("started") or []
    if not started:
        print("\n" + str(res.get("message", "Eksik araç yok.")))
        return

    print("\nKurulum baslatildi:", ", ".join(started))
    while True:
        cur = get_toolchain_status()
        active = [t for t in cur["tools"] if t["state"]["status"] == "running"]
        for t in cur["tools"]:
            if t["id"] in started:
                print(f"  - {t['name']}: {t['state']['status']} | {t['state']['message']}")
        if not active:
            break
        print("-" * 50)
        time.sleep(3.0)

    print("\nTum otomatik kurulumlar tamamlandi!")


if __name__ == "__main__":
    main()
