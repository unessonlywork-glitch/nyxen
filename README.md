# NYXEN v3.0

Simple toolkit for your own computer, phone and accounts. Linux (Kali / Debian / Ubuntu).

    python3 nyxen.py            # run (no sudo needed)
    python3 nyxen.py --check    # re-run the setup check

## What changed in v3.0
- Simple theme: plain text, little color (none with NO_COLOR or when piped). No logo animation.
- Runs as a normal user. `sudo` is asked only for tasks that need it (apt, dd, nmap ARP, dmidecode).
- Python packages (yt-dlp, spotdl, ddgs, playwright, neonize, instagrapi) live in `~/.nyxen/venv`.
  This fixes "Cannot uninstall uvicorn ... installed by debian" and keeps yt-dlp always up to date.
- Digital Store: ~60-130 web searches (shops + open web, EN/FR/AR, retries), 7 shop search pages,
  real price read from every page in a sandboxed browser (JSON-LD, meta, microdata, price blocks,
  text), currency conversion, per-month price, out-of-stock and "very low price" flags, CSV export.
- Security: browser refuses local/private addresses, no downloads, never root; only http(s);
  session/report files are 0600; QR page has a CSP and no clickable javascript: links;
  camera server listens on the LAN IP only with a 128-bit token; zip/tar extraction is checked;
  ISO burner can verify the USB (SHA-256); WiFi checker no longer sends MACs to an online service.
- Fixed: f-string syntax that breaks on Python < 3.12, QR "text" mode turned into https://,
  missing `iphone_usb` module crash, ADB port 5555 left open, Instagram session errors.

## Notes
- `services/iphone_usb.py` was not in the upload: the iPhone USB mirror shows a clear message without it.
- Shop search URLs in `digital_store.SHOP_SEARCH` are best effort; a shop that changes is skipped.
