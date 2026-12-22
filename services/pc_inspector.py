#!/usr/bin/env python3
"""
NYXEN - Computer Details
------------------------------------------
Import into nyxen.py:
    import pc_inspector
    pc_inspector.run()

Or:
    from pc_inspector import run
    run()

Designed for Kali / Debian / Ubuntu and other Linux systems.
Read-only: it does not change hardware settings or install packages.

The inspector uses multiple independent sources and fallbacks. It labels
unavailable/uncertain values instead of inventing hardware identities.
"""

from __future__ import annotations

import glob
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Iterable

from .common import B, D, X, is_root, sudo_ready, user_home

APP_TITLE = "Computer Details"
TIMEOUT = 8
PRIVILEGED = {"dmidecode", "smartctl", "lshw"}  # need administrator rights to read the hardware
_SUDO = {"ok": False}


# ------------------------------ Core helpers ------------------------------

def _run(command: list[str], timeout: int = TIMEOUT) -> str:
    """Run a command safely and return combined output, or an empty string."""
    if command and command[0] in PRIVILEGED and not is_root() and _SUDO["ok"]:
        command = ["sudo", "-n"] + command
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=timeout,
            check=False,
            env={**os.environ, "LC_ALL": "C"},
        )
        return (result.stdout or "").strip()
    except (FileNotFoundError, subprocess.TimeoutExpired, PermissionError, OSError):
        return ""


def _which(*names: str) -> str | None:
    for name in names:
        path = shutil.which(name)
        if path:
            return path
    return None


def _read(path: str | Path) -> str:
    try:
        return Path(path).read_text(errors="replace").strip()
    except (OSError, PermissionError):
        return ""


def _first(*values: str) -> str:
    for value in values:
        value = str(value).strip()
        if value and value not in {"[Not Specified]", "None", "Unknown", "N/A"}:
            return value
    return "Not detected"


def _clean(value: str) -> str:
    value = re.sub(r"\s+", " ", str(value or "")).strip()
    return value if value else "Not detected"


def _human_bytes(value: int | str | None) -> str:
    try:
        number = int(value)  # type: ignore[arg-type]
    except (ValueError, TypeError):
        return "Not detected"
    if number <= 0:
        return "Not detected"
    units = ("B", "KB", "MB", "GB", "TB", "PB")
    size = float(number)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return "Not detected"


def _kv_output(text: str) -> dict[str, str]:
    data: dict[str, str] = {}
    for line in text.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            data[key.strip().lower()] = value.strip()
    return data


def _yes_no(value: bool | None) -> str:
    if value is None:
        return "Not detected"
    return "Yes" if value else "No"


def _root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def _heading(text: str) -> None:
    print(f"\n{B}{text}{X}")
    print("-" * min(76, max(18, len(text) + 4)))


def _item(label: str, value: Any) -> None:
    value = _clean(str(value))
    print(f"  {label:<25}: {value}")


def _note(text: str) -> None:
    print(f"  {D}{text}{X}")


def _decode_hex_file(path: str) -> str:
    value = _read(path)
    try:
        return bytes.fromhex(value).decode("utf-8", errors="replace").strip()
    except ValueError:
        return ""


# ------------------------------ CPU ---------------------------------------

def get_cpu() -> dict[str, str]:
    info: dict[str, str] = {}
    cpuinfo = _read("/proc/cpuinfo")
    first_block = cpuinfo.split("\n\n", 1)[0] if cpuinfo else ""
    proc = _kv_output(first_block.replace("\t", " "))
    lscpu = _kv_output(_run(["lscpu"]))
    dmidecode = _run(["dmidecode", "-t", "processor"]) if _which("dmidecode") else ""
    dm = _kv_output(dmidecode)

    model = _first(
        lscpu.get("model name", ""),
        proc.get("model name", ""),
        proc.get("hardware", ""),
        dm.get("version", ""),
        dm.get("manufacturer", ""),
    )
    if model == "Not detected":
        model = _first(_run(["sysctl", "-n", "machdep.cpu.brand_string"]) if _which("sysctl") else "")

    sockets = _first(lscpu.get("socket(s)", ""), dm.get("socket designation", ""))
    cores_socket = _first(lscpu.get("core(s) per socket", ""))
    cores_total = _first(lscpu.get("core(s) per socket", ""))
    try:
        cores_total = str(int(cores_socket) * int(sockets)) if cores_socket != "Not detected" and sockets != "Not detected" else _first(lscpu.get("cpu(s)", ""))
    except ValueError:
        cores_total = _first(lscpu.get("cpu(s)", ""))

    threads = _first(lscpu.get("cpu(s)", ""))
    max_mhz = _first(lscpu.get("cpu max mhz", ""), lscpu.get("cpu mhz", ""))
    min_mhz = _first(lscpu.get("cpu min mhz", ""))
    current_freqs = []
    for p in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq"):
        raw = _read(p)
        if raw.isdigit():
            current_freqs.append(int(raw) / 1000)
    current = f"{sum(current_freqs) / len(current_freqs):.0f} MHz average (live)" if current_freqs else "Not detected"

    flags = ""
    for line in cpuinfo.splitlines():
        if line.lower().startswith(("flags", "features")):
            flags = line.split(":", 1)[-1].strip()
            break

    virt = _first(lscpu.get("virtualization", ""))
    if virt == "Not detected":
        virt = "Hardware virtualization flags present" if any(x in flags.split() for x in ("vmx", "svm")) else "Not detected"

    info.update({
        "Model": model,
        "Architecture": _first(lscpu.get("architecture", ""), platform.machine()),
        "Physical cores": cores_total,
        "Logical processors / threads": threads,
        "Sockets": sockets,
        "Maximum frequency": f"{max_mhz} MHz" if max_mhz != "Not detected" else max_mhz,
        "Minimum frequency": f"{min_mhz} MHz" if min_mhz != "Not detected" else min_mhz,
        "Current frequency": current,
        "Virtualization support": virt,
        "CPU vendor": _first(proc.get("vendor_id", ""), dm.get("manufacturer", "")),
        "CPU stepping": _first(proc.get("stepping", "")),
        "CPU family / model": _first(
            f"{proc.get('cpu family', '')} / {proc.get('model', '')}"
            if proc.get("cpu family") or proc.get("model") else ""
        ),
    })
    return info


# ------------------------------ GPU / PCI ---------------------------------

def get_gpu() -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    lspci = _run(["lspci", "-nn"]) if _which("lspci") else ""
    for line in lspci.splitlines():
        if re.search(r"VGA compatible controller|3D controller|Display controller", line, re.I):
            found.append({"Device": line.strip(), "VRAM": "Check vendor tool / driver (not always exposed)"})

    # DRM sysfs gives vendor/device IDs and sometimes memory information.
    for card in sorted(glob.glob("/sys/class/drm/card[0-9]*")):
        name = os.path.basename(card)
        if re.search(r"\d", name) is None:
            continue
        vendor = _read(f"{card}/device/vendor")
        device = _read(f"{card}/device/device")
        driver_link = f"{card}/device/driver"
        try:
            driver = os.path.basename(os.path.realpath(driver_link)) if os.path.islink(driver_link) else "Not bound"
        except OSError:
            driver = "Not detected"
        if vendor or device:
            found.append({
                "Device": f"{name}: PCI vendor {vendor or '?'} / device {device or '?'}",
                "Driver": driver,
            })

    # NVIDIA details, if proprietary/open NVIDIA tooling exists.
    if _which("nvidia-smi"):
        raw = _run([
            "nvidia-smi",
            "--query-gpu=name,memory.total,driver_version,temperature.gpu,utilization.gpu",
            "--format=csv,noheader"
        ])
        for line in raw.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 5:
                found.append({
                    "NVIDIA GPU": parts[0],
                    "VRAM": parts[1],
                    "Driver": parts[2],
                    "Temperature": parts[3],
                    "GPU load": parts[4],
                })

    # AMD dedicated memory info when exposed by the kernel.
    for path in glob.glob("/sys/class/drm/card*/device/mem_info_vram_total"):
        amount = _read(path)
        if amount.isdigit():
            found.append({"AMD VRAM": _human_bytes(amount)})

    # Remove exact duplicate dictionaries while preserving order.
    unique: list[dict[str, str]] = []
    seen = set()
    for entry in found:
        key = tuple(sorted(entry.items()))
        if key not in seen:
            seen.add(key)
            unique.append(entry)
    return unique


# ------------------------------ RAM ---------------------------------------

def get_memory() -> dict[str, str]:
    meminfo = _kv_output(_read("/proc/meminfo"))
    total_kb = meminfo.get("memtotal", "").split()[0] if meminfo.get("memtotal") else ""
    available_kb = meminfo.get("memavailable", "").split()[0] if meminfo.get("memavailable") else ""
    swap_kb = meminfo.get("swaptotal", "").split()[0] if meminfo.get("swaptotal") else ""
    used = "Not detected"
    try:
        used = _human_bytes((int(total_kb) - int(available_kb)) * 1024)
    except (ValueError, TypeError):
        pass

    dm = _run(["dmidecode", "-t", "memory"]) if _which("dmidecode") else ""
    devices = re.split(r"\n\s*Memory Device\n", dm)
    sticks = []
    for block in devices:
        if "Size:" not in block:
            continue
        data = _kv_output(block)
        size = _first(data.get("size", ""))
        if size.lower() == "no module installed":
            continue
        sticks.append({
            "Size": size,
            "Type": _first(data.get("type", "")),
            "Speed": _first(data.get("configured memory speed", ""), data.get("speed", "")),
            "Manufacturer": _first(data.get("manufacturer", "")),
            "Part number": _first(data.get("part number", "")),
            "Locator": _first(data.get("locator", "")),
        })

    lshw = _run(["lshw", "-class", "memory", "-short"]) if _which("lshw") else ""
    return {
        "Installed / usable RAM": _human_bytes(int(total_kb) * 1024) if total_kb.isdigit() else "Not detected",
        "Estimated RAM in use": used,
        "Available RAM": _human_bytes(int(available_kb) * 1024) if available_kb.isdigit() else "Not detected",
        "Swap total": _human_bytes(int(swap_kb) * 1024) if swap_kb.isdigit() else "Not detected",
        "Memory modules (DMI)": json.dumps(sticks, ensure_ascii=False) if sticks else "Not exposed by firmware / dmidecode unavailable",
        "Memory hardware summary": lshw if lshw else "Not detected",
    }


# ------------------------------ Storage -----------------------------------

def get_storage() -> list[dict[str, str]]:
    result: list[dict[str, str]] = []
    raw = _run(["lsblk", "-J", "-b", "-o", "NAME,PATH,TYPE,SIZE,MODEL,VENDOR,SERIAL,TRAN,ROTA,RO,REV,FSTYPE,MOUNTPOINT"])
    try:
        devices = json.loads(raw).get("blockdevices", [])
    except (json.JSONDecodeError, AttributeError):
        devices = []

    def walk(items: Iterable[dict[str, Any]]) -> None:
        for d in items:
            if d.get("type") == "disk":
                result.append({
                    "Device": _first(str(d.get("path") or d.get("name") or "")),
                    "Model": _first(str(d.get("vendor") or ""), str(d.get("model") or "")),
                    "Serial": _first(str(d.get("serial") or "")),
                    "Capacity": _human_bytes(d.get("size")),
                    "Connection": _first(str(d.get("tran") or "")),
                    "Drive type": ("SSD" if str(d.get("rota")) == "0" else "HDD" if str(d.get("rota")) == "1" else "Not detected"),
                    "Read-only": _first(str(d.get("ro") or "")),
                    "Firmware": _first(str(d.get("rev") or "")),
                })
            children = d.get("children") or []
            if children:
                walk(children)
    walk(devices)

    # Try to obtain SMART identity and health, but never run self-tests.
    if _which("smartctl"):
        for disk in result:
            path = disk.get("Device", "")
            if not path.startswith("/dev/"):
                continue
            smart = _run(["smartctl", "-H", "-i", path], timeout=10)
            if smart:
                health = re.search(r"SMART overall-health self-assessment test result:\s*(.+)", smart, re.I)
                nvme = re.search(r"SMART Health Status:\s*(.+)", smart, re.I)
                model = re.search(r"Device Model:\s*(.+)", smart)
                serial = re.search(r"Serial Number:\s*(.+)", smart)
                if health or nvme:
                    disk["SMART health"] = (health or nvme).group(1).strip()
                if model:
                    disk["SMART model"] = model.group(1).strip()
                if serial and disk.get("Serial") == "Not detected":
                    disk["Serial"] = serial.group(1).strip()
                if "Permission denied" in smart:
                    disk["SMART health"] = "Permission denied (try running toolkit with sudo)"
    return result


# ------------------------------ Board / BIOS ------------------------------

def get_motherboard() -> dict[str, str]:
    dmi = {}
    if _which("dmidecode"):
        for kind, label in (("baseboard", "board"), ("bios", "bios"), ("system", "system")):
            dmi[label] = _kv_output(_run(["dmidecode", "-t", kind]))
    board = dmi.get("board", {})
    bios = dmi.get("bios", {})
    system = dmi.get("system", {})
    return {
        "Computer manufacturer": _first(system.get("manufacturer", ""), _read("/sys/class/dmi/id/sys_vendor")),
        "Computer model": _first(system.get("product name", ""), _read("/sys/class/dmi/id/product_name")),
        "Computer version": _first(system.get("version", ""), _read("/sys/class/dmi/id/product_version")),
        "Motherboard manufacturer": _first(board.get("manufacturer", ""), _read("/sys/class/dmi/id/board_vendor")),
        "Motherboard model": _first(board.get("product name", ""), _read("/sys/class/dmi/id/board_name")),
        "Motherboard version": _first(board.get("version", ""), _read("/sys/class/dmi/id/board_version")),
        "BIOS vendor": _first(bios.get("vendor", ""), _read("/sys/class/dmi/id/bios_vendor")),
        "BIOS version": _first(bios.get("version", ""), _read("/sys/class/dmi/id/bios_version")),
        "BIOS date": _first(bios.get("release date", ""), _read("/sys/class/dmi/id/bios_date")),
        "Board serial": _first(board.get("serial number", ""), _read("/sys/class/dmi/id/board_serial")),
        "Secure Boot": _secure_boot(),
    }


def _secure_boot() -> str:
    # EFI variable is often readable without root, but may not exist on legacy BIOS.
    paths = glob.glob("/sys/firmware/efi/efivars/SecureBoot-*")
    for path in paths:
        try:
            data = Path(path).read_bytes()
            if len(data) >= 5:
                return "Enabled" if data[4] == 1 else "Disabled"
        except OSError:
            pass
    if not Path("/sys/firmware/efi").exists():
        return "UEFI not detected (possibly legacy BIOS)"
    return "Not readable / not exposed"


# ------------------------------ Temperatures ------------------------------

def get_temperatures() -> list[dict[str, str]]:
    readings: list[dict[str, str]] = []
    # lm-sensors
    sensors = _run(["sensors", "-A"]) if _which("sensors") else ""
    if sensors:
        for line in sensors.splitlines():
            match = re.match(r"^\s*([^:]+):\s*\+?(-?\d+(?:\.\d+)?)\s*°?C", line)
            if match:
                readings.append({"Sensor": match.group(1).strip(), "Temperature": f"{match.group(2)} °C", "Source": "sensors"})

    # Kernel thermal zones as a fallback / cross-check.
    for path in sorted(glob.glob("/sys/class/thermal/thermal_zone*/temp")):
        raw = _read(path)
        if raw.lstrip("-").isdigit():
            celsius = int(raw) / 1000
            zone = path.split("/")[-2]
            typ = _read(f"/sys/class/thermal/{zone}/type") or zone
            readings.append({"Sensor": typ, "Temperature": f"{celsius:.1f} °C", "Source": "Linux thermal zone"})

    # NVMe temperature via hwmon can appear separately.
    for path in glob.glob("/sys/class/hwmon/hwmon*/temp*_input"):
        raw = _read(path)
        if raw.lstrip("-").isdigit():
            label = _read(path.replace("_input", "_label")) or os.path.basename(path)
            celsius = int(raw) / 1000
            readings.append({"Sensor": label, "Temperature": f"{celsius:.1f} °C", "Source": "hwmon"})
    unique = []
    seen = set()
    for r in readings:
        key = (r["Sensor"], r["Temperature"], r["Source"])
        if key not in seen:
            seen.add(key)
            unique.append(r)
    return unique


# ------------------------------ Battery -----------------------------------

def get_battery() -> list[dict[str, str]]:
    batteries = []
    for base in glob.glob("/sys/class/power_supply/BAT*"):
        def val(name: str) -> str:
            return _read(f"{base}/{name}")
        energy_full = val("energy_full") or val("charge_full")
        energy_design = val("energy_full_design") or val("charge_full_design")
        health = "Not detected"
        try:
            health = f"{(int(energy_full) / int(energy_design)) * 100:.1f}% of design capacity"
        except (ValueError, ZeroDivisionError):
            pass
        batteries.append({
            "Battery": os.path.basename(base),
            "Manufacturer": _first(val("manufacturer")),
            "Model": _first(val("model_name")),
            "Serial": _first(val("serial_number")),
            "Status": _first(val("status")),
            "Current charge": f"{val('capacity')}%" if val("capacity") else "Not detected",
            "Battery health": health,
            "Design capacity": _human_bytes(energy_design) if energy_design else "Not exposed",
            "Full charge capacity": _human_bytes(energy_full) if energy_full else "Not exposed",
        })
    return batteries


# ------------------------------ Display -----------------------------------

def get_displays() -> list[dict[str, str]]:
    result = []
    xrandr = _run(["xrandr", "--current"]) if _which("xrandr") else ""
    if xrandr:
        current_name = ""
        for line in xrandr.splitlines():
            m = re.match(r"^(\S+)\s+connected(?:\s+primary)?(?:\s+(\d+x\d+\+\d+\+\d+))?", line)
            if m:
                current_name = m.group(1)
                result.append({"Display": current_name, "Current mode": m.group(2) or "Not shown"})
            elif current_name and re.match(r"^\s+\d+x\d+", line):
                modes = re.findall(r"(\d+\.\d+)\*", line)
                if modes:
                    result[-1]["Refresh rate"] = modes[0] + " Hz"
                    current_name = ""
    if not result:
        # Wayland / desktop-independent fallback from DRM connector status.
        for status_path in sorted(glob.glob("/sys/class/drm/card*-*/status")):
            connector = status_path.split("/")[-2]
            status = _read(status_path)
            if status == "connected":
                modes = _read(status_path.replace("/status", "/modes")).splitlines()
                result.append({
                    "Display": connector,
                    "Status": status,
                    "Available modes": ", ".join(modes[:8]) if modes else "Not exposed",
                })
    edid_paths = glob.glob("/sys/class/drm/card*-*/edid")
    for edid_path in edid_paths:
        try:
            raw = Path(edid_path).read_bytes()
            if len(raw) >= 128:
                name = ""
                # EDID monitor name descriptor 0xFC
                for i in range(54, min(len(raw), 126), 18):
                    block = raw[i:i+18]
                    if len(block) == 18 and block[0:3] == b"\x00\x00\x00" and block[3] == 0xFC:
                        name = block[5:18].decode("ascii", errors="ignore").strip(" \n\x00")
                        break
                if name:
                    result.append({"Monitor identity": name, "Source": os.path.basename(os.path.dirname(edid_path))})
        except OSError:
            pass
    return result


# ------------------------------ Network / Bluetooth -----------------------

def get_network() -> dict[str, str]:
    result = {}
    hostname = socket.gethostname()
    result["Hostname"] = hostname
    result["Local IP addresses"] = _first(_run(["hostname", "-I"]) if _which("hostname") else "")
    result["Network interfaces"] = _run(["ip", "-brief", "address"]) if _which("ip") else "ip command unavailable"
    result["Wi-Fi devices"] = _run(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"]) if _which("nmcli") else "NetworkManager CLI unavailable"
    result["Wi-Fi hardware"] = _run(["lspci", "-nnk"]) if _which("lspci") else ""
    result["Bluetooth"] = _run(["bluetoothctl", "list"]) if _which("bluetoothctl") else "bluetoothctl unavailable"
    return result


# ------------------------------ OS / security -----------------------------

def get_system() -> dict[str, str]:
    os_release = _kv_output(_read("/etc/os-release").replace("=", ": "))
    uname = platform.uname()
    uptime = _read("/proc/uptime").split()
    up = "Not detected"
    if uptime:
        try:
            seconds = int(float(uptime[0]))
            days, rem = divmod(seconds, 86400)
            hours, rem = divmod(rem, 3600)
            minutes = rem // 60
            up = f"{days} days, {hours} hours, {minutes} minutes"
        except ValueError:
            pass
    return {
        "Distribution": _first(os_release.get("pretty_name", "").strip('"'), platform.platform()),
        "Kernel": uname.release,
        "Kernel type": uname.system,
        "Architecture": uname.machine,
        "Hostname": uname.node,
        "Python version": platform.python_version(),
        "Logged-in user": _first(os.environ.get("USER", "")),
        "Running as administrator": _yes_no(_root()),
        "System uptime": up,
        "Virtual machine hints": _virtualization_hint(),
    }


def _virtualization_hint() -> str:
    output = _run(["systemd-detect-virt"]) if _which("systemd-detect-virt") else ""
    if output and output != "none":
        return output
    if output == "none":
        return "No VM detected by systemd-detect-virt"
    dmi = " ".join(_read(p) for p in (
        "/sys/class/dmi/id/sys_vendor",
        "/sys/class/dmi/id/product_name",
        "/sys/class/dmi/id/board_vendor",
    )).lower()
    if any(x in dmi for x in ("virtualbox", "vmware", "qemu", "kvm", "hyper-v", "xen")):
        return "Possible virtual machine (DMI identity)"
    return "Not detected"


# ------------------------------ Extra identification ---------------------

def get_usb_devices() -> str:
    if _which("lsusb"):
        return _run(["lsusb"])
    return "lsusb unavailable"


def get_pci_devices() -> str:
    if _which("lspci"):
        return _run(["lspci", "-nnk"])
    return "lspci unavailable"


def get_audio_devices() -> str:
    if _which("aplay"):
        return _run(["aplay", "-l"])
    if _which("pactl"):
        return _run(["pactl", "list", "short", "sinks"])
    return "Audio listing tools unavailable"


def get_fans() -> list[dict[str, str]]:
    fans = []
    for path in glob.glob("/sys/class/hwmon/hwmon*/fan*_input"):
        raw = _read(path)
        label = _read(path.replace("_input", "_label")) or os.path.basename(path)
        if raw.isdigit():
            fans.append({"Fan": label, "Speed": f"{raw} RPM"})
    return fans


# ------------------------------ Report ------------------------------------

def collect_report() -> dict[str, Any]:
    """Collect a full report. Safe to call from another Python module."""
    return {
        "System": get_system(),
        "CPU": get_cpu(),
        "GPU": get_gpu(),
        "Memory": get_memory(),
        "Storage": get_storage(),
        "Motherboard and BIOS": get_motherboard(),
        "Temperatures": get_temperatures(),
        "Fans": get_fans(),
        "Battery": get_battery(),
        "Displays": get_displays(),
        "Network and Bluetooth": get_network(),
        "USB devices": get_usb_devices(),
        "PCI devices": get_pci_devices(),
        "Audio devices": get_audio_devices(),
    }


def _print_section(title: str, data: Any) -> None:
    _heading(title)
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, (dict, list)):
                _item(key, json.dumps(value, ensure_ascii=False))
            else:
                _item(key, value)
    elif isinstance(data, list):
        if not data:
            _note("No information detected by the available system interfaces.")
        for index, entry in enumerate(data, 1):
            if isinstance(entry, dict):
                print(f"  [{index}]")
                for key, value in entry.items():
                    _item(key, value)
            else:
                _item(f"Item {index}", entry)
    else:
        print(data if data else "  Not detected")


def _simple_line(label: str, value: Any) -> None:
    value = _clean(str(value))
    print(f"  {label:<21} {value}")


def _simple_network(network: dict[str, str]) -> None:
    interfaces = network.get("Network interfaces", "")
    active = []
    for line in interfaces.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1].upper() == "UP":
            name = parts[0]
            if name != "lo" and not name.startswith(("docker", "br-", "veth")):
                active.append(name)
    _simple_line("Active connection", ", ".join(active) if active else "No active connection detected")

    ips = network.get("Local IP addresses", "").split()
    useful_ips = [ip for ip in ips if not ip.startswith(("127.", "172.17.", "172.18.")) and ":" not in ip]
    _simple_line("Local IP", useful_ips[0] if useful_ips else "Not detected")

    wifi_rows = network.get("Wi-Fi devices", "").splitlines()
    wifi_state = []
    for row in wifi_rows:
        parts = row.split(":")
        if len(parts) >= 4 and parts[1] == "wifi":
            wifi_state.append(f"{parts[0]} ({parts[2]})")
    _simple_line("Wi-Fi", ", ".join(wifi_state) if wifi_state else "No Wi-Fi adapter/connection reported")
    bluetooth = network.get("Bluetooth", "")
    _simple_line("Bluetooth", "Available" if bluetooth and "not available" not in bluetooth.lower() and "unavailable" not in bluetooth.lower() and bluetooth != "Not detected" else "Not detected")


def print_simple_report(report: dict[str, Any] | None = None) -> None:
    """Show the important PC information in a beginner-friendly summary."""
    report = report or collect_report()
    system = report.get("System", {})
    cpu = report.get("CPU", {})
    memory = report.get("Memory", {})
    board = report.get("Motherboard and BIOS", {})
    storage = report.get("Storage", [])
    gpu = report.get("GPU", [])
    temperatures = report.get("Temperatures", [])
    fans = report.get("Fans", [])
    battery = report.get("Battery", [])
    displays = report.get("Displays", [])

    print(f"\n{B}Your PC - quick overview{X}\n")

    _heading("COMPUTER")
    _simple_line("Computer", board.get("Computer manufacturer", "Not detected") + " " + board.get("Computer model", "Not detected"))
    _simple_line("Operating system", system.get("Distribution", "Not detected"))
    _simple_line("PC uptime", system.get("System uptime", "Not detected"))

    _heading("PERFORMANCE")
    _simple_line("Processor", cpu.get("Model", "Not detected"))
    _simple_line("CPU cores", cpu.get("Physical cores", "Not detected"))
    _simple_line("Graphics card", "; ".join(
        (entry.get("NVIDIA GPU") or entry.get("Device", "Graphics device detected").split(": ", 1)[-1])
        for entry in gpu if isinstance(entry, dict)
    ) or "Not detected")
    _simple_line("RAM installed", memory.get("Installed / usable RAM", "Not detected"))
    _simple_line("RAM available", memory.get("Available RAM", "Not detected"))

    _heading("STORAGE")
    if storage:
        for index, disk in enumerate(storage, 1):
            if isinstance(disk, dict):
                name = disk.get("Model", "Drive")
                details = f"{disk.get('Capacity', 'Unknown size')} | {disk.get('Drive type', 'Unknown type')}"
                if disk.get("SMART health"):
                    details += f" | Health: {disk['SMART health']}"
                _simple_line(f"Drive {index} - {name}", details)
    else:
        _simple_line("Drives", "No storage devices detected")

    _heading("SCREEN & TEMPERATURE")
    if displays:
        first = displays[0]
        _simple_line("Display", first.get("Monitor identity") or first.get("Display", "Connected display"))
        _simple_line("Resolution", first.get("Current mode") or first.get("Available modes", "Not detected"))
    else:
        _simple_line("Display", "No display information detected")
    if temperatures:
        for item in temperatures[:4]:
            if isinstance(item, dict):
                _simple_line(item.get("Sensor", "Temperature"), item.get("Temperature", "Not detected"))
    else:
        _simple_line("Temperature", "Not available (sensor not exposed)")
    if fans:
        _simple_line("Fan speed", ", ".join(x.get("Speed", "") for x in fans if isinstance(x, dict)))
    else:
        _simple_line("Fan speed", "Not reported by the system")

    _heading("BATTERY")
    if battery:
        for item in battery:
            if isinstance(item, dict):
                _simple_line("Charge", item.get("Current charge", "Not detected"))
                _simple_line("Battery condition", item.get("Battery health", "Not detected"))
    else:
        _simple_line("Status", "No battery detected (normal on desktop PCs)")

    _heading("INTERNET & CONNECTIONS")
    _simple_network(report.get("Network and Bluetooth", {}))

    print("\n  Tip: choose Advanced report to see the full technical details.")
    print("  'Not detected' means Linux could not read that information; it does not automatically mean something is broken.")


def print_full_report(report: dict[str, Any] | None = None) -> None:
    report = report or collect_report()
    for section, data in report.items():
        _print_section(section, data)
    _heading("DETECTION NOTES")
    _note("This report combines Linux kernel data, firmware/DMI, and installed utilities.")
    _note("Some firmware hides serial numbers, RAM module details, temperatures, or battery data.")
    _note("Running with sudo may reveal more DMI and SMART details, but is not required.")
    _note("A detected model name is not proof that a component is healthy.")
    _note("SMART health is a warning indicator, not a guarantee that a drive will not fail.")


def save_report(report: dict[str, Any] | None = None, path: str | None = None) -> str:
    """Save report as JSON in the user's home directory unless a path is supplied."""
    report = report or collect_report()
    if not path:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        folder = Path(user_home()) / "Nyxen-Reports"
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)  # the report holds serial numbers: keep it private
        path = str(folder / f"pc-report-{stamp}.json")
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    target.chmod(0o600)
    return str(target)


# ------------------------------ User interface ----------------------------

def run() -> None:
    """Entry point called from nyxen.py."""
    _SUDO["ok"] = sudo_ready()  # one password prompt now, so the details below are complete
    if not _SUDO["ok"]:
        print(f"{D}No administrator rights: some details (BIOS, disk health) will be missing.{X}")
    while True:
        print(f"\n{B}{APP_TITLE}{X}\n")
        print("[1] Simple PC overview (easy to understand)")
        print("[2] CPU")
        print("[3] GPU")
        print("[4] RAM")
        print("[5] Storage + SMART health")
        print("[6] Motherboard + BIOS")
        print("[7] Temperatures + fans")
        print("[8] Battery")
        print("[9] Display / monitor")
        print("[10] Network / Bluetooth")
        print("[11] USB / PCI / Audio devices")
        print("[12] Save full report as JSON")
        print("[13] Advanced technical report (everything)")
        print("[0] Back")
        choice = input("\nChoose: ").strip()

        if choice == "0":
            return
        elif choice == "1":
            report = collect_report()
            print_simple_report(report)
            input("\nPress Enter to continue...")
        elif choice == "2":
            _print_section("CPU", get_cpu())
        elif choice == "3":
            _print_section("GPU", get_gpu())
        elif choice == "4":
            _print_section("RAM", get_memory())
        elif choice == "5":
            _print_section("STORAGE", get_storage())
        elif choice == "6":
            _print_section("MOTHERBOARD / BIOS", get_motherboard())
        elif choice == "7":
            _print_section("TEMPERATURES", get_temperatures())
            _print_section("FANS", get_fans())
        elif choice == "8":
            batteries = get_battery()
            _heading("BATTERY")
            if not batteries:
                _simple_line("Status", "No battery detected (normal on desktop PCs)")
            else:
                for index, item in enumerate(batteries, 1):
                    print(f"  Battery {index}")
                    _simple_line("Charge", item.get("Current charge", "Not detected"))
                    _simple_line("Condition", item.get("Battery health", "Not detected"))
                    _simple_line("Status", item.get("Status", "Not detected"))
        elif choice == "9":
            _print_section("DISPLAY", get_displays())
        elif choice == "10":
            _heading("INTERNET & CONNECTIONS")
            _simple_network(get_network())
        elif choice == "11":
            _print_section("USB DEVICES", get_usb_devices())
            _print_section("PCI DEVICES", get_pci_devices())
            _print_section("AUDIO DEVICES", get_audio_devices())
        elif choice == "12":
            try:
                saved = save_report()
                print(f"\nReport saved: {saved}")
            except OSError as exc:
                print(f"\nCould not save report: {exc}")
        elif choice == "13":
            report = collect_report()
            print_full_report(report)
        else:
            print("Invalid choice.")
            time.sleep(1)
            continue

        input("\nPress Enter to return to the inspector menu...")


if __name__ == "__main__":
    run()
