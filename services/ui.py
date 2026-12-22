"""NYXEN screens: banner and the short guide shown before each service."""
import ctypes.util
import importlib.util
import shutil

from .common import B, D, G, R, X, apt_install, pip_install, venv_has

# name -> (system needs, python packages, steps)
#   system needs   : {command or "py:module" or "lib:name": apt package}
#   python packages: {module: pip package}  (installed in the private environment)
GUIDES = {
    "store": ({"chromium": "chromium"}, {"ddgs": "ddgs", "playwright": "playwright"},
              "Khtar service, type w currency. Khass internet."),
    "pc": ({"dmidecode": "dmidecode", "smartctl": "smartmontools", "sensors": "lm-sensors",
            "lspci": "pciutils", "lsusb": "usbutils"}, {},
           "Khtar report li bghiti. Ghadi y9ssed password dyal sudo."),
    "update": ({}, {}, "Khass ghir internet. Kaybda bo7do."),
    "iso": ({"lsblk": "util-linux"}, {},
            "1) Dkhel USB  2) Khtar drive  3) Jerr fichier .iso. USB kaytmse7!"),
    "wifi": ({"nmap": "nmap"}, {}, "Connecta l WiFi dyalk. Scanni ghir network dyalk."),
    "phone": ({"adb": "adb", "scrcpy": "scrcpy", "idevice_id": "libimobiledevice-utils"}, {},
              "Android: fe33el USB debugging, branchi, wrek 'Allow'. iPhone: wrek 'Trust'."),
    "camera": ({"adb": "adb", "py:tkinter": "python3-tk", "py:PIL.ImageTk": "python3-pil.imagetk",
                "openssl": "openssl"}, {},
               "Branchi tele b USB (wla nefs WiFi), khtar mode."),
    "qr": ({"py:qrcode": "python3-qrcode"}, {}, "Lse9 link wla ay text, Enter."),
    "social": ({"ffmpeg": "ffmpeg"}, {"yt_dlp": "yt-dlp[default]"},
               "Lse9 link, khtar quality."),
    "messages": ({"ffmpeg": "ffmpeg", "lib:magic": "libmagic1"}, {},
                 "Khtar app. WhatsApp: scanni QR. Instagram: login."),
}


def has(need):
    """need = command name, 'py:module' (system python) or 'lib:name' (shared library)."""
    if need.startswith("py:"):
        try:
            return importlib.util.find_spec(need[3:]) is not None
        except (ImportError, ValueError):
            return False
    if need.startswith("lib:"):
        return bool(ctypes.util.find_library(need[4:]))
    return bool(shutil.which(need))


_has = has  # old name


def missing_for(key):
    """(missing system packages, missing python packages) for one service."""
    apt, pip, _ = GUIDES[key]
    return (sorted({p for n, p in apt.items() if not has(n)}),
            [p for m, p in pip.items() if not venv_has(m)])


def guide(key, title):
    """Show what the service needs, install what is missing. Returns False to go back."""
    apt, pip, steps = GUIDES[key]
    print(f"\n{B}{title}{X}\n")
    checks = [(n.split(":")[-1], has(n)) for n in apt] + [(p, venv_has(m)) for m, p in pip.items()]
    if checks:
        print("  " + "   ".join(f"{G + '[ok]' if good else R + '[missing]'}{X} {name}"
                                for name, good in checks))
    print(f"  {D}{steps}{X}\n")
    need_apt, need_pip = missing_for(key)
    label = "Enter = install what is missing and start" if need_apt or need_pip else "Enter = start"
    if input(f"{B}{label}, 0 = back : {X}").strip() == "0":
        return False
    if need_apt:
        apt_install(need_apt)
    if need_pip:
        pip_install(need_pip)
    return True
