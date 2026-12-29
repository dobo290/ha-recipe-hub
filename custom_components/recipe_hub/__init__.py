"""Recipe Hub custom integration for Home Assistant."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from aiohttp import web
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .const import CARD_JS_URL, DOMAIN, STATIC_URL_PATH, STORAGE_KEY, STORAGE_VERSION
from .providers import RecipeProviders


def _coerce_number(val: Any) -> int | float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        num = float(val)
    elif isinstance(val, str):
        s = val.strip().replace(",", ".")
        if not s:
            return None
        try:
            num = float(s)
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(num):
        return None
    return int(num) if num.is_integer() else num


def _coerce_votes(val: Any) -> int:
    num = _coerce_number(val)
    if num is None or num < 0:
        return 0
    return int(num)


def _get_providers(hass: HomeAssistant) -> RecipeProviders:
    data = hass.data[DOMAIN]
    session = async_get_clientsession(hass)
    return RecipeProviders(session, data.get("config", {}))


class _SourcesView(HomeAssistantView):
    url = "/api/recipe_hub/sources"
    name = "api:recipe_hub:sources"
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        return self.json({"sources": _get_providers(hass).configured_sources()})


class _SearchView(HomeAssistantView):
    url = "/api/recipe_hub/search"
    name = "api:recipe_hub:search"
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        q = request.query.get("q", "").strip()
        source = request.query.get("source", "all").strip().lower()
        try:
            limit = min(40, max(1, int(request.query.get("limit", "24"))))
        except ValueError:
            limit = 24

        if source == "favorites":
            favs: list[dict[str, Any]] = hass.data[DOMAIN]["favorites"]
            if q:
                terms = [w.lower() for w in q.split() if w.strip()]
                favs = [
                    x for x in favs if all(t in x.get("title", "").lower() for t in terms)
                ]
            return self.json(
                {
                    "query": q,
                    "source": "favorites",
                    "count": len(favs),
                    "results": favs,
                    "errors": {},
                }
            )

        try:
            res = await _get_providers(hass).search(q, source, limit)
            return self.json(res)
        except Exception as err:
            return self.json({"error": str(err)}, status_code=500)


class _RandomView(HomeAssistantView):
    url = "/api/recipe_hub/random"
    name = "api:recipe_hub:random"
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        source = request.query.get("source", "all").strip().lower()
        if source == "favorites":
            import random

            favs = hass.data[DOMAIN]["favorites"]
            if not favs:
                return self.json({"error": "No favorites saved yet"}, status_code=404)
            return self.json({"result": random.choice(favs)})
        try:
            item = await _get_providers(hass).random(source)
            return self.json({"result": item})
        except Exception as err:
            return self.json({"error": str(err)}, status_code=500)


class _DetailView(HomeAssistantView):
    url = "/api/recipe_hub/recipe"
    name = "api:recipe_hub:recipe"
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        source = request.query.get("source", "").strip().lower()
        rid = request.query.get("id", "").strip()
        try:
            return self.json(await _get_providers(hass).detail(source, rid))
        except Exception as err:
            return self.json({"error": str(err)}, status_code=400)


class _ImportView(HomeAssistantView):
    url = "/api/recipe_hub/import"
    name = "api:recipe_hub:import"
    requires_auth = True

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        try:
            body = await request.json()
            url = str(body.get("url") or "").strip()
            rec = await _get_providers(hass).import_url(url)
            return self.json(rec)
        except Exception as err:
            return self.json({"error": str(err)}, status_code=400)


class _FavoritesView(HomeAssistantView):
    url = "/api/recipe_hub/favorites"
    name = "api:recipe_hub:favorites"
    requires_auth = True

    async def get(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        return self.json({"favorites": hass.data[DOMAIN]["favorites"]})

    async def post(self, request: web.Request) -> web.Response:
        hass: HomeAssistant = request.app["hass"]
        try:
            item = await request.json()
        except Exception:
            return self.json({"error": "Invalid JSON"}, status_code=400)
        if not isinstance(item, dict):
            return self.json({"error": "Invalid JSON object"}, status_code=400)
        source = str(item.get("source") or "").strip()[:64]
        rid = str(item.get("id") or "").strip()[:200]
        key = (source, rid)
        if not key[0] or not key[1]:
            return self.json({"error": "Missing source/id"}, status_code=400)

        favs: list[dict[str, Any]] = hass.data[DOMAIN]["favorites"]
        idx = next(
            (i for i, x in enumerate(favs) if (x.get("source"), str(x.get("id"))) == key),
            None,
        )
        if idx is not None:
            favs.pop(idx)
            saved = False
        else:
            total_time = _coerce_number(item.get("totalTime"))
            if total_time is not None and total_time < 0:
                total_time = None
            favs.insert(
                0,
                {
                    "source": source,
                    "sourceLabel": str(item.get("sourceLabel") or source)[:64],
                    "id": rid,
                    "title": str(item.get("title", ""))[:160],
                    "subtitle": str(item.get("subtitle", ""))[:180],
                    "image": str(item.get("image", ""))[:400],
                    "url": str(item.get("url", ""))[:400],
                    "totalTime": total_time,
                    "rating": _coerce_number(item.get("rating")),
                    "votes": _coerce_votes(item.get("votes", 0)),
                },
            )
            saved = True

        store: Store[list[dict[str, Any]]] = hass.data[DOMAIN]["store"]
        await store.async_save(favs)
        return self.json({"saved": saved, "favorites": favs})


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Recipe Hub from a config entry."""
    store: Store[list[dict[str, Any]]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
    favs = await store.async_load()
    if not isinstance(favs, list):
        favs = []

    merged_cfg = {**entry.data, **entry.options}
    existing = hass.data.get(DOMAIN, {})
    hass.data[DOMAIN] = {
        "config": merged_cfg,
        "store": store,
        "favorites": favs,
        "registered": existing.get("registered", False),
    }

    if not hass.data[DOMAIN]["registered"]:
        frontend_dir = str(Path(__file__).parent / "frontend")
        await hass.http.async_register_static_paths(
            [StaticPathConfig(STATIC_URL_PATH, frontend_dir, True)]
        )
        add_extra_js_url(hass, CARD_JS_URL)
        hass.http.register_view(_SourcesView())
        hass.http.register_view(_SearchView())
        hass.http.register_view(_RandomView())
        hass.http.register_view(_DetailView())
        hass.http.register_view(_ImportView())
        hass.http.register_view(_FavoritesView())
        hass.data[DOMAIN]["registered"] = True

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    if DOMAIN in hass.data:
        hass.data[DOMAIN]["config"] = {**entry.data, **entry.options}


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    return True
