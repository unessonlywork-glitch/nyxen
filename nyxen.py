#!/usr/bin/env python3
"""NYXEN - simple toolkit. Each service lives in the services/ folder."""
import glob
import os
import sys

from services import common, ui
from services.common import B, D, R, X, Y, clear, is_root, warn
from services.digital_store import digital_store
from services.first_run import first_run
from services.iso_burner import iso_burner
from services.messenger import messenger
from services.pc_inspector import run as pc_inspector
from services.phone_camera import phone_camera
from services.phone_debug import phone_debug
from services.qr_creator import qr_creator
from services.social_downloader import social_downloader
from services.update_searcher import update_searcher
from services.wifi_checker import wifi_checker

try:  # Tab-completion for file paths in input()
    import readline

    def _path_completer(text, state):
        text = os.path.expanduser(text)
        matches = [m + ("/" if os.path.isdir(m) else "") for m in glob.glob(text + "*")]
        return matches[state] if state < len(matches) else None

    readline.set_completer_delims(" \t\n")
    readline.set_completer(_path_completer)
    readline.parse_and_bind("tab: complete")
except ImportError:
    pass

# Category -> (title, guide key, function). Add a new service here and in ui.GUIDES.
MENU = {
    "STORE": [("Buy Digital Services", "store", digital_store)],
    "SYSTEM": [("Computer Details", "pc", pc_inspector),
               ("Update Searcher", "update", update_searcher),
               ("Burn ISO to USB", "iso", iso_burner)],
    "NETWORK": [("WiFi Checker", "wifi", wifi_checker)],
    "PHONE": [("Phone Debug", "phone", phone_debug),
              ("Phone Camera (USB / WiFi)", "camera", phone_camera)],
    "MEDIA & SOCIAL": [("Social Media Downloader", "social", social_downloader),
                       ("Messages (WhatsApp / Instagram)", "messages", messenger),
                       ("QR Creator", "qr", qr_creator)],
}
SERVICES = {str(i): item for i, item in
            enumerate((item for items in MENU.values() for item in items), 1)}


def show_menu():
    clear()
    print(f"{B}NYXEN{X} {D}v{common.VERSION}{X}")
    print(f"{D}Tools for your own computer, phone and accounts.{X}")
    number = 0
    for category, items in MENU.items():
        print(f"\n{B}{category}{X}")
        for title, _, _ in items:
            number += 1
            common.menu_item(number, title)
    print()
    common.menu_item(0, "Exit")
    print()


def pause(message):
    try:
        input(message)
    except (KeyboardInterrupt, EOFError):
        print()


def main():
    if os.name != "posix":
        print(f"{R}NYXEN runs on Linux (Kali / Debian / Ubuntu).{X}")
        return
    if is_root():
        warn("You are root. It is not needed: NYXEN asks for sudo only when a task needs it.")
    try:
        first_run(force="--check" in sys.argv)
    except (KeyboardInterrupt, EOFError):
        print()
    except Exception as e:
        print(f"{Y}Setup check skipped: {e}{X}")
    while True:
        show_menu()
        try:
            choice = input(f"{B}nyxen > {X}").strip()
        except (KeyboardInterrupt, EOFError):
            choice = "0"
        if choice == "0":
            print("\nBye!")
            return
        if choice not in SERVICES:
            pause(f"{R}Invalid option. Press Enter...{X}")
            continue
        title, key, service = SERVICES[choice]
        clear()
        result = None
        try:
            if not ui.guide(key, title):
                continue
            result = service()
        except (KeyboardInterrupt, EOFError):
            print("\nCancelled")
        except Exception as e:
            print(f"{R}Error: {e}{X}")
        if result != "back":
            pause(f"\n{Y}Press Enter to go back...{X}")


if __name__ == "__main__":
    main()
