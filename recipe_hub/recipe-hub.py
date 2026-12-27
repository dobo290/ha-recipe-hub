#!/usr/bin/env python3
"""
recipe-hub.py — Fast, zero-dependency multi-source German recipe aggregator
Sources: Chefkoch (JSON API v2), WMF (sitemap + JSON-LD),
         Emmi kocht einfach (WP REST + JSON-LD), Gaumenfreundin (WP REST + JSON-LD).
Also persists local favorites in /var/lib/recipe-hub/favorites.json.
"""

import concurrent.futures
import gzip
import html
import json
import os
import random
import re
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("RECIPE_HUB_PORT", "8775"))
FAV_FILE = os.environ.get("RECIPE_HUB_FAV_FILE", "/var/lib/recipe-hub/favorites.json")
UA = "Mozilla/5.0 (compatible; HomeAssistant-RecipeHub/1.0)"

ALLOWED_HOSTS = {
    "wmf": "https://www.wmf.com/de/de/rezepte/",
    "emmi": "https://emmikochteinfach.de/",
    "gaumen": "https://www.gaumenfreundin.de/",
}

_cache = {}
_cache_lock = threading.Lock()
_wmf_index = []  # [{"id": url, "title": str, "url": str, "hay": str}]
_wmf_updated = 0.0
_fav_lock = threading.Lock()


def _cache_get(key, ttl):
    with _cache_lock:
        item = _cache.get(key)
        if item and (time.time() - item[0]) < ttl:
            return item[1]
    return None


def _cache_set(key, val):
    with _cache_lock:
        if len(_cache) > 500:
            oldest = sorted(_cache.items(), key=lambda kv: kv[1][0])[:100]
            for k, _ in oldest:
                _cache.pop(k, None)
        _cache[key] = (time.time(), val)


def http_get(url, timeout=10):
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return raw.decode("utf-8", "ignore")


def strip_tags(s):
    if not s:
        return ""
    s = re.sub(r"<br\s*/?>", "\n", str(s), flags=re.I)
    s = re.sub(r"</p\s*>", "\n\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(re.sub(r"[ \t]+", " ", s)).strip()


def fold_umlauts(s):
    return (
        s.lower()
        .replace("ä", "ae")
        .replace("ö", "oe")
        .replace("ü", "ue")
        .replace("ß", "ss")
    )


def parse_iso_duration_min(val):
    if not val:
        return None
    if isinstance(val, (int, float)):
        return int(val)
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?", str(val))
    if not m:
        return None
    days = int(m.group(1) or 0)
    hours = int(m.group(2) or 0)
    mins = int(m.group(3) or 0)
    total = days * 1440 + hours * 60 + mins
    return total if total > 0 else None


def extract_jsonld_recipe(page_html):
    blocks = re.findall(
        r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        page_html,
        re.S | re.I,
    )
    for raw in blocks:
        try:
            data = json.loads(raw.strip())
        except Exception:
            continue
        items = (
            data
            if isinstance(data, list)
            else (list(data.get("@graph", [])) if isinstance(data, dict) and "@graph" in data else [data])
        )
        for obj in items:
            if not isinstance(obj, dict):
                continue
            t = obj.get("@type", "")
            if t == "Recipe" or (isinstance(t, list) and "Recipe" in t):
                return obj
    return None


def normalize_image(img):
    if isinstance(img, str):
        return img
    if isinstance(img, list) and img:
        return normalize_image(img[0])
    if isinstance(img, dict):
        return img.get("url") or img.get("contentUrl") or ""
    return ""


def normalize_instructions(inst):
    steps = []
    if isinstance(inst, str):
        for p in re.split(r"\n{1,}", strip_tags(inst)):
            p = p.strip()
            if p:
                steps.append(p)
        return steps
    if isinstance(inst, list):
        for item in inst:
            if isinstance(item, str):
                t = strip_tags(item)
                if t:
                    steps.append(t)
            elif isinstance(item, dict):
                t = item.get("@type", "")
                if t == "HowToSection" and isinstance(item.get("itemListElement"), list):
                    name = strip_tags(item.get("name", ""))
                    if name:
                        steps.append(f"## {name}")
                    steps.extend(normalize_instructions(item["itemListElement"]))
                else:
                    txt = strip_tags(item.get("text") or item.get("name") or "")
                    if txt:
                        steps.append(txt)
    return steps


def ck_img(rec, fmt="crop-420x280"):
    tpl = rec.get("previewImageUrlTemplate") or ""
    if tpl and "<format>" in tpl:
        return tpl.replace("<format>", fmt)
    return ""


# ============================================================ WMF Index
def refresh_wmf_index():
    global _wmf_index, _wmf_updated
    try:
        sm = http_get("https://www.wmf.com/media/sitemap/sitemap_de.xml", timeout=15)
        urls = sorted(
            set(
                re.findall(
                    r"<loc>(https://www\.wmf\.com/de/de/rezepte/[a-z0-9-]+-\d+\.html)</loc>",
                    sm,
                )
            )
        )
        idx = []
        for u in urls:
            slug = u.rsplit("/", 1)[-1]
            slug = re.sub(r"-\d+\.html$", "", slug)
            title = slug.replace("-", " ").strip()
            title = title[:1].upper() + title[1:]
            title = (
                title.replace(" mit ", " mit ")
                .replace(" und ", " und ")
                .replace(" im ", " im ")
                .replace(" in ", " in ")
                .replace(" aus ", " aus ")
                .replace(" der ", " der ")
                .replace(" die ", " die ")
                .replace(" das ", " das ")
            )
            idx.append({"id": u, "title": title, "url": u, "hay": fold_umlauts(title)})
        if idx:
            _wmf_index = idx
            _wmf_updated = time.time()
    except Exception as exc:
        print("WMF index error:", exc, flush=True)


def wmf_loop():
    while True:
        refresh_wmf_index()
        time.sleep(24 * 3600)


# ============================================================ Searches
def search_chefkoch(q, limit=12):
    qs = urllib.parse.urlencode({"query": q or "", "limit": limit, "order": 0})
    data = json.loads(http_get(f"https://api.chefkoch.de/v2/recipes?{qs}", timeout=8))
    out = []
    for item in data.get("results", []):
        r = item.get("recipe", {})
        if not r.get("id"):
            continue
        rating_obj = r.get("rating") or {}
        out.append({
            "source": "chefkoch",
            "sourceLabel": "Chefkoch",
            "id": str(r["id"]),
            "title": r.get("title", ""),
            "subtitle": r.get("subtitle", ""),
            "image": ck_img(r, "crop-420x280"),
            "url": r.get("siteUrl", ""),
            "totalTime": r.get("totalTime") or r.get("preparationTime"),
            "rating": round(rating_obj.get("rating", 0), 1) if rating_obj.get("rating") else None,
            "votes": rating_obj.get("numVotes") or 0,
            "difficulty": r.get("difficulty"),
        })
    return out


def search_wmf(q, limit=8):
    if not _wmf_index:
        return []
    if not q:
        picks = _wmf_index[:limit]
    else:
        terms = [fold_umlauts(w) for w in q.split() if w.strip()]
        picks = [e for e in _wmf_index if all(t in e["hay"] for t in terms)][:limit]
    return [
        {
            "source": "wmf",
            "sourceLabel": "WMF",
            "id": e["id"],
            "title": e["title"],
            "subtitle": "WMF Rezeptwelt",
            "image": "",
            "url": e["url"],
            "totalTime": None,
            "rating": None,
            "votes": 0,
            "difficulty": None,
        }
        for e in picks
    ]


def search_wp(source, label, base_url, q, limit=6):
    if not q:
        url = f"{base_url}/wp-json/wp/v2/posts?per_page={limit}&_embed=wp:featuredmedia"
    else:
        url = f"{base_url}/wp-json/wp/v2/posts?search={urllib.parse.quote(q)}&per_page={limit}&_embed=wp:featuredmedia"
    data = json.loads(http_get(url, timeout=8))
    out = []
    for p in data:
        link = p.get("link", "")
        if not link:
            continue
        title = strip_tags(p.get("title", {}).get("rendered", ""))
        img = ""
        try:
            fm = p.get("_embedded", {}).get("wp:featuredmedia", [])
            if fm:
                img = fm[0].get("media_details", {}).get("sizes", {}).get("medium", {}).get("source_url") or fm[0].get("source_url", "")
        except Exception:
            pass
        out.append({
            "source": source,
            "sourceLabel": label,
            "id": link,
            "title": title,
            "subtitle": label,
            "image": img,
            "url": link,
            "totalTime": None,
            "rating": None,
            "votes": 0,
            "difficulty": None,
        })
    return out


def do_search(q, source="all", limit=24):
    ck = f"s:{source}:{q.lower()}:{limit}"
    cached = _cache_get(ck, 600)
    if cached is not None:
        return cached

    tasks = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        if source in ("all", "chefkoch"):
            tasks["chefkoch"] = ex.submit(search_chefkoch, q, 14 if source == "all" else limit)
        if source in ("all", "wmf"):
            tasks["wmf"] = ex.submit(search_wmf, q, 8 if source == "all" else limit)
        if source in ("all", "emmi"):
            tasks["emmi"] = ex.submit(search_wp, "emmi", "Emmi kocht einfach", "https://emmikochteinfach.de", q, 6 if source == "all" else limit)
        if source in ("all", "gaumen"):
            tasks["gaumen"] = ex.submit(search_wp, "gaumen", "Gaumenfreundin", "https://www.gaumenfreundin.de", q, 6 if source == "all" else limit)

        results = []
        errors = {}
        buckets = {}
        for k, fut in tasks.items():
            try:
                buckets[k] = fut.result(timeout=10)
            except Exception as exc:
                buckets[k] = []
                errors[k] = str(exc)[:100]

        # Interleave nicely when searching 'all' so every source appears near the top
        if source == "all":
            order = ["chefkoch", "wmf", "emmi", "gaumen"]
            for i in range(max((len(v) for v in buckets.values()), default=0)):
                for k in order:
                    lst = buckets.get(k, [])
                    if i < len(lst):
                        results.append(lst[i])
        else:
            results = buckets.get(source, [])

    payload = {"query": q, "source": source, "count": len(results), "results": results[:limit], "errors": errors}
    _cache_set(ck, payload)
    return payload


# ============================================================ Recipe Detail
def get_chefkoch_detail(rid):
    if not re.match(r"^\d+$", str(rid)):
        raise ValueError("Invalid Chefkoch ID")
    r = json.loads(http_get(f"https://api.chefkoch.de/v2/recipes/{rid}", timeout=10))
    groups = []
    for g in r.get("ingredientGroups", []):
        items = []
        for ing in g.get("ingredients", []):
            amt = ing.get("amount")
            unit = (ing.get("unit") or "").strip()
            name = (ing.get("name") or "").strip()
            amt_txt = ""
            if amt and amt != 0:
                amt_txt = str(int(amt)) if float(amt).is_integer() else str(round(float(amt), 2)).replace(".", ",")
            items.append({"amount": amt_txt, "unit": unit, "name": name})
        groups.append({"header": g.get("header") or "", "items": items})

    rating_obj = r.get("rating") or {}
    return {
        "source": "chefkoch",
        "sourceLabel": "Chefkoch",
        "id": str(r["id"]),
        "title": r.get("title", ""),
        "subtitle": r.get("subtitle", ""),
        "image": ck_img(r, "crop-960x640"),
        "url": r.get("siteUrl", ""),
        "servings": r.get("servings") or 4,
        "prepTime": r.get("preparationTime") or None,
        "cookTime": r.get("cookingTime") or None,
        "totalTime": r.get("totalTime") or r.get("preparationTime") or None,
        "difficulty": r.get("difficulty"),
        "rating": round(rating_obj.get("rating", 0), 1) if rating_obj.get("rating") else None,
        "votes": rating_obj.get("numVotes") or 0,
        "kcal": r.get("kCalories") or None,
        "ingredientGroups": groups,
        "instructions": normalize_instructions(r.get("instructions", "")),
    }


UNIT_WORDS = (
    r"kg|mg|g|ml|cl|dl|l|EL|TL|Esslöffel|Teelöffel|Msp\.?|Messerspitze|Prise[n]?|"
    r"Bund|Bündel|Stück|Stk\.?|St\.?|Scheibe[n]?|Zehe[n]?|Zweig[e]?|Blatt|Blätter|"
    r"Packung|Päckchen|Pck\.?|Pkt\.?|Dose[n]?|Glas|Gläser|Becher|Tasse[n]?|Kugel[n]?|"
    r"Knolle[n]?|Stange[n]?|Spritzer|Schuss|Handvoll|Portion(?:en)?|cm|mm"
)

ING_RE = re.compile(
    r"^\s*"
    r"(?P<amt>(?:\d+\s+[½¼¾⅓⅔⅛]|\d+\s+\d+/\d+|\d+/\d+|[½¼¾⅓⅔⅛]|\d+(?:[.,]\d+)?(?:\s*[-–—]\s*\d+(?:[.,]\d+)?)?))"
    r"\s*"
    r"(?P<unit>(?:" + UNIT_WORDS + r")(?=\s|$|[.,]))?"
    r"\s*"
    r"(?P<name>.*)$",
    re.I,
)


def parse_ingredient_line(raw):
    text = strip_tags(raw)
    if not text:
        return None
    m = ING_RE.match(text)
    if not m or not (m.group("name") or "").strip():
        return {"amount": "", "unit": "", "name": text}
    return {
        "amount": m.group("amt").strip(),
        "unit": (m.group("unit") or "").strip(),
        "name": m.group("name").strip(),
    }


def get_jsonld_detail(source, label, url):
    prefix = ALLOWED_HOSTS.get(source)
    if not prefix or not url.startswith(prefix):
        raise ValueError("URL not allowed for source")
    page_html = http_get(url, timeout=12)
    rec = extract_jsonld_recipe(page_html)
    if not rec:
        raise ValueError("Kein schema.org/Recipe auf dieser Seite gefunden")

    ing_raw = rec.get("recipeIngredient") or []
    items = [p for i in ing_raw if (p := parse_ingredient_line(i))]
    groups = [{"header": "", "items": items}]

    serv_raw = rec.get("recipeYield")
    serv = 4
    if isinstance(serv_raw, list) and serv_raw:
        serv_raw = serv_raw[0]
    m = re.search(r"(\d+)", str(serv_raw or ""))
    if m:
        serv = int(m.group(1))

    rating_val = None
    votes = 0
    ag = rec.get("aggregateRating") or {}
    if isinstance(ag, dict) and ag.get("ratingValue"):
        try:
            rating_val = round(float(str(ag["ratingValue"]).replace(",", ".")), 1)
            votes = int(ag.get("ratingCount") or ag.get("reviewCount") or 0)
        except Exception:
            pass

    kcal = None
    nut = rec.get("nutrition") or {}
    if isinstance(nut, dict) and nut.get("calories"):
        mc = re.search(r"(\d+)", str(nut["calories"]))
        if mc:
            kcal = int(mc.group(1))

    prep = parse_iso_duration_min(rec.get("prepTime"))
    cook = parse_iso_duration_min(rec.get("cookTime"))
    total = parse_iso_duration_min(rec.get("totalTime")) or ((prep or 0) + (cook or 0) or None)

    return {
        "source": source,
        "sourceLabel": label,
        "id": url,
        "title": strip_tags(rec.get("name", "")),
        "subtitle": strip_tags(rec.get("description", ""))[:180],
        "image": normalize_image(rec.get("image")),
        "url": url,
        "servings": serv,
        "prepTime": prep,
        "cookTime": cook,
        "totalTime": total,
        "difficulty": None,
        "rating": rating_val,
        "votes": votes,
        "kcal": kcal,
        "ingredientGroups": groups,
        "instructions": normalize_instructions(rec.get("recipeInstructions", [])),
    }


def do_recipe(source, rid):
    ck = f"r:{source}:{rid}"
    cached = _cache_get(ck, 3600)
    if cached is not None:
        return cached
    if source == "chefkoch":
        out = get_chefkoch_detail(rid)
    elif source == "wmf":
        out = get_jsonld_detail("wmf", "WMF", rid)
    elif source == "emmi":
        out = get_jsonld_detail("emmi", "Emmi kocht einfach", rid)
    elif source == "gaumen":
        out = get_jsonld_detail("gaumen", "Gaumenfreundin", rid)
    else:
        raise ValueError(f"Unknown source: {source}")
    _cache_set(ck, out)
    return out


# ============================================================ Favorites
def load_favorites():
    with _fav_lock:
        try:
            with open(FAV_FILE, encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except Exception:
            return []


def toggle_favorite(item):
    key = (item.get("source"), str(item.get("id")))
    if not key[0] or not key[1]:
        raise ValueError("Missing source/id")
    with _fav_lock:
        os.makedirs(os.path.dirname(FAV_FILE), exist_ok=True)
        try:
            with open(FAV_FILE, encoding="utf-8") as f:
                favs = json.load(f)
        except Exception:
            favs = []
        idx = next((i for i, x in enumerate(favs) if (x.get("source"), str(x.get("id"))) == key), None)
        if idx is not None:
            favs.pop(idx)
            saved = False
        else:
            favs.insert(0, {
                "source": item.get("source"),
                "sourceLabel": item.get("sourceLabel") or item.get("source"),
                "id": str(item.get("id")),
                "title": str(item.get("title", ""))[:160],
                "subtitle": str(item.get("subtitle", ""))[:180],
                "image": str(item.get("image", ""))[:400],
                "url": str(item.get("url", ""))[:400],
                "totalTime": item.get("totalTime"),
                "rating": item.get("rating"),
                "votes": item.get("votes", 0),
            })
            saved = True
        tmp = FAV_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(favs, f, ensure_ascii=False, indent=2)
        os.replace(tmp, FAV_FILE)
        return {"saved": saved, "favorites": favs}


RANDOM_TERMS = [
    "Pasta", "Suppe", "Curry", "Auflauf", "Salat", "Kuchen", "Brot",
    "Hähnchen", "Reis", "Eintopf", "Pfanne", "Fisch", "Kartoffel",
    "Vegetarisch", "Pizza", "Lasagne", "Bowl", "Dessert", "Gulasch", "Risotto",
]


def do_random(source="all"):
    if source == "favorites":
        favs = load_favorites()
        if not favs:
            raise ValueError("Noch keine Favoriten gespeichert")
        return random.choice(favs)
    pick_src = source
    if pick_src == "all":
        pick_src = random.choice(["chefkoch", "chefkoch", "wmf", "emmi", "gaumen"])
    if pick_src == "wmf" and _wmf_index:
        e = random.choice(_wmf_index)
        return {
            "source": "wmf",
            "sourceLabel": "WMF",
            "id": e["id"],
            "title": e["title"],
            "subtitle": "WMF Rezeptwelt",
            "image": "",
            "url": e["url"],
            "totalTime": None,
            "rating": None,
            "votes": 0,
        }
    term = random.choice(RANDOM_TERMS)
    if pick_src == "chefkoch":
        items = search_chefkoch(term, 20)
    elif pick_src == "emmi":
        items = search_wp("emmi", "Emmi kocht einfach", "https://emmikochteinfach.de", term, 10)
    elif pick_src == "gaumen":
        items = search_wp("gaumen", "Gaumenfreundin", "https://www.gaumenfreundin.de", term, 10)
    else:
        items = search_chefkoch(term, 20)
    if not items:
        items = search_chefkoch(term, 12)
    if not items:
        raise ValueError("Kein Zufallsrezept gefunden")
    return random.choice(items)


# ============================================================ HTTP Server
class Handler(BaseHTTPRequestHandler):
    def _send(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        try:
            if parsed.path in ("/health", "/"):
                self._send(200, {
                    "ok": True,
                    "wmf_indexed": len(_wmf_index),
                    "favorites": len(load_favorites()),
                })
            elif parsed.path == "/search":
                q = (qs.get("q") or [""])[0].strip()
                source = (qs.get("source") or ["all"])[0].strip().lower()
                limit = min(40, max(1, int((qs.get("limit") or ["24"])[0])))
                if source == "favorites":
                    favs = load_favorites()
                    if q:
                        terms = [fold_umlauts(w) for w in q.split() if w.strip()]
                        favs = [x for x in favs if all(t in fold_umlauts(x.get("title", "")) for t in terms)]
                    self._send(200, {"query": q, "source": "favorites", "count": len(favs), "results": favs, "errors": {}})
                else:
                    self._send(200, do_search(q, source, limit))
            elif parsed.path == "/random":
                source = (qs.get("source") or ["all"])[0].strip().lower()
                item = do_random(source)
                self._send(200, {"result": item})
            elif parsed.path == "/recipe":
                source = (qs.get("source") or [""])[0].strip().lower()
                rid = (qs.get("id") or [""])[0].strip()
                self._send(200, do_recipe(source, rid))
            elif parsed.path == "/favorites":
                self._send(200, {"favorites": load_favorites()})
            else:
                self._send(404, {"error": "not found"})
        except Exception as exc:
            self._send(500, {"error": str(exc)[:240]})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/favorites":
            self._send(404, {"error": "not found"})
            return
        try:
            length = min(65536, int(self.headers.get("Content-Length", "0")))
            raw = self.rfile.read(length)
            item = json.loads(raw.decode("utf-8"))
            self._send(200, toggle_favorite(item))
        except Exception as exc:
            self._send(400, {"error": str(exc)[:240]})

    def log_message(self, fmt, *args):
        pass


def main():
    os.makedirs(os.path.dirname(FAV_FILE), exist_ok=True)
    threading.Thread(target=wmf_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"recipe-hub listening on 0.0.0.0:{PORT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
