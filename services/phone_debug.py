"""NYXEN service: phone_debug."""
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import zipfile

from .common import (
    B,
    C,
    G,
    R,
    UA,
    X,
    Y,
    ask_choice,
    ask_yes_no,
    apt_install,
    ensure_tools,
    http_json,
    run,
    sudo_prefix,
    sudo_ready,
    user_home,
)

RECORDS = os.path.join(user_home(), "PhoneRecords")


# ---------- Phone Debug ----------
# Show phone screen: Android (adb + scrcpy, USB or WiFi) and iPhone (USB pairing + AirPlay).
# Use only on phones you own or have permission to debug.
def prun(cmd, timeout=15):
    """Run a command (list) and return stdout, or '' on any failure."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL).stdout.strip()
    except Exception:
        return ""


def ask_int(prompt, lo, hi, default):
    raw = input(f"{B}{prompt} [{default}]: {X}").strip()
    if not raw:
        return default
    if raw.isdigit() and lo <= int(raw) <= hi:
        return int(raw)
    print(f"{Y}Invalid value, using {default}.{X}")
    return default


def local_ip():
    out = prun(["ip", "-4", "route", "get", "1.1.1.1"])
    m = re.search(r"src (\d+\.\d+\.\d+\.\d+)", out)
    return m.group(1) if m else ""


# --- Phone: Android ---
ANDROID_HELP = f"""
{B}How to enable USB debugging on Android{X}
  1. {B}Settings > About phone{X}, tap {B}Build number{X} 7 times (Developer mode).
  2. {B}Settings > System > Developer options{X}, turn on {B}USB debugging{X}.
     (Xiaomi/Redmi: also turn on "USB debugging (Security settings)".)
  3. Plug the USB cable. Use a DATA cable, not a charge-only cable.
  4. On the phone choose USB mode {B}File transfer{X} and tap {B}Allow{X} on the
     "Allow USB debugging?" popup (tick "Always allow from this computer").
"""


def adb_devices():
    """Return a list of dicts: serial, state, model, wifi."""
    prun(["adb", "start-server"], timeout=20)
    out = prun(["adb", "devices", "-l"])
    devices = []
    for line in out.splitlines()[1:]:
        p = line.split()
        if len(p) < 2:
            continue
        serial, state = p[0], p[1]
        if state == "no":  # "no permissions"
            state = "no permissions"
        m = re.search(r"model:(\S+)", line)
        devices.append({
            "serial": serial,
            "state": state,
            "model": m.group(1).replace("_", " ") if m else "",
            "wifi": bool(re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", serial)),
        })
    return devices


def adb_prop(serial, prop):
    return prun(["adb", "-s", serial, "shell", "getprop", prop])


def android_info(serial):
    brand = adb_prop(serial, "ro.product.manufacturer").capitalize()
    model = adb_prop(serial, "ro.product.model")
    ver = adb_prop(serial, "ro.build.version.release")
    sdk = adb_prop(serial, "ro.build.version.sdk")
    size = prun(["adb", "-s", serial, "shell", "wm", "size"]).replace("Physical size:", "").strip()
    bat = re.search(r"level: (\d+)", prun(["adb", "-s", serial, "shell", "dumpsys", "battery"]))
    print(f"\n{B}Phone{X}")
    print(f"{C}Brand / Model  :{X} {brand} {model}")
    print(f"{C}Android        :{X} {ver} (API {sdk})")
    print(f"{C}Screen         :{X} {size or 'Unknown'}")
    print(f"{C}Battery        :{X} {bat.group(1) + '%' if bat else 'Unknown'}")
    print(f"{C}Serial         :{X} {serial}\n")


def android_wait_authorized():
    """Explain and wait until a phone shows up as 'device'. Return the device list."""
    for attempt in range(3):
        devs = adb_devices()
        ready = [d for d in devs if d["state"] == "device"]
        if ready:
            return devs
        bad = [d for d in devs if d["state"] != "device"]
        if bad:
            for d in bad:
                if d["state"] == "unauthorized":
                    print(f"{Y}{d['serial']} is UNAUTHORIZED: unlock the phone and tap "
                          f"'Allow' on the USB debugging popup.{X}")
                elif d["state"] == "offline":
                    print(f"{Y}{d['serial']} is OFFLINE: unplug/replug the cable, or "
                          f"toggle USB debugging off and on.{X}")
                else:
                    print(f"{Y}{d['serial']} state: {d['state']}. If 'no permissions', run "
                          f"'sudo adb kill-server' then retry.{X}")
        else:
            print(f"{Y}No Android phone detected yet.{X}")
            if attempt == 0:
                print(ANDROID_HELP)
        if attempt < 2:
            if not ask_yes_no("Retry detection ?"):
                return devs
            print(f"{C}[*] Looking again...{X}")
            time.sleep(1.5)
    return adb_devices()


def android_wifi_connect(serial=None):
    """Connect adb over WiFi. Return the 'ip:port' serial or None."""
    print(f"""
{B}Wireless ADB{X}
  {G}[1]{X} The phone is plugged by USB now: switch it to WiFi automatically
  {G}[2]{X} Android 11+ wireless debugging with pairing code (no cable at all)
  {G}[3]{X} The phone already listens on an IP:port (type it)
  {R}[0]{X} Back
""")
    c = ask_choice("wireless > ", {"0", "1", "2", "3"})
    if c == "0":
        return None

    if c == "1":
        if not serial:
            devs = [d for d in adb_devices() if d["state"] == "device" and not d["wifi"]]
            if not devs:
                print(f"{R}Plug the phone with USB first (with USB debugging allowed).{X}")
                return None
            serial = devs[0]["serial"]
        out = prun(["adb", "-s", serial, "shell", "ip", "-f", "inet", "addr", "show", "wlan0"])
        m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", out)
        if not m:
            print(f"{R}Could not read the phone WiFi IP. Is the phone connected to WiFi ?{X}")
            return None
        ip = m.group(1)
        prun(["adb", "-s", serial, "tcpip", "5555"])
        time.sleep(2)
        target = f"{ip}:5555"
        print(prun(["adb", "connect", target]))
        print(f"{Y}You can unplug the USB cable now.{X}")
        return target if any(d["serial"] == target and d["state"] == "device"
                             for d in adb_devices()) else None

    if c == "2":
        print(f"{C}On the phone: Developer options > Wireless debugging > ON > "
              f"'Pair device with pairing code'.{X}")
        pair = input(f"{B}Pairing address (IP:PORT shown in the pairing popup): {X}").strip()
        code = input(f"{B}6-digit pairing code: {X}").strip()
        print(prun(["adb", "pair", pair, code], timeout=30))
        print(f"{C}Now use the IP:PORT shown on the main 'Wireless debugging' screen "
              f"(it is different from the pairing port).{X}")
        target = input(f"{B}Connect address (IP:PORT): {X}").strip()
    else:
        target = input(f"{B}Phone address (IP:PORT, e.g. 192.168.1.20:5555): {X}").strip()

    if not re.match(r"^\d+\.\d+\.\d+\.\d+:\d+$", target):
        print(f"{R}Invalid address.{X}")
        return None
    print(prun(["adb", "connect", target], timeout=20))
    return target if any(d["serial"] == target and d["state"] == "device"
                         for d in adb_devices()) else None


PRESETS = {
    "1": ("Balanced       (1024px, 8 Mbps, 60 fps)", 1024, 8, 60),
    "2": ("Max quality    (full res, 16 Mbps, 60 fps)", 0, 16, 60),
    "3": ("Smooth / weak PC or WiFi (800px, 4 Mbps, 30 fps)", 800, 4, 30),
    "4": ("Custom", None, None, None),
}


def scrcpy_version():
    m = re.search(r"scrcpy (\d+)\.(\d+)", prun(["scrcpy", "--version"]))
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def android_mirror(serial, label):
    print(f"\n{B}Mirror options for {label}{X}")
    for k, (name, *_rest) in PRESETS.items():
        print(f"  {G}[{k}]{X} {name}")
    p = ask_choice("\nQuality preset: ", set(PRESETS))
    _, size, bitrate, fps = PRESETS[p]
    if p == "4":
        size = ask_int("Max size in pixels (0 = full)", 0, 4000, 1024)
        bitrate = ask_int("Bitrate in Mbps", 1, 64, 8)
        fps = ask_int("Max FPS", 5, 120, 60)

    view_only = ask_yes_no("View only (no mouse/keyboard control) ?")
    stay_awake = ask_yes_no("Keep the phone screen awake while mirroring ?")
    screen_off = ask_yes_no("Turn the PHONE screen off (saves battery, mirror stays on) ?")
    touches = ask_yes_no("Show touches (white dots where fingers tap) ?")
    top = ask_yes_no("Keep the window always on top ?")
    record = None
    if ask_yes_no("Record the screen to a video file ?"):
        folder = RECORDS
        os.makedirs(folder, exist_ok=True)
        record = os.path.join(folder, time.strftime("phone_%Y%m%d_%H%M%S.mp4"))

    cmd = ["scrcpy", "-s", serial, "--window-title", f"NYXEN - {label}",
           "-b", f"{bitrate}M", "--max-fps", str(fps)]
    if size:
        cmd += ["-m", str(size)]
    if view_only:
        cmd.append("--no-control")
    if stay_awake:
        cmd.append("--stay-awake")
    if screen_off:
        cmd.append("--turn-screen-off")
    if touches:
        cmd.append("--show-touches")
    if top:
        cmd.append("--always-on-top")
    if record:
        cmd += ["--record", record]

    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        print(f"{R}No graphical desktop detected (no DISPLAY). Run NYXEN from a desktop "
              f"terminal, not from SSH/TTY.{X}")
        return

    print(f"\n{G}[+] Starting the mirror. Close the window or press Ctrl+C here to stop.{X}")
    print(f"{C}Shortcuts (MOD = left Alt or left Super): MOD+F fullscreen | MOD+R rotate | "
          f"MOD+H home | MOD+B back | MOD+S app switch | MOD+P power | MOD+O screen off | "
          f"MOD+N notifications. Right click = back, middle click = home.{X}\n")
    try:
        code = subprocess.call(cmd)
    except KeyboardInterrupt:
        code = 0
    if code != 0:
        print(f"{R}scrcpy stopped with code {code}. Common fixes: unlock the phone, accept the "
              f"popup, lower the quality preset, or update scrcpy.{X}")
    elif record and os.path.exists(record):
        print(f"{G}[+] Recording saved: {record}{X}")


def android_pick(mode="any"):
    """Find, authorize and choose an Android phone. mode: 'usb' | 'wifi' | 'any'."""
    if not ensure_tools({"adb": "adb", "scrcpy": "scrcpy"}):
        return None
    print(f"{C}[*] Looking for Android phones...{X}")
    if mode != "wifi":
        android_wait_authorized()  # explains unauthorized / offline / USB debugging

    def ready_list():
        r = [d for d in adb_devices() if d["state"] == "device"]
        if mode == "usb":
            r = [d for d in r if not d["wifi"]]
        elif mode == "wifi":
            r = [d for d in r if d["wifi"]]
        return r

    ready = ready_list()
    while not ready:
        if mode == "usb":
            print(f"\n{Y}No phone found on the USB cable. Check: DATA cable (not charge-only), "
                  f"USB debugging ON, 'Allow' popup accepted, USB mode = File transfer.{X}")
            print(f"  {G}[1]{X} Detect again")
            print(f"  {R}[0]{X} Back")
            c = ask_choice("android > ", {"0", "1"})
        else:
            print(f"\n{Y}No wireless phone connected yet.{X}")
            print(f"  {G}[1]{X} Connect wirelessly")
            print(f"  {G}[2]{X} Detect again")
            print(f"  {R}[0]{X} Back")
            c = ask_choice("android > ", {"0", "1", "2"})
        if c == "0":
            return None
        if c == "1" and mode != "usb":
            usb = [d for d in adb_devices() if d["state"] == "device" and not d["wifi"]]
            android_wifi_connect(usb[0]["serial"] if usb else None)
        ready = ready_list()

    if len(ready) == 1:
        d = ready[0]
        print(f"{G}[+] Using {d['model'] or 'Android phone'} ({d['serial']}){X}")
        return d
    print(f"\n{B}Android phones found: {len(ready)}{X}")
    for i, d in enumerate(ready, 1):
        kind = "WiFi" if d["wifi"] else "USB cable"
        print(f"  {B}[{i}]{X} {d['model'] or 'Android phone':<22} {d['serial']:<24} ({kind})")
    c = ask_choice("\nChoose a phone (0 = back): ",
                   {"0"} | {str(i) for i in range(1, len(ready) + 1)})
    return None if c == "0" else ready[int(c) - 1]


def close_wireless(serial):
    """adb tcpip leaves port 5555 open to the whole WiFi until reboot: offer to close it."""
    if serial.endswith(":5555") and ask_yes_no("Close wireless debugging (port 5555) on the phone now ?"):
        prun(["adb", "-s", serial, "usb"], timeout=15)
        prun(["adb", "disconnect", serial], timeout=10)
        print(f"{G}[+] Closed.{X}")


def android_flow(mode="any"):
    d = android_pick(mode)
    if not d:
        return
    android_info(d["serial"])
    try:
        android_mirror(d["serial"], d["model"] or d["serial"])
    finally:
        close_wireless(d["serial"])


# --- Android: control the phone from the PC (mouse + keyboard) ---
CONTROL_HELP = f"""
{B}How to control the phone from the PC{X}
  Left click       = tap          (hold + drag = swipe / scroll)
  Mouse wheel      = scroll
  Right click      = BACK         Middle click = HOME
  Keyboard         = type straight into the phone (tap a text field first)
  Ctrl+V           = paste the PC clipboard into the phone
  MOD+F fullscreen | MOD+R rotate | MOD+H home | MOD+B back | MOD+S app switcher
  MOD+P power      | MOD+N notification panel | MOD+O phone screen off
  (MOD = left Alt, or left Super / Windows key on some desktops)
  Close the window or press Ctrl+C here to stop.
"""


KEYS = {
    "home": 3, "back": 4, "recents": 187, "power": 26, "wake": 224, "sleep": 223,
    "vol+": 24, "vol-": 25, "mute": 164, "enter": 66, "del": 67, "menu": 82,
    "play": 85, "next": 87, "prev": 88,
}


CONSOLE_HELP = f"""
{B}Phone command console{X}
  {C}Buttons :{X} home back recents power wake sleep vol+ vol- mute enter del menu play next prev
  {C}Panels  :{X} notif | settings | close        {C}Lock :{X} unlock
  {C}Scroll  :{X} up down left right
  {C}Touch   :{X} tap X Y | swipe X1 Y1 X2 Y2 [ms]
  {C}Typing  :{X} text hello world
  {C}Apps    :{X} apps (list installed) | app com.package.name | url https://example.com
  {C}Other   :{X} shot (screenshot to ~/PhoneRecords) | info | help | quit
"""


def adb_sh(serial, *args, timeout=20):
    try:
        r = subprocess.run(["adb", "-s", serial, "shell", *args], capture_output=True,
                           text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return (r.stdout + r.stderr).strip()
    except Exception as e:
        return f"error: {e}"


def screen_wh(serial):
    sizes = re.findall(r"(\d+)x(\d+)", prun(["adb", "-s", serial, "shell", "wm", "size"]))
    return (int(sizes[-1][0]), int(sizes[-1][1])) if sizes else (1080, 2400)


def android_console(serial):
    w, h = screen_wh(serial)
    print(CONSOLE_HELP)
    while True:
        line = input(f"{B}phone > {X}").strip()
        if not line:
            continue
        cmd, _, arg = line.partition(" ")
        cmd, arg = cmd.lower(), arg.strip()
        out = ""
        try:
            if cmd in ("quit", "exit", "q", "0", "back_menu"):
                return
            elif cmd in ("help", "?"):
                print(CONSOLE_HELP)
            elif cmd in KEYS:
                out = adb_sh(serial, "input", "keyevent", str(KEYS[cmd]))
            elif cmd == "notif":
                out = adb_sh(serial, "cmd", "statusbar", "expand-notifications")
            elif cmd == "settings":
                out = adb_sh(serial, "cmd", "statusbar", "expand-settings")
            elif cmd == "close":
                out = adb_sh(serial, "cmd", "statusbar", "collapse")
            elif cmd == "unlock":
                adb_sh(serial, "input", "keyevent", "224")
                time.sleep(0.5)
                out = adb_sh(serial, "input", "swipe", str(w // 2), str(int(h * 0.8)),
                             str(w // 2), str(int(h * 0.2)), "300")
                print(f"{Y}If a PIN / pattern is set, type it yourself: text 1234 then enter.{X}")
            elif cmd == "tap":
                x, y = arg.split()
                out = adb_sh(serial, "input", "tap", str(int(x)), str(int(y)))
            elif cmd == "swipe":
                p = [str(int(v)) for v in arg.split()]
                if len(p) not in (4, 5):
                    raise ValueError
                out = adb_sh(serial, "input", "swipe", *p)
            elif cmd in ("up", "down", "left", "right"):
                # 'down' = see content further down = finger moves up
                m = {"down": (0.5, 0.7, 0.5, 0.3), "up": (0.5, 0.3, 0.5, 0.7),
                     "left": (0.8, 0.5, 0.2, 0.5), "right": (0.2, 0.5, 0.8, 0.5)}[cmd]
                out = adb_sh(serial, "input", "swipe", str(int(w * m[0])), str(int(h * m[1])),
                             str(int(w * m[2])), str(int(h * m[3])), "250")
            elif cmd == "text":
                if not arg:
                    raise ValueError
                out = adb_sh(serial, "input", "text", shlex.quote(arg.replace(" ", "%s")))
            elif cmd == "apps":
                pk = adb_sh(serial, "pm", "list", "packages", "-3")
                print("\n".join(sorted(l.replace("package:", "") for l in pk.splitlines())))
            elif cmd == "app":
                if not re.fullmatch(r"[A-Za-z0-9._]+", arg):
                    raise ValueError
                out = adb_sh(serial, "monkey", "-p", arg, "-c",
                             "android.intent.category.LAUNCHER", "1")
                out = "" if "Events injected" in out else out
            elif cmd == "url":
                if not arg:
                    raise ValueError
                out = adb_sh(serial, "am", "start", "-a", "android.intent.action.VIEW",
                             "-d", shlex.quote(arg))
                out = "" if out.startswith("Starting") else out
            elif cmd == "shot":
                folder = RECORDS
                os.makedirs(folder, exist_ok=True)
                path = os.path.join(folder, time.strftime("shot_%Y%m%d_%H%M%S.png"))
                with open(path, "wb") as f:
                    subprocess.run(["adb", "-s", serial, "exec-out", "screencap", "-p"],
                                   stdout=f, timeout=30)
                print(f"{G}[+] Saved: {path}{X}")
            elif cmd == "info":
                android_info(serial)
            else:
                print(f"{R}Unknown command. Type 'help'.{X}")
        except ValueError:
            print(f"{R}Wrong arguments. Type 'help' to see the syntax.{X}")
        if out:
            print(out)


def android_control_window(serial, label):
    ver = scrcpy_version()
    kb = ms = "1"
    if ver >= (2, 4):
        print(f"""
{B}Input mode{X}
  Keyboard: {G}[1]{X} normal (text injection)   {G}[2]{X} real keyboard (UHID: games, all keys)
  Mouse   : {G}[1]{X} normal (clicks = touches) {G}[2]{X} real mouse pointer (UHID, Android 9+)
""")
        kb = ask_choice("Keyboard mode [1/2]: ", {"1", "2"})
        ms = ask_choice("Mouse mode [1/2]: ", {"1", "2"})
    else:
        print(f"{Y}scrcpy {ver[0]}.{ver[1]} detected: real keyboard/mouse (UHID) needs scrcpy 2.4+. "
              f"Using the normal mode.{X}")
    cmd = ["scrcpy", "-s", serial, "--window-title", f"NYXEN Control - {label}",
           "-m", "1280", "-b", "8M", "--max-fps", "60", "--stay-awake"]
    if kb == "2":
        cmd.append("--keyboard=uhid")
    if ms == "2":
        cmd.append("--mouse=uhid")
    if ask_yes_no("Turn the PHONE screen off while you control it (saves battery) ?"):
        cmd.append("--turn-screen-off")
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        print(f"{R}No graphical desktop detected. Run NYXEN from a desktop terminal.{X}")
        return
    print(CONTROL_HELP)
    try:
        code = subprocess.call(cmd)
    except KeyboardInterrupt:
        code = 0
    if code != 0:
        print(f"{R}scrcpy stopped with code {code}. Unlock the phone, accept the popup, or "
              f"update scrcpy.{X}")


def android_control():
    d = android_pick("any")
    if not d:
        return
    serial, label = d["serial"], d["model"] or d["serial"]
    android_info(serial)
    while True:
        print(f"""{B}Control {label} from the PC{X}
  {G}[1]{X} Control window  (PC mouse + keyboard drive the phone screen)
  {G}[2]{X} Command console (home, back, tap, swipe, type text, screenshot, open apps...)
  {R}[0]{X} Back
""")
        c = ask_choice("control > ", {"0", "1", "2"})
        if c == "0":
            return
        if c == "1":
            android_control_window(serial, label)
        else:
            android_console(serial)
        close_wireless(serial)
        print()


# --- Phone: iPhone ---

# model identifier -> marketing name (same idea as the WiFi Checker table)
IPHONE_NAMES = {
    "iPhone5,1": "iPhone 5", "iPhone5,2": "iPhone 5", "iPhone5,3": "iPhone 5c",
    "iPhone5,4": "iPhone 5c", "iPhone6,1": "iPhone 5s", "iPhone6,2": "iPhone 5s",
    "iPhone7,2": "iPhone 6", "iPhone7,1": "iPhone 6 Plus", "iPhone8,1": "iPhone 6s",
    "iPhone8,2": "iPhone 6s Plus", "iPhone8,4": "iPhone SE (1st gen)",
    "iPhone9,1": "iPhone 7", "iPhone9,3": "iPhone 7", "iPhone9,2": "iPhone 7 Plus",
    "iPhone9,4": "iPhone 7 Plus",
    "iPhone10,1": "iPhone 8", "iPhone10,4": "iPhone 8", "iPhone10,2": "iPhone 8 Plus",
    "iPhone10,5": "iPhone 8 Plus", "iPhone10,3": "iPhone X", "iPhone10,6": "iPhone X",
    "iPhone11,2": "iPhone XS", "iPhone11,4": "iPhone XS Max", "iPhone11,6": "iPhone XS Max",
    "iPhone11,8": "iPhone XR", "iPhone12,1": "iPhone 11", "iPhone12,3": "iPhone 11 Pro",
    "iPhone12,5": "iPhone 11 Pro Max", "iPhone12,8": "iPhone SE (2nd gen)",
    "iPhone13,1": "iPhone 12 mini", "iPhone13,2": "iPhone 12", "iPhone13,3": "iPhone 12 Pro",
    "iPhone13,4": "iPhone 12 Pro Max", "iPhone14,4": "iPhone 13 mini", "iPhone14,5": "iPhone 13",
    "iPhone14,2": "iPhone 13 Pro", "iPhone14,3": "iPhone 13 Pro Max",
    "iPhone14,6": "iPhone SE (3rd gen)", "iPhone14,7": "iPhone 14", "iPhone14,8": "iPhone 14 Plus",
    "iPhone15,2": "iPhone 14 Pro", "iPhone15,3": "iPhone 14 Pro Max", "iPhone15,4": "iPhone 15",
    "iPhone15,5": "iPhone 15 Plus", "iPhone16,1": "iPhone 15 Pro",
    "iPhone16,2": "iPhone 15 Pro Max", "iPhone17,3": "iPhone 16", "iPhone17,4": "iPhone 16 Plus",
    "iPhone17,1": "iPhone 16 Pro", "iPhone17,2": "iPhone 16 Pro Max", "iPhone17,5": "iPhone 16e",
}


def iphone_udids():
    out = prun(["idevice_id", "-l"])
    return [l.strip() for l in out.splitlines() if l.strip()]


def iphone_info(udid):
    def get(key):
        return prun(["ideviceinfo", "-u", udid, "-k", key])
    ptype = get("ProductType")
    print(f"\n{B}iPhone{X}")
    print(f"{C}Name           :{X} {get('DeviceName') or 'Unknown'}")
    pname = IPHONE_NAMES.get(ptype)
    print(f"{C}Model          :{X} {pname + ' (' + ptype + ')' if pname else (ptype or 'Unknown')}")
    print(f"{C}iOS version    :{X} {get('ProductVersion') or 'Unknown'}")
    print(f"{C}UDID           :{X} {udid}\n")


def iphone_usb_check():
    """Detect and pair an iPhone over USB. Return the udid or None."""
    if not ensure_tools({"idevice_id": "libimobiledevice-utils", "usbmuxd": "usbmuxd"}):
        return None
    sudo_ready()
    subprocess.call(sudo_prefix() + ["systemctl", "start", "usbmuxd"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"{C}[*] Looking for an iPhone on USB... (unlock it){X}")
    for _ in range(3):
        udids = iphone_udids()
        if udids:
            break
        time.sleep(1.5)
    if not udids:
        print(f"{Y}No iPhone found over USB. Plug it, unlock it and tap 'Trust' if it asks. "
              f"Use an original / MFi cable.{X}")
        # Diagnostic: show the REAL output of the tools (prun hides errors)
        try:
            r = subprocess.run(["idevice_id", "-l"], capture_output=True, text=True,
                               timeout=15, stdin=subprocess.DEVNULL)
            print(f"{C}[debug] idevice_id -l  exit={r.returncode}{X}")
            print(f"{C}[debug] stdout: {r.stdout.strip() or '(empty)'}{X}")
            print(f"{C}[debug] stderr: {r.stderr.strip() or '(empty)'}{X}")
        except Exception as e:
            print(f"{R}[debug] could not run idevice_id: {e}{X}")
        usb = run("lsusb | grep -i apple")
        print(f"{C}[debug] lsusb: {usb or 'no Apple device on the USB bus'}{X}")
        print(f"{C}[debug] usbmuxd: {run('systemctl is-active usbmuxd') or 'unknown'}{X}")
        return None
    udid = udids[0]
    pair = prun(["idevicepair", "-u", udid, "validate"])
    if "SUCCESS" not in pair:
        print(f"{Y}Pairing needed: unlock the iPhone and tap {B}Trust{X}{Y}, then enter the "
              f"passcode.{X}")
        out = prun(["idevicepair", "-u", udid, "pair"], timeout=45)
        print(out)
        if "SUCCESS" not in out:
            print(f"{R}Pairing failed. Unplug/replug, unlock the phone, accept Trust, retry.{X}")
            return None
    iphone_info(udid)
    return udid


def iphone_airplay_mirror():
    """Wireless mirror of the iPhone screen through an AirPlay receiver (UxPlay)."""
    if not ensure_tools({"uxplay": "uxplay"}):
        return
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        print(f"{R}No graphical desktop detected. Run NYXEN from a desktop terminal.{X}")
        return

    # Bonjour/mDNS is how the iPhone finds the receiver.
    if not shutil.which("avahi-daemon"):
        ensure_tools({"avahi-daemon": "avahi-daemon"})
    sudo_ready()
    subprocess.call(sudo_prefix() + ["systemctl", "start", "avahi-daemon"],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    name = "NYXEN-Screen"
    ip = local_ip()
    print(f"""
{B}iPhone wireless mirror (AirPlay){X}
  This PC will appear on the iPhone as {B}{name}{X}  (IP {ip or 'unknown'}).

  {B}On the iPhone:{X}
   1. Connect it to the {B}SAME WiFi{X} as this PC (not Guest WiFi, no client isolation).
   2. Open {B}Control Center{X} (swipe down from top-right, or up from the bottom).
   3. Tap {B}Screen Mirroring{X} and choose {B}{name}{X}.
   4. If a code appears on the PC, type it on the iPhone.

  {Y}Tips:{X} VPN / firewalls can block it. If you use ufw run:
        sudo ufw allow 7000,7001,7100,5353/udp && sudo ufw allow 7000,7001,7100/tcp
  Press {B}Ctrl+C{X} here (or close the window) to stop.
""")
    print(f"{Y}Note: PIN mode FAILS on many iPhones (iOS 15 and older: 'client_proof_len 20 invalid'). "
          f"If it fails, answer No.{X}")
    pin = ask_yes_no("Ask for a PIN code on connection ? (recommended: No)")
    cmd = ["uxplay", "-n", name, "-nh", "-p"]
    if pin:
        cmd.append("-pin")
    # -p = fixed ports (7000/7001/7100) so a firewall rule can be written.
    try:
        subprocess.call(cmd)
    except KeyboardInterrupt:
        pass
    print(f"\n{Y}Mirror stopped.{X}")


QVH_DIR = os.path.join(user_home(), ".nyxen", "bin")


QVH_DEPS = ["libusb-1.0-0", "pkg-config", "gstreamer1.0-tools", "gstreamer1.0-plugins-base",
            "gstreamer1.0-plugins-good", "gstreamer1.0-plugins-bad",
            "gstreamer1.0-plugins-ugly", "gstreamer1.0-libav"]


QVH_API = "https://api.github.com/repos/danielpaulus/quicktime_video_hack/releases/latest"


QVH_PAGE = "https://github.com/danielpaulus/quicktime_video_hack/releases"


def find_qvh():
    p = shutil.which("qvh")
    if p:
        return p
    p = os.path.join(QVH_DIR, "qvh")
    return p if os.path.isfile(p) and os.access(p, os.X_OK) else None


def _safe_extract(archive, kind, folder):
    root = os.path.realpath(folder)
    if kind == "zip":
        with zipfile.ZipFile(archive) as z:
            for name in z.namelist():
                if not os.path.realpath(os.path.join(root, name)).startswith(root + os.sep):
                    raise ValueError(f"unsafe path in archive: {name}")
            z.extractall(root)
    else:
        with tarfile.open(archive) as t:
            for member in t.getmembers():
                if (not os.path.realpath(os.path.join(root, member.name)).startswith(root + os.sep)
                        or member.issym() or member.islnk() or member.isdev()):
                    raise ValueError(f"unsafe entry in archive: {member.name}")
            t.extractall(root)


def _qvh_from_release(target):
    """Download the official Linux release of qvh. Return True on success."""
    try:
        rel = http_json(QVH_API)
    except Exception as e:
        print(f"{Y}Could not read the release list ({e}).{X}")
        return False
    arm = platform.machine().lower() in ("aarch64", "arm64")
    assets = [a for a in rel.get("assets", []) if "linux" in a["name"].lower()]
    pref = [a for a in assets if (("arm" in a["name"].lower() or "aarch64" in a["name"].lower()) == arm)]
    assets = pref or assets
    if not assets:
        print(f"{Y}The latest release has no Linux file.{X}")
        return False
    a = assets[0]
    print(f"{C}[*] Downloading {a['name']} ...{X}")
    tmp = tempfile.mkdtemp(prefix="qvh_")
    try:
        archive = os.path.join(tmp, a["name"])
        req = urllib.request.Request(a["browser_download_url"], headers=UA)
        with urllib.request.urlopen(req, timeout=90) as r, open(archive, "wb") as f:
            shutil.copyfileobj(r, f)
        lower = a["name"].lower()
        src = archive
        if lower.endswith(".zip"):
            _safe_extract(archive, "zip", tmp)
        elif lower.endswith((".tar.gz", ".tgz", ".tar")):
            _safe_extract(archive, "tar", tmp)
        else:
            src = archive
        if src != archive or lower.endswith((".zip", ".tar.gz", ".tgz", ".tar")):
            src = None
            for root, _dirs, files in os.walk(tmp):
                for fn in files:
                    low = fn.lower()
                    if fn != a["name"] and (low.startswith("qvh") or "quicktime" in low) \
                            and not low.endswith((".md", ".txt")):
                        src = os.path.join(root, fn)
                        break
                if src:
                    break
        if not src:
            print(f"{Y}Could not find the qvh program inside the download.{X}")
            return False
        import hashlib
        with open(src, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        print(f"{C}Source : {a['browser_download_url']}{X}\n{C}SHA-256: {digest}{X}")
        if not ask_yes_no("Install this program (compare the SHA-256 with the release page if you can) ?"):
            return False
        shutil.copy(src, target)
        os.chmod(target, 0o755)
        return True
    except Exception as e:
        print(f"{Y}Download failed: {e}{X}")
        return False
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _qvh_from_source(target):
    """Fallback: build qvh with Go."""
    print(f"{C}[*] Trying to build qvh from source with Go...{X}")
    apt_install(["golang-go", "build-essential", "libusb-1.0-0-dev", "libgstreamer1.0-dev",
                 "libgstreamer-plugins-base1.0-dev"])
    if not shutil.which("go"):
        return False
    env = dict(os.environ, GOBIN=QVH_DIR)
    code = subprocess.call(["go", "install", "github.com/danielpaulus/quicktime_video_hack@latest"],
                           env=env)
    built = os.path.join(QVH_DIR, "quicktime_video_hack")
    if code == 0 and os.path.isfile(built):
        os.replace(built, target)
        return True
    return False


def install_qvh():
    print(f"""
{Y}The live USB mirror for iPhone needs a small open-source tool called {B}qvh{X}{Y}
(it uses the same USB 'screen capture' channel as QuickTime on a Mac) plus GStreamer.{X}
""")
    if not ask_yes_no("Install it now ?"):
        return None
    print(f"{C}[*] Installing dependencies with apt (sudo password may be asked)...{X}")
    apt_install(QVH_DEPS)
    os.makedirs(QVH_DIR, exist_ok=True)
    target = os.path.join(QVH_DIR, "qvh")
    if _qvh_from_release(target) or _qvh_from_source(target):
        print(f"{G}[+] qvh installed: {target}{X}")
        return target
    print(f"{R}Automatic install failed. Download the Linux file from:{X}\n  {QVH_PAGE}\n"
          f"{Y}Put it here and make it executable:{X}\n  {target}\n  chmod +x {target}")
    return None


def iphone_usb_mirror():
    """Live iPhone screen over USB only (iphone_usb.py next to this file)."""
    udid = iphone_usb_check()
    if not udid:
        return
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        print(f"{R}No graphical desktop detected. Run NYXEN from a desktop terminal.{X}")
        return
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    try:
        import iphone_usb
    except ImportError:
        print(f"{R}The iPhone USB mirror module (iphone_usb.py) is not in services/. "
              f"Use the WiFi (AirPlay) mirror instead, or add that file next to this one.{X}")
        return
    iphone_usb.run(udid)


# --- Phone: menu ---
def phone_detect_summary():
    print(f"{C}[*] Auto-detecting phones in the background...{X}")
    found = []
    if shutil.which("adb"):
        found += [f"Android: {d['model'] or d['serial']} ({d['state']}, "
                  f"{'WiFi' if d['wifi'] else 'USB cable'})" for d in adb_devices()]
    if shutil.which("idevice_id"):
        found += [f"iPhone: {u} (USB cable)" for u in iphone_udids()]
    if found:
        print(f"{G}Detected:{X}")
        for f in found:
            print(f"  - {f}")
    else:
        print(f"{Y}Nothing detected yet (that is OK, I will guide you).{X}")


def show_phone_screen():
    print(f"{B}Show phone screen{X}\n")
    phone_detect_summary()
    print(f"""
  {G}[1]{X} Android phone
  {G}[2]{X} iPhone
  {R}[0]{X} Back
""")
    c = ask_choice("phone > ", {"0", "1", "2"})
    if c == "0":
        return
    print(f"""
  {G}[1]{X} With the {B}USB cable{X}  (best quality, no WiFi needed)
  {G}[2]{X} With {B}WiFi{X}          (no cable)
  {R}[0]{X} Back
""")
    k = ask_choice("connection > ", {"0", "1", "2"})
    if k == "0":
        return
    if c == "1":
        android_flow("usb" if k == "1" else "wifi")
    else:
        if k == "1":
            iphone_usb_mirror()
        else:
            iphone_airplay_mirror()


def phone_control():
    print(f"{B}Control the phone from the PC mouse{X}\n")
    phone_detect_summary()
    print(f"""
  {G}[1]{X} Android phone  (mouse + keyboard + command console, USB cable or WiFi)
  {G}[2]{X} iPhone         (what is possible)
  {R}[0]{X} Back
""")
    c = ask_choice("control > ", {"0", "1", "2"})
    if c == "1":
        android_control()
    elif c == "2":
        print(f"""
{B}iPhone control{X}
  Apple does not allow a computer to inject touches or clicks into an iPhone
  (no mouse control over USB or AirPlay without a Mac + Xcode or a jailbreak).
  What works with this tool:
   * See the iPhone screen live on the PC: Show phone screen > iPhone (USB cable or WiFi).
  What works on the phone itself:
   * Settings > Accessibility > Touch > AssistiveTouch > ON, then pair a Bluetooth mouse:
     the iPhone shows a pointer and a mouse can click, scroll and open apps.
""")


PHONE_OPTIONS = {
    "1": ("Show phone screen (USB cable or WiFi)", show_phone_screen),
    "2": ("Control the phone from the PC (mouse / keyboard)", phone_control),
    "3": ("iPhone check / pairing / info", iphone_usb_check),
    # Next options go here, same style: "4": ("Name", function),
}


def phone_debug():
    while True:
        print(f"{B}Phone Debug{X}\n")
        for k, (name, _) in PHONE_OPTIONS.items():
            print(f"  {G}[{k}]{X} {name}")
        print(f"  {R}[0]{X} Back\n")
        c = input(f"{B}phone-debug > {X}").strip()
        if c == "0":
            return "back"
        if c in PHONE_OPTIONS:
            print()
            try:
                PHONE_OPTIONS[c][1]()
            except KeyboardInterrupt:
                print(f"\n{Y}Cancelled{X}")
            except Exception as e:
                print(f"{R}Error: {e}{X}")
            input(f"\n{Y}Press Enter to go back...{X}")
            print()
        else:
            print(f"{R}Invalid option.{X}\n")
