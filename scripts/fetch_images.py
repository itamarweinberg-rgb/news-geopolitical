"""Pick a freely licensed Wikimedia Commons photo for each story that has an `img` query.

Results go to images.json keyed by "<date>|<topic>", with an 800px copy saved under img/.
Existing entries are kept, so each story is resolved once. When a reviewer rejects a photo,
they delete its entry and add its title to images-rejected.json; the next run then picks the
next candidate for that story.
"""
import html, json, os, re, time, urllib.parse, urllib.request

API = "https://commons.wikimedia.org/w/api.php"
UA = {"User-Agent": "news-geopolitical-briefing/1.0 (github.com/itamarweinberg-rgb/news-geopolitical)"}
BAD_TITLE = re.compile(r"damaged|collision|restaurant|map|flag|logo|coat of arms|emblem|diagram|chart|locator|svg|seal of", re.I)
OK_LICENSE = re.compile(r"^(cc0|cc by(-sa)? [\d.]+|public domain|pd)", re.I)


def get(url):
    # Commons sometimes throttles or times out; retry a few times before giving up.
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return r.read()
        except Exception as e:
            if attempt == 3:
                raise
            print("retry", url[:80], e)
            time.sleep(5 * (attempt + 1))


def strip(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def candidates(query):
    params = {
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
        "gsrsearch": f"filetype:bitmap {query}", "gsrlimit": 20,
        "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 800,
    }
    # Long metadata is split over several responses ("continue"); without following it,
    # most results come back with no imageinfo and would be skipped.
    found, cont = {}, {}
    for _ in range(8):
        # An overloaded search answers HTTP 200 with an "error" body: wait and ask again.
        for attempt in range(5):
            data = json.loads(get(API + "?" + urllib.parse.urlencode({**params, **cont})))
            if "error" not in data:
                break
            print("  Commons API error:", data["error"].get("code"))
            if attempt == 4:
                raise RuntimeError(f"Commons API: {data['error'].get('code')}")
            time.sleep(8 * (attempt + 1))
        for pid, p in data.get("query", {}).get("pages", {}).items():
            found.setdefault(pid, {}).update(p)
        # A "gsroffset" would only bring further search results, which are not needed.
        cont = data.get("continue", {})
        time.sleep(1)
        if "iistart" not in cont and "iicontinue" not in cont:
            break
    pages = sorted(found.values(), key=lambda p: p.get("index", 99))
    print(f"  {query!r}: {len(pages)} results, {sum('imageinfo' in p for p in pages)} with info")
    for p in pages:
        ii = (p.get("imageinfo") or [{}])[0]
        meta = ii.get("extmetadata", {})
        lic = strip(meta.get("LicenseShortName", {}).get("value"))
        if ii.get("mime") != "image/jpeg" or BAD_TITLE.search(p["title"]):
            continue
        if ii.get("width", 0) < 1000 or not 0.45 <= ii["height"] / ii["width"] <= 1.0:
            continue
        if not OK_LICENSE.match(lic) or re.search(r"\bNC\b|\bND\b", lic):
            continue
        yield {
            "thumb": ii["thumburl"], "page": ii["descriptionurl"], "license": lic,
            "credit": strip(meta.get("Artist", {}).get("value"))[:80] or "Wikimedia Commons",
            "title": p["title"].removeprefix("File:"),
        }


def main():
    briefings = json.load(open("briefings.json", encoding="utf-8"))["briefings"]
    images = json.load(open("images.json", encoding="utf-8")) if os.path.exists("images.json") else {}
    rejected = json.load(open("images-rejected.json", encoding="utf-8")) if os.path.exists("images-rejected.json") else {}
    os.makedirs("img", exist_ok=True)
    for b in briefings:
        for s in b["stories"]:
            key = f"{b['date']}|{s['topic']}"
            if not s.get("img") or key in images:
                continue
            # `img` is a list of {"q": English Commons query, "he": short Hebrew caption},
            # tried in order; the caption of the query that matched is kept.
            opts = s["img"] if isinstance(s["img"], list) else [{"q": q} for q in s["img"].split(";")]
            # Besides this story's own rejects, "*|<topic>" holds photos rejected for a topic on every day.
            skip = set(rejected.get(key, [])) | set(rejected.get(f"*|{s['topic']}", []))
            # One story failing must not lose the photos already found for the others.
            try:
                pick = next(({**c, "he": o.get("he", "")} for o in opts for c in candidates(o["q"].strip())
                             if c["title"] not in skip), None)
                print(key, "->", pick and pick["title"])
                if not pick:
                    continue
                path = f"img/{b['date']}-{s['topic']}.jpg"
                data = get(pick.pop("thumb"))
            except Exception as e:
                print(key, "failed:", e)
                continue
            with open(path, "wb") as f:
                f.write(data)
            # Hidden on the site until the morning routine looks at it and drops "pending".
            images[key] = {"src": path, **pick, "pending": True}
    with open("images.json", "w", encoding="utf-8") as f:
        json.dump(images, f, ensure_ascii=False, indent=1)


main()
