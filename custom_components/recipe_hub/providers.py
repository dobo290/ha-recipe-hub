"""Open recipe providers for Recipe Hub (TheMealDB, Mealie, Tandoor, JSON-LD URL)."""

from __future__ import annotations

import asyncio
import html
import ipaddress
import json
import random
import re
import socket
import urllib.parse
from typing import Any

import aiohttp

UA = "HomeAssistant-RecipeHub/1.1"
MEALDB_BASE = "https://www.themealdb.com/api/json/v1/1"
MAX_REDIRECTS = 5
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
MEALIE_SLUG_RE = re.compile(r"^[A-Za-z0-9_-]+$")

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


def strip_tags(s: Any) -> str:
    if not s:
        return ""
    txt = re.sub(r"<br\s*/?>", "\n", str(s), flags=re.I)
    txt = re.sub(r"</p\s*>", "\n\n", txt, flags=re.I)
    txt = re.sub(r"<[^>]+>", "", txt)
    return html.unescape(re.sub(r"[ \t]+", " ", txt)).strip()


def parse_ingredient_line(raw: Any) -> dict[str, str] | None:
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


def parse_iso_duration_min(val: Any) -> int | None:
    if not val:
        return None
    if isinstance(val, (int, float)):
        return int(val)
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?", str(val))
    if not m:
        return None
    total = int(m.group(1) or 0) * 1440 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)
    return total if total > 0 else None


def normalize_instructions(inst: Any) -> list[str]:
    steps: list[str] = []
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
                if item.get("@type") == "HowToSection" and isinstance(
                    item.get("itemListElement"), list
                ):
                    name = strip_tags(item.get("name", ""))
                    if name:
                        steps.append(f"## {name}")
                    steps.extend(normalize_instructions(item["itemListElement"]))
                else:
                    txt = strip_tags(item.get("text") or item.get("name") or "")
                    if txt:
                        steps.append(txt)
    return steps


def normalize_image(img: Any) -> str:
    if isinstance(img, str):
        return img
    if isinstance(img, list) and img:
        return normalize_image(img[0])
    if isinstance(img, dict):
        return str(img.get("url") or img.get("contentUrl") or "")
    return ""


def extract_jsonld_recipe(page_html: str) -> dict[str, Any] | None:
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
            else (
                list(data.get("@graph", []))
                if isinstance(data, dict) and "@graph" in data
                else [data]
            )
        )
        for obj in items:
            if not isinstance(obj, dict):
                continue
            t = obj.get("@type", "")
            if t == "Recipe" or (isinstance(t, list) and "Recipe" in t):
                return obj
    return None


def _is_safe_public_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host in ("localhost", "localhost.localdomain"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        return ip.is_global
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
                ip = ip.ipv4_mapped
            if not ip.is_global:
                return False
        return bool(infos)
    except Exception:
        return False


def _format_mealdb_detail(m: dict[str, Any]) -> dict[str, Any]:
    items = []
    for i in range(1, 21):
        name = (m.get(f"strIngredient{i}") or "").strip()
        meas = (m.get(f"strMeasure{i}") or "").strip()
        if not name:
            continue
        parsed = parse_ingredient_line(f"{meas} {name}".strip())
        if parsed:
            items.append(parsed)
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


def _format_mealdb_summary(m: dict[str, Any]) -> dict[str, Any]:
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


class RecipeProviders:
    """Async provider router with Mealie, Tandoor, TheMealDB, and JSON-LD URL import."""

    def __init__(self, session: aiohttp.ClientSession, config: dict[str, Any]) -> None:
        self._session = session
        self._mealie_url = (config.get("mealie_url") or "").rstrip("/")
        self._mealie_token = (config.get("mealie_token") or "").strip()
        self._tandoor_url = (config.get("tandoor_url") or "").rstrip("/")
        self._tandoor_token = (config.get("tandoor_token") or "").strip()

    def configured_sources(self) -> list[dict[str, str]]:
        out = [{"id": "themealdb", "label": "TheMealDB"}]
        if self._mealie_url:
            out.append({"id": "mealie", "label": "Mealie"})
        if self._tandoor_url:
            out.append({"id": "tandoor", "label": "Tandoor"})
        return out

    async def _get_json(
        self, url: str, headers: dict[str, str] | None = None
    ) -> Any:
        hdrs = {"User-Agent": UA, **(headers or {})}
        async with self._session.get(
            url, headers=hdrs, timeout=aiohttp.ClientTimeout(total=10)
        ) as resp:
            resp.raise_for_status()
            return await resp.json(content_type=None)

    async def search_themealdb(self, q: str, limit: int = 16) -> list[dict[str, Any]]:
        url = f"{MEALDB_BASE}/search.php?s={urllib.parse.quote(q)}"
        data = await self._get_json(url)
        meals = data.get("meals") or []
        return [_format_mealdb_summary(m) for m in meals[:limit]]

    async def search_mealie(self, q: str, limit: int = 16) -> list[dict[str, Any]]:
        if not self._mealie_url:
            return []
        hdrs = (
            {"Authorization": f"Bearer {self._mealie_token}"}
            if self._mealie_token
            else {}
        )
        qs = urllib.parse.urlencode({"search": q, "perPage": limit})
        data = await self._get_json(f"{self._mealie_url}/api/recipes?{qs}", hdrs)
        items = data.get("items") or []
        out = []
        for r in items:
            slug = r.get("slug") or r.get("id")
            rid = r.get("id")
            img = (
                f"{self._mealie_url}/api/media/recipes/{rid}/images/min-original.webp"
                if rid and r.get("image")
                else ""
            )
            out.append({
                "source": "mealie",
                "sourceLabel": "Mealie",
                "id": str(slug),
                "title": r.get("name", ""),
                "subtitle": r.get("description") or "Mealie",
                "image": img,
                "url": f"{self._mealie_url}/g/home/r/{slug}",
                "totalTime": parse_iso_duration_min(r.get("totalTime")),
                "rating": r.get("rating") or None,
                "votes": 0,
            })
        return out

    async def search_tandoor(self, q: str, limit: int = 16) -> list[dict[str, Any]]:
        if not self._tandoor_url:
            return []
        hdrs = (
            {"Authorization": f"Bearer {self._tandoor_token}"}
            if self._tandoor_token
            else {}
        )
        qs = urllib.parse.urlencode({"query": q, "page_size": limit})
        data = await self._get_json(f"{self._tandoor_url}/api/recipe/?{qs}", hdrs)
        items = data.get("results") or []
        out = []
        for r in items:
            rid = r.get("id")
            out.append({
                "source": "tandoor",
                "sourceLabel": "Tandoor",
                "id": str(rid),
                "title": r.get("name", ""),
                "subtitle": r.get("description") or "Tandoor",
                "image": r.get("image") or "",
                "url": f"{self._tandoor_url}/view/recipe/{rid}",
                "totalTime": (r.get("working_time") or 0) + (r.get("waiting_time") or 0) or None,
                "rating": r.get("rating") or None,
                "votes": 0,
            })
        return out

    async def search(
        self, q: str, source: str = "all", limit: int = 24
    ) -> dict[str, Any]:
        tasks: dict[str, asyncio.Task[list[dict[str, Any]]]] = {}
        if source in ("all", "themealdb"):
            tasks["themealdb"] = asyncio.create_task(self.search_themealdb(q, limit))
        if source in ("all", "mealie") and self._mealie_url:
            tasks["mealie"] = asyncio.create_task(self.search_mealie(q, limit))
        if source in ("all", "tandoor") and self._tandoor_url:
            tasks["tandoor"] = asyncio.create_task(self.search_tandoor(q, limit))

        buckets: dict[str, list[dict[str, Any]]] = {}
        errors: dict[str, str] = {}
        for k, task in tasks.items():
            try:
                buckets[k] = await task
            except Exception as err:
                buckets[k] = []
                errors[k] = str(err)[:120]

        results: list[dict[str, Any]] = []
        if source == "all":
            order = ["mealie", "tandoor", "themealdb"]
            max_len = max((len(v) for v in buckets.values()), default=0)
            for i in range(max_len):
                for k in order:
                    lst = buckets.get(k, [])
                    if i < len(lst):
                        results.append(lst[i])
        else:
            results = buckets.get(source, [])

        return {
            "query": q,
            "source": source,
            "count": len(results[:limit]),
            "results": results[:limit],
            "errors": errors,
        }

    async def random(self, source: str = "all") -> dict[str, Any]:
        picks = ["themealdb"]
        if self._mealie_url:
            picks.append("mealie")
        if self._tandoor_url:
            picks.append("tandoor")
        chosen = source if source in picks else random.choice(picks)

        if chosen == "themealdb":
            data = await self._get_json(f"{MEALDB_BASE}/random.php")
            meals = data.get("meals") or []
            if not meals:
                raise ValueError("No recipe returned by TheMealDB")
            return _format_mealdb_summary(meals[0])
        res = await self.search("", chosen, limit=25)
        items = res.get("results") or []
        if not items:
            raise ValueError(f"No recipes found in {chosen}")
        return random.choice(items)

    async def detail(self, source: str, rid: str) -> dict[str, Any]:
        if source == "themealdb":
            if not re.match(r"^\d+$", rid):
                raise ValueError("Invalid TheMealDB ID")
            data = await self._get_json(f"{MEALDB_BASE}/lookup.php?i={rid}")
            meals = data.get("meals") or []
            if not meals:
                raise ValueError("Recipe not found")
            return _format_mealdb_detail(meals[0])

        if source == "mealie":
            if not self._mealie_url:
                raise ValueError("Mealie is not configured")
            if not MEALIE_SLUG_RE.match(rid):
                raise ValueError("Invalid Mealie recipe ID")
            hdrs = (
                {"Authorization": f"Bearer {self._mealie_token}"}
                if self._mealie_token
                else {}
            )
            r = await self._get_json(
                f"{self._mealie_url}/api/recipes/{urllib.parse.quote(rid, safe='')}",
                hdrs,
            )
            items = []
            for ing in r.get("recipeIngredient") or []:
                note = ing.get("display") or ing.get("note") or ing.get("originalText") or ""
                parsed = parse_ingredient_line(note)
                if parsed:
                    items.append(parsed)
            steps = [
                strip_tags(st.get("text") or "")
                for st in (r.get("recipeInstructions") or [])
                if strip_tags(st.get("text") or "")
            ]
            img = (
                f"{self._mealie_url}/api/media/recipes/{r['id']}/images/original.webp"
                if r.get("id") and r.get("image")
                else ""
            )
            return {
                "source": "mealie",
                "sourceLabel": "Mealie",
                "id": str(r.get("slug") or rid),
                "title": r.get("name", ""),
                "subtitle": r.get("description", ""),
                "image": img,
                "url": f"{self._mealie_url}/g/home/r/{urllib.parse.quote(str(r.get('slug') or rid), safe='')}",
                "servings": int(r.get("recipeYield") or 4)
                if str(r.get("recipeYield") or "").isdigit()
                else 4,
                "prepTime": parse_iso_duration_min(r.get("prepTime")),
                "cookTime": parse_iso_duration_min(r.get("performTime")),
                "totalTime": parse_iso_duration_min(r.get("totalTime")),
                "difficulty": None,
                "rating": r.get("rating") or None,
                "votes": 0,
                "kcal": None,
                "ingredientGroups": [{"header": "", "items": items}],
                "instructions": steps,
            }

        if source == "tandoor":
            if not self._tandoor_url:
                raise ValueError("Tandoor is not configured")
            if not re.match(r"^\d+$", rid):
                raise ValueError("Invalid Tandoor ID")
            hdrs = (
                {"Authorization": f"Bearer {self._tandoor_token}"}
                if self._tandoor_token
                else {}
            )
            r = await self._get_json(f"{self._tandoor_url}/api/recipe/{rid}/", hdrs)
            groups = []
            steps = []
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
                "source": "tandoor",
                "sourceLabel": "Tandoor",
                "id": str(rid),
                "title": r.get("name", ""),
                "subtitle": r.get("description", ""),
                "image": r.get("image") or "",
                "url": f"{self._tandoor_url}/view/recipe/{rid}",
                "servings": int(r.get("servings") or 4),
                "prepTime": r.get("working_time") or None,
                "cookTime": r.get("waiting_time") or None,
                "totalTime": (r.get("working_time") or 0) + (r.get("waiting_time") or 0) or None,
                "difficulty": None,
                "rating": r.get("rating") or None,
                "votes": 0,
                "kcal": None,
                "ingredientGroups": groups or [{"header": "", "items": []}],
                "instructions": steps,
            }

        if source == "url":
            return await self.import_url(rid)

        raise ValueError(f"Unknown source: {source}")

    async def import_url(self, url: str) -> dict[str, Any]:
        current_url = url
        raw = b""
        for hop in range(MAX_REDIRECTS + 1):
            if not await asyncio.to_thread(_is_safe_public_url, current_url):
                msg = (
                    "URL must be a public http(s) address"
                    if hop == 0
                    else "Redirected to non-public address"
                )
                raise ValueError(msg)
            async with self._session.get(
                current_url,
                headers={"User-Agent": UA},
                timeout=aiohttp.ClientTimeout(total=12),
                allow_redirects=False,
            ) as resp:
                if resp.status in REDIRECT_STATUSES:
                    location = resp.headers.get("Location")
                    if not location:
                        raise ValueError("Redirect response missing Location header")
                    current_url = urllib.parse.urljoin(current_url, location)
                    continue
                resp.raise_for_status()
                raw = await resp.read()
                break
        else:
            raise ValueError("Too many redirects")
        final_url = current_url
        page_html = raw[:2_000_000].decode("utf-8", "ignore")
        rec = extract_jsonld_recipe(page_html)
        if not rec:
            raise ValueError("No schema.org/Recipe JSON-LD found on this page")

        items = [
            p
            for i in (rec.get("recipeIngredient") or [])
            if (p := parse_ingredient_line(i))
        ]
        serv_raw = rec.get("recipeYield")
        if isinstance(serv_raw, list) and serv_raw:
            serv_raw = serv_raw[0]
        m = re.search(r"(\d+)", str(serv_raw or ""))
        serv = int(m.group(1)) if m else 4
        prep = parse_iso_duration_min(rec.get("prepTime"))
        cook = parse_iso_duration_min(rec.get("cookTime"))
        total = parse_iso_duration_min(rec.get("totalTime")) or (
            (prep or 0) + (cook or 0) or None
        )
        host = urllib.parse.urlparse(final_url).hostname or "Web"
        return {
            "source": "url",
            "sourceLabel": host.replace("www.", ""),
            "id": final_url,
            "title": strip_tags(rec.get("name", "")),
            "subtitle": strip_tags(rec.get("description", ""))[:180],
            "image": normalize_image(rec.get("image")),
            "url": final_url,
            "servings": serv,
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
