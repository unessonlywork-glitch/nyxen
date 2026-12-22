"""NYXEN shared helpers: plain theme, safe commands, private Python environment."""
import glob
import importlib
import importlib.machinery
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections import deque
from urllib.parse import urlparse

APP_NAME = "NYXEN"
VERSION = "3.0"

# ---------- Theme ----------
# Plain text, a little color. No color at all when piped, on a dumb terminal or with NO_COLOR.
_COLOR = (hasattr(sys.stdout, "isatty") and sys.stdout.isatty()
          and "NO_COLOR" not in os.environ and os.environ.get("TERM") != "dumb")


def _code(n):
    return f"\033[{n}m" if _COLOR else ""


G, R, Y, C, B, X, D = (_code(32), _code(31), _code(33), _code(36), _code(1), _code(0), _code(2))
SPIN = "|/-\\"


def clear():
    if _COLOR:
        print("\033[2J\033[3J\033[H", end="", flush=True)


def title(text):
    print(f"\n{B}{text}{X}")


def step(text):
    print(f"{C}[*]{X} {text}")


def ok(text):
    print(f"{G}[+]{X} {text}")


def warn(text):
    print(f"{Y}[!]{X} {text}")


def fail(text):
    print(f"{R}[-]{X} {text}")


def note(text):
    print(f"{D}{text}{X}")


def menu_item(key, text):
    print(f"  {G}[{key}]{X} {text}")


def progress(label, done, total, width=30):
    """One line, rewritten in place. Plain ASCII so every terminal draws it the same way."""
    total = max(total, 1)
    done = min(done, total)
    if not _COLOR:
        if done >= total:
            print(f"{label}: {done}/{total}")
        return
    n = done * width // total
    sys.stdout.write(f"\r\033[K{label:<12}[{'#' * n}{'.' * (width - n)}] {done * 100 // total:3d}%")
    if done >= total:
        sys.stdout.write("\n")
    sys.stdout.flush()


# ---------- Paths and ownership ----------
def user_home():
    name = os.environ.get("SUDO_USER")
    if name:
        try:
            import pwd
            return pwd.getpwnam(name).pw_dir
        except Exception:
            pass
    return os.path.expanduser("~")


APP_DIR = os.path.join(user_home(), ".nyxen")
VENV_DIR = os.path.join(APP_DIR, "venv")


def is_root():
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _own(path):
    """When started with sudo, give the file back to the real user."""
    user = os.environ.get("SUDO_USER")
    if is_root() and user:
        try:
            shutil.chown(path, user=user)
        except Exception:
            pass


def own_tree(folder):
    for root, dirs, files in os.walk(folder):
        for name in dirs + files:
            _own(os.path.join(root, name))
    _own(folder)


def _mkdir(path):
    os.makedirs(path, exist_ok=True)
    _own(path)


def private_dir(path):
    """A folder only its owner can open (sessions, reports, keys)."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)
    _own(path)


def write_private(path, text):
    """Write a file readable by its owner only, with no moment where it is world-readable."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    _own(path)


def has_display():
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


# ---------- Small helpers ----------
def run(cmd, timeout=15):
    """Run a command and return its output, or '' on any failure.
    A list is run directly. A string goes through the shell: use it for fixed text only."""
    try:
        r = subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True, text=True,
                           errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def read(path):
    try:
        with open(path, errors="ignore") as f:
            return f.read().strip()
    except Exception:
        return ""


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def ask(prompt):
    return input(f"{B}{prompt}{X}").strip()


def ask_yes_no(question):
    while True:
        a = input(f"{B}{question}{X} [y/n] : ").strip().lower()
        if a in ("y", "yes"):
            return True
        if a in ("n", "no"):
            return False
        print(f"{Y}Please answer y or n.{X}")


def ask_choice(prompt, valid):
    while True:
        c = input(f"{B}{prompt}{X}").strip()
        if c in valid:
            return c
        print(f"{R}Invalid choice.{X}")


# ---------- Running slow commands with one clean status line ----------
def run_task(cmd, label, env=None):
    """Run a long command (apt, pip). One status line while it works; the end of the log only
    if it fails. Returns the exit code."""
    tty = _COLOR
    if not tty:
        print(f"{label}...")
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, text=True, errors="replace", env=env)
    except OSError as e:
        fail(f"{label}: {e}")
        return 1
    tail = deque(maxlen=12)

    def pump():
        for line in proc.stdout:
            tail.append(line.rstrip())

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    started, i = time.time(), 0
    try:
        while proc.poll() is None:
            if tty:
                sys.stdout.write(f"\r\033[K{C}[{SPIN[i % 4]}]{X} {label} {int(time.time() - started)}s")
                sys.stdout.flush()
            i += 1
            time.sleep(0.2)
    except KeyboardInterrupt:
        proc.terminate()
        if tty:
            print()
        raise
    reader.join(2)
    if tty:
        sys.stdout.write("\r\033[K")
    if proc.returncode == 0:
        ok(f"{label} ({int(time.time() - started)}s)")
    else:
        fail(f"{label} failed")
        for line in tail:
            note("    " + line)
    return proc.returncode


# ---------- Administrator rights: asked only when a task needs them ----------
def sudo_prefix():
    return [] if is_root() else ["sudo"]


def sudo_ready():
    """Make sure sudo will not stop to ask for a password in the middle of a task."""
    if is_root():
        return True
    if not shutil.which("sudo"):
        fail("sudo is missing: run NYXEN as root or install sudo.")
        return False
    quiet = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    if subprocess.call(["sudo", "-n", "true"], **quiet) == 0:
        return True
    note("Administrator password needed for this step (asked once).")
    return subprocess.call(["sudo", "-v"]) == 0


_apt_updated = False


def apt_install(packages):
    """Install system packages. Returns True when the install command succeeded."""
    global _apt_updated
    packages = sorted(set(packages))
    if not packages:
        return True
    if not shutil.which("apt-get"):
        fail("apt-get not found: NYXEN needs Kali / Debian / Ubuntu.")
        return False
    if not sudo_ready():
        return False
    base = sudo_prefix() + ["env", "DEBIAN_FRONTEND=noninteractive", "apt-get"]
    if not _apt_updated:
        run_task(base + ["update", "-qq"], "Updating package lists")
        _apt_updated = True
    code = run_task(base + ["install", "-y", "-qq"] + packages, f"Installing {', '.join(packages)}")
    if code != 0 and len(packages) > 1:  # one bad package must not block the others
        results = [run_task(base + ["install", "-y", "-qq", p], f"Installing {p}") == 0
                   for p in packages]
        return all(results)
    return code == 0


def ensure_tools(tools):
    """tools = {command_name: apt_package}. Offer to install what is missing."""
    missing = {c: p for c, p in tools.items() if not shutil.which(c)}
    if not missing:
        return True
    pkgs = sorted(set(missing.values()))
    warn(f"Missing tools: {', '.join(missing)}  (apt: {', '.join(pkgs)})")
    if not ask_yes_no("Install them now ?"):
        return False
    apt_install(pkgs)
    if any(not shutil.which(c) for c in missing):
        fail(f"Install failed. Try by hand: sudo apt install {' '.join(pkgs)}")
        return False
    return True


# ---------- Private Python environment (~/.nyxen/venv) ----------
# Python packages from pip live here, never in the system folders. That avoids the classic
# "Cannot uninstall ... installed by debian" error and keeps the system clean.
def venv_python():
    return os.path.join(VENV_DIR, "bin", "python")


def _venv_sites():
    return glob.glob(os.path.join(VENV_DIR, "lib", "python*", "site-packages"))


def activate_venv():
    """Let this process import the packages installed in the private environment."""
    for path in _venv_sites():
        if path not in sys.path:
            sys.path.insert(1, path)
    importlib.invalidate_caches()


def venv_has(module):
    """Is this module installed in the private environment (not just somewhere on the system)?"""
    for path in _venv_sites():
        try:
            if importlib.machinery.PathFinder.find_spec(module, [path]):
                return True
        except (ImportError, ValueError):
            pass
    return False


def create_venv():
    if os.path.isfile(venv_python()):
        return True
    private_dir(APP_DIR)
    step("Creating the private Python environment (one time)...")
    quiet = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    code = subprocess.call([sys.executable, "-m", "venv", VENV_DIR], **quiet)
    if code != 0:
        shutil.rmtree(VENV_DIR, ignore_errors=True)
        if apt_install(["python3-venv"]):
            code = subprocess.call([sys.executable, "-m", "venv", VENV_DIR], **quiet)
    if code != 0:
        fail("Could not create the Python environment. Try: sudo apt install python3-venv")
        return False
    own_tree(APP_DIR)
    return True


def pip_install(packages, upgrade=True):
    """Install packages in the private environment. Returns True on success."""
    if not create_venv():
        return False
    cmd = [venv_python(), "-m", "pip", "install", "--disable-pip-version-check"]
    cmd += (["-U"] if upgrade else []) + list(packages)
    code = run_task(cmd, f"Installing {', '.join(packages)}")
    activate_venv()
    own_tree(APP_DIR)
    return code == 0


def ensure_pip(module, package):
    """Make sure a Python package is available in the private environment."""
    if venv_has(module):
        activate_venv()
        return True
    warn(f"This needs the Python package '{package}'.")
    if not ask_yes_no("Install it now (private environment, nothing system-wide) ?"):
        return False
    return pip_install([package]) and venv_has(module)


def tool_path(name):
    """A command installed on the system or in the private environment."""
    local = os.path.join(VENV_DIR, "bin", name)
    return shutil.which(name) or (local if os.path.isfile(local) else None)


activate_venv()


# ---------- Network ----------
UA = {"User-Agent": f"Mozilla/5.0 (compatible; Nyxen/{VERSION})"}


def http_get(url, timeout=8, limit=2_000_000):
    if urlparse(url).scheme not in ("http", "https"):  # never file:// or ftp://
        raise ValueError("only http(s) addresses are allowed")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(limit).decode("utf-8", errors="ignore")


def http_json(url, timeout=8):
    return json.loads(http_get(url, timeout))


def is_public_host(host):
    """False for this computer, the home network and any private address (SSRF guard)."""
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    try:
        return bool(infos) and all(ipaddress.ip_address(i[4][0].split("%")[0]).is_global
                                   for i in infos)
    except ValueError:
        return False


def safe_public_url(url):
    """http(s) only, no embedded password, and the host must be on the public internet."""
    try:
        u = urlparse(url)
    except ValueError:
        return False
    return (u.scheme in ("http", "https") and bool(u.hostname) and not u.username
            and is_public_host(u.hostname))


def looks_like_url(raw):
    raw = raw.strip()
    if re.match(r"^https?://\S+$", raw, re.I):
        return True
    return bool(re.match(r"^(www\.)?([a-z0-9-]+\.)+[a-z]{2,}(/\S*)?$", raw, re.I))


def normalize_url(raw):
    raw = raw.strip().strip("'\"")
    if not raw:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", raw):
        raw = "https://" + raw
    return raw


def open_in_browser(target):
    """Open a file or an http(s) address with the desktop's default program."""
    if "://" in target and not target.lower().startswith(("http://", "https://", "file://")):
        return False
    user = os.environ.get("SUDO_USER")
    cmd = ["sudo", "-u", user, "xdg-open", target] if is_root() and user else ["xdg-open", target]
    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL)
        return True
    except Exception:
        return False
