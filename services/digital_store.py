"""Find prices for digital services: web search + shop search pages + real page reading."""
import csv
import json
import os
import random
import re
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import parse_qsl, quote_plus, urlencode, urlparse, urlunparse

from .common import (B, C, D, G, R, X, Y, _mkdir, ask_yes_no, ensure_pip, ensure_tools, fail,
                     http_json, is_root, note, ok, open_in_browser, progress, safe_public_url,
                     step, title, user_home, venv_python, warn)

SERVICES = ["ChatGPT", "Claude", "Gemini", "Perplexity", "Midjourney", "GitHub Copilot",
            "Netflix", "Shahid", "Disney+", "Prime Video", "Crunchyroll", "HBO Max",
            "Spotify", "YouTube Premium", "Apple Music", "Deezer", "Canva", "CapCut",
            "Adobe Creative Cloud", "Figma", "Microsoft 365", "Windows 11", "Google One",
            "NordVPN", "ExpressVPN", "Surfshark", "Duolingo", "Coursera", "LinkedIn Premium",
            "Telegram Premium", "Discord Nitro", "Xbox Game Pass", "PlayStation Plus",
            "Steam Gift Card", "PUBG Mobile UC", "Free Fire Diamonds"]

# Other spellings that count as the same product when we check a page title.
ALIASES = {
    "ChatGPT": ["chatgpt", "chat gpt", "openai"], "Claude": ["claude", "anthropic"],
    "Gemini": ["gemini", "google ai"], "GitHub Copilot": ["copilot"],
    "Prime Video": ["prime video", "amazon prime"], "Disney+": ["disney"],
    "HBO Max": ["hbo max", "hbo"], "Microsoft 365": ["microsoft 365", "office 365", "office"],
    "Windows 11": ["windows 11", "windows"], "Adobe Creative Cloud": ["adobe", "creative cloud"],
    "Xbox Game Pass": ["game pass", "gamepass", "xbox"],
    "PlayStation Plus": ["playstation plus", "ps plus", "psn"], "Steam Gift Card": ["steam"],
    "PUBG Mobile UC": ["pubg"], "Free Fire Diamonds": ["free fire"],
    "Discord Nitro": ["discord", "nitro"], "LinkedIn Premium": ["linkedin"],
    "Telegram Premium": ["telegram"],
}

SITES = ["z2u.com", "g2g.com", "eneba.com", "g2a.com", "kinguin.net", "gamsgo.com",
         "playerok.com", "plati.market", "ggsel.net", "difmark.com", "driffle.com",
         "gamivo.com", "seagm.com", "offgamers.com", "mtcgame.com", "g2play.net",
         "loaded.com", "instant-gaming.com", "eldorado.gg", "u7buy.com", "igvault.com",
         "turgame.com", "dundle.com", "recharge.com"]

# Search pages of some shops (best effort: a shop that changes its address is simply skipped).
SHOP_SEARCH = {
    "eneba.com": "https://www.eneba.com/store/all?text={q}",
    "g2a.com": "https://www.g2a.com/search?query={q}",
    "kinguin.net": "https://www.kinguin.net/listing?phrase={q}",
    "gamivo.com": "https://www.gamivo.com/search/{q}",
    "instant-gaming.com": "https://www.instant-gaming.com/en/search/?q={q}",
    "plati.market": "https://plati.market/search/{q}",
    "g2g.com": "https://www.g2g.com/search?q={q}",
}

TYPES = ["Subscription", "Account", "Top up", "Gift card / Key", "Any"]
WORDS = {"Subscription": "subscription", "Account": "account", "Top up": "top up",
         "Gift card / Key": "gift card key", "Any": "buy"}
CURRENCIES = ["USD", "EUR", "JPY", "GBP", "CNY", "AUD", "CAD", "CHF", "HKD", "SGD", "MAD"]

SIGNS = {"$": "USD", "US$": "USD", "€": "EUR", "£": "GBP", "₽": "RUB", "₺": "TRY",
         "DH": "MAD", "DHS": "MAD"}
CODES = "USD|EUR|GBP|MAD|DHS|DH|RUB|TRY|CAD|AUD|CHF"
AMOUNT = r"\d[\d.,]{0,9}"
PRICE = re.compile(
    rf"(?<![A-Za-z])(?P<s1>US\$|\$|€|£|₽|₺|{CODES})\s?(?P<n1>{AMOUNT})(?!\d)"
    rf"|(?<![\d.,])(?P<n2>{AMOUNT})\s?(?P<s2>€|£|₽|₺|\$|{CODES})(?![A-Za-z])", re.I)
BAD_BEFORE = re.compile(r"(was|save|saving|off|old price|msrp|rrp|instead of|-)\s*$", re.I)
OUT_OF_STOCK = re.compile(r"\b(out of stock|sold out|currently unavailable)\b", re.I)
SKIP = re.compile(r"support\.|help\.|/help|/blog|/guide|/article|how-to|reddit\.|youtube\.|"
                  r"wikipedia\.|facebook\.|quora\.|/news/|/forum", re.I)
TRACKING = re.compile(r"^(utm_|fbclid|gclid|msclkid|ref$|referrer|aff|click|cjevent|irclickid|mc_)",
                      re.I)


# ---------- Small pure helpers (easy to test) ----------
def number(value):
    """'1,299.00' '1.299,00' '12,99' '12.99' '10,000' '1.234.567' -> float, or None."""
    s = re.sub(r"[^\d.,]", "", str(value))
    if not s:
        return None
    if "." in s and "," in s:  # the last sign is the decimal point
        last = max(s.rfind("."), s.rfind(","))
        text = re.sub(r"[.,]", "", s[:last]) + "." + s[last + 1:]
    elif s.count(".") > 1 or s.count(",") > 1:  # repeated sign = thousands
        text = re.sub(r"[.,]", "", s)
    elif "." in s or "," in s:
        head, frac = re.split(r"[.,]", s)
        text = head + frac if len(frac) == 3 else head + "." + frac
    else:
        text = s
    try:
        return float(text) or None
    except ValueError:
        return None


def currency_of(sign):
    sign = str(sign or "").strip().upper()
    return SIGNS.get(sign, sign)


def prices_in(text):
    """Every (value, currency, position) that looks like a price in a piece of text."""
    found = []
    for m in PRICE.finditer(text or ""):
        value = number(m["n1"] or m["n2"])
        if value and 0.1 <= value <= 1_000_000:
            found.append((value, currency_of(m["s1"] or m["s2"]), m.start()))
    return found


def text_price(text):
    """Best guess of the real price inside page text: skip 'was / save / -20%' numbers and
    prefer a price written next to words like 'price', 'from', 'buy', 'cart'."""
    best = None
    for value, cur, pos in prices_in(text):
        if BAD_BEFORE.search(text[max(0, pos - 16):pos]):
            continue
        near = text[max(0, pos - 60):pos].lower()
        key = (0 if re.search(r"price|from|only|buy|now|pay|total|cart", near) else 1, pos)
        if best is None or key < best[0]:
            best = (key, (value, cur))
    return best[1] if best else None


def card_price(text):
    """Product cards often show 'old price, discount, new price': the lowest of the first three."""
    found = [(v, c) for v, c, pos in prices_in(text)
             if not BAD_BEFORE.search(text[max(0, pos - 16):pos])][:3]
    return min(found) if found else None


def canonical(url):
    """Same page, same address: no tracking parameters, no www, no fragment."""
    u = urlparse(url.strip())
    host = (u.hostname or "").lower().removeprefix("www.")
    port = f":{u.port}" if u.port else ""
    query = urlencode([(k, v) for k, v in parse_qsl(u.query) if not TRACKING.match(k)])
    return urlunparse((u.scheme.lower(), host + port, u.path.rstrip("/") or "/", "", query, ""))


def site_of(url):
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    return next((s for s in SITES if host == s or host.endswith("." + s)), host)


def find_duration(text):
    text = text or ""
    m = re.search(r"\b(\d{1,3})\s?-?\s?(days?|weeks?|months?|mos?|years?|yrs?)\b", text, re.I)
    if m:
        unit = m[2].lower()
        unit = ("day" if unit.startswith("d") else "week" if unit.startswith("w") else
                "year" if unit.startswith("y") else "month")
        n = int(m[1])
        return f"{n} {unit}{'' if n == 1 else 's'}"
    low = text.lower()
    if "lifetime" in low:
        return "lifetime"
    if re.search(r"\b(annual|yearly)\b", low):
        return "12 months"
    if re.search(r"\bmonthly\b", low):
        return "1 month"
    return None


def kind_of(text):
    low = text.lower()
    return ("Account" if "account" in low else
            "Top up" if re.search(r"top.?up|recharge", low) else
            "Gift card / Key" if re.search(r"gift|\bkey\b|\bcode\b", low) else
            "Subscription" if re.search(r"subscri|month|year|premium|plus|\bpro\b", low)
            else "Other")


def relevant(text, names):
    low = text.lower()
    return any(n in low or all(t in low for t in n.split()) for n in names)


def names_for(service):
    return ALIASES.get(service) or [service.lower().rstrip("+")]


def new_offer(url, title_text, site, how, price=None):
    return {"url": url, "title": " ".join(str(title_text).split())[:90], "site": site,
            "price": price, "how": how, "variants": 1, "stock": True,
            "duration": find_duration(f"{title_text} {url}"), "type": kind_of(f"{title_text} {url}")}


def parse(result, site, names):
    """One web-search result -> an offer, or None if it is not a product page of this service."""
    try:
        url = canonical(result.get("href", ""))
        host = (urlparse(url).hostname or "")
    except ValueError:
        return None
    if not url.startswith("http") or SKIP.search(url):
        return None
    if site and not (host == site or host.endswith("." + site)):
        return None
    heading = result.get("title", "")
    if not relevant(f"{heading} {url}", names):
        return None
    offer = new_offer(url, heading, site or site_of(url), "search preview")
    found = card_price(f"{heading} {result.get('body', '')}")
    offer["price"] = found
    return offer


def cards_to_offers(shop, cards, names):
    offers = []
    for c in cards or []:
        heading, href = c.get("title", ""), c.get("href", "")
        if not heading or not relevant(heading, names) or SKIP.search(href):
            continue
        try:
            url = canonical(href)
        except ValueError:
            continue
        offers.append(new_offer(url, heading, shop, "shop search page, verify",
                                card_price(c.get("text", ""))))
    return offers


def ld_scan(node, acc):
    """Walk the page's product data (JSON-LD): prices, currency and stock."""
    if isinstance(node, list):
        for item in node:
            ld_scan(item, acc)
    elif isinstance(node, dict):
        kind = str(node.get("priceType", ""))
        if not re.search(r"list|strike|msrp|srp", kind, re.I):
            value = number(node.get("lowPrice") or node.get("price") or "")
            if value and node.get("priceCurrency"):
                acc["prices"].append((value, currency_of(node["priceCurrency"])))
        stock = str(node.get("availability", ""))
        if re.search(r"OutOfStock|SoldOut|Discontinued", stock, re.I):
            acc["oos"] = True
        for item in node.values():
            if isinstance(item, (list, dict)):
                ld_scan(item, acc)


def read_page(offer, page):
    """Step 2: take the real price from the page itself."""
    if page.get("title"):
        offer["title"] = " ".join(page["title"].split())[:90]
    acc = {"prices": [], "oos": False}
    for block in page.get("ld", []):
        try:
            ld_scan(json.loads(block), acc)
        except ValueError:
            pass
    text = page.get("text", "")
    distinct = sorted({round(v, 2) for v, _ in acc["prices"]})
    meta, micro = page.get("meta") or ["", ""], page.get("micro") or ["", ""]
    if acc["prices"]:
        offer["price"], offer["how"] = min(acc["prices"]), "product data"
        offer["variants"] = max(len(distinct), 1)
    elif number(meta[0]) and meta[1]:
        offer["price"], offer["how"] = (number(meta[0]), currency_of(meta[1])), "product data"
    elif number(micro[0]) and micro[1]:
        offer["price"], offer["how"] = (number(micro[0]), currency_of(micro[1])), "product data"
    else:
        found = next((p for p in (text_price(s) for s in page.get("prices", [])) if p), None)
        if found:
            offer["price"], offer["how"] = found, "price on page"
        else:
            found = text_price(text)
            if found:
                offer["price"], offer["how"] = found, "page text, verify"
    offer["stock"] = not (acc["oos"] or OUT_OF_STOCK.search(text[:1500]))
    offer["duration"] = (find_duration(offer["title"]) or find_duration(offer["url"])
                         or find_duration(text[:800]) or offer["duration"])


def convert(price, currency, rates):
    """rates are per 1 USD. Returns None when it cannot convert."""
    if not price:
        return None
    amount, source = price
    if source == currency:
        return amount
    if source in rates and currency in rates:
        return amount / rates[source] * rates[currency]
    return None


def months_of(duration):
    m = re.match(r"(\d+) (day|week|month|year)s?$", duration or "")
    if not m:
        return None
    n, unit = int(m[1]), m[2]
    return n * {"day": 1 / 30, "week": 7 / 30, "month": 1, "year": 12}[unit] or None


def per_month(o):
    months = months_of(o.get("duration"))
    if not months or o.get("value") is None or o.get("variants", 1) > 1:
        return None  # several options on one page: we cannot know which price is which
    return o["value"] / months


# ---------- Step 1: collect candidate pages ----------
def search_text(query, max_results):
    from ddgs import DDGS
    last = None
    for attempt in range(3):  # search engines rate-limit: wait a little and try again
        try:
            return DDGS(timeout=12).text(query, max_results=max_results)
        except Exception as e:
            last = e
            time.sleep(1.5 * (attempt + 1) + random.random())
    raise last


def build_queries(service, kind, deep):
    word = WORDS[kind]
    queries = [(s, f"{service} {word} site:{s}") for s in SITES]
    web = [f"buy {service} {word} cheap", f"{service} {word} best price",
           f"{service} 1 month price shop", f"{service} 12 months deal",
           f"cheapest {service} {word} online store", f"{service} {word} price comparison"]
    if deep:
        queries += [(s, f"buy {service} cheap site:{s}") for s in SITES]
        web += [f"{service} 3 months price", f"{service} lifetime {word}", f"{service} {word} reseller",
                f"{service} {word} Morocco price MAD", f"{service} abonnement pas cher",
                f"{service} prix pas cher achat", f"{service} اشتراك رخيص"]
    return queries + [(None, q) for q in web]


def collect(service, kind, deep):
    """Web search (many angles) + the search pages of the main shops."""
    names = names_for(service)
    queries = build_queries(service, kind, deep)
    found, failed = {}, 0
    pool = ThreadPoolExecutor(max_workers=3)

    def one(site, query):
        time.sleep(random.uniform(0.1, 0.6))
        rows = search_text(query, 8 if site else 20)
        return [o for o in (parse(r, site, names) for r in rows) if o]

    try:
        jobs = [pool.submit(one, *q) for q in queries]
        for done, job in enumerate(as_completed(jobs), 1):
            try:
                for o in job.result():
                    found.setdefault(o["url"], o)
            except Exception:
                failed += 1
            progress("Searching", done, len(jobs))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    per_site, cap = (7, 140) if deep else (4, 70)
    seen, offers = Counter(), []
    for o in sorted(found.values(), key=lambda o: o["site"] not in SITES):  # known shops first
        seen[o["site"]] += 1
        if seen[o["site"]] <= per_site:
            offers.append(o)
    return offers[:cap], failed


# ---------- Step 2: open the pages in a sandboxed browser ----------
def browse(jobs, limit, on_page):
    """Run browser_worker.py as a normal user. on_page(page_dict) is called as pages arrive."""
    chromium = shutil.which("chromium") or shutil.which("chromium-browser")
    user = os.environ.get("SUDO_USER")
    user = user if user and user != "root" else "nobody"
    with open(os.path.join(os.path.dirname(__file__), "browser_worker.py"), encoding="utf-8") as f:
        code = f.read()
    with tempfile.TemporaryDirectory() as home:
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": home, "LANG": "C.UTF-8"}
        cmd = [venv_python(), "-c", code]
        if is_root():  # last resort: never let the browser run as root
            shutil.chown(home, user=user)
            os.chmod(home, 0o700)
            cmd = ["runuser", "-u", user, "--", "env", f"HOME={home}"] + cmd
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, cwd=home, env=env)
        killer = threading.Timer(limit + 40, proc.kill)
        killer.start()
        try:
            proc.stdin.write(json.dumps({"chromium": chromium, "limit": limit, "jobs": jobs}))
            proc.stdin.close()
            for line in proc.stdout:
                try:
                    on_page(json.loads(line))
                except (ValueError, KeyError, TypeError):
                    continue
            return proc.wait() == 0
        except KeyboardInterrupt:
            proc.kill()
            raise
        finally:
            killer.cancel()


def enrich(offers, service, deep):
    """Visit shop search pages and every candidate page; merge what the pages really show."""
    names = names_for(service)
    by_url = {o["url"]: o for o in offers}
    jobs = [{"url": u, "mode": "product"} for u in by_url]
    for shop, template in SHOP_SEARCH.items():
        jobs.append({"url": template.format(q=quote_plus(service)), "mode": "listing", "shop": shop})
    with ThreadPoolExecutor(max_workers=16) as pool:  # refuse private / local addresses
        checks = list(pool.map(lambda j: safe_public_url(j["url"]), jobs))
    jobs = [j for j, good in zip(jobs, checks) if good]
    if not jobs:
        warn("No page could be checked (no internet?). Showing search previews only.")
        return
    shops = {j["url"]: j.get("shop") for j in jobs}
    done = [0]
    total = len(jobs)
    progress("Checking", 0, total)

    def on_page(page):
        done[0] += 1
        if page.get("mode") == "listing":
            for o in cards_to_offers(shops.get(page["url"]) or site_of(page["url"]),
                                     page.get("cards"), names):
                by_url.setdefault(o["url"], o)
        elif page["url"] in by_url and page.get("status", 0) and page["status"] < 400:
            read_page(by_url[page["url"]], page)
        progress("Checking", done[0], total)

    limit = 330 if deep else 200
    if not browse(jobs, limit, on_page):
        warn("The browser stopped early. Some prices come only from search previews. "
             "If this repeats: sudo apt install chromium")
    offers[:] = list(by_url.values())


# ---------- Showing and saving results ----------
def pick(heading, items):
    print(f"\n{B}{heading}{X}")
    for i, item in enumerate(items, 1):
        end = "\n" if i % 3 == 0 or i == len(items) else ""
        print(f"  {G}[{i:>2}]{X} {item:<22}", end=end)
    while True:
        c = input(f"{B}Number (0 = back): {X}").strip()
        if c == "0":
            return None
        if c.isdigit() and 1 <= int(c) <= len(items):
            return items[int(c) - 1]


def shown_price(o, currency):
    if o["value"] is not None:
        return f"{o['value']:.2f} {currency}"
    if o["price"]:
        return f"{o['price'][0]:.2f} {o['price'][1]} (original)"
    return "no price"


def print_offer(i, o, currency):
    flags = []
    if o.get("low"):
        flags.append(f"{R}very low price: check carefully{X}")
    if not o.get("stock", True):
        flags.append(f"{Y}out of stock{X}")
    if o.get("variants", 1) > 1:
        flags.append(f"{Y}several options on the page{X}")
    if o["site"] not in SITES:
        flags.append(f"{Y}unknown shop{X}")
    print(f"\n{B}{i:>2}) {shown_price(o, currency)}{X}  {o['duration'] or 'duration not shown'}"
          f"  |  {o['type']}  |  {o['site']}" + (f"  {D}[{o['how']}]{X}" if o["how"] else ""))
    print(f"    {o['title']}")
    print(f"    {C}{o['url']}{X}")
    if flags:
        print("    " + "  ".join(flags))


def safe_cell(text):
    """A spreadsheet runs any cell that starts with = + - @ as a formula: neutralise that."""
    text = str(text)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def save_csv(offers, service, currency):
    folder = os.path.join(user_home(), "Downloads", "Nyxen-Store")
    _mkdir(folder)
    name = re.sub(r"[^A-Za-z0-9]+", "_", service).strip("_") or "offers"
    path = os.path.join(folder, time.strftime(f"{name}_%Y%m%d_%H%M%S.csv"))
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["price", "currency", "original_price", "duration", "type", "shop", "title",
                    "url", "source"])
        for o in offers:
            orig = f"{o['price'][0]:.2f} {o['price'][1]}" if o["price"] else ""
            w.writerow([f"{o['value']:.2f}" if o["value"] is not None else "", currency, orig,
                        o["duration"] or "", o["type"], o["site"], safe_cell(o["title"]),
                        o["url"], o["how"]])
    os.chmod(path, 0o600)
    return path


def rank(offers, currency, rates):
    for o in offers:
        o["value"] = convert(o["price"], currency, rates)
        o["low"] = False
    priced = sorted((o for o in offers if o["value"] is not None), key=lambda o: o["value"])
    if len(priced) >= 5:  # a price far under the middle of the market is a warning sign
        middle = statistics.median(o["value"] for o in priced)
        for o in priced:
            o["low"] = o["value"] < 0.35 * middle
    others = [o for o in offers if o["value"] is None and o["price"]]
    return priced, others


def digital_store():
    if not (ensure_pip("ddgs", "ddgs") and ensure_pip("playwright", "playwright")
            and ensure_tools({"chromium": "chromium"})):
        return
    warn("Compare with the official price. Resold or shared accounts can be banned or taken "
         "back: never give your own password to a seller.")
    service = pick("Digital services", SERVICES + ["Other (type the name)"])
    if not service:
        return "back"
    if service.startswith("Other"):
        service = input(f"{B}Service name: {X}").strip()
        if not service:
            return "back"
    kind = pick("What do you want?", TYPES)
    currency = kind and pick("Currency", CURRENCIES)
    depth = currency and pick("How deep?", ["Normal (about 2 min)", "Deep (about 5 min)"])
    if not depth:
        return "back"
    deep = depth.startswith("Deep")
    try:
        rates = http_json("https://open.er-api.com/v6/latest/USD")["rates"]
    except Exception:
        rates = {}
        warn("Exchange rates unavailable: prices stay in their original currency.")

    started = time.time()
    step(f"Searching {service} on {len(SITES)} marketplaces and the web...")
    offers, failed = collect(service, kind, deep)
    if failed:
        note(f"{failed} searches got no answer (rate limit). The rest is complete.")
    if not offers:
        fail(f"Nothing found for {service}. Try 'Any', 'Deep', or again in a few minutes.")
        return
    step(f"Opening {len(offers)} pages in a safe browser to read the real prices...")
    enrich(offers, service, deep)
    if kind != "Any":
        offers = [o for o in offers if o["type"] in (kind, "Other")]
    priced, others = rank(offers, currency, rates)
    elapsed = int(time.time() - started)
    if not priced and not others:
        fail("Pages were found but none showed a readable price (blocked or login needed).")
        return
    title(f"{service}: {len(priced) + len(others)} priced offers on "
          f"{len({o['site'] for o in priced + others})} sites  ({elapsed}s)")
    for name, count in Counter(o["type"] for o in priced + others).items():
        note(f"  {name}: {count}")
    if not ask_yes_no("\nShow the offers ?"):
        return "back"

    shown, page_size, shown_count = priced + others, 15, 0
    in_stock = [o for o in priced if o.get("stock", True) and not o.get("low")]
    monthly = [o for o in in_stock if per_month(o) is not None]
    print()
    if in_stock:
        ok(f"Lowest price: {in_stock[0]['value']:.2f} {currency} at {in_stock[0]['site']}")
    if monthly:
        best = min(monthly, key=per_month)
        ok(f"Best per month: {per_month(best):.2f} {currency} at {best['site']}")
    show_next = True
    while True:
        if show_next:
            chunk = shown[shown_count:shown_count + page_size]
            for i, o in enumerate(chunk, shown_count + 1):
                print_offer(i, o, currency)
            shown_count += len(chunk)
            print(f"\n{Y}Confirm price, region and type on the site before paying. "
                  f"A very low price is often a scam.{X}")
        show_next = False
        more = "m = more, " if shown_count < len(shown) else ""
        c = input(f"\n{B}Number = open it, {more}s = save CSV, 0 = back : {X}").strip().lower()
        if c in ("0", ""):
            return "back"
        if c == "s":
            ok(f"Saved: {save_csv(shown, service, currency)}")
        elif c == "m" and shown_count < len(shown):
            show_next = True
        elif c.isdigit() and 1 <= int(c) <= len(shown):
            if not open_in_browser(shown[int(c) - 1]["url"]):
                fail("Could not open the browser. Copy the link above.")
