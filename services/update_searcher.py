"""NYXEN service: update_searcher.

Quick check : programs you used recently, compared with the official releases.
Deep scan   : the whole computer (system packages, snap, flatpak, npm, NYXEN's own packages,
              firmware, kernel, manual installs) with the exact terminal commands to update.
Nothing is changed unless you choose to run a step, and each step asks first.
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import time
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .common import (
    B, C, D, G, R, UA, X, Y,
    ask_yes_no, fail, http_get, http_json, note, ok, private_dir, read, run, step,
    sudo_prefix, sudo_ready, title, user_home, venv_python, warn, write_private,
)

RECENT_DAYS = 90
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._:\-@/]*$")  # only these reach a command line
SHOW_ROWS = 20


def clean_version(v):
    """'4:25.2.1-1' -> '25.2.1' | '140.5.0esr-1~deb13u1' -> '140.5.0'"""
    if not v:
        return None
    v = re.sub(r"^\d+:", "", v.strip())
    m = re.search(r"\d+(?:\.\d+)+", v)
    return m.group(0) if m else None


def vkey(v, n=6):
    t = [int(x) for x in v.split(".")]
    return tuple(t + [0] * (n - len(t)))


def is_newer(current, latest):
    return vkey(latest) > vkey(current)


def max_version(versions):
    best = None
    for v in versions:
        c = clean_version(v)
        if c and (best is None or vkey(c) > vkey(best)):
            best = c
    return best


# --- "latest version" sources: each one asks the OFFICIAL website/project ---
def src_github(repo):
    return lambda: clean_version(
        http_json(f"https://api.github.com/repos/{repo}/releases/latest")["tag_name"])


def src_mozilla(product, key):
    return lambda: clean_version(
        http_json(f"https://product-details.mozilla.org/1.0/{product}_versions.json")[key])


def src_chrome():
    url = ("https://versionhistory.googleapis.com/v1/chrome/platforms/linux/"
           "channels/stable/versions?pageSize=1&orderBy=version%20desc")
    return clean_version(http_json(url)["versions"][0]["version"])


def src_vscode():
    return clean_version(http_json("https://update.code.visualstudio.com/api/releases/stable")[0])


def src_vlc():
    page = http_get("https://get.videolan.org/vlc/last/")
    return max_version(re.findall(r"vlc-(\d+(?:\.\d+)+)\.tar\.xz", page))


def src_virtualbox():
    return clean_version(http_get("https://download.virtualbox.org/virtualbox/LATEST.TXT"))


def src_wireshark():
    page = http_get("https://www.wireshark.org/download/src/")
    stable = [v for v in re.findall(r"wireshark-(\d+\.\d+\.\d+)\.tar\.xz", page)
              if int(v.split(".")[1]) % 2 == 0]  # even minor = stable
    return max_version(stable)


def src_nmap():
    page = http_get("https://nmap.org/dist/")
    return max_version(re.findall(r"nmap-(\d+(?:\.\d+)+)\.tar\.bz2", page))


def src_libreoffice():
    page = http_get("https://download.documentfoundation.org/libreoffice/stable/")
    return max_version(re.findall(r'href="(\d+\.\d+\.\d+)/"', page))


def src_discord():
    req = urllib.request.Request(
        "https://discord.com/api/download?platform=linux&format=deb", headers=UA)
    with urllib.request.urlopen(req, timeout=8) as r:
        return clean_version(r.geturl().rsplit("/", 1)[-1])


# Official download page shown to the user when an update exists.
# Key = first name in the program's "bins" list (or its "name").
UPDATE_LINKS = {
    "firefox": "https://www.mozilla.org/firefox/linux/",
    "thunderbird": "https://www.thunderbird.net/download/",
    "google-chrome": "https://www.google.com/chrome/",
    "brave": "https://brave.com/linux/",
    "vscode": "https://code.visualstudio.com/download",
    "vlc": "https://www.videolan.org/vlc/",
    "virtualbox": "https://www.virtualbox.org/wiki/Linux_Downloads",
    "wireshark": "https://www.wireshark.org/download.html",
    "nmap": "https://nmap.org/download.html",
    "libreoffice": "https://www.libreoffice.org/download/download-libreoffice/",
    "obsidian": "https://obsidian.md/download",
    "telegram": "https://desktop.telegram.org/",
    "discord": "https://discord.com/download",
    "keepassxc": "https://keepassxc.org/download/",
    "hashcat": "https://hashcat.net/hashcat/",
    "aircrack-ng": "https://www.aircrack-ng.org/downloads.html",
    "sqlmap": "https://github.com/sqlmapproject/sqlmap/releases/latest",
}


# To support a new program: add one dict here (and its link in UPDATE_LINKS).
#   name   = title shown to the user
#   bins   = command names used to find it on this PC
#   dirs   = its config/cache folders in $HOME (used to know if it was used recently)
#   latest = function that returns the latest official version
#   by_pkg = optional {apt package: its own latest function} (Firmware ESR channel)
APP_REGISTRY = [
    {"name": "firefox", "bins": ["firefox", "firefox-esr"],
     "dirs": [".mozilla/firefox", ".cache/mozilla"],
     "latest": src_mozilla("firefox", "LATEST_FIREFOX_VERSION"),
     "by_pkg": {"firefox-esr": src_mozilla("firefox", "FIREFOX_ESR")}},
    {"name": "thunderbird", "bins": ["thunderbird"], "dirs": [".thunderbird"],
     "latest": src_mozilla("thunderbird", "LATEST_THUNDERBIRD_VERSION")},
    {"name": "google-chrome", "bins": ["google-chrome", "google-chrome-stable"],
     "dirs": [".config/google-chrome"], "latest": src_chrome},
    {"name": "brave", "bins": ["brave-browser", "brave"], "dirs": [".config/BraveSoftware"],
     "latest": src_github("brave/brave-browser")},
    {"name": "vscode", "bins": ["code"], "dirs": [".config/Code"], "latest": src_vscode},
    {"name": "vlc", "bins": ["vlc"], "dirs": [".config/vlc"], "latest": src_vlc},
    {"name": "virtualbox", "bins": ["virtualbox", "VirtualBox"],
     "dirs": [".config/VirtualBox", ".VirtualBox"], "latest": src_virtualbox},
    {"name": "wireshark", "bins": ["wireshark"], "dirs": [".config/wireshark"],
     "latest": src_wireshark},
    {"name": "nmap", "bins": ["nmap"], "dirs": [".nmap"], "latest": src_nmap},
    {"name": "libreoffice", "bins": ["libreoffice", "soffice"], "dirs": [".config/libreoffice"],
     "latest": src_libreoffice},
    {"name": "obsidian", "bins": ["obsidian"], "dirs": [".config/obsidian"],
     "latest": src_github("obsidianmd/obsidian-releases")},
    {"name": "telegram", "bins": ["telegram-desktop", "Telegram"],
     "dirs": [".local/share/TelegramDesktop"], "latest": src_github("telegramdesktop/tdesktop")},
    {"name": "discord", "bins": ["discord", "Discord"], "dirs": [".config/discord"],
     "latest": src_discord},
    {"name": "keepassxc", "bins": ["keepassxc"], "dirs": [".config/keepassxc"],
     "latest": src_github("keepassxreboot/keepassxc")},
    {"name": "hashcat", "bins": ["hashcat"], "dirs": [".local/share/hashcat", ".hashcat"],
     "latest": src_github("hashcat/hashcat")},
    {"name": "aircrack-ng", "bins": ["aircrack-ng"], "dirs": [],
     "latest": src_github("aircrack-ng/aircrack-ng")},
    {"name": "sqlmap", "bins": ["sqlmap"], "dirs": [".local/share/sqlmap"],
     "latest": src_github("sqlmapproject/sqlmap")},
]


def shell_history_counts(home):
    counts = Counter()
    for f in (".bash_history", ".zsh_history", ".local/share/fish/fish_history"):
        for line in read(os.path.join(home, f)).splitlines()[-5000:]:
            counts.update(re.findall(r"[A-Za-z0-9_.+-]+", line))
    return counts


def recently_used_counts(home):
    """Read the desktop's own 'recently used' log (recently-used.xbel)."""
    result = Counter()
    text = read(os.path.join(home, ".local/share/recently-used.xbel"))
    pattern = r'<bookmark:application name="[^"]*" exec="([^"]+)" modified="([^"]+)" count="(\d+)"'
    now = datetime.now(timezone.utc)
    for exec_cmd, modified, count in re.findall(pattern, text):
        try:
            age = (now - datetime.fromisoformat(modified.replace("Z", "+00:00"))).days
        except ValueError:
            continue
        if age <= RECENT_DAYS:
            cmd = exec_cmd.replace("&apos;", "").replace("'", "").split()
            if cmd:
                result[os.path.basename(cmd[0])] += min(int(count), 20)
    return result


def dir_age_days(path):
    """Age (days) of the newest change in a folder or its direct children."""
    try:
        newest = os.stat(path).st_mtime
        for entry in os.scandir(path):
            try:
                newest = max(newest, entry.stat().st_mtime)
            except OSError:
                pass
        return (time.time() - newest) / 86400
    except OSError:
        return None


def usage_score(app, path, home, hist, recent):
    score = 0
    for b in app["bins"]:
        score += min(hist.get(b, 0), 30) + recent.get(b, 0)
    for d in app["dirs"]:
        age = dir_age_days(os.path.join(home, d))
        if age is not None and age <= RECENT_DAYS:
            score += 10 + int((RECENT_DAYS - age) // 9)
    try:
        if time.time() - os.stat(os.path.realpath(path)).st_atime < RECENT_DAYS * 86400:
            score += 3
    except OSError:
        pass
    return score


# ---------- Reading the system (never starts a program unless it has to) ----------
def capture(cmd, timeout=30):
    """stdout of a command in English, whatever its exit code ('' if it cannot run)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout,
                           stdin=subprocess.DEVNULL, env={**os.environ, "LC_ALL": "C"})
        return r.stdout
    except Exception:
        return ""


def installed_info(path):
    """(version, apt package or None) of a program, read from the package database first."""
    for p in {path, os.path.realpath(path)}:
        out = run(f"dpkg -S {shlex.quote(p)}")
        if out:
            pkg = out.splitlines()[0].split(": ", 1)[0].split(",")[0].strip().split(":")[0]
            ver = clean_version(run(f"dpkg-query -W -f='${{Version}}' {shlex.quote(pkg)}"))
            if ver:
                return ver, pkg
    # not from apt: ask the program with no display (no window can open)
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    try:
        out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=5,
                             stdin=subprocess.DEVNULL, env=env).stdout
        return clean_version(out), None
    except Exception:
        return None, None


APT_LINE = re.compile(r"^(?P<pkg>[^/\s]+)/(?P<suite>\S+) (?P<new>\S+) (?P<arch>\S+) "
                      r"\[upgradable from: (?P<old>[^\]]+)\]")


def apt_upgradable():
    rows = []
    for line in capture(["apt", "list", "--upgradable"], 60).splitlines():
        m = APT_LINE.match(line)
        if m:
            rows.append({**m.groupdict(), "security": "security" in m["suite"]})
    return rows


def apt_lists_age_days():
    for p in ("/var/lib/apt/periodic/update-success-stamp", "/var/lib/apt/lists"):
        try:
            return (time.time() - os.stat(p).st_mtime) / 86400
        except OSError:
            pass
    return None


def snap_updates():
    if not shutil.which("snap"):
        return []
    rows = capture(["snap", "refresh", "--list"], 40).splitlines()[1:]
    return [{"name": r.split()[0], "version": r.split()[1] if len(r.split()) > 1 else ""}
            for r in rows if r.strip()]


def flatpak_updates():
    if not shutil.which("flatpak"):
        return []
    out = capture(["flatpak", "remote-ls", "--updates", "--columns=application,version"], 60)
    rows = []
    for line in out.splitlines():
        parts = re.split(r"\t|\s{2,}", line.strip())
        if parts and parts[0] and parts[0] != "Application ID":
            rows.append({"name": parts[0], "version": parts[1] if len(parts) > 1 else ""})
    return rows


def npm_updates():
    if not shutil.which("npm"):
        return []
    try:
        data = json.loads(capture(["npm", "outdated", "-g", "--json"], 60) or "{}")
    except ValueError:
        return []
    return [{"name": n, "current": v.get("current", "?"), "latest": v.get("latest", "?")}
            for n, v in sorted(data.items()) if isinstance(v, dict)]


def nyxen_updates():
    """Packages NYXEN installed in its own private environment (yt-dlp, spotdl, ...)."""
    py = venv_python()
    if not os.path.isfile(py):
        return []
    try:
        data = json.loads(capture([py, "-m", "pip", "list", "--outdated", "--format=json",
                                   "--disable-pip-version-check"], 90) or "[]")
    except ValueError:
        return []
    return [{"name": d["name"], "current": d["version"], "latest": d["latest_version"]}
            for d in data]


def firmware_updates():
    if not shutil.which("fwupdmgr"):
        return None
    out = capture(["fwupdmgr", "get-updates", "--no-metadata-check"], 40)
    return bool(re.search(r"Update Version|Upgrade from", out))


def broken_packages():
    return run(["dpkg", "--audit"]).strip()


def held_packages():
    return [p for p in run(["apt-mark", "showhold"]).splitlines() if p.strip()]


def manual_installs(home):
    """AppImages and programs in /opt: nothing updates them automatically."""
    found, seen = [], set()
    for folder in (os.path.join(home, d) for d in ("Downloads", "Applications", "Desktop",
                                                   ".local/bin", "bin")):
        try:
            for entry in os.scandir(folder):
                if entry.is_file() and entry.name.lower().endswith(".appimage") \
                        and entry.path not in seen:
                    seen.add(entry.path)
                    found.append((entry.path, (time.time() - entry.stat().st_mtime) / 86400))
        except OSError:
            pass
    try:
        for entry in os.scandir("/opt"):
            if entry.is_dir() and not run(["dpkg", "-S", entry.path]):  # skip apt-managed ones
                found.append((entry.path, (time.time() - entry.stat().st_mtime) / 86400))
    except OSError:
        pass
    return sorted(found, key=lambda f: -f[1])


def system_label():
    pretty = ""
    for line in read("/etc/os-release").splitlines():
        if line.startswith("PRETTY_NAME="):
            pretty = line.split("=", 1)[1].strip('"')
    return f"{pretty or 'Linux'}, kernel {os.uname().release}"


# ---------- Programs: installed version vs the official release ----------
def find_candidates(home, only_recent):
    hist, recent = shell_history_counts(home), recently_used_counts(home)
    candidates = []
    for app in APP_REGISTRY:
        path = next((shutil.which(b) for b in app["bins"] if shutil.which(b)), None)
        if not path:
            continue
        score = usage_score(app, path, home, hist, recent)
        if score > 0 or not only_recent:
            candidates.append({"app": app, "path": path, "score": score})
    return sorted(candidates, key=lambda c: c["score"], reverse=True)


def check_one(item, apt_names):
    app, path = item["app"], item["path"]
    current, pkg = installed_info(path)
    if not current:
        return None
    latest_fn = app.get("by_pkg", {}).get(pkg) or app["latest"]
    try:
        latest = latest_fn()
    except Exception:
        return {"error": True}
    if not latest:
        return {"error": True}
    res = {"name": app["name"], "pkg": pkg, "current": current, "latest": latest,
           "link": UPDATE_LINKS.get(app["name"], ""), "source": "apt" if pkg else "manual"}
    if pkg in apt_names:
        res["status"] = "apt"          # your repositories already have a newer package
    elif is_newer(current, latest):
        res["status"] = "upstream"     # a newer release exists, but not in your repositories
    else:
        res["status"] = "ok"
    return res


def check_programs(candidates, apt_names):
    with ThreadPoolExecutor(max_workers=8) as ex:
        return [r for r in ex.map(lambda c: check_one(c, apt_names), candidates) if r]


# ---------- The update steps (the terminal commands) ----------
def build_steps(report):
    """Each step: label, commands to show (strings) and the same commands to run (lists)."""
    sudo = sudo_prefix()
    sd = "sudo " if sudo else ""
    steps = []
    if report["broken"]:
        steps.append({"label": "Repair interrupted installs", "show": [f"{sd}dpkg --configure -a"],
                      "argv": [sudo + ["dpkg", "--configure", "-a"]]})
    if report["apt"]:
        steps.append({"label": "System packages (apt)",
                      "show": [f"{sd}apt update && {sd}apt full-upgrade"],
                      "argv": [sudo + ["apt-get", "update"], sudo + ["apt-get", "full-upgrade"]]})
    else:
        only = [r["pkg"] for r in report["programs"]
                if r["status"] == "apt" and r["pkg"] and SAFE_NAME.match(r["pkg"])]
        if only:
            steps.append({"label": "Programs (apt)",
                          "show": [f"{sd}apt install --only-upgrade {' '.join(only)}"],
                          "argv": [sudo + ["apt-get", "install", "--only-upgrade"] + only]})
    if report["snap"]:
        steps.append({"label": "Snap packages", "show": [f"{sd}snap refresh"],
                      "argv": [sudo + ["snap", "refresh"]]})
    if report["flatpak"]:
        steps.append({"label": "Flatpak apps", "show": ["flatpak update"],
                      "argv": [["flatpak", "update"]]})
    names = [n["name"] for n in report["npm"] if SAFE_NAME.match(n["name"])]
    if names:
        steps.append({"label": "npm global packages",
                      "show": [f"npm update -g {' '.join(names)}"],
                      "argv": [["npm", "update", "-g"] + names]})
    names = [n["name"] for n in report["nyxen"] if SAFE_NAME.match(n["name"])]
    if names:
        py = venv_python()
        steps.append({"label": "NYXEN packages (yt-dlp, spotdl...)",
                      "show": [f"{py} -m pip install -U {' '.join(names)}"],
                      "argv": [[py, "-m", "pip", "install", "-U"] + names]})
    if report["firmware"]:
        steps.append({"label": "Firmware", "show": [f"{sd}fwupdmgr update"],
                      "argv": [sudo + ["fwupdmgr", "update"]]})
    return steps


def run_steps(steps):
    if any(a and a[0] == "sudo" for s in steps for a in s["argv"]) and not sudo_ready():
        fail("Administrator rights are needed. Nothing was changed.")
        return
    for s in steps:
        print(f"\n{B}{s['label']}{X}")
        for cmd in s["show"]:
            print(f"  {C}$ {cmd}{X}")
        if not ask_yes_no("Run this step now ?"):
            continue
        for argv in s["argv"]:
            if subprocess.call(argv) != 0:
                fail("The step stopped with an error. Read the message above. Nothing else was run.")
                break
        else:
            ok(f"{s['label']}: done")


def save_script(steps, home):
    folder = os.path.join(home, "Nyxen-Reports")
    private_dir(folder)
    path = os.path.join(folder, time.strftime("update_%Y%m%d_%H%M%S.sh"))
    lines = ["#!/usr/bin/env bash", "# Made by NYXEN. Read it, then run: bash <this file>",
             "set -e", ""]
    for s in steps:
        lines.append(f"# {s['label']}")
        lines += s["show"] + [""]
    write_private(path, "\n".join(lines))
    os.chmod(path, 0o700)
    return path


# ---------- Showing the report ----------
def section(name, count, extra=""):
    state = f"{G}up to date{X}" if not count else f"{Y}{count} update{'s' if count != 1 else ''}{X}"
    print(f"\n{B}{name}{X}  {state} {D}{extra}{X}")


def rows(items, fmt):
    for item in items[:SHOW_ROWS]:
        print("   " + fmt(item))
    if len(items) > SHOW_ROWS:
        note(f"   ... and {len(items) - SHOW_ROWS} more")


def show_programs(programs):
    due = [r for r in programs if r["status"] != "ok"]
    section("Programs vs official releases", len(due), f"({len(programs)} checked)")
    for r in due:
        print(f"   {B}{r['name']}{X}   {r['current']} -> {G}{r['latest']}{X}")
        if r["status"] == "apt":
            print(f"      {C}$ sudo apt install --only-upgrade {r['pkg']}{X}")
        elif r["source"] == "apt":
            note("      Not in your repositories yet. Debian/Kali fix security bugs without "
                 "changing the number, so waiting for apt is safe.")
            if r["link"]:
                note(f"      Newer build: {r['link']}")
        else:
            print(f"      Download: {r['link'] or 'see the official site'}")
            if r["link"]:
                note("      For a .deb file:  sudo apt install ~/Downloads/<file>.deb")


def sec_line(p):
    tag = f"{R}  [security]{X}" if p["security"] else ""
    return f"{p['pkg']:<28} {p['old']} -> {G}{p['new']}{X}{tag}"


def show_report(r, deep):
    title(f"Update report  -  {system_label()}")
    age = r["lists_age"]
    if age is not None:
        stale = age > 7
        print(f"{Y if stale else D}Package lists refreshed {age:.0f} day(s) ago"
              f"{' - refresh them for accurate results' if stale else ''}{X}")
    if deep:
        sec = sum(1 for p in r["apt"] if p["security"])
        section("System packages (apt)", len(r["apt"]), f"({sec} security)" if sec else "")
        rows(sorted(r["apt"], key=lambda p: not p["security"]), sec_line)
        section("Snap", len(r["snap"]))
        rows(r["snap"], lambda p: f"{p['name']:<28} {p['version']}")
        section("Flatpak", len(r["flatpak"]))
        rows(r["flatpak"], lambda p: f"{p['name']:<40} {p['version']}")
        section("npm (global)", len(r["npm"]))
        rows(r["npm"], lambda p: f"{p['name']:<28} {p['current']} -> {G}{p['latest']}{X}")
        section("NYXEN packages", len(r["nyxen"]))
        rows(r["nyxen"], lambda p: f"{p['name']:<28} {p['current']} -> {G}{p['latest']}{X}")
        if r["firmware"] is not None:
            section("Firmware (fwupd)", 1 if r["firmware"] else 0)
    show_programs(r["programs"])
    if r["errors"] and not r["programs"]:
        warn("Could not reach the official websites. Check your internet connection.")
    if deep:
        if r["reboot"]:
            print(f"\n{Y}[!] A restart is needed to finish a previous update (kernel or libraries).{X}")
        if r["broken"]:
            print(f"\n{R}[!] Some packages are half-installed:{X}\n   {r['broken'][:300]}")
        if r["held"]:
            note(f"\nHeld back on purpose: {', '.join(r['held'][:10])}")
        if r["manual"]:
            print(f"\n{B}Installed by hand{X} {D}(nothing updates these automatically){X}")
            rows(r["manual"], lambda f: f"{f[0]}  {D}({f[1]:.0f} days old){X}")


def collect(deep, home):
    apt = apt_upgradable()
    apt_names = {p["pkg"] for p in apt}
    candidates = find_candidates(home, only_recent=not deep)
    results = check_programs(candidates, apt_names) if candidates else []
    report = {"apt": apt if deep else [], "lists_age": apt_lists_age_days(),
              "programs": [r for r in results if not r.get("error")],
              "errors": sum(1 for r in results if r.get("error")),
              "snap": [], "flatpak": [], "npm": [], "nyxen": [], "firmware": None,
              "reboot": os.path.exists("/var/run/reboot-required"), "broken": "", "held": [],
              "manual": []}
    if deep:
        step("Checking snap, flatpak, npm, NYXEN packages and firmware...")
        report["snap"], report["flatpak"] = snap_updates(), flatpak_updates()
        report["npm"], report["nyxen"] = npm_updates(), nyxen_updates()
        report["firmware"] = firmware_updates()
        report["broken"], report["held"] = broken_packages(), held_packages()
        report["manual"] = manual_installs(home)
    return report


def update_searcher():
    print(f"{B}Update Searcher{X}\n")
    print(f"  {G}[1]{X} Quick check   programs you used recently vs official releases")
    print(f"  {G}[2]{X} Deep scan     whole computer + the commands to update it")
    print(f"  {R}[0]{X} Back\n")
    choice = input(f"{B}update > {X}").strip()
    if choice not in ("1", "2"):
        return "back"
    deep = choice == "2"
    home = user_home()

    age = apt_lists_age_days()
    if deep and (age is None or age > 1) and ask_yes_no(
            "Refresh the package lists first (recommended, needs sudo) ?"):
        if sudo_ready():
            subprocess.call(sudo_prefix() + ["apt-get", "update"])
    step("Scanning your computer (this can take a minute)..." if deep
         else "Searching for updates...")
    report = collect(deep, home)
    print()
    show_report(report, deep)

    steps = build_steps(report)
    if not steps:
        if not any(r["status"] != "ok" for r in report["programs"]):
            print()
            ok("Everything checked is up to date.")
        return
    print(f"\n{B}Terminal commands{X}")
    for s in steps:
        print(f"  {D}# {s['label']}{X}")
        for cmd in s["show"]:
            print(f"  {C}$ {cmd}{X}")
    while True:
        print(f"\n  {G}[1]{X} Run the steps now (asks before each one)")
        print(f"  {G}[2]{X} Save the commands as a script")
        print(f"  {R}[0]{X} Back")
        c = input(f"{B}update > {X}").strip()
        if c == "1":
            run_steps(steps)
        elif c == "2":
            ok(f"Saved: {save_script(steps, home)}")
        elif c == "0":
            return "back"
