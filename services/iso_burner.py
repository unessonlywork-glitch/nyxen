"""NYXEN service: iso_burner."""
import hashlib
import json
import os
import shlex
import subprocess
import time

from .common import (
    B,
    C,
    G,
    R,
    X,
    Y,
    ask_yes_no,
    human,
    progress,
    run,
    sudo_prefix,
    sudo_ready,
)

# A disk holding any of these is where Linux lives: it can never be a target.
SYSTEM_MOUNTS = {"/", "/boot", "/boot/efi", "/home", "/usr", "/var", "/opt", "[SWAP]"}
BLOCK = 4 * 1024 * 1024


def collect_mounts(dev):
    mounts = dev.get("mountpoints") or [dev.get("mountpoint")]
    mounts = [m for m in mounts if m]
    for child in dev.get("children", []) or []:
        mounts += collect_mounts(child)
    return mounts


def detect_drives():
    """Backend detection of every physical drive."""
    out = run("lsblk -J -b -o NAME,MODEL,SIZE,TYPE,RM,TRAN,MOUNTPOINTS")
    if not out:
        out = run("lsblk -J -b -o NAME,MODEL,SIZE,TYPE,RM,TRAN,MOUNTPOINT")
    try:
        devices = json.loads(out)["blockdevices"]
    except Exception:
        return []
    drives = []
    for d in devices:
        if d.get("type") != "disk" or d["name"].startswith(("zram", "ram")):
            continue
        mounts = collect_mounts(d)
        drives.append({
            "name": d["name"],
            "path": "/dev/" + d["name"],
            "model": (d.get("model") or "Unknown model").strip(),
            "size": int(d.get("size") or 0),
            "usb": d.get("tran") == "usb" or str(d.get("rm")).lower() in ("1", "true"),
            "system": any(m in SYSTEM_MOUNTS for m in mounts),
            "mounts": mounts,
            "parts": ["/dev/" + c["name"] for c in d.get("children", []) or []],
        })
    return drives


def parent_disk_of(path):
    """Return the disk name (sda, sdb...) that holds a given file."""
    src = run(f"findmnt -n -o SOURCE -T {shlex.quote(path)}")
    if not src:
        return ""
    parent = run(f"lsblk -no PKNAME {shlex.quote(src)}").splitlines()
    return parent[0] if parent else os.path.basename(src)


def sha256_file(path):
    h, done, total = hashlib.sha256(), 0, os.path.getsize(path)
    with open(path, "rb") as f:
        while chunk := f.read(BLOCK):
            h.update(chunk)
            done += len(chunk)
            progress("Reading ISO", done, total)
    return h.hexdigest()


def sha256_drive(sudo, device, size):
    """Read the first `size` bytes back from the drive, skipping the cache (direct I/O)."""
    cmd = sudo + ["dd", f"if={device}", f"bs={BLOCK}", f"count={-(-size // BLOCK)}",
                  "iflag=direct", "status=none"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    h, left = hashlib.sha256(), size
    try:
        while left > 0:
            chunk = proc.stdout.read(min(BLOCK, left))
            if not chunk:
                break
            h.update(chunk)
            left -= len(chunk)
            progress("Reading USB", size - left, size)
    finally:
        proc.stdout.close()
        proc.terminate()
        proc.wait()
    return h.hexdigest() if left == 0 else None


def iso_burner():
    print(f"{C}[*] Detecting your drives in the background...{X}")
    drives = detect_drives()
    time.sleep(1)
    if not drives:
        print(f"{R}No drives detected.{X}")
        return

    # Step 1: permission to show drives
    if not ask_yes_no("Show all HardDrives ?"):
        print(f"\n{Y}Okay.{X}")
        time.sleep(1)
        return "back"

    # Step 2: show drives
    print(f"\n{B}Your drives{X}\n")
    for i, d in enumerate(drives, 1):
        kind = f"{G}USB / Removable{X}" if d["usb"] else f"{Y}Internal{X}"
        flag = f"  {R}[SYSTEM DISK - protected]{X}" if d["system"] else ""
        print(f"  {B}[{i}]{X} {d['path']:<12} {human(d['size']):<10} {d['model']}  ({kind}){flag}")

    # Step 3: choose one
    while True:
        c = input(f"\n{B}Choose the drive number (or 0 to cancel): {X}").strip()
        if c == "0":
            print(f"{Y}Cancelled.{X}")
            return "back"
        if c.isdigit() and 1 <= int(c) <= len(drives):
            target = drives[int(c) - 1]
            if target["system"]:
                print(f"{R}That is your SYSTEM disk (Linux is installed on it). "
                      f"Burning an ISO there would destroy your computer. Choose another one.{X}")
                continue
            break
        print(f"{R}Invalid number.{X}")

    if not target["usb"]:
        print(f"\n{R}{B}WARNING:{X} {target['path']} is NOT a USB drive, it looks like an internal disk.")
        if not ask_yes_no("Are you really sure you want to use it ?"):
            print(f"{Y}Cancelled.{X}")
            return "back"

    # Step 4: ISO location
    print(f"""
{B}ISO location{X}
{C}Tips to avoid problems:{X}
  1. Easiest way: {B}drag the .iso file into this terminal window{X}, it pastes the path for you.
  2. Or type the full path, for example: /home/kali/Downloads/kali.iso
  3. {B}~{X} means your home folder, so ~/Downloads/kali.iso works too.
  4. Press {B}Tab{X} to auto-complete the file name.
  5. Avoid spaces in the file name (rename it if needed).
  6. Type {B}0{X} to cancel.
""")
    while True:
        raw = input(f"{B}ISO path: {X}").strip().strip("'\"")
        if raw == "0":
            print(f"{Y}Cancelled.{X}")
            return "back"
        iso = os.path.abspath(os.path.expanduser(raw.replace("\\ ", " ")))
        if not os.path.isfile(iso):
            print(f"{R}File not found. Check the path and try again.{X}")
        elif not iso.lower().endswith(".iso"):
            print(f"{R}This is not an .iso file.{X}")
        elif os.path.getsize(iso) > target["size"]:
            print(f"{R}The ISO ({human(os.path.getsize(iso))}) is bigger than the drive "
                  f"({human(target['size'])}).{X}")
        elif parent_disk_of(iso) == target["name"]:
            print(f"{R}The ISO file is stored ON the drive you chose. "
                  f"Burning would erase it. Copy the ISO somewhere else first.{X}")
        else:
            break

    # Step 5: summary + permission
    print(f"""
{B}Summary{X}
  ISO   : {iso} ({human(os.path.getsize(iso))})
  Drive : {target['path']}  {target['model']}  {human(target['size'])}
  {R}{B}ALL DATA on {target['path']} will be ERASED.{X}
""")
    if not ask_yes_no("Do you allow me to start ?"):
        print(f"{Y}Nothing was written.{X}")
        return "back"
    typed = input(f"{B}Final check: type the drive name ({target['name']}) to confirm: {X}").strip()
    if typed != target["name"]:
        print(f"{R}Name does not match. Cancelled, nothing was written.{X}")
        return "back"

    # Step 6: the real work
    if not sudo_ready():
        print(f"{R}Administrator rights are needed to write to a drive. Nothing was written.{X}")
        return "back"
    sudo = sudo_prefix()

    print(f"{C}[*] Unmounting partitions...{X}")
    for part in target["parts"]:
        subprocess.call(sudo + ["umount", part], stderr=subprocess.DEVNULL)

    print(f"{C}[*] Burning... please do not unplug the drive.{X}\n")
    code = subprocess.call(sudo + [
        "dd", f"if={iso}", f"of={target['path']}",
        "bs=4M", "status=progress", "conv=fsync",
    ])
    print(f"\n{C}[*] Flushing data (sync)...{X}")
    subprocess.call(["sync"])

    if code == 0:
        print(f"\n{G}[+] Written.{X}")
        if ask_yes_no("Check the USB against the ISO now (recommended) ?"):
            want = sha256_file(iso)
            got = sha256_drive(sudo, target["path"], os.path.getsize(iso))
            if got == want:
                print(f"{G}{B}[+] Verified: the USB is an exact copy. You can remove it.{X}")
            else:
                print(f"{R}[-] The USB does NOT match the ISO. Try again, or use another USB.{X}")
        else:
            print(f"{G}[+] Done. You can safely remove the USB.{X}")
    else:
        print(f"\n{R}[-] Burning failed (dd exit code {code}). "
              f"Check the drive and the ISO, then try again.{X}")
