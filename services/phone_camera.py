#!/usr/bin/env python3
"""
NYXEN service: show YOUR phone camera on the computer (Linux / Windows).
No app on the phone: its browser films, this computer displays.
USB  = Android (adb) or iPhone (Personal Hotspot over the cable).   WiFi = Android and iPhone.
"""
import importlib
import io
import os
import secrets
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .common import APP_DIR, apt_install, pip_install, user_home

WIN = os.name == "nt"
HOME = APP_DIR
USB_PORT, WIFI_PORT = 8765, 8766
MAX_FRAME = 4 * 1024 * 1024

PHONE_PAGE = """<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>NYXEN Camera</title>
<style>body{margin:0;background:#000;color:#fff;font-family:sans-serif;text-align:center}
video{width:100%;max-height:75vh}button{font-size:20px;padding:14px 22px;margin:6px;border-radius:10px}</style>
<video id="v" autoplay playsinline muted></video><p id="s">Tap Start, then Allow.</p>
<button id="go">Start camera</button><button id="flip">Switch camera</button>
<script>
var v=document.getElementById('v'),s=document.getElementById('s'),c=document.createElement('canvas');
var facing='environment',stream=null,running=false,lock=null;
function say(t){s.textContent=t}
async function wake(){try{lock=await navigator.wakeLock.request('screen')}catch(e){}}
async function open(){
  try{
    if(stream)stream.getTracks().forEach(function(t){t.stop()});
    stream=await navigator.mediaDevices.getUserMedia({audio:false,
      video:{facingMode:facing,width:{ideal:1280},height:{ideal:720}}});
    v.srcObject=stream;await v.play();wake();
    if(!running){running=true;send()}
  }catch(e){say('Camera blocked ('+e.name+'). Allow the camera for this page, then tap Start.')}
}
function send(){
  if(!v.videoWidth){setTimeout(send,200);return}
  c.width=v.videoWidth;c.height=v.videoHeight;c.getContext('2d').drawImage(v,0,0);
  c.toBlob(async function(b){
    try{var r=await fetch('frame'+location.search,{method:'POST',body:b});
      if(!r.ok)throw 0;say('Live on your computer. Keep this page open.');setTimeout(send,30)}
    catch(e){say('Waiting for the computer...');setTimeout(send,1000)}
  },'image/jpeg',0.7);
}
document.getElementById('go').onclick=open;
document.getElementById('flip').onclick=function(){facing=facing=='user'?'environment':'user';open()};
document.addEventListener('visibilitychange',function(){if(!document.hidden&&running)open()});
</script>"""

class Feed:
    """Holds only the newest frame."""
    def __init__(self):
        self.frame, self.n = b"", 0

    def put(self, data):
        self.frame, self.n = data, self.n + 1


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not WIN

    def handle_error(self, request, client_address):
        pass  # a phone closing its page is normal, not an error to print


def make_handler(feed, token):
    """Serves the phone only. The computer shows the frames in its own window."""
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 60

        def log_message(self, *args):
            pass

        def reply(self, code, body=b"", kind="text/html; charset=utf-8"):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def allowed(self):
            key = parse_qs(urlparse(self.path).query).get("k", [""])[0]
            return secrets.compare_digest(key.encode(), token.encode())

        def do_GET(self):
            if urlparse(self.path).path == "/" and self.allowed():
                return self.reply(200, PHONE_PAGE.encode())
            self.reply(404)

        def do_POST(self):
            size = self.headers.get("Content-Length", "")
            if not (self.allowed() and size.isdigit() and 0 < int(size) <= MAX_FRAME):
                self.close_connection = True
                return self.reply(403)
            feed.put(self.rfile.read(int(size)))
            self.reply(200)
    return Handler


def serve(host, port, handler, tls=None):
    server = Server((host, port), handler)
    if tls:
        server.socket = tls.wrap_socket(server.socket, server_side=True,
                                        do_handshake_on_connect=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))  # sends nothing, only picks the interface
        return s.getsockname()[0]
    except OSError:
        return ""
    finally:
        s.close()


def tls_context():
    """Phones only open the camera on HTTPS: make a local certificate once."""
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    cert, key = os.path.join(HOME, "cam_cert.pem"), os.path.join(HOME, "cam_key.pem")
    if not (os.path.isfile(cert) and os.path.isfile(key)):
        tool = shutil.which("openssl") or r"C:\Program Files\Git\usr\bin\openssl.exe"
        old_mask = os.umask(0o077)  # the private key is never readable by others, not even briefly
        try:
            if os.path.isfile(tool):
                subprocess.run([tool, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "825",
                                "-subj", "/CN=NYXEN", "-keyout", key, "-out", cert],
                               check=True, capture_output=True)
            else:
                make_cert_python(cert, key)
        finally:
            os.umask(old_mask)
        os.chmod(key, 0o600)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    return ctx


def make_cert_python(cert, key):
    """Windows without openssl."""
    try:
        import cryptography  # noqa: F401
    except ImportError:
        print("[*] One-time setup (certificate library)...")
        pip_install(["cryptography"])
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "NYXEN")])
    now = datetime.now(timezone.utc)
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
         .not_valid_after(now + timedelta(days=825)).sign(k, hashes.SHA256()))
    with open(cert, "wb") as f:
        f.write(c.public_bytes(serialization.Encoding.PEM))
    with open(key, "wb") as f:
        f.write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()))


def find_adb():
    """Use the installed adb, otherwise get the official one automatically."""
    local = os.path.join(HOME, "platform-tools", "adb.exe")
    adb = shutil.which("adb") or (local if os.path.isfile(local) else None)
    if adb:
        return adb
    print("[*] One-time setup: installing adb (for Android)...")
    if WIN:
        url = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
        with urllib.request.urlopen(url, timeout=120) as r:
            zipfile.ZipFile(io.BytesIO(r.read())).extractall(HOME)
        return local
    apt_install(["adb"])
    return shutil.which("adb")


def adb_run(adb, *args):
    return subprocess.run([adb, *args], capture_output=True, text=True, timeout=30,
                          stdin=subprocess.DEVNULL)


def iphone_usb_ip():
    """An iPhone sharing its hotspot over the cable gives the computer a 172.20.10.x address."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("172.20.10.1", 9))  # sends nothing, only picks the interface
        ip = s.getsockname()[0]
        return ip if ip.startswith("172.20.10.") and ip != "172.20.10.1" else ""
    except OSError:
        return ""
    finally:
        s.close()


def prepare_iphone_usb():
    """Linux needs usbmuxd to talk to an iPhone."""
    if WIN or shutil.which("usbmuxd"):
        return
    print("[*] One-time setup: iPhone USB support...")
    apt_install(["usbmuxd", "libimobiledevice-utils"])


def wait_usb_phone(adb):
    """Wait until an Android or an iPhone is ready on the cable. Ctrl+C cancels."""
    print("\n[*] Plug the phone with a data cable.\n"
          "    iPhone : tap Trust, then Settings > Personal Hotspot > ON\n"
          "    Android: turn on USB debugging (About phone > tap Build number 7 times >\n"
          "             Developer options), then tap ALLOW\n"
          "    Waiting... (Ctrl+C = back)")
    while True:
        ip = iphone_usb_ip()
        if ip:
            return "iphone", ip
        if adb:
            for line in adb_run(adb, "devices").stdout.splitlines()[1:]:
                r = line.split()
                if len(r) > 1 and r[1] == "device" and ":" not in r[0] \
                        and not r[0].startswith("emulator-"):
                    return "android", r[0]
        time.sleep(1.5)


def show_qr(url):
    try:
        import qrcode
        qr = qrcode.QRCode(border=2)
        qr.add_data(url)
        qr.print_ascii(invert=True)
    except Exception:
        pass  # the printed link is enough


def load_window_libs():
    """tkinter draws the window, Pillow reads the pictures. Installed once if missing."""
    for attempt in (1, 2):
        try:
            import tkinter
            from PIL import Image, ImageTk
            return tkinter, Image, ImageTk
        except ImportError:
            if attempt == 2:
                raise
        print("[*] One-time setup: installing the window libraries...")
        if WIN:
            subprocess.call([sys.executable, "-m", "pip", "install", "-q", "pillow"])
        else:
            apt_install(["python3-tk", "python3-pil.imagetk"])
        importlib.invalidate_caches()


def show_window(feed, libs):
    """Own window on the computer. Close it (or Ctrl+C) to stop."""
    tk, Image, ImageTk = libs
    root = tk.Tk()
    root.title("NYXEN - Phone Camera")
    root.geometry("960x600")
    root.configure(bg="black")
    label = tk.Label(root, bg="black", fg="white", font=("Arial", 14),
                     text="Waiting for the phone...\nF = full screen | R = rotate | M = mirror | "
                          "S = photo | Esc = close")
    label.pack(fill="both", expand=True)
    view = {"seen": 0, "angle": 0, "mirror": False, "full": False, "img": None, "stop": False,
            "drawn": None}

    def key(event):
        k = event.keysym.lower()
        if k == "f":
            view["full"] = not view["full"]
            root.attributes("-fullscreen", view["full"])
        elif k == "r":
            view["angle"] = (view["angle"] + 90) % 360
        elif k == "m":
            view["mirror"] = not view["mirror"]
        elif k == "s" and view["img"]:
            path = os.path.join(user_home(), time.strftime("camera_%Y%m%d_%H%M%S.jpg"))
            view["img"].save(path)
            print(f"[+] Photo saved: {path}")
        elif k == "escape":
            view["stop"] = True

    def tick():
        if view["stop"]:
            return root.destroy()
        state = (feed.n, view["angle"], view["mirror"], root.winfo_width(), root.winfo_height())
        if feed.n and state != view["drawn"]:
            view["drawn"] = state
            try:
                img = Image.open(io.BytesIO(feed.frame)).convert("RGB")
                if view["mirror"]:
                    img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                if view["angle"]:
                    img = img.rotate(-view["angle"], expand=True)
                view["img"] = img
                scale = min(state[3] / img.width, state[4] / img.height)
                size = (max(1, int(img.width * scale)), max(1, int(img.height * scale)))
                photo = ImageTk.PhotoImage(img.resize(size))
                label.configure(image=photo, text="")
                label.photo = photo  # keep a reference or tkinter erases it
            except Exception:
                pass  # a damaged or oversized frame: just wait for the next one
        root.after(15, tick)

    root.bind("<Key>", key)
    old = signal.signal(signal.SIGINT, lambda *_: view.update(stop=True))
    try:
        tick()
        root.mainloop()
    finally:
        signal.signal(signal.SIGINT, old)


def start(mode):
    feed, servers, adb, serial = Feed(), [], None, None
    token = secrets.token_urlsafe(16)
    try:
        libs = load_window_libs()
        kind, ip = "wifi", ""
        if mode == "usb":
            prepare_iphone_usb()
            try:
                adb = find_adb()
            except OSError:
                adb = None  # no internet: an iPhone still works
            kind, found = wait_usb_phone(adb)
            if kind == "android":
                serial = found
            else:
                ip = found
        if kind == "android":
            servers.append(serve("127.0.0.1", USB_PORT, make_handler(feed, token)))
            done = adb_run(adb, "-s", serial, "reverse", f"tcp:{USB_PORT}", f"tcp:{USB_PORT}")
            if done.returncode != 0:
                print(f"[-] USB link failed: {done.stderr.strip()}")
                return
            url = f"http://localhost:{USB_PORT}/?k={token}"
            adb_run(adb, "-s", serial, "shell", "am", "start", "-a",
                    "android.intent.action.VIEW", "-d", f"'{url}'")
            print("\n[+] On the phone: tap 'Start camera', then 'Allow'.")
        else:
            ip = ip or lan_ip()
            if not ip:
                print("[-] No network. Connect the computer to WiFi first.")
                return
            # iPhone by cable: listen on the cable address only
            servers.append(serve(ip, WIFI_PORT, make_handler(feed, token), tls_context()))
            url = f"https://{ip}:{WIFI_PORT}/?k={token}"
            print("\n[+] iPhone found on the cable. Scan the QR or type the link:\n" if kind == "iphone"
                  else "\n[+] Phone on the SAME WiFi. Scan the QR or type the link:\n")
            show_qr(url)
            print(f"    {url}\n\n    Warning page? It is your own computer: Advanced > Proceed."
                  f"\n    Nothing loads? Allow port {WIFI_PORT} in the firewall.")
        print("\n[*] The camera window is open. Close it to stop.")
        show_window(feed, libs)
    except KeyboardInterrupt:
        print("\nStopped.")
    except Exception as e:
        print(f"[-] {e}")
    finally:
        for s in servers:
            s.shutdown()
            s.server_close()
        if adb and serial:
            try:
                adb_run(adb, "-s", serial, "reverse", "--remove", f"tcp:{USB_PORT}")
            except Exception:
                pass


def phone_camera():
    print("=== Phone Camera ===\n\n  [1] USB cable (Android / iPhone)\n  [2] WiFi (Android / iPhone)"
          "\n  [0] Back\n")
    choice = input("camera > ").strip()
    if choice not in ("1", "2"):
        return "back"
    start("usb" if choice == "1" else "wifi")


if __name__ == "__main__":
    phone_camera()
