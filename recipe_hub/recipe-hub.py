#!/usr/bin/env python3
"""
recipe-hub.py — Standalone open-source Recipe Hub API server.
Zero external dependencies (Python 3 stdlib only).

Open providers:
  - TheMealDB (official free public JSON API)
  - Mealie (optional self-hosted, MEALIE_URL + MEALIE_TOKEN)
  - Tandoor (optional self-hosted, TANDOOR_URL + TANDOOR_TOKEN)
  - User-initiated JSON-LD URL import (SSRF-safe, public http/https URLs only)
"""

import concurrent.futures
import html
import ipaddress
import json
import os
import random
import re
import socket
import threading
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("RECIPE_HUB_PORT", "8775"))
FAV_FILE = os.environ.get("RECIPE_HUB_FAV_FILE", "/var/lib/recipe-hub/favorites.json")
MEALIE_URL = os.environ.get("MEALIE_URL", "").rstrip("/")
MEALIE_TOKEN = os.environ.get("MEALIE_TOKEN", "").strip()
TANDOOR_URL = os.environ.get("TANDOOR_URL", "").rstrip("/")
TANDOOR_TOKEN = os.environ.get("TANDOOR_TOKEN", "").strip()
UA = "HomeAssistant-RecipeHub/1.1"
MEALDB_BASE = "https://www.themealdb.com/api/json/v1/1"

_fav_lock = threading.Lock()

UNIT_WORDS = (
    r"kg|mg|g|ml|cl|dl|l|EL|TL|Esslöffel|Teelöffel|Msp\.?|Messerspitze|Prise[n]?|"
    r"Bund|Bündel|Stück|Stk\.?|St\.?|Scheibe[n]?|Zehe[n]?|Zweig[e]?|Blatt|Blätter|"
    r"Packung|Päckchen|Pck\.?|Pkt\.?|Dose[n]?|Glas|Gläser|Becher|Tasse[n]?|Kugel[n]?|"
    r"Knolle[n]?|Stange[n]?|Spritzer|Schuss|Handvoll|Portion(?:en)?|cm|mm|"
    r"cup[s]?|tbsp|tsp|oz|lb[s]?|clove[s]?|pinch|can[s]?|slice[s]?|piece[s]?"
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


def strip_tags(s):
    if not s:
        return ""
    s = re.sub(r"<br\s*/?>", "\n", str(s), flags=re.I)
    s = re.sub(r"</p\s*>", "\n\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(re.sub(r"[ \t]+", " ", s)).strip()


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


def parse_iso_duration_min(val):
    if not val:
        return None
    if isinstance(val, (int, float)):
        return int(val)
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?", str(val))
    if not m:
        return None
    total = int(m.group(1) or 0) * 1440 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)
    return total if total > 0 else None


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
                if item.get("@type") == "HowToSection" and isinstance(item.get("itemListElement"), list):
                    name = strip_tags(item.get("name", ""))
                    if name:
                        steps.append(f"## {name}")
                    steps.extend(normalize_instructions(item["itemListElement"]))
                else:
                    txt = strip_tags(item.get("text") or item.get("name") or "")
                    if txt:
                        steps.append(txt)
    return steps


def normalize_image(img):
    if isinstance(img, str):
        return img
    if isinstance(img, list) and img:
        return normalize_image(img[0])
    if isinstance(img, dict):
        return img.get("url") or img.get("contentUrl") or ""
    return ""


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


def is_safe_public_url(url):
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host in ("localhost", "localhost.localdomain"):
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
        return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)
    except Exception:
        return False


def http_get_text(url, headers=None, timeout=10):
    hdrs = {"User-Agent": UA, **(headers or {})}
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(2_000_000).decode("utf-8", "ignore"), r.geturl()


def http_get_json(url, headers=None, timeout=10):
    txt, _ = http_get_text(url, headers, timeout)
    return json.loads(txt)


def configured_sources():
    out = [{"id": "themealdb", "label": "TheMealDB"}]
    if MEALIE_URL:
        out.append({"id": "mealie", "label": "Mealie"})
    if TANDOOR_URL:
        out.append({"id": "tandoor", "label": "Tandoor"})
    return out


def format_mealdb_summary(m):
    return {
        "source": "themealdb",
        "sourceLabel": "TheMealDB",
        "id": str(m.get("idMeal", "")),
        "title": m.get("strMeal", ""),
        "subtitle": " · ".join(x for x in (m.get("strCategory"), m.get("strArea")) if x),
        "image": m.get("strMealThumb") or "",
        "url": m.get("strSource") or "",
        "totalTime": None,
        "rating": None,
        "votes": 0,
    }


def search_themealdb(q, limit=16):
    data = http_get_json(f"{MEALDB_BASE}/search.php?s={urllib.parse.quote(q)}")
    return [format_mealdb_summary(m) for m in (data.get("meals") or [])[:limit]]


def search_mealie(q, limit=16):
    if not MEALIE_URL:
        return []
    hdrs = {"Authorization": f"Bearer {MEALIE_TOKEN}"} if MEALIE_TOKEN else {}
    qs = urllib.parse.urlencode({"search": q, "perPage": limit})
    data = http_get_json(f"{MEALIE_URL}/api/recipes?{qs}", hdrs)
    out = []
    for r in data.get("items") or []:
        slug = r.get("slug") or r.get("id")
        rid = r.get("id")
        img = f"{MEALIE_URL}/api/media/recipes/{rid}/images/min-original.webp" if rid and r.get("image") else ""
        out.append({
            "source": "mealie",
            "sourceLabel": "Mealie",
            "id": str(slug),
            "title": r.get("name", ""),
            "subtitle": r.get("description") or "Mealie",
            "image": img,
            "url": f"{MEALIE_URL}/g/home/r/{slug}",
            "totalTime": parse_iso_duration_min(r.get("totalTime")),
            "rating": r.get("rating") or None,
            "votes": 0,
        })
    return out


def search_tandoor(q, limit=16):
    if not TANDOOR_URL:
        return []
    hdrs = {"Authorization": f"Bearer {TANDOOR_TOKEN}"} if TANDOOR_TOKEN else {}
    qs = urllib.parse.urlencode({"query": q, "page_size": limit})
    data = http_get_json(f"{TANDOOR_URL}/api/recipe/?{qs}", hdrs)
    out = []
    for r in data.get("results") or []:
        rid = r.get("id")
        out.append({
            "source": "tandoor",
            "sourceLabel": "Tandoor",
            "id": str(rid),
            "title": r.get("name", ""),
            "subtitle": r.get("description") or "Tandoor",
            "image": r.get("image") or "",
            "url": f"{TANDOOR_URL}/view/recipe/{rid}",
            "totalTime": (r.get("working_time") or 0) + (r.get("waiting_time") or 0) or None,
            "rating": r.get("rating") or None,
            "votes": 0,
        })
    return out


def do_search(q, source="all", limit=24):
    tasks = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        if source in ("all", "themealdb"):
            tasks["themealdb"] = ex.submit(search_themealdb, q, limit)
        if source in ("all", "mealie") and MEALIE_URL:
            tasks["mealie"] = ex.submit(search_mealie, q, limit)
        if source in ("all", "tandoor") and TANDOOR_URL:
            tasks["tandoor"] = ex.submit(search_tandoor, q, limit)
        buckets, errors = {}, {}
        for k, fut in tasks.items():
            try:
                buckets[k] = fut.result(timeout=10)
            except Exception as exc:
                buckets[k] = []
                errors[k] = str(exc)[:120]
    results = []
    if source == "all":
        order = ["mealie", "tandoor", "themealdb"]
        for i in range(max((len(v) for v in buckets.values()), default=0)):
            for k in order:
                if i < len(buckets.get(k, [])):
                    results.append(buckets[k][i])
    else:
        results = buckets.get(source, [])
    return {"query": q, "source": source, "count": len(results[:limit]), "results": results[:limit], "errors": errors}


def do_random(source="all"):
    if source == "favorites":
        favs = load_favorites()
        if not favs:
            raise ValueError("No favorites saved yet")
        return random.choice(favs)
    picks = ["themealdb"]
    if MEALIE_URL:
        picks.append("mealie")
    if TANDOOR_URL:
        picks.append("tandoor")
    chosen = source if source in picks else random.choice(picks)
    if chosen == "themealdb":
        meals = http_get_json(f"{MEALDB_BASE}/random.php").get("meals") or []
        if not meals:
            raise ValueError("No recipe returned by TheMealDB")
        return format_mealdb_summary(meals[0])
    items = do_search("", chosen, 25).get("results") or []
    if not items:
        raise ValueError(f"No recipes found in {chosen}")
    return random.choice(items)


def do_import_url(url):
    if not is_safe_public_url(url):
        raise ValueError("URL must be a public http(s) address")
    page_html, final_url = http_get_text(url, timeout=12)
    if not is_safe_public_url(final_url):
        raise ValueError("Redirected to non-public address")
    rec = extract_jsonld_recipe(page_html)
    if not rec:
        raise ValueError("No schema.org/Recipe JSON-LD found on this page")
    items = [p for i in (rec.get("recipeIngredient") or []) if (p := parse_ingredient_line(i))]
    serv_raw = rec.get("recipeYield")
    if isinstance(serv_raw, list) and serv_raw:
        serv_raw = serv_raw[0]
    m = re.search(r"(\d+)", str(serv_raw or ""))
    prep = parse_iso_duration_min(rec.get("prepTime"))
    cook = parse_iso_duration_min(rec.get("cookTime"))
    total = parse_iso_duration_min(rec.get("totalTime")) or ((prep or 0) + (cook or 0) or None)
    host = urllib.parse.urlparse(url).hostname or "Web"
    return {
        "source": "url",
        "sourceLabel": host.replace("www.", ""),
        "id": url,
        "title": strip_tags(rec.get("name", "")),
        "subtitle": strip_tags(rec.get("description", ""))[:180],
        "image": normalize_image(rec.get("image")),
        "url": url,
        "servings": int(m.group(1)) if m else 4,
        "prepTime": prep,
        "cookTime": cook,
        "totalTime": total,
        "difficulty": None,
        "rating": None,
        "votes": 0,
        "kcal": None,
        "ingredientGroups": [{"header": "", "items": items}],
        "instructions": normalize_instructions(rec.get("recipeInstructions", [])),
    }


def do_recipe(source, rid):
    if source == "themealdb":
        if not re.match(r"^\d+$", str(rid)):
            raise ValueError("Invalid TheMealDB ID")
        meals = http_get_json(f"{MEALDB_BASE}/lookup.php?i={rid}").get("meals") or []
        if not meals:
            raise ValueError("Recipe not found")
        m = meals[0]
        items = []
        for i in range(1, 21):
            name = (m.get(f"strIngredient{i}") or "").strip()
            meas = (m.get(f"strMeasure{i}") or "").strip()
            if name and (p := parse_ingredient_line(f"{meas} {name}".strip())):
                items.append(p)
        return {
            "source": "themealdb",
            "sourceLabel": "TheMealDB",
            "id": str(m.get("idMeal", "")),
            "title": m.get("strMeal", ""),
            "subtitle": " · ".join(x for x in (m.get("strCategory"), m.get("strArea")) if x),
            "image": m.get("strMealThumb") or "",
            "url": m.get("strSource") or m.get("strYoutube") or "",
            "servings": 4,
            "prepTime": None,
            "cookTime": None,
            "totalTime": None,
            "difficulty": None,
            "rating": None,
            "votes": 0,
            "kcal": None,
            "ingredientGroups": [{"header": "", "items": items}],
            "instructions": normalize_instructions(m.get("strInstructions") or ""),
        }
    if source == "url":
        return do_import_url(rid)
    if source == "mealie":
        if not MEALIE_URL:
            raise ValueError("Mealie is not configured")
        hdrs = {"Authorization": f"Bearer {MEALIE_TOKEN}"} if MEALIE_TOKEN else {}
        r = http_get_json(f"{MEALIE_URL}/api/recipes/{urllib.parse.quote(rid)}", hdrs)
        items = [p for ing in (r.get("recipeIngredient") or []) if (p := parse_ingredient_line(ing.get("display") or ing.get("note") or ing.get("originalText") or ""))]
        steps = [strip_tags(st.get("text") or "") for st in (r.get("recipeInstructions") or []) if strip_tags(st.get("text") or "")]
        img = f"{MEALIE_URL}/api/media/recipes/{r['id']}/images/original.webp" if r.get("id") and r.get("image") else ""
        return {
            "source": "mealie", "sourceLabel": "Mealie", "id": str(r.get("slug") or rid),
            "title": r.get("name", ""), "subtitle": r.get("description", ""), "image": img,
            "url": f"{MEALIE_URL}/g/home/r/{r.get('slug') or rid}",
            "servings": int(r.get("recipeYield") or 4) if str(r.get("recipeYield") or "").isdigit() else 4,
            "prepTime": parse_iso_duration_min(r.get("prepTime")),
            "cookTime": parse_iso_duration_min(r.get("performTime")),
            "totalTime": parse_iso_duration_min(r.get("totalTime")),
            "difficulty": None, "rating": r.get("rating") or None, "votes": 0, "kcal": None,
            "ingredientGroups": [{"header": "", "items": items}], "instructions": steps,
        }
    if source == "tandoor":
        if not TANDOOR_URL:
            raise ValueError("Tandoor is not configured")
        if not re.match(r"^\d+$", str(rid)):
            raise ValueError("Invalid Tandoor ID")
        hdrs = {"Authorization": f"Bearer {TANDOOR_TOKEN}"} if TANDOOR_TOKEN else {}
        r = http_get_json(f"{TANDOOR_URL}/api/recipe/{rid}/", hdrs)
        groups, steps = [], []
        for st in r.get("steps") or []:
            if st.get("name"):
                steps.append(f"## {st['name']}")
            if st.get("instruction"):
                steps.append(strip_tags(st["instruction"]))
            items = []
            for ing in st.get("ingredients") or []:
                amt = ing.get("amount")
                amt_txt = ""
                if amt:
                    f = float(amt)
                    amt_txt = str(int(f)) if f.is_integer() else str(round(f, 2)).replace(".", ",")
                items.append({
                    "amount": amt_txt,
                    "unit": (ing.get("unit") or {}).get("name", ""),
                    "name": (ing.get("food") or {}).get("name", "") + (f" ({ing['note']})" if ing.get("note") else ""),
                })
            if items:
                groups.append({"header": st.get("name") or "", "items": items})
        return {
            "source": "tandoor", "sourceLabel": "Tandoor", "id": str(rid),
            "title": r.get("name", ""), "subtitle": r.get("description", ""), "image": r.get("image") or "",
            "url": f"{TANDOOR_URL}/view/recipe/{rid}", "servings": int(r.get("servings") or 4),
            "prepTime": r.get("working_time") or None, "cookTime": r.get("waiting_time") or None,
            "totalTime": (r.get("working_time") or 0) + (r.get("waiting_time") or 0) or None,
            "difficulty": None, "rating": r.get("rating") or None, "votes": 0, "kcal": None,
            "ingredientGroups": groups or [{"header": "", "items": []}], "instructions": steps,
        }
    raise ValueError(f"Unknown source: {source}")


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
                self._send(200, {"ok": True, "sources": configured_sources(), "favorites": len(load_favorites())})
            elif parsed.path == "/sources":
                self._send(200, {"sources": configured_sources()})
            elif parsed.path == "/search":
                q = (qs.get("q") or [""])[0].strip()
                source = (qs.get("source") or ["all"])[0].strip().lower()
                limit = min(40, max(1, int((qs.get("limit") or ["24"])[0])))
                if source == "favorites":
                    favs = load_favorites()
                    if q:
                        terms = [w.lower() for w in q.split() if w.strip()]
                        favs = [x for x in favs if all(t in x.get("title", "").lower() for t in terms)]
                    self._send(200, {"query": q, "source": "favorites", "count": len(favs), "results": favs, "errors": {}})
                else:
                    self._send(200, do_search(q, source, limit))
            elif parsed.path == "/random":
                source = (qs.get("source") or ["all"])[0].strip().lower()
                self._send(200, {"result": do_random(source)})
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
        try:
            length = min(65536, int(self.headers.get("Content-Length", "0")))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if parsed.path == "/favorites":
                self._send(200, toggle_favorite(body))
            elif parsed.path == "/import":
                self._send(200, do_import_url(str(body.get("url") or "").strip()))
            else:
                self._send(404, {"error": "not found"})
        except Exception as exc:
            self._send(400, {"error": str(exc)[:240]})

    def log_message(self, fmt, *args):
        pass


def main():
    os.makedirs(os.path.dirname(FAV_FILE), exist_ok=True)
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"recipe-hub listening on 0.0.0.0:{PORT}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
