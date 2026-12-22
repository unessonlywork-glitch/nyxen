"""Runs as a normal user (never root) in a throw-away browser. It opens pages and prints what
they show, one JSON per line.  Input on stdin (JSON):
  {"chromium": path or null, "limit": seconds, "jobs": [{"url": ..., "mode": "product"|"listing"}]}
Safety: no downloads, no images/video/fonts, only http(s), and any address that points to this
computer or to the home network is refused (a search result must never reach your router)."""
import asyncio
import ipaddress
import json
import re
import sys
from urllib.parse import urlparse

from playwright.async_api import async_playwright

USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0 Safari/537.36")
BLOCKED = ("image", "media", "font")
ACCEPT = re.compile(r"^\s*(accept( all)?( cookies)?|allow all( cookies)?|i agree|agree|got it|"
                    r"tout accepter|accepter)\s*$", re.I)

PRODUCT_JS = r"""() => {
  const val = (e) => ((e && (e.content || e.getAttribute('content') || e.innerText
                              || e.textContent)) || '').toString().trim();
  const mp = document.querySelector('meta[property="product:price:amount"],' +
      'meta[property="og:price:amount"],meta[itemprop="price"]');
  const mc = document.querySelector('meta[property="product:price:currency"],' +
      'meta[property="og:price:currency"],meta[itemprop="priceCurrency"]');
  const ip = document.querySelector('[itemprop="price"]');
  const ic = document.querySelector('[itemprop="priceCurrency"]');
  return {
    title: (document.querySelector('h1')?.innerText || document.title || '').trim(),
    final: location.href,
    ld: [...document.querySelectorAll('script[type="application/ld+json"]')]
        .map(s => s.textContent).slice(0, 10),
    meta: [val(mp), val(mc)],
    micro: [val(ip), val(ic)],
    prices: [...document.querySelectorAll('[class*="price" i],[id*="price" i],[data-price]')]
        .slice(0, 15).map(e => (e.getAttribute('data-price') || e.innerText || '')
        .trim().replace(/\s+/g, ' ').slice(0, 60)).filter(Boolean),
    text: (document.querySelector('main') || document.body).innerText.slice(0, 6000)
  };
}"""

LISTING_JS = r"""() => {
  const PRICE = /(?:[$€£₽₺]|USD|EUR|GBP|MAD|DH)\s?\d|\d\s?(?:[$€£₽₺]|USD|EUR|GBP|MAD|DH)\b/i;
  const out = [], seen = new Set();
  for (const a of document.querySelectorAll('a[href]')) {
    let box = a, text = '';
    for (let i = 0; i < 4 && box; i++, box = box.parentElement) {
      const t = (box.innerText || '').trim();
      if (PRICE.test(t) && t.length < 500) { text = t; break; }
    }
    if (!text || !/^https?:/.test(a.href) || seen.has(a.href)) continue;
    seen.add(a.href);
    const lines = text.split('\n').map(l => l.trim()).filter(Boolean);
    const title = (a.getAttribute('title') || a.querySelector('img')?.alt ||
                   lines.find(l => l.length > 8 && !PRICE.test(l)) || '').trim();
    out.push({href: a.href, title: title.slice(0, 120),
              text: text.replace(/\s+/g, ' ').slice(0, 300)});
    if (out.length >= 60) break;
  }
  return {cards: out, final: location.href};
}"""


async def main():
    job = json.loads(sys.stdin.read())
    cache = {}

    async def public(host):
        if host in cache:
            return cache[host]
        good = False
        try:
            try:
                ips = [ipaddress.ip_address(host)]
            except ValueError:
                infos = await asyncio.get_running_loop().getaddrinfo(host, None)
                ips = [ipaddress.ip_address(i[4][0].split("%")[0]) for i in infos]
            good = bool(ips) and all(ip.is_global for ip in ips)
        except Exception:
            good = False
        cache[host] = good
        return good

    async with async_playwright() as p:
        options = {"headless": True,
                   "args": ["--disable-extensions", "--mute-audio", "--no-first-run"]}
        if job.get("chromium"):
            options["executable_path"] = job["chromium"]
        browser = await p.chromium.launch(**options)
        context = await browser.new_context(locale="en-US", user_agent=USER_AGENT,
                                            accept_downloads=False, service_workers="block",
                                            viewport={"width": 1280, "height": 900})

        async def guard(route):
            request = route.request
            parts = urlparse(request.url)
            if (request.resource_type in BLOCKED or parts.scheme not in ("http", "https")
                    or not await public(parts.hostname or "")):
                await route.abort()
            else:
                await route.continue_()

        await context.route("**/*", guard)
        slots = asyncio.Semaphore(6)

        async def visit(item):
            url, mode = item["url"], item.get("mode", "product")
            out = {"url": url, "mode": mode}
            async with slots:
                page = await context.new_page()
                try:
                    response = await page.goto(url, wait_until="domcontentloaded", timeout=25000)
                    await page.wait_for_timeout(1200)
                    try:
                        await page.get_by_role("button", name=ACCEPT).first.click(timeout=1200)
                    except Exception:
                        pass
                    if mode == "listing":
                        for _ in range(2):  # lazy lists load while scrolling
                            await page.mouse.wheel(0, 1800)
                            await page.wait_for_timeout(900)
                        await page.wait_for_timeout(1200)
                    else:
                        await page.wait_for_timeout(2000)  # let prices load
                    out["status"] = response.status if response else 0
                    if response and response.status < 400:
                        out.update(await page.evaluate(LISTING_JS if mode == "listing"
                                                       else PRODUCT_JS))
                except Exception:
                    pass
                finally:
                    try:
                        await page.close()
                    except Exception:
                        pass
            print(json.dumps(out), flush=True)

        tasks = [asyncio.create_task(visit(j)) for j in job["jobs"]]
        _, pending = await asyncio.wait(tasks, timeout=float(job.get("limit", 240)))
        for t in pending:
            t.cancel()
        await browser.close()


asyncio.run(main())
