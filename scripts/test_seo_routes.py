"""
SEO route checks for the Next.js app (frontend/). Standard library only.

Run against a running server, for example:
    npm run build && npm run start          (in frontend/, with NEXT_PUBLIC_SITE_URL set)
    python scripts/test_seo_routes.py --base http://127.0.0.1:3000 --site-url https://mvmntdesign.com

Checks:
  1. Every route in ROUTES returns 200 with a self-canonical (canonical == SITE_URL + path).
  2. An unknown slug returns 404 and is noindex.
  3. /robots.txt has the exact Host and Sitemap lines for SITE_URL and does not disallow the whole site
     (production, the default), or is a single * group that disallows all (--preview).
  4. /sitemap.xml lists only SITE_URL hosts and includes every route in ROUTES.
  5. Every route's FAQPage JSON-LD matches its visible FAQ exactly (homepage must have one).
  6. Every route has exactly one H1 and a unique <title> and meta description.
  7. Every title is at most 60 characters, every description at most 155, and no H1 ends on a dangling word.
  8. Every route in SERVICE_ROUTES names a service and a place (Canberra or Sydney) in its description.
  9. A request for DUPLICATE_HOST is served (200, no redirect) until the domain cutover (S13).
 10. No sitemap entry for a route in ROUTES carries a lastmod (the app has no real edit date for them).
 11. /llms.txt is 200 and links every route in ROUTES at SITE_URL with that page's meta description.
 12. Production robots.txt has exactly one group each for * and every AI crawler in AI_CRAWLERS,
     each naming only that agent, with the same rules and CONTENT_SIGNAL, and no other group.
Exit code 0 on pass, 1 on any failure.
"""

import argparse
import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

# Add each planned page here when its route ships.
ROUTES = [
    "/",
    "/web-design-canberra",
    "/medical-practice-website-design",
    "/branding-canberra",
    "/shopify-developer",
    "/pricing",
    "/work",
    "/privacy",
]
# Routes with no FAQ by design (portfolio and compliance pages): they must carry no FAQPage node.
NO_FAQ_ROUTES = {"/work", "/privacy"}
UNKNOWN = "/does-not-exist-xyz"
TITLE_MAX = 60
DESC_MAX = 155
# An H1 that ends on one of these words is an unfinished phrase (for example "Bespoke design for").
DANGLING = {"for", "of", "to", "with", "and", "the", "a"}
# Service and pricing pages: the description must say what the studio does and where.
SERVICE_ROUTES = [
    "/",
    "/web-design-canberra",
    "/medical-practice-website-design",
    "/branding-canberra",
    "/shopify-developer",
    "/pricing",
]
SERVICE_WORDS = ("web design", "website", "brand", "shopify")
PLACES = ("Canberra", "Sydney")
# The Vercel production alias serves the same app and must not redirect yet: the Shopify app
# URLs, the vercel.app Search Console property and possibly the Sanity preview still use it.
# Its redirect to SITE_URL is a domain cutover step (S13 in NOTES-for-Jimmy.md).
DUPLICATE_HOST = "mvmnt-designs.vercel.app"

# Must match frontend/app/robots.ts.
CONTENT_SIGNAL = "search=yes, ai-input=yes, ai-train=yes"
AI_CRAWLERS = [
    "GPTBot",
    "OAI-SearchBot",
    "ChatGPT-User",
    "ClaudeBot",
    "Claude-SearchBot",
    "Claude-User",
    "Google-Extended",
    "PerplexityBot",
    "Perplexity-User",
    "Applebot-Extended",
    "CCBot",
    "Meta-ExternalAgent",
]


def fetch(url: str) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"User-Agent": "seo-route-check"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_redirect(url: str, host: str) -> tuple[int, str | None]:
    """Status and Location for url sent with a Host header, without following redirects."""
    headers = {"User-Agent": "seo-route-check", "Host": host}
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=30) as r:
            return r.status, r.headers.get("Location")
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Location")


def canonical_of(doc: str) -> str | None:
    for tag in re.findall(r"<link[^>]+>", doc):
        if re.search(r'rel="canonical"', tag):
            m = re.search(r'href="([^"]+)"', tag)
            return html.unescape(m.group(1)) if m else None
    return None


def norm(u: str) -> str:
    return u.rstrip("/") or u


def jsonld_nodes(doc: str) -> list[dict]:
    nodes: list[dict] = []
    for raw in re.findall(
        r'<script type="application/ld\+json"[^>]*>(.*?)</script>', doc, re.S
    ):
        data = json.loads(raw)
        nodes.extend(data.get("@graph", [data]) if isinstance(data, dict) else data)
    return nodes


def visible_faqs(doc: str) -> list[tuple[str, str]]:
    section = re.search(r'<section[^>]*id="questions".*?</section>', doc, re.S)
    if not section:
        return []
    pairs = re.findall(
        r"<summary[^>]*>(.*?)</summary>\s*<p[^>]*>(.*?)</p>", section.group(0), re.S
    )
    strip = lambda s: html.unescape(re.sub(r"<[^>]+>|<!-- -->", "", s)).strip()
    return [(strip(q), strip(a)) for q, a in pairs]


def robots_groups(text: str) -> list[dict]:
    """Groups as RFC 9309 reads them: consecutive User-Agent lines share the rules that follow."""
    groups: list[dict] = []
    for line in text.splitlines():
        key, _, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            if not groups or groups[-1]["rules"]:
                groups.append({"agents": [], "rules": []})
            groups[-1]["agents"].append(value)
        elif key in ("allow", "disallow", "content-signal") and groups:
            groups[-1]["rules"].append(f"{key}: {value}")
    return groups


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:3000")
    ap.add_argument("--site-url", default="https://mvmntdesign.com")
    ap.add_argument(
        "--preview",
        action="store_true",
        help="the server is a preview or local non-production build (robots must disallow all)",
    )
    args = ap.parse_args()
    base, site = args.base.rstrip("/"), args.site_url.rstrip("/")
    failures: list[str] = []

    def check(ok: bool, msg: str) -> None:
        print(f"  [{'PASS' if ok else 'FAIL'}] {msg}")
        if not ok:
            failures.append(msg)

    print("1. Routes return 200 with a self-canonical")
    docs: dict[str, str] = {}
    for path in ROUTES:
        status, doc = fetch(base + path)
        docs[path] = doc
        canon = canonical_of(doc)
        check(status == 200, f"{path} status {status}")
        check(
            canon is not None and norm(canon) == norm(site + path),
            f"{path} canonical {canon}",
        )

    print("2. Unknown slug is a real 404")
    status, doc = fetch(base + UNKNOWN)
    check(status == 404, f"{UNKNOWN} status {status}")
    check(
        re.search(r'<meta name="robots" content="noindex', doc) is not None,
        f"{UNKNOWN} is noindex",
    )

    print("3. robots.txt")
    status, robots = fetch(base + "/robots.txt")
    check(status == 200, f"/robots.txt status {status}")
    disallow_all = re.search(r"^Disallow: /\s*$", robots, re.M) is not None
    if args.preview:
        check(
            robots_groups(robots) == [{"agents": ["*"], "rules": ["disallow: /"]}],
            "preview robots is one * group that disallows the whole site",
        )
    else:
        check(not disallow_all, "production robots does not disallow the whole site")
        check(
            re.search(rf"^Sitemap: {re.escape(site)}/sitemap\.xml$", robots, re.M)
            is not None,
            "robots Sitemap line is SITE_URL/sitemap.xml",
        )
        check(
            re.search(rf"^Host: {re.escape(site)}$", robots, re.M) is not None,
            "robots Host line is SITE_URL",
        )
        check(
            "Disallow: /api/" in robots and "Disallow: /studio/" in robots,
            "robots disallows /api/ and /studio/",
        )

    print("4. sitemap.xml")
    status, sm = fetch(base + "/sitemap.xml")
    locs = re.findall(r"<loc>(.*?)</loc>", sm)
    check(
        status == 200 and len(locs) > 0,
        f"/sitemap.xml status {status}, {len(locs)} URLs",
    )
    origin = urllib.parse.urlsplit(site)[:2]
    check(
        all(urllib.parse.urlsplit(loc)[:2] == origin for loc in locs),
        "every sitemap URL is on SITE_URL's scheme and host",
    )
    for path in ROUTES:
        check(
            any(norm(loc) == norm(site + path) for loc in locs), f"sitemap lists {path}"
        )

    print("5. FAQ JSON-LD matches the visible FAQ")
    for path, doc in docs.items():
        faq_nodes = [n for n in jsonld_nodes(doc) if n.get("@type") == "FAQPage"]
        if path in NO_FAQ_ROUTES:
            check(len(faq_nodes) == 0, f"{path} has no FAQPage node (found {len(faq_nodes)})")
            continue
        check(
            len(faq_nodes) == 1, f"{path} has one FAQPage node (found {len(faq_nodes)})"
        )
        if faq_nodes:
            ld = [
                (q["name"], q["acceptedAnswer"]["text"])
                for q in faq_nodes[0]["mainEntity"]
            ]
            vis = visible_faqs(doc)
            check(len(vis) > 0, f"{path} visible FAQ found ({len(vis)} items)")
            check(ld == vis, f"{path} FAQPage questions/answers equal the visible FAQ")

    print("6. One H1, unique title and description")
    titles: dict[str, str] = {}
    descs: dict[str, str] = {}
    for path, doc in docs.items():
        h1s = re.findall(r"<h1[\s>]", doc)
        check(len(h1s) == 1, f"{path} has one H1 (found {len(h1s)})")
        t = re.search(r"<title>(.*?)</title>", doc, re.S)
        d = re.search(r'<meta name="description" content="([^"]*)"', doc)
        check(t is not None, f"{path} has a <title>")
        check(d is not None, f"{path} has a meta description")
        if t:
            titles.setdefault(html.unescape(t.group(1)), path)
        if d:
            descs.setdefault(html.unescape(d.group(1)), path)
    check(len(titles) == len(docs), f"titles unique ({len(titles)}/{len(docs)})")
    check(len(descs) == len(docs), f"descriptions unique ({len(descs)}/{len(docs)})")

    print("7. Title and description length, complete H1")
    for path, doc in docs.items():
        t = re.search(r"<title>(.*?)</title>", doc, re.S)
        d = re.search(r'<meta name="description" content="([^"]*)"', doc)
        tl = len(html.unescape(t.group(1))) if t else 0
        dl = len(html.unescape(d.group(1))) if d else 0
        check(0 < tl <= TITLE_MAX, f"{path} title is {tl} characters (max {TITLE_MAX})")
        check(
            0 < dl <= DESC_MAX,
            f"{path} description is {dl} characters (max {DESC_MAX})",
        )
        h1 = re.search(r"<h1[^>]*>(.*?)</h1>", doc, re.S)
        text = re.sub(r"<!-- -->|<[^>]+>", " ", h1.group(1)) if h1 else ""
        text = " ".join(html.unescape(text).split())
        last = text.lower().rstrip(".").rsplit(" ", 1)[-1] if text else ""
        check(
            bool(text) and last not in DANGLING,
            f"{path} H1 is a complete phrase: {text!r}",
        )

    meta: dict[str, str] = {}
    for path, doc in docs.items():
        d = re.search(r'<meta name="description" content="([^"]*)"', doc)
        meta[path] = html.unescape(d.group(1)) if d else ""

    print("8. Service pages name a service and a place")
    for path in SERVICE_ROUTES:
        desc = meta.get(path, "")
        check(
            any(w in desc.lower() for w in SERVICE_WORDS),
            f"{path} description names a service: {desc!r}",
        )
        check(
            any(p in desc for p in PLACES),
            f"{path} description names Canberra or Sydney",
        )

    print("9. Duplicate host is served, not redirected, before the domain cutover")
    for path in ("/", "/pricing?ref=check"):
        status, loc = fetch_redirect(base + path, DUPLICATE_HOST)
        check(
            status == 200 and loc is None,
            f"{DUPLICATE_HOST}{path} status {status}, Location {loc}",
        )

    print("10. Sitemap carries no build-time lastmod")
    for block in re.findall(r"<url>(.*?)</url>", sm, re.S):
        loc = re.search(r"<loc>(.*?)</loc>", block)
        if loc and any(norm(loc.group(1)) == norm(site + p) for p in ROUTES):
            check("<lastmod>" not in block, f"{loc.group(1)} has no lastmod")

    print("11. llms.txt")
    status, llms = fetch(base + "/llms.txt")
    check(
        status == 200 and llms.startswith("# MVMNT Design\n"),
        f"/llms.txt status {status} with the H1 '# MVMNT Design'",
    )
    links = {
        norm(u): d.strip()
        for u, d in re.findall(r"^- \[[^\]]+\]\(([^)]+)\): (.+)$", llms, re.M)
    }
    for path in ROUTES:
        check(
            links.get(norm(site + path)) == meta.get(path),
            f"/llms.txt links {path} with its meta description",
        )

    print("12. robots.txt AI crawlers")
    if args.preview:
        print("  [INFO] preview robots; AI crawler groups not expected")
    else:
        groups = robots_groups(robots)
        rules = sorted(
            [
                "allow: /",
                "disallow: /api/",
                "disallow: /studio/",
                f"content-signal: {CONTENT_SIGNAL}",
            ]
        )
        for ua in ["*", *AI_CRAWLERS]:
            mine = [g for g in groups if ua in g["agents"]]
            check(
                len(mine) == 1
                and mine[0]["agents"] == [ua]
                and sorted(mine[0]["rules"]) == rules,
                f"robots has one group for {ua} alone, with the shared rules and the signal",
            )
        check(
            len(groups) == 1 + len(AI_CRAWLERS),
            f"robots has {len(groups)} groups, expected {1 + len(AI_CRAWLERS)}",
        )

    print(f"\n{'PASS' if not failures else 'FAIL'}: {len(failures)} failure(s)")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
