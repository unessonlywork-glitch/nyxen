"""NYXEN service: wifi_checker."""
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import os
import platform
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
from urllib.parse import urlparse

from .common import (
    B,
    C,
    G,
    R,
    X,
    Y,
    ask_yes_no,
    http_get,
    read,
    run,
    sudo_prefix,
    sudo_ready,
)


# ---------- WiFi Checker ----------
# Finds every device on YOUR network and identifies it, using only passive-friendly
# discovery methods: ARP, UPnP/SSDP, mDNS, NetBIOS, reverse DNS, MAC vendor (OUI)
# database and a quick check of common ports. Use only on networks you own/manage.
OUI_FILES = [
    "/usr/share/nmap/nmap-mac-prefixes",
    "/usr/share/ieee-data/oui.txt",
    "/var/lib/ieee-data/oui.txt",
    "/usr/share/arp-scan/ieee-oui.txt",
    "/usr/share/wireshark/manuf",
]


_OUI = {}


PORT_NAMES = {
    22: "SSH", 23: "Telnet", 53: "DNS", 80: "HTTP", 135: "RPC", 139: "NetBIOS",
    443: "HTTPS", 445: "SMB", 515: "LPD", 554: "RTSP", 631: "IPP", 3389: "RDP",
    5555: "ADB", 7000: "AirPlay", 8008: "Cast", 8009: "Cast", 8060: "Roku",
    8080: "HTTP-alt", 9100: "Printer", 62078: "iOS-sync",
}


BRANDS = [
    ("apple", "Apple"), ("samsung", "Samsung"), ("huawei", "Huawei"), ("honor", "Honor"),
    ("xiaomi", "Xiaomi"), ("oppo", "OPPO"), ("vivo", "vivo"), ("oneplus", "OnePlus"),
    ("realme", "realme"), ("google", "Google"), ("sony", "Sony"), ("lg elec", "LG"),
    ("tp-link", "TP-Link"), ("tplink", "TP-Link"), ("hewlett", "HP"), ("hp inc", "HP"),
    ("dell", "Dell"), ("lenovo", "Lenovo"), ("asustek", "ASUS"), ("intel", "Intel"),
    ("microsoft", "Microsoft"), ("amazon", "Amazon"), ("espressif", "Espressif (IoT chip)"),
    ("tuya", "Tuya (IoT)"), ("raspberry", "Raspberry Pi"), ("nintendo", "Nintendo"),
    ("realtek", "Realtek"), ("zte", "ZTE"), ("netgear", "Netgear"), ("d-link", "D-Link"),
    ("tenda", "Tenda"), ("mercusys", "Mercusys"), ("cisco", "Cisco"),
    ("motorola", "Motorola"), ("nokia", "Nokia"), ("tcl", "TCL"), ("hisense", "Hisense"),
    ("roku", "Roku"), ("canon", "Canon"), ("epson", "Epson"), ("brother", "Brother"),
    ("azurewave", "AzureWave"), ("liteon", "Lite-On"), ("murata", "Murata"),
    ("inventec", "Inventec"), ("compal", "Compal"), ("quanta", "Quanta"),
]


VENDOR_TYPE = {
    "Apple": "Apple device (iPhone / iPad / Mac)",
    "Samsung": "Samsung device (phone / TV / appliance)",
    "Huawei": "Huawei device (phone / router)",
    "Honor": "Honor phone", "OPPO": "OPPO phone", "vivo": "vivo phone",
    "OnePlus": "OnePlus phone", "realme": "realme phone", "Motorola": "Motorola phone",
    "Xiaomi": "Xiaomi device (phone / smart-home)",
    "Google": "Google device (Pixel / Nest / Chromecast)",
    "Sony": "Sony device (TV / PlayStation / phone)",
    "LG": "LG device (TV / phone)",
    "Amazon": "Amazon device (Echo / Fire TV / Kindle)",
    "Nintendo": "Nintendo console", "Roku": "Roku streaming device",
    "Raspberry Pi": "Raspberry Pi", "Microsoft": "Microsoft device (PC / Xbox)",
    "TCL": "Smart TV (TCL)", "Hisense": "Smart TV (Hisense)",
    "Canon": "Printer", "Epson": "Printer", "Brother": "Printer",
    "TP-Link": "Network device (router / extender / smart plug)",
    "Netgear": "Network device", "D-Link": "Network device", "Tenda": "Network device",
    "Mercusys": "Network device", "ZTE": "Network device (router / phone)",
    "Cisco": "Network device",
    "Espressif (IoT chip)": "Smart-home / IoT device", "Tuya (IoT)": "Smart-home / IoT device",
    "HP": "Computer / printer", "Dell": "Computer", "Lenovo": "Computer",
    "ASUS": "Computer / router", "Intel": "Computer (Intel Wi-Fi card)",
    "Realtek": "Computer / network device", "AzureWave": "Laptop (Wi-Fi module)",
    "Lite-On": "Laptop (Wi-Fi module)", "Murata": "Phone / IoT (Wi-Fi module)",
    "Inventec": "Laptop", "Compal": "Laptop", "Quanta": "Laptop",
}


# Specific models recognised from the device's own announced name -> (regex, type, year, company)
HOST_MODELS = [
    (r"galaxy-?s25|sm-s93", "Samsung Galaxy S25 series", 2025, "Samsung"),
    (r"galaxy-?s24|sm-s92", "Samsung Galaxy S24 series", 2024, "Samsung"),
    (r"galaxy-?s23|sm-s91", "Samsung Galaxy S23 series", 2023, "Samsung"),
    (r"galaxy-?s22|sm-s90", "Samsung Galaxy S22 series", 2022, "Samsung"),
    (r"galaxy-?s21|sm-g99", "Samsung Galaxy S21 series", 2021, "Samsung"),
    (r"galaxy-?s20|sm-g98", "Samsung Galaxy S20 series", 2020, "Samsung"),
    (r"galaxy-?s10|sm-g97", "Samsung Galaxy S10 series", 2019, "Samsung"),
    (r"galaxy-?s9|sm-g96", "Samsung Galaxy S9 series", 2018, "Samsung"),
    (r"galaxy-?s8|sm-g95", "Samsung Galaxy S8 series", 2017, "Samsung"),
    (r"pixel-?9", "Google Pixel 9", 2024, "Google"),
    (r"pixel-?8", "Google Pixel 8", 2023, "Google"),
    (r"pixel-?7", "Google Pixel 7", 2022, "Google"),
    (r"pixel-?6", "Google Pixel 6", 2021, "Google"),
    (r"ps5|playstation-?5", "PlayStation 5", 2020, "Sony"),
    (r"ps4|playstation-?4", "PlayStation 4", 2013, "Sony"),
    (r"xbox-?series|xboxseries", "Xbox Series X|S", 2020, "Microsoft"),
    (r"xbox-?one", "Xbox One", 2013, "Microsoft"),
    (r"nintendo-?switch", "Nintendo Switch", 2017, "Nintendo"),
]


# Generic name hints -> (regex, type, company)
TYPE_RULES = [
    (r"iphone", "iPhone", "Apple"),
    (r"ipad", "iPad", "Apple"),
    (r"macbook|imac|mac-?mini|mac-?studio|macpro", "Mac computer", "Apple"),
    (r"apple-?tv|appletv", "Apple TV", "Apple"),
    (r"homepod", "HomePod speaker", "Apple"),
    (r"galaxy|sm-[a-z]\d", "Samsung phone / tablet", "Samsung"),
    (r"xiaomi|redmi|poco", "Xiaomi phone (Redmi / Poco)", "Xiaomi"),
    (r"oppo|reno\d|cph\d{4}", "OPPO phone", "OPPO"),
    (r"realme|rmx\d{4}", "realme phone", "realme"),
    (r"huawei|honor", "Huawei / Honor phone", "Huawei"),
    (r"oneplus", "OnePlus phone", "OnePlus"),
    (r"pixel", "Google Pixel phone", "Google"),
    (r"chromecast", "Chromecast", "Google"),
    (r"android-?tv|google-?tv|bravia|shield", "Android TV", ""),
    (r"roku", "Roku streaming device", "Roku"),
    (r"firetv|fire-?stick|echo-|echodot|alexa", "Amazon Fire TV / Echo", "Amazon"),
    (r"tizen|\[tv\]|ue\d{2}[a-z]", "Samsung Smart TV", "Samsung"),
    (r"webos|lgwebos", "LG Smart TV", "LG"),
    (r"android", "Android phone / tablet", ""),
    (r"desktop-|laptop-|win-[a-z0-9]{6}|windows", "Windows PC", "Microsoft"),
    (r"raspberry", "Raspberry Pi", "Raspberry Pi"),
    (r"kali|ubuntu|debian|fedora|archlinux|linux", "Linux computer", ""),
    (r"printer|laserjet|officejet|deskjet|epson|brother", "Printer", ""),
    (r"esp[-_]?\d|tasmota|shelly|tuya|smartplug|bulb", "Smart-home / IoT device", ""),
    (r"\btv\b|-tv|tv-", "Smart TV", ""),
]


APPLE_IPHONES = {
    "iPhone5,1": ("iPhone 5", 2012), "iPhone5,2": ("iPhone 5", 2012),
    "iPhone5,3": ("iPhone 5c", 2013), "iPhone5,4": ("iPhone 5c", 2013),
    "iPhone6,1": ("iPhone 5s", 2013), "iPhone6,2": ("iPhone 5s", 2013),
    "iPhone7,2": ("iPhone 6", 2014), "iPhone7,1": ("iPhone 6 Plus", 2014),
    "iPhone8,1": ("iPhone 6s", 2015), "iPhone8,2": ("iPhone 6s Plus", 2015),
    "iPhone8,4": ("iPhone SE (1st gen)", 2016),
    "iPhone9,1": ("iPhone 7", 2016), "iPhone9,3": ("iPhone 7", 2016),
    "iPhone9,2": ("iPhone 7 Plus", 2016), "iPhone9,4": ("iPhone 7 Plus", 2016),
    "iPhone10,1": ("iPhone 8", 2017), "iPhone10,4": ("iPhone 8", 2017),
    "iPhone10,2": ("iPhone 8 Plus", 2017), "iPhone10,5": ("iPhone 8 Plus", 2017),
    "iPhone10,3": ("iPhone X", 2017), "iPhone10,6": ("iPhone X", 2017),
    "iPhone11,2": ("iPhone XS", 2018), "iPhone11,4": ("iPhone XS Max", 2018),
    "iPhone11,6": ("iPhone XS Max", 2018), "iPhone11,8": ("iPhone XR", 2018),
    "iPhone12,1": ("iPhone 11", 2019), "iPhone12,3": ("iPhone 11 Pro", 2019),
    "iPhone12,5": ("iPhone 11 Pro Max", 2019), "iPhone12,8": ("iPhone SE (2nd gen)", 2020),
    "iPhone13,1": ("iPhone 12 mini", 2020), "iPhone13,2": ("iPhone 12", 2020),
    "iPhone13,3": ("iPhone 12 Pro", 2020), "iPhone13,4": ("iPhone 12 Pro Max", 2020),
    "iPhone14,4": ("iPhone 13 mini", 2021), "iPhone14,5": ("iPhone 13", 2021),
    "iPhone14,2": ("iPhone 13 Pro", 2021), "iPhone14,3": ("iPhone 13 Pro Max", 2021),
    "iPhone14,6": ("iPhone SE (3rd gen)", 2022), "iPhone14,7": ("iPhone 14", 2022),
    "iPhone14,8": ("iPhone 14 Plus", 2022), "iPhone15,2": ("iPhone 14 Pro", 2022),
    "iPhone15,3": ("iPhone 14 Pro Max", 2022), "iPhone15,4": ("iPhone 15", 2023),
    "iPhone15,5": ("iPhone 15 Plus", 2023), "iPhone16,1": ("iPhone 15 Pro", 2023),
    "iPhone16,2": ("iPhone 15 Pro Max", 2023), "iPhone17,3": ("iPhone 16", 2024),
    "iPhone17,4": ("iPhone 16 Plus", 2024), "iPhone17,1": ("iPhone 16 Pro", 2024),
    "iPhone17,2": ("iPhone 16 Pro Max", 2024), "iPhone17,5": ("iPhone 16e", 2025),
    "AppleTV14,1": ("Apple TV 4K (3rd gen)", 2022), "AppleTV11,1": ("Apple TV 4K (2nd gen)", 2021),
    "AppleTV6,2": ("Apple TV 4K (1st gen)", 2017), "AppleTV5,3": ("Apple TV HD", 2015),
    "AudioAccessory1,1": ("HomePod", 2018), "AudioAccessory5,1": ("HomePod mini", 2020),
    "AudioAccessory6,1": ("HomePod (2nd gen)", 2023),
}


def is_random_mac(mac):
    """Phones use a random 'private' MAC per network: bit 1 of the first byte is set."""
    try:
        return bool(int(mac.split(":")[0], 16) & 0x02)
    except ValueError:
        return False


def load_oui():
    if _OUI:
        return
    for f in OUI_FILES:
        txt = read(f)
        if not txt:
            continue
        for line in txt.splitlines():
            if "(hex)" in line:
                a, _, b = line.partition("(hex)")
                _OUI[a.strip().replace("-", "").upper()] = b.strip()
                continue
            m = re.match(r"^([0-9A-Fa-f]{6})[\t ]+(.+)$", line)
            if m:
                _OUI[m.group(1).upper()] = m.group(2).strip()
                continue
            m = re.match(r"^([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){2})\t+(\S+)(?:\t+(.+))?$", line)
            if m:
                _OUI[m.group(1).replace(":", "").upper()] = (m.group(3) or m.group(2)).strip()
        if len(_OUI) > 1000:
            break


def vendor_of(mac):
    if is_random_mac(mac):
        return ""
    load_oui()
    v = _OUI.get(mac.replace(":", "")[:6].upper())
    if v:
        return v
    return ""  # never ask an online service: it would reveal the devices of your home network


def brand_from_vendor(vendor):
    low = vendor.lower()
    for key, brand in BRANDS:
        if key in low:
            return brand
    return vendor.split(",")[0].strip()


# --- Minimal DNS / mDNS helpers (no external libraries) ---
def dns_encode(name):
    return b"".join(bytes([len(p)]) + p.encode() for p in name.strip(".").split(".")) + b"\0"


def dns_read_name(data, off):
    labels, jumped, end = [], False, off
    for _ in range(64):
        ln = data[off]
        if ln == 0:
            off += 1
            break
        if ln & 0xC0 == 0xC0:
            ptr = ((ln & 0x3F) << 8) | data[off + 1]
            if not jumped:
                end = off + 2
            jumped, off = True, ptr
            continue
        off += 1
        labels.append(data[off:off + ln].decode("utf-8", "ignore"))
        off += ln
    return ".".join(labels), (end if jumped else off)


def dns_parse(data):
    """Return list of (name, type, value). value: str for PTR, list[str] for TXT."""
    recs = []
    try:
        qd, an, ns, ar = struct.unpack(">HHHH", data[4:12])
        off = 12
        for _ in range(qd):
            _, off = dns_read_name(data, off)
            off += 4
        for _ in range(an + ns + ar):
            name, off = dns_read_name(data, off)
            rtype, _, _, rdlen = struct.unpack(">HHIH", data[off:off + 10])
            off += 10
            if rtype == 12:
                val = dns_read_name(data, off)[0]
            elif rtype == 16:
                val, i = [], off
                while i < off + rdlen:
                    ln = data[i]
                    val.append(data[i + 1:i + 1 + ln].decode("utf-8", "ignore"))
                    i += 1 + ln
            else:
                val = data[off:off + rdlen]
            recs.append((name, rtype, val))
            off += rdlen
    except Exception:
        pass
    return recs


def mdns_ask(ip, name, qtype=12, timeout=1.0):
    pkt = struct.pack(">HHHHHH", 0, 0, 1, 0, 0, 0) + dns_encode(name) + struct.pack(">HH", qtype, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    recs = []
    try:
        s.sendto(pkt, (ip, 5353))
        end = time.time() + timeout
        while time.time() < end:
            try:
                data, _ = s.recvfrom(9000)
            except socket.timeout:
                break
            recs += dns_parse(data)
    except OSError:
        pass
    finally:
        s.close()
    return recs


def netbios_name(ip):
    q = (b"\x82\x28\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00\x20" + b"CK" + b"A" * 30
         + b"\x00\x00\x21\x00\x01")
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(0.8)
    try:
        s.sendto(q, (ip, 137))
        data, _ = s.recvfrom(1024)
        if len(data) > 72 and data[56] > 0:
            return data[57:72].decode("ascii", "ignore").strip()
    except OSError:
        pass
    finally:
        s.close()
    return ""


# --- Network discovery steps ---
def detect_network():
    route = run("ip -4 route show default")
    m = re.search(r"default via (\S+) dev (\S+)", route)
    if not m:
        return None
    gateway, iface = m.groups()
    m2 = re.search(r"inet (\d+\.\d+\.\d+\.\d+)/(\d+)",
                   run(["ip", "-4", "-o", "addr", "show", "dev", iface, "scope", "global"]))
    if not m2:
        return None
    ip, prefix = m2.group(1), int(m2.group(2))
    net = ipaddress.ip_network(f"{ip}/{max(prefix, 22)}", strict=False)  # at most ~1000 hosts
    ssid = run("iwgetid -r") or run("nmcli -t -f active,ssid dev wifi | grep '^yes' | cut -d: -f2")
    return {
        "iface": iface, "ip": ip, "gateway": gateway, "net": net,
        "ssid": ssid, "wifi": os.path.isdir(f"/sys/class/net/{iface}/wireless"),
        "mac": read(f"/sys/class/net/{iface}/address").lower(),
    }


def arp_warmup(info):
    """Make every device answer ARP: UDP pokes + ping sweep (works even if ping is blocked)."""
    hosts = [str(h) for h in info["net"].hosts() if str(h) != info["ip"]]
    def ping(h):
        try:
            subprocess.run(["ping", "-c", "1", "-W", "1", h],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass

    # Sleeping phones only wake up every ~100-300 ms (power saving), so we knock
    # several times, a few seconds apart, instead of once.
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind((info["ip"], 0))
        for rnd in range(4):
            for h in hosts:
                try:
                    s.sendto(b"\x00", (h, 9))
                except OSError:
                    pass
            if rnd == 1:
                with ThreadPoolExecutor(max_workers=128) as ex:
                    list(ex.map(ping, hosts))
            else:
                time.sleep(1.0)
    finally:
        s.close()
    time.sleep(0.5)


def read_arp(iface):
    result = {}
    for line in read("/proc/net/arp").splitlines()[1:]:
        p = line.split()
        if len(p) >= 6 and p[5] == iface and p[2] == "0x2" and p[3] != "00:00:00:00:00:00":
            result[p[0]] = p[3].lower()
    return result


def nmap_arp_scan(info):
    """Raw ARP requests with retries (most reliable way to find sleeping phones). Needs root."""
    if not shutil.which("nmap"):
        return {}
    cmd = ["nmap", "-sn", "-PR", "-n", "--max-retries", "5", "-e", info["iface"], str(info["net"])]
    if not sudo_ready():
        print(f"{Y}      No administrator rights: skipping the deep ARP scan.{X}")
        return {}
    cmd = sudo_prefix() + cmd
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=180).stdout
    except Exception:
        return {}
    found = {}
    for block in out.split("Nmap scan report for ")[1:]:
        m = re.search(r"MAC Address: ([0-9A-Fa-f:]{17})", block)
        if m:
            found[block.split()[0]] = m.group(1).lower()
    return found


def check_single_ip(info, ip):
    """Wake and identify one specific device by its IP."""
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        print(f"{R}That is not a valid IP address.{X}")
        return None
    if addr not in info["net"]:
        print(f"{R}{ip} is outside your network range ({info['net']}). This PC and that device are "
              f"on different networks (Guest WiFi, another router or another VLAN), so they "
              f"cannot see each other.{X}")
        return None
    print(f"{C}[*] Waking {ip}...{X}")
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind((info["ip"], 0))
        for _ in range(6):
            try:
                s.sendto(b"\x00", (ip, 9))
            except OSError:
                pass
            time.sleep(0.4)
    finally:
        s.close()
    try:
        subprocess.run(["ping", "-c", "3", "-W", "1", ip],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass
    mac = ""
    for _ in range(6):
        mac = read_arp(info["iface"]).get(ip, "")
        if mac:
            break
        time.sleep(0.5)
    if not mac:
        print(f"{R}{ip} does not answer from this PC.{X} Possible reasons: wrong IP, the device is "
              f"asleep/off, the router has 'AP / client isolation' enabled, or it is on another "
              f"network (Guest WiFi).")
        return None
    return build_device(info, ip, mac, probe_host(ip), {})


def ssdp_discover(local_ip, wait=3.5):
    found = {}
    msg = ('M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n'
           'MAN: "ssdp:discover"\r\nMX: 2\r\nST: ssdp:all\r\n\r\n').encode()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local_ip))
        s.bind((local_ip, 0))
        s.settimeout(0.5)
        for _ in range(2):
            s.sendto(msg, ("239.255.255.250", 1900))
        end = time.time() + wait
        while time.time() < end:
            try:
                data, addr = s.recvfrom(65535)
            except socket.timeout:
                continue
            hdr = {k.lower(): v for k, v in
                   re.findall(r"^([A-Za-z\-]+):\s*(.*?)\r?$", data.decode("utf-8", "ignore"), re.M)}
            d = found.setdefault(addr[0], {"location": ""})
            d["location"] = d["location"] or hdr.get("location", "")
    except OSError:
        pass
    finally:
        s.close()
    return found


def ssdp_details(ip, info):
    out, loc = {}, info.get("location", "")
    try:
        if loc.startswith("http") and urlparse(loc).hostname == ip:  # only trust the device itself
            xml = http_get(loc, timeout=2.5)
            for tag in ("friendlyName", "manufacturer", "modelName", "deviceType"):
                m = re.search(rf"<{tag}>(.*?)</{tag}>", xml, re.S)
                if m:
                    out[tag] = m.group(1).strip()
    except Exception:
        pass
    return out


def probe_host(ip):
    """Ask one device who it is: reverse DNS, mDNS, NetBIOS and a quick port check."""
    res = {"rdns": "", "netbios": "", "mdns_name": "", "model": "", "services": [], "ports": []}
    box = []

    def _rdns():
        try:
            box.append(socket.gethostbyaddr(ip)[0])
        except Exception:
            pass

    t = threading.Thread(target=_rdns, daemon=True)
    t.start()

    rev = ".".join(reversed(ip.split("."))) + ".in-addr.arpa"
    for _, rt, val in mdns_ask(ip, rev):
        if rt == 12 and isinstance(val, str) and val.endswith(".local"):
            res["mdns_name"] = val[:-6]
            break
    for _, rt, val in mdns_ask(ip, "_device-info._tcp.local"):
        if rt == 16:
            for s in val:
                if s.startswith("model="):
                    res["model"] = s[6:]
    for _, rt, val in mdns_ask(ip, "_services._dns-sd._udp.local"):
        if rt == 12 and isinstance(val, str):
            res["services"].append(val)
    res["netbios"] = netbios_name(ip)

    def check(p):
        try:
            with socket.create_connection((ip, p), timeout=0.5):
                return p
        except OSError:
            return None

    with ThreadPoolExecutor(max_workers=len(PORT_NAMES)) as ex:
        res["ports"] = [p for p in ex.map(check, PORT_NAMES) if p]

    t.join(1.5)
    if box and not re.match(r"^\d+[.-]\d+[.-]\d+[.-]\d+", box[0]):
        res["rdns"] = box[0].split(".")[0]
    return res


# --- Identification brain ---
def apple_from_model(model):
    if not model:
        return None
    if model in APPLE_IPHONES:
        return APPLE_IPHONES[model]
    if model.startswith("iPhone"):
        return (f"iPhone ({model})", "")
    if model.startswith("iPad"):
        return (f"iPad ({model})", "")
    if re.match(r"(MacBook|iMac|Macmini|Mac\d|MacPro)", model):
        return (f"Mac ({model})", "")
    return None


def classify(d):
    """Return (device_type, year, company) from everything we learned about a device."""
    names = " ".join(n for n in d["names"] if n).lower()
    ssdp = d.get("ssdp") or {}
    services = " ".join(d.get("services", [])).lower()
    ports = set(d.get("ports", []))
    company = brand_from_vendor(d.get("vendor", ""))
    dtype, year = "", ""

    am = apple_from_model(d.get("model", ""))
    if am:
        dtype, year = am
        company = "Apple"

    if not dtype:
        for rx, label, yr, brand in HOST_MODELS:
            if re.search(rx, names):
                dtype, year, company = label, yr, brand
                break
    if not dtype:
        for rx, label, brand in TYPE_RULES:
            if re.search(rx, names):
                dtype, company = label, (brand or company)
                break

    if not dtype:  # services and open ports
        if "_apple-mobdev2" in services or 62078 in ports:
            dtype, company = "iPhone / iPad", "Apple"
        elif "_googlecast" in services or 8008 in ports or 8009 in ports:
            dtype, company = "Chromecast / Google TV / Cast speaker", company or "Google"
        elif "_androidtvremote" in services:
            dtype = "Android TV"
        elif "_airplay" in services or "_raop" in services or 7000 in ports:
            dtype, company = "Apple TV / AirPlay TV or speaker", company or "Apple"
        elif 8060 in ports:
            dtype, company = "Roku streaming device", "Roku"
        elif {9100, 631, 515} & ports or "_ipp" in services or "_printer" in services:
            dtype = "Printer"
        elif 5555 in ports:
            dtype = "Android device (ADB debugging open)"
        elif "_hap" in services:
            dtype = "HomeKit accessory"
        elif 554 in ports:
            dtype = "IP camera / DVR"
        elif 3389 in ports:
            dtype = "Windows PC (Remote Desktop on)"
        elif 445 in ports or "_smb" in services:
            dtype = "Computer / NAS (file sharing)"

    if not dtype and ssdp:
        dt = ssdp.get("deviceType", "").lower()
        kind = ("Router / Gateway" if "internetgateway" in dt else
                "Smart TV / media renderer" if "mediarenderer" in dt else
                "Printer" if "printer" in dt else
                "Media server / NAS" if "mediaserver" in dt else "UPnP device")
        dtype = kind + (f" ({ssdp['modelName']})" if ssdp.get("modelName") else "")
        if ssdp.get("manufacturer"):
            company = brand_from_vendor(ssdp["manufacturer"])

    if not dtype and company in VENDOR_TYPE:
        dtype = VENDOR_TYPE[company]

    if d.get("is_gw"):
        model = ssdp.get("modelName")
        dtype = "Router / Gateway" + (f" ({model})" if model else "")
    if d.get("is_self"):
        dtype = f"This computer ({platform.system()})"
    if not dtype:
        dtype = ("Phone / tablet / laptop (private MAC, brand hidden)" if d.get("random")
                 else "Unknown device")
    if not company:
        company = "Unknown (private MAC)" if d.get("random") else "Unknown"
    return dtype, (year or "Unknown"), company


def stage(n, total, text):
    print(f"{C}[{n}/{total}]{X} {text}", flush=True)


def run_wifi_scan(info):
    total = 5
    stage(1, total, "Waking up every device on the network (ARP + ping sweep)...")
    arp_warmup(info)
    arp = read_arp(info["iface"])

    stage(2, total, "Deep ARP scan (needs root: type your sudo password if asked)...")
    arp.update(nmap_arp_scan(info))
    print(f"      {G}{len(arp)} device(s) answered{X}", flush=True)

    stage(3, total, "Listening to smart devices (UPnP / SSDP)...")
    ssdp = ssdp_discover(info["ip"])
    arp.update({ip: m for ip, m in read_arp(info["iface"]).items()})
    ips = sorted(arp, key=ipaddress.IPv4Address)

    stage(4, total, "Interrogating each device (names, services, open ports)...")
    with ThreadPoolExecutor(max_workers=24) as ex:
        probes = dict(zip(ips, ex.map(probe_host, ips)))
        details = dict(zip(ips, ex.map(lambda i: ssdp_details(i, ssdp.get(i, {})), ips)))

    stage(5, total, "Identifying brands and models...")
    devices = []
    all_ips = set(ips) | {info["ip"]}
    arp[info["ip"]] = info["mac"]
    empty = {"rdns": "", "netbios": "", "mdns_name": "", "model": "", "services": [], "ports": []}
    for ip in sorted(all_ips, key=ipaddress.IPv4Address):
        devices.append(build_device(info, ip, arp[ip], probes.get(ip, empty), details.get(ip, {})))
    return devices


def build_device(info, ip, mac, p, sd):
    is_self = ip == info["ip"]
    host = socket.gethostname() if is_self else ""
    names = [host, p["mdns_name"], p["netbios"], sd.get("friendlyName", ""), p["rdns"]]
    d = {
        "ip": ip, "mac": mac, "random": is_random_mac(mac), "vendor": vendor_of(mac),
        "names": names, "ssdp": sd, "model": p["model"], "services": p["services"],
        "ports": p["ports"], "is_gw": ip == info["gateway"], "is_self": is_self,
    }
    d["type"], d["year"], d["company"] = classify(d)
    d["name"] = next((n for n in names if n), "Unknown")
    return d


def show_devices(devices, start=1, header=True):
    if header:
        print(f"\n{B}Devices found: {len(devices)}{X}\n")
    for i, d in enumerate(devices, start):
        ports = ", ".join(f"{p}/{PORT_NAMES[p]}" for p in d["ports"]) or "none visible"
        mac = d["mac"] + (" (private MAC)" if d["random"] else "")
        print(f"{B}{i}) {d['name']}{X}  {d['ip']}")
        print(f"   {C}Type{X}    {d['type']}")
        print(f"   {C}Brand{X}   {d['company']}   {C}Year{X} {d['year']}")
        print(f"   {C}MAC{X}     {mac}")
        print(f"   {C}Ports{X}   {ports}")
        if 23 in d["ports"]:
            print(f"   {R}Warning: Telnet is open (unencrypted remote access).{X}")
        if 5555 in d["ports"]:
            print(f"   {R}Warning: Android debugging (ADB) is open on the network.{X}")
        print()


def wifi_checker():
    print(f"{B}WiFi Checker{X}\n")
    print(f"  {G}[1]{X} Scan everything")
    print(f"  {R}[0]{X} Back\n")
    choice = input(f"{B}wifi > {X}").strip()
    if choice != "1":
        return "back"

    info = detect_network()
    if not info:
        print(f"\n{R}No network detected. Connect to your WiFi / Ethernet and try again.{X}")
        return
    print()
    print(f"  Network   : {info['ssid'] or 'wired / unknown name'} "
          f"({'WiFi' if info['wifi'] else 'Ethernet'}, {info['iface']})")
    print(f"  Your IP   : {info['ip']}   Router: {info['gateway']}   Range: {info['net']}")
    print(f"{Y}Scan only networks you own or manage.{X}\n")
    if not ask_yes_no("Start the full scan ?"):
        print(f"\n{Y}Okay.{X}")
        time.sleep(1)
        return "back"

    print()
    if info["ip"].startswith("10.0.2.") or info["iface"].startswith(("docker", "virbr", "vboxnet", "veth")):
        print(f"{R}Warning: you look like you are inside a VM with NAT, so you only see the VM's "
              f"private network. Set the VM network to 'Bridged Adapter' to see your real WiFi.{X}\n")
    devices = run_wifi_scan(info)
    show_devices(devices)
    print(f"{Y}A device is missing? Unlock it and keep its screen on, check that it is on this same "
          f"WiFi (not 'Guest'), and that your router has no 'client isolation'.{X}")

    while True:
        ip = input(f"\n{B}Type the Device ip to check it directly "
                   f"(iPhone: Settings > Wi-Fi > (i) > IP Address) or press Enter to finish: {X}").strip()
        if not ip:
            break
        d = check_single_ip(info, ip)
        if d:
            if all(d["ip"] != x["ip"] for x in devices):
                devices.append(d)
            show_devices([d], start=len(devices), header=False)

    if not _OUI:
        print(f"{Y}Tip: for brand names install the vendor list: sudo apt install ieee-data nmap{X}")
