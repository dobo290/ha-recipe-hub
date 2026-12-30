# Recipe Hub for Home Assistant

[![Validate](https://github.com/dobo290/ha-recipe-hub/actions/workflows/validate.yml/badge.svg)](https://github.com/dobo290/ha-recipe-hub/actions/workflows/validate.yml)
[![HACS](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://github.com/hacs/default)
[![Release](https://img.shields.io/github/v/release/dobo290/ha-recipe-hub)](https://github.com/dobo290/ha-recipe-hub/releases/latest)

Searchable **Recipe Hub** for Home Assistant — available in the **official HACS default catalog** (works on HAOS, Supervised, and HA Container with **zero extra ports or reverse-proxy config**!), OR as a **Home Assistant Add-on**.

![Recipe Hub Screenshot](https://raw.githubusercontent.com/dobo290/ha-recipe-hub/main/docs/screenshot.png)

Uses **only open, legal, self-hosted & public-safe recipe sources**:

- **TheMealDB** — official free public JSON API (works out of the box)
- **Mealie** — optional self-hosted connector (`URL` + `API Token`)
- **Tandoor** — optional self-hosted connector (`URL` + `API Token`)
- **JSON-LD URL Import** — paste any public recipe URL (`schema.org/Recipe`) into the search bar to load & scale it on demand (with SSRF protection blocking private/local networks)
- **Persistent Favorites** — saved directly in Home Assistant storage (`.storage/recipe_hub_favorites`)

## Features

- **Instant search** with clear `×` button and immediate full-recipe display
- **Random recipe picker (`🎲 Zufall`)** respecting active source filter (including `★ Favoriten`)
- **Live portion scaler** supporting decimals (`1,5`), fractions (`½`, `1/2`, `1 ½`), and ranges (`10–12 → 20–24`)
- **Interactive ingredient checklist** for cooking on wall tablets / iPads
- **Zero external Python dependencies** & **auto-registered Lovelace card** (`custom:recipe-hub-card`)
- **Authenticated HA HTTP API** (`/api/recipe_hub/*`, `requires_auth = True`) — works seamlessly over LAN, HTTPS, reverse proxy, and Nabu Casa

## Installation via HACS (Recommended)

**Recipe Hub** is included in the default HACS repository catalog:

1. Open **HACS → Integrations** (or **Marketplace**).
2. Search for **Recipe Hub** and click **Download**.
3. Restart Home Assistant.
4. Go to **Settings → Devices & Services → Add Integration → Recipe Hub** (optionally enter Mealie/Tandoor credentials).
5. Add a panel view to your dashboard:

```yaml
type: panel
title: Recipes
path: recipes
icon: mdi:book-open-variant
cards:
  - type: custom:recipe-hub-card
```

## Alternative: Home Assistant Add-on (HAOS / Supervised)

Add `https://github.com/dobo290/ha-recipe-hub` under **Settings → Add-ons → Add-on Store → ⋮ → Repositories** and install **Recipe Hub**. Configure `api_url` on the card if using the standalone add-on or systemd service.

## License

MIT — see [LICENSE](LICENSE).
