"""NYXEN service: social_downloader."""
import html as _html
import json
import os
from urllib.parse import parse_qs
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from urllib.parse import urlparse

from .common import (
    B,
    C,
    D,
    G,
    R,
    SPIN,
    X,
    Y,
    _mkdir,
    ask_choice,
    ask_yes_no,
    ensure_pip,
    ensure_tools,
    normalize_url,
    own_tree,
    pip_install,
    run,
    venv_python,
)
from .common import user_home


# ---------- YouTube Downloader ----------
YT_TARGETS = [144, 240, 360, 480, 720, 1080, 1440, 2160]


YT_LABEL = {1440: "1440p (2K)", 2160: "2160p (4K)", 1080: "1080p (Full HD)", 720: "720p (HD)"}


YTDLP = "yt-dlp"  # placeholder at the start of every command list; yt_exec() swaps it


def js_flags():
    """YouTube needs a JavaScript runtime. deno works by default; node 22+ must be enabled."""
    if shutil.which("deno"):
        return []
    node = shutil.which("node")
    match = re.match(r"v(\d+)", run([node, "--version"])) if node else None
    return ["--js-runtimes", "node"] if match and int(match[1]) >= 22 else []


def ytdlp_prefix():
    return [venv_python(), "-m", "yt_dlp"] + js_flags()


def yt_info(url):
    try:
        r = subprocess.run(ytdlp_prefix() + ["-J", "--no-playlist", "--no-warnings", url],
                           capture_output=True, text=True, timeout=120,
                           stdin=subprocess.DEVNULL)
    except Exception as e:
        return None, str(e)
    if r.returncode != 0:
        lines = r.stderr.strip().splitlines()
        return None, lines[-1] if lines else "unknown error"
    try:
        return json.loads(r.stdout), ""
    except Exception:
        return None, "could not read video info"


def yt_max_height(info):
    hs = [f.get("height") or 0 for f in info.get("formats", [])
          if f.get("vcodec") not in (None, "none")]
    return max(hs) if hs else 0


def yt_update():
    pip_install(["yt-dlp[default]"])


YT_FLAGS = [
    "--quiet", "--no-warnings", "--progress", "--newline",
    "--progress-template",
    "download:MTPROG|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|"
    "%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s|%(info.vcodec)s|"
    "%(info.playlist_index)s|%(info.n_entries)s",
    "--progress-template",
    "postprocess:MTPP|%(progress.postprocessor)s|%(progress.status)s",
]


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _mib(b):
    return f"{b / 1048576:.1f}"


def _clock(sec):
    m, s = divmod(int(sec), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _bar(pct, width):
    filled = int(width * min(pct, 100.0) / 100)
    return "#" * filled + "." * (width - filled)


def draw_bar(label, done, total, speed, eta):
    """One single line, rewritten in place (like a real download manager)."""
    cols = shutil.get_terminal_size((80, 20)).columns
    width = max(8, min(30, cols - 57 - len(label)))
    if total:
        pct = min(done / total * 100, 100.0)
        line = f"{label} [{_bar(pct, width)}] {pct:5.1f}%  {_mib(done)}/{_mib(total)} MiB"
    else:
        line = f"{label} {_mib(done)} MiB"
    if speed:
        line += f"  {_mib(speed)} MiB/s"
    if eta is not None:
        line += f"  ETA {_clock(eta)}"
    sys.stdout.write("\r\033[K" + f"{C}{line}{X}")
    sys.stdout.flush()


def draw_count_bar(label, done, total, started, unit="songs"):
    """Single-line progress by item count (used for Spotify)."""
    cols = shutil.get_terminal_size((80, 20)).columns
    width = max(8, min(30, cols - 62 - len(label)))
    pct = done / total * 100 if total else 0
    elapsed = time.time() - started
    eta = f"  ETA {_clock(elapsed / done * (total - done))}" if 0 < done < total else ""
    line = (f"{label} [{_bar(pct, width)}] {pct:5.1f}%  {done}/{total} {unit}  "
            f"{_clock(elapsed)} elapsed{eta}")
    sys.stdout.write("\r\033[K" + f"{C}{line}{X}")
    sys.stdout.flush()


def yt_exec(cmd):
    """Run yt-dlp silently and show ONE progress bar line. Return the exit code."""
    proc = subprocess.Popen(ytdlp_prefix() + YT_FLAGS + cmd[1:], stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            text=True, errors="replace", bufsize=1)
    errors, label, active, in_list = [], None, False, False
    try:
        for raw in proc.stdout:
            line = raw.strip()
            if line.startswith("MTPROG|"):
                p = line.split("|")
                if len(p) < 9:
                    continue
                kind = "Audio" if p[6] == "none" else "Video"
                idx, n = _num(p[7]), _num(p[8])
                multi = idx is not None and n is not None and n > 1
                in_list = in_list or multi
                new = f"[{int(idx)}/{int(n)}] {kind}" if multi else kind
                if active and new != label and not multi:
                    sys.stdout.write("\n")
                label, active = new, True
                draw_bar(label, _num(p[1]) or 0, _num(p[2]) or _num(p[3]), _num(p[4]), _num(p[5]))
            elif line.startswith("MTPP|"):
                p = line.split("|")
                msg = {"Merger": "Merging video + audio...",
                       "ExtractAudio": "Converting to MP3..."}.get(p[1] if len(p) > 1 else "")
                if msg and not in_list and len(p) > 2 and p[2] == "started":
                    if active:
                        sys.stdout.write("\n")
                        active = False
                    print(f"{C}[*] {msg}{X}")
            elif line:
                errors.append(line)
        proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        raise
    if active:
        sys.stdout.write("\n")
    if proc.returncode != 0:
        for e in errors[-3:]:
            print(f"{R}{e}{X}")
    return proc.returncode


def newest_file(folder, since):
    best, best_t = None, since
    for fn in os.listdir(folder):
        p = os.path.join(folder, fn)
        try:
            t = os.path.getmtime(p)
        except OSError:
            continue
        if os.path.isfile(p) and t >= best_t and not fn.endswith((".part", ".ytdl")):
            best, best_t = p, t
    return best


SOCIAL_SITES = [
    ("YouTube", ("youtube.com", "youtu.be", "youtube-nocookie.com")),
    ("TikTok", ("tiktok.com",)),
    ("Instagram", ("instagram.com", "instagr.am")),
    ("Snapchat", ("snapchat.com",)),
    ("Spotify", ("spotify.com", "spotify.link")),
]


BROWSERS = {"1": "firefox", "2": "chrome", "3": "chromium", "4": "brave", "5": "edge"}


def detect_platform(url):
    host = (urlparse(url).hostname or "").lower()
    for name, doms in SOCIAL_SITES:
        if any(host == d or host.endswith("." + d) for d in doms):
            return name
    return None


def safe_name(name, fallback="Playlist"):
    """Make a string safe to use as a folder / file name."""
    name = re.sub(r'[\\/:*?"<>|{}\x00-\x1f]', "_", name or "").strip(" .")
    return name[:80].strip(" .") or fallback


def fmt_length(sec):
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    return f"{h}h {rem // 60:02d}m" if h else f"{rem // 60} min"


def count_files(folder, ext, since=None):
    n = 0
    try:
        for fn in os.listdir(folder):
            p = os.path.join(folder, fn)
            if fn.lower().endswith("." + ext) and os.path.isfile(p):
                if since is None or os.path.getmtime(p) >= since:
                    n += 1
    except OSError:
        pass
    return n


def chown_tree(folder):
    own_tree(folder)


# ---------- Generic downloader (TikTok / Instagram / Snapchat) ----------
def dl_run(cmd, platform):
    """Download with the progress bar; on failure: update yt-dlp, then browser login cookies."""
    code = yt_exec(cmd)
    if code == 0:
        return 0
    print(f"{Y}Download failed. Usually an outdated yt-dlp (these sites change often).{X}")
    if ask_yes_no("Update yt-dlp and retry ?"):
        yt_update()
        code = yt_exec(cmd)
        if code == 0:
            return 0
    if platform != "YouTube":
        print(f"\n{Y}{platform} may need your login (private post, rate limit, region).{X}")
        print(f"{D}This reads the cookies of a browser on THIS computer, only to download "
              f"this link. Nothing is saved or sent anywhere else.{X}")
        print(f"{B}Use the login of which browser (you must be logged in there)?{X}")
        for k, b in BROWSERS.items():
            print(f"  {G}[{k}]{X} {b}")
        print(f"  {R}[0]{X} Skip\n")
        c = ask_choice("browser > ", {"0"} | set(BROWSERS))
        if c != "0":
            code = yt_exec(cmd[:1] + ["--cookies-from-browser", BROWSERS[c]] + cmd[1:])
    return code


def simple_flow(url, platform, outdir):
    """TikTok / Instagram / Snapchat: best quality, no watermark stream when the site offers it."""
    _mkdir(outdir)
    tmpl = os.path.join(outdir, "%(title).100B [%(id)s].%(ext)s")
    start = time.time() - 1
    fmt = "bv*[format_id!*=download]+ba/b[format_id!*=download]/bv*+ba/b"
    cmd = ["yt-dlp", "--no-mtime", "-f", fmt, "--merge-output-format", "mp4", "-o", tmpl, url]
    print(f"\n{C}[*] Downloading from {platform} (best quality, no watermark)...{X}\n")
    code = dl_run(cmd, platform)
    if code != 0:
        print(f"\n{R}[-] Download failed.{X}")
        return
    result = newest_file(outdir, start)
    chown_tree(outdir)
    print(f"\n{G}{B}[+] Done!{X} Saved in: {result or outdir}")


# ---------- YouTube (single video + playlists) ----------
YT_PL_TARGETS = [360, 480, 720, 1080, 1440, 2160]


def yt_playlist_kind(url):
    """Return (kind, list_id): kind = None | 'playlist' | 'both' (video inside a playlist)."""
    u = urlparse(url)
    q = parse_qs(u.query)
    lst = (q.get("list") or [""])[0]
    if not lst or lst.startswith("RD"):  # RD... = auto-generated Mix (endless): treat as a video
        return None, ""
    if u.path.rstrip("/") == "/playlist":
        return "playlist", lst
    return "both", lst


def yt_playlist_info(url):
    try:
        r = subprocess.run(ytdlp_prefix() + ["-J", "--flat-playlist", "--no-warnings", url],
                           capture_output=True, text=True, timeout=300,
                           stdin=subprocess.DEVNULL)
    except Exception as e:
        return None, str(e)
    if r.returncode != 0:
        lines = r.stderr.strip().splitlines()
        return None, lines[-1] if lines else "unknown error"
    try:
        return json.loads(r.stdout), ""
    except Exception:
        return None, "could not read the playlist info"


def archive_count(path):
    try:
        with open(path, errors="ignore") as f:
            return sum(1 for l in f if l.strip())
    except OSError:
        return 0


def yt_playlist_flow(url, outdir):
    print(f"{C}[*] Reading playlist info (this can take a moment)...{X}")
    info, err = yt_playlist_info(url)
    if not info:
        print(f"{Y}[!] {err}{X}")
        if ask_yes_no("Update yt-dlp and try again ?"):
            yt_update()
            info, err = yt_playlist_info(url)
        if not info:
            print(f"{R}Could not read this playlist: {err}{X}")
            return
    raw = [e for e in (info.get("entries") or []) if e]
    entries = [e for e in raw if not str(e.get("title") or "").startswith(("[Private", "[Deleted"))]
    total, skipped = len(entries), len(raw) - len(entries)
    if total == 0:
        print(f"{R}This playlist has no downloadable videos (empty, private or unavailable).{X}")
        return
    title = info.get("title") or "YouTube Playlist"
    durs = [e.get("duration") for e in entries]
    length = fmt_length(sum(durs)) if all(isinstance(d, (int, float)) for d in durs) else None

    print(f"\n{G}{B}Playlist:{X} {title}")
    print(f"{C}Videos  :{X} {total}" + (f"  ({skipped} private/deleted will be skipped)" if skipped else ""))
    if length:
        print(f"{C}Length  :{X} {length}")
    print()
    if not ask_yes_no(f"This is a playlist with {total} videos. Are you sure you want to "
                      f"download the FULL playlist ?"):
        print(f"{Y}Okay, nothing downloaded.{X}")
        return

    print(f"\n{B}Choose the quality (each video gets the best available up to this limit):{X}")
    for i, h in enumerate(YT_PL_TARGETS, 1):
        print(f"  {G}[{i}]{X} Up to {YT_LABEL.get(h, str(h) + 'p')}")
    audio_key = str(len(YT_PL_TARGETS) + 1)
    print(f"  {G}[{audio_key}]{X} Audio only (MP3)")
    print(f"  {R}[0]{X} Cancel\n")
    c = ask_choice("quality > ", {"0", audio_key} | {str(i) for i in range(1, len(YT_PL_TARGETS) + 1)})
    if c == "0":
        return

    folder = os.path.join(outdir, "Playlists", safe_name(title))
    _mkdir(os.path.join(outdir, "Playlists"))
    _mkdir(folder)
    tmpl = os.path.join(folder, "%(playlist_index)03d - %(title).100B [%(id)s].%(ext)s")
    if c == audio_key:
        mode = "mp3"
        extra = ["-x", "--audio-format", "mp3", "--audio-quality", "0"]
    else:
        h = YT_PL_TARGETS[int(c) - 1]
        mode = f"{h}p"
        extra = ["-f", f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b",
                 "-S", "res,vcodec:h264,acodec:m4a",
                 "--merge-output-format", "mkv" if h > 1080 else "mp4"]
    archive = os.path.join(folder, f".nyxen_archive_{mode}.txt")  # lets us resume / retry
    cmd = (["yt-dlp", "--yes-playlist", "--ignore-errors", "--no-mtime",
            "--download-archive", archive, "-o", tmpl] + extra + [url])

    print(f"\n{C}[*] Downloading {total} videos into:{X} {folder}\n")
    yt_exec(cmd)
    done = archive_count(archive)
    while done < total:
        print(f"\n{Y}Downloaded {done}/{total} videos. {total - done} missing "
              f"(blocked, private or failed).{X}")
        if not ask_yes_no("Retry the missing ones now (yt-dlp is updated first) ?"):
            break
        yt_update()
        print()
        yt_exec(cmd)
        new = archive_count(archive)
        if new <= done:
            print(f"{Y}No more videos could be downloaded.{X}")
            done = new
            break
        done = new
    chown_tree(folder)
    flag = f"{G}{B}[+] Playlist complete!{X}" if done >= total else f"{Y}{B}[~] Playlist finished with gaps.{X}"
    print(f"\n{flag} {done}/{total} videos saved in: {folder}")


def youtube_flow(url, outdir):
    kind, lst = yt_playlist_kind(url)
    if kind:
        playlist_url = f"https://www.youtube.com/playlist?list={lst}"
        if kind == "playlist":
            return yt_playlist_flow(playlist_url, outdir)
        print(f"{Y}This link is a video that belongs to a playlist.{X}")
        print(f"  {G}[1]{X} Download only this video")
        print(f"  {G}[2]{X} Download the full playlist")
        print(f"  {R}[0]{X} Cancel\n")
        c = ask_choice("choice > ", {"0", "1", "2"})
        if c == "0":
            return
        if c == "2":
            return yt_playlist_flow(playlist_url, outdir)
        print()

    print(f"{C}[*] Reading video info...{X}")
    info, err = yt_info(url)
    if not info:
        print(f"{Y}[!] {err}{X}")
        if ask_yes_no("Update yt-dlp and try again ?"):
            yt_update()
            info, err = yt_info(url)
        if not info:
            print(f"{R}Could not read this video: {err}{X}")
            return
    title = info.get("title", "video")
    maxh = yt_max_height(info)
    mins = int(info.get("duration") or 0) // 60
    print(f"\n{G}{B}{title}{X}  {C}({mins} min, best native quality: {maxh}p){X}\n")

    heights = [h for h in YT_TARGETS if h <= maxh] or YT_TARGETS
    print(f"{B}Choose the resolution:{X}")
    for i, h in enumerate(heights, 1):
        print(f"  {G}[{i}]{X} {YT_LABEL.get(h, str(h) + 'p')}")
    audio_key = str(len(heights) + 1)
    print(f"  {G}[{audio_key}]{X} Audio only (MP3)")
    print(f"  {R}[0]{X} Cancel\n")
    valid = {"0", audio_key} | {str(i) for i in range(1, len(heights) + 1)}
    c = ask_choice("resolution > ", valid)
    if c == "0":
        return

    _mkdir(outdir)
    tmpl = os.path.join(outdir, "%(title).120B [%(id)s].%(ext)s")
    start = time.time() - 1
    base = ["yt-dlp", "--no-playlist", "--no-mtime", "-o", tmpl]

    if c == audio_key:
        cmd = base + ["-x", "--audio-format", "mp3", "--audio-quality", "0", url]
    else:
        h = heights[int(c) - 1]
        fmt = f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b"
        container = "mkv" if h > 1080 else "mp4"
        cmd = base + ["-f", fmt, "-S", "res,vcodec:h264,acodec:m4a",
                      "--merge-output-format", container, url]
        print(f"\n{C}[*] Downloading {h}p...{X}\n")
    code = dl_run(cmd, "YouTube")

    if code != 0:
        print(f"\n{R}[-] Download failed.{X}")
        return
    result = newest_file(outdir, start)
    chown_tree(outdir)
    print(f"\n{G}{B}[+] Done!{X} Saved in: {result or outdir}")


# ---------- Spotify (songs, playlists, albums) ----------
# Spotify streams are DRM-protected, so (like every tool of this kind) the audio is matched
# song-by-song on YouTube Music and saved with the Spotify tags + cover art, using `spotdl`.
SPOTIFY_FORMATS = {
    "1": ("MP3  (320 kbps, plays everywhere)", "mp3", "320k"),
    "2": ("M4A  (AAC 256 kbps, better quality per MB)", "m4a", "256k"),
}


SPOTIFY_KIND_LABEL = {"playlist": "playlist", "album": "album", "artist": "artist"}


SPOTIFY_KIND_DIR = {"playlist": "Playlists", "album": "Albums", "artist": "Artists"}


def ensure_spotdl():
    return ensure_pip("spotdl", "spotdl")


def spotify_kind(url):
    for part in urlparse(url).path.split("/"):
        if part in ("track", "album", "playlist", "artist"):
            return part
    return None  # short links (spotify.link): resolved later


SPOTIFY_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0 Safari/537.36")


def spotify_quick_info(url):
    """Instant info (name + song count) from the public Spotify page: 1 small request, ~1 second."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": SPOTIFY_UA,
                                                   "Accept-Language": "en"})
        with urllib.request.urlopen(req, timeout=8) as r:
            final = r.geturl()
            page = r.read(500000).decode("utf-8", errors="ignore")
    except Exception:
        return None
    meta = {}
    for tag in re.findall(r"<meta\s+([^>]+?)/?>", page):
        attrs = dict(re.findall(r'([\w:-]+)="([^"]*)"', tag))
        key = attrs.get("property") or attrs.get("name")
        if key and "content" in attrs:
            meta.setdefault(key, _html.unescape(attrs["content"]))
    name = meta.get("og:title", "").strip()
    if not name:
        return None
    count = None
    if str(meta.get("music:song_count", "")).isdigit():
        count = int(meta["music:song_count"])
    else:
        m = re.search(r"(\d+)\s+(?:items?|songs?|tracks?)", meta.get("og:description", ""))
        if m:
            count = int(m.group(1))
    return {"url": final, "name": name, "count": count}


def spotify_fetch(url, timeout=240):
    """Slow fallback: ask spotdl for the song list (shows a live timer). Return (songs, error)."""
    tmpdir = tempfile.mkdtemp(prefix="mtspot_")
    path = os.path.join(tmpdir, "songs.spotdl")
    log = tempfile.TemporaryFile(mode="w+", errors="replace")
    proc = subprocess.Popen([venv_python(), "-m", "spotdl", "save", url, "--save-file", path,
                             "--log-level", "ERROR"], stdout=log, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL)
    started, i = time.time(), 0
    try:
        while proc.poll() is None:
            if time.time() - started > timeout:
                proc.kill()
                break
            sys.stdout.write(f"\r\033[K{C}[{SPIN[i % 4]}] Reading songs from Spotify... "
                             f"{int(time.time() - started)}s  (Ctrl+C to cancel){X}")
            sys.stdout.flush()
            i += 1
            time.sleep(0.2)
    except KeyboardInterrupt:
        proc.kill()
        shutil.rmtree(tmpdir, ignore_errors=True)
        raise
    sys.stdout.write("\r\033[K")
    try:
        if os.path.isfile(path):
            with open(path, encoding="utf-8", errors="ignore") as f:
                return json.load(f), ""
        log.seek(0)
        lines = log.read().strip().splitlines()
        return None, lines[-1] if lines else "timed out"
    except Exception as e:
        return None, str(e)
    finally:
        log.close()
        shutil.rmtree(tmpdir, ignore_errors=True)


def spotify_download(url, folder, total, fmt_key, since):
    """Run spotdl in the background and draw one progress line from the files that appear."""
    _, ext, bitrate = SPOTIFY_FORMATS[fmt_key]
    _mkdir(folder)
    cmd = [venv_python(), "-m", "spotdl", "download", url,
           "--output", os.path.join(folder, "{artists} - {title}.{output-ext}"),
           "--format", ext, "--overwrite", "skip", "--simple-tui", "--log-level", "ERROR",
           "--threads", str(max(4, min(total, 12)))]
    if bitrate:
        cmd += ["--bitrate", bitrate]
    log = tempfile.TemporaryFile(mode="w+", errors="replace")
    started = time.time()
    proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    try:
        while proc.poll() is None:
            draw_count_bar("Songs", min(count_files(folder, ext, since), total), total, started)
            time.sleep(0.5)
    except KeyboardInterrupt:
        proc.terminate()
        log.close()
        raise
    done = min(count_files(folder, ext, since), total)
    draw_count_bar("Songs", done, total, started)
    sys.stdout.write("\n")
    if proc.returncode != 0 or done < total:
        log.seek(0)
        for line in log.read().strip().splitlines()[-4:]:
            print(f"{R}{line}{X}")
    log.close()
    return done


def spotify_update():
    pip_install(["spotdl"])


def spotify_flow(url, outdir):
    if not ensure_spotdl():
        return
    print(f"{C}[*] Reading Spotify info...{X}")
    quick = spotify_quick_info(url)                      # instant (public page)
    kind = spotify_kind(url) or (spotify_kind(quick["url"]) if quick else None)
    name = quick["name"] if quick else ""
    total = quick["count"] if quick else None
    songs = None

    if kind != "track" and not total:                    # slow fallback (spotdl, live timer)
        songs, err = spotify_fetch(url)
        if songs is None:
            print(f"{Y}[!] {err}{X}")
            if ask_yes_no("Update spotdl and try again ?"):
                spotify_update()
                songs, err = spotify_fetch(url)
            if songs is None:
                print(f"{R}Could not read this Spotify link: {err}{X}")
                return
        if not songs:
            print(f"{R}No songs found in this link.{X}")
            return
        total = len(songs)
        name = songs[0].get("list_name") or songs[0].get("album_name") or name
    if kind is None:
        kind = "track" if total == 1 else "playlist"

    print(f"\n{Y}Note: Spotify audio is DRM-protected, so each song is matched and downloaded "
          f"from YouTube Music (with Spotify tags + cover).{X}")

    # ---- single song ----
    if kind == "track":
        if songs:
            s0 = songs[0]
            name = f"{', '.join(s0.get('artists') or [])} - {s0.get('name', '')}"
        if name:
            print(f"\n{G}{B}Song:{X} {name}")
        print(f"\n{B}Choose the format:{X}")
        for k, (fname, _, _) in SPOTIFY_FORMATS.items():
            print(f"  {G}[{k}]{X} {fname}")
        print(f"  {R}[0]{X} Cancel\n")
        fk = ask_choice("format > ", {"0"} | set(SPOTIFY_FORMATS))
        if fk == "0":
            return
        folder = os.path.join(outdir, "Songs")
        _mkdir(outdir)
        print(f"\n{C}[*] Downloading...{X}\n")
        done = spotify_download(url, folder, 1, fk, time.time() - 1)
        chown_tree(outdir)
        if done:
            print(f"\n{G}{B}[+] Done!{X} Saved in: {folder}")
        else:
            print(f"\n{R}[-] Download failed.{X}")
        return

    # ---- playlist / album / artist ----
    label = SPOTIFY_KIND_LABEL.get(kind, "playlist")
    name = name or "Spotify Collection"
    print(f"\n{G}{B}{label.capitalize()}:{X} {name}")
    print(f"{C}Songs   :{X} {total}\n")
    if not ask_yes_no(f"This is a {label} with {total} songs. Are you sure you want to "
                      f"download all of them ?"):
        print(f"{Y}Okay, nothing downloaded.{X}")
        return

    print(f"\n{B}Choose the format:{X}")
    for k, (fname, _, _) in SPOTIFY_FORMATS.items():
        print(f"  {G}[{k}]{X} {fname}")
    print(f"  {R}[0]{X} Cancel\n")
    fk = ask_choice("format > ", {"0"} | set(SPOTIFY_FORMATS))
    if fk == "0":
        return

    group = os.path.join(outdir, SPOTIFY_KIND_DIR.get(kind, "Playlists"))
    folder = os.path.join(group, safe_name(name, "Spotify Collection"))
    _mkdir(outdir)
    _mkdir(group)
    print(f"\n{C}[*] Downloading {total} songs into:{X} {folder}\n")
    done = spotify_download(url, folder, total, fk, None)
    while done < total:
        print(f"\n{Y}Downloaded {done}/{total} songs. {total - done} missing "
              f"(no match found or failed).{X}")
        if not ask_yes_no("Retry the missing ones now (spotdl is updated first) ?"):
            break
        spotify_update()
        print()
        new = spotify_download(url, folder, total, fk, None)
        if new <= done:
            print(f"{Y}No more songs could be downloaded.{X}")
            done = new
            break
        done = new
    chown_tree(outdir)
    flag = (f"{G}{B}[+] {label.capitalize()} complete!{X}" if done >= total
            else f"{Y}{B}[~] {label.capitalize()} finished with gaps.{X}")
    print(f"\n{flag} {done}/{total} songs saved in: {folder}")


# ---------- Social Media Downloader (entry point) ----------
def social_downloader():
    print(f"{B}Social Media Downloader{X}\n")
    print(f"{C}Supported: YouTube (videos + playlists) | TikTok | Instagram | Snapchat | "
          f"Spotify (songs + playlists){X}\n")
    if not (ensure_tools({"ffmpeg": "ffmpeg"}) and ensure_pip("yt_dlp", "yt-dlp[default]")):
        return
    if not js_flags() and not shutil.which("deno"):
        print(f"{Y}YouTube: no JavaScript runtime found, some formats may be missing. "
              f"Install deno (deno.com) or Node 22+.{X}")
    url = input(f"{B}Paste the link (0 = back): {X}").strip()
    if url in ("", "0"):
        return "back"
    url = normalize_url(url)
    platform = detect_platform(url)
    if not platform:
        print(f"{R}Unsupported link. Use a YouTube, TikTok, Instagram, Snapchat or Spotify link.{X}")
        return
    print(f"{G}[+] Detected: {platform}{X}\n")
    outdir = os.path.join(user_home(), "Downloads", "Nyxen-Social", platform)
    if platform == "YouTube":
        youtube_flow(url, outdir)
    elif platform == "Spotify":
        spotify_flow(url, outdir)
    else:
        simple_flow(url, platform, outdir)
