"""First run: quick check of the PC, then one clear list of what is missing."""
import os
import shutil
import socket
import sys

from . import ui
from .common import B, D, G, R, X, Y, _mkdir, _own, apt_install, has_display, pip_install
from .common import user_home, venv_has

# system need -> apt package ("py:x" = python module, "lib:x" = shared library)
APT = {"lsblk": "util-linux", "findmnt": "util-linux", "xdg-open": "xdg-utils",
       "openssl": "openssl", "usbmuxd": "usbmuxd", "uxplay": "uxplay",
       "avahi-daemon": "avahi-daemon", "git": "git"}
for _apt, _pip, _steps in ui.GUIDES.values():
    APT.update(_apt)
# python module -> pip package (installed in the private environment, never system-wide)
PIP = {}
for _apt, _pip, _steps in ui.GUIDES.values():
    PIP.update(_pip)
PIP.update({"spotdl": "spotdl", "neonize": "neonize", "instagrapi": "instagrapi"})


def analyze():
    notes = []
    apt = sorted({p for n, p in APT.items() if not ui.has(n)})
    pip = [p for m, p in PIP.items() if not venv_has(m)]
    try:
        socket.create_connection(("github.com", 443), 4).close()
    except OSError:
        notes.append("Ma kaynch internet: connecta bach t installi.")
    if shutil.disk_usage("/").free < 2 * 1024 ** 3:
        notes.append("Blassa f disk qlila (qel men 2 GB).")
    if not has_display():
        notes.append("Ma kaynch desktop: mirror w camera window ma ghadich ybano.")
    return {"apt": apt, "pip": pip, "notes": notes}


def first_run(force=False):
    folder = os.path.join(user_home(), ".nyxen")
    marker = os.path.join(folder, "setup_done")
    if os.path.exists(marker) and not force:
        return
    if not shutil.which("apt-get"):
        print(f"{R}NYXEN khasso Kali / Ubuntu / Debian.{X}")
        sys.exit(1)
    print(f"{D}Checking your system...{X}")
    found = analyze()
    for line in found["notes"]:
        print(f"{Y}! {line}{X}")
    missing = found["apt"] + found["pip"]
    if missing:
        print(f"\n{B}Khassek had l7wayj:{X}")
        for name in missing:
            print(f"  {R}[missing]{X} {name}")
        print(f"{D}Python packages ghadi ytsayebo f dossier prive ~/.nyxen/venv.{X}")
        if input(f"\n{B}Installihom daba ? [Y/n] : {X}").strip().lower() in ("", "y", "yes"):
            apt_install(found["apt"])
            if found["pip"]:
                pip_install(found["pip"])
            left = analyze()
            left = left["apt"] + left["pip"]
            if left:  # keep asking on the next start until it works
                print(f"{Y}Ma t installawch: {', '.join(left)}{X}")
                input("Press Enter...")
                return
            print(f"{G}[ok] Kolchi wajed.{X}")
        else:
            print(f"{Y}Wakha. Bach t3awd l analyse: python3 nyxen.py --check{X}")
        input("Press Enter...")
    _mkdir(folder)
    with open(marker, "w") as f:
        f.write("ok\n")
    _own(marker)
