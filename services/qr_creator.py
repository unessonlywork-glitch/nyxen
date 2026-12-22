"""NYXEN service: qr_creator. Makes a QR code page that works offline."""
import html as _html
import importlib
import os
import time
from datetime import datetime
from urllib.parse import urlparse

from .common import (B, R, X, Y, _mkdir, _own, apt_install, ask_yes_no, fail, looks_like_url,
                     normalize_url, ok, open_in_browser, pip_install, user_home, warn)


def ensure_qrcode():
    try:
        import qrcode
        return qrcode
    except ImportError:
        pass
    warn("The 'qrcode' python library is missing.")
    if not ask_yes_no("Install it now ?"):
        return None
    apt_install(["python3-qrcode"])
    importlib.invalidate_caches()
    try:
        import qrcode
        return qrcode
    except ImportError:
        pass
    if pip_install(["qrcode"]):
        try:
            import qrcode
            return qrcode
        except ImportError:
            pass
    fail("Install failed. Try: sudo apt install python3-qrcode")
    return None


def qr_svg(text, qrcode):
    """Pure SVG (no Pillow needed): sharp at any size and works 100% offline."""
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=0, box_size=1)
    qr.add_data(text)
    qr.make(fit=True)
    m = qr.get_matrix()
    n, quiet = len(m), 4
    path = "".join(f"M{x + quiet},{y + quiet}h1v1h-1z"
                   for y, row in enumerate(m) for x, v in enumerate(row) if v)
    size = n + 2 * quiet
    return (f'<svg id="qr" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
            f'shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#ffffff"/>'
            f'<path d="{path}" fill="#000000"/></svg>')


QR_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
      content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:">
<title>NYXEN QR</title>
<style>
  :root{color-scheme:light dark;--bg:#f4f4f5;--card:#ffffff;--text:#18181b;--muted:#71717a;
        --line:#e4e4e7;--btn:#18181b;--btn-text:#ffffff}
  @media (prefers-color-scheme:dark){
    :root{--bg:#111113;--card:#1c1c1f;--text:#f4f4f5;--muted:#a1a1aa;--line:#2e2e33;
          --btn:#f4f4f5;--btn-text:#18181b}}
  *{box-sizing:border-box}
  body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;
       background:var(--bg);color:var(--text);font-family:system-ui,sans-serif;padding:20px}
  .card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:28px;
        width:100%;max-width:420px;text-align:center}
  h1{margin:0 0 4px;font-size:20px}
  .sub{color:var(--muted);font-size:14px;margin-bottom:20px}
  .qr{background:#fff;border-radius:12px;padding:12px;display:inline-block;border:1px solid var(--line)}
  .qr svg{width:260px;height:260px;display:block;max-width:70vw;max-height:70vw}
  .url{margin:18px 0;padding:10px 12px;border:1px solid var(--line);border-radius:10px;
       font-size:13px;word-break:break-all;direction:ltr;text-align:left}
  .row{display:flex;gap:8px;flex-wrap:wrap;justify-content:center}
  button,a.btn{background:var(--btn);color:var(--btn-text);border:0;border-radius:10px;
       padding:9px 14px;font-weight:600;font-size:14px;cursor:pointer;text-decoration:none}
  .foot{margin-top:16px;color:var(--muted);font-size:12px}
</style></head>
<body>
<div class="card">
  <h1>Your QR code</h1>
  <div class="sub">Scan it with your phone camera</div>
  <div class="qr">__SVG__</div>
  <div class="url" id="url" data-url="__URL_ATTR__">__URL_TEXT__</div>
  <div class="row">
    <button onclick="dlPNG()">PNG</button>
    <button onclick="dlSVG()">SVG</button>
    <button onclick="copyLink()" id="cp">Copy</button>
    __OPEN__
  </div>
  <div class="foot">NYXEN | __DATE__</div>
</div>
<script>
const url = document.getElementById('url').dataset.url;
function save(href, name){const a=document.createElement('a');a.href=href;a.download=name;
  document.body.appendChild(a);a.click();a.remove();}
function svgText(){return new XMLSerializer().serializeToString(document.getElementById('qr'));}
function dlSVG(){const b=new Blob([svgText()],{type:'image/svg+xml'});
  save(URL.createObjectURL(b),'qr.svg');}
function dlPNG(){const img=new Image();
  img.onload=()=>{const c=document.createElement('canvas');c.width=c.height=1024;
    const x=c.getContext('2d');x.imageSmoothingEnabled=false;x.drawImage(img,0,0,1024,1024);
    save(c.toDataURL('image/png'),'qr.png');};
  img.src='data:image/svg+xml;charset=utf-8,'+encodeURIComponent(svgText());}
function copyLink(){const done=()=>{const b=document.getElementById('cp');
    b.textContent='Copied';setTimeout(()=>b.textContent='Copy',1500);};
  if(navigator.clipboard&&window.isSecureContext){navigator.clipboard.writeText(url).then(done);}
  else{const t=document.createElement('textarea');t.value=url;document.body.appendChild(t);
    t.select();document.execCommand('copy');t.remove();done();}}
</script>
</body></html>
"""


def prepare(raw):
    """A web address gets https:// when missing; any other text stays exactly as typed."""
    raw = raw.strip()
    if looks_like_url(raw):
        return normalize_url(raw)
    return raw


def open_button(content):
    """An 'Open link' button only for http(s): a javascript: link must never be clickable."""
    if urlparse(content).scheme in ("http", "https"):
        return (f'<a class="btn" href="{_html.escape(content, quote=True)}" target="_blank" '
                f'rel="noopener noreferrer">Open</a>')
    return ""


def build_qr_page(content, outdir):
    qrcode = ensure_qrcode()
    if not qrcode:
        return None
    page = (QR_HTML.replace("__SVG__", qr_svg(content, qrcode))
            .replace("__URL_ATTR__", _html.escape(content, quote=True))
            .replace("__URL_TEXT__", _html.escape(content))
            .replace("__OPEN__", open_button(content))
            .replace("__DATE__", datetime.now().strftime("%Y-%m-%d %H:%M")))
    _mkdir(outdir)
    path = os.path.join(outdir, time.strftime("qr_%Y%m%d_%H%M%S.html"))
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)
    _own(path)
    return path


def qr_creator():
    print(f"{B}QR Creator{X}\n")
    outdir = os.path.join(user_home(), "Nyxen-QR")
    while True:
        raw = input(f"{B}Paste a link or any text, Enter to finish: {X}").strip()
        if not raw:
            return "back"
        content = prepare(raw)
        if len(content) > 1800:
            print(f"{R}Too long for a reliable QR (max ~1800 characters).{X}")
            continue
        path = build_qr_page(content, outdir)
        if not path:
            return
        ok(f"QR page saved: {path}")
        if not open_in_browser(path):
            print(f"{Y}Could not auto-open. Open this file by hand: {path}{X}")
        print()
