# Recipe Hub Add-on

Durchsuchbare Rezepte-API für Home Assistant (Port `8775`) ohne externe Python-Abhängigkeiten.

## Endpunkte

- `GET /health` — Status & Anzahl indexierter WMF-Rezepte
- `GET /search?q=<suchbegriff>&source=all|chefkoch|wmf|emmi|gaumen|favorites&limit=24`
- `GET /random?source=all|chefkoch|wmf|emmi|gaumen|favorites`
- `GET /recipe?source=<source>&id=<id_oder_url>`
- `GET /favorites` / `POST /favorites` — Persistente Favoriten unter `/data/favorites.json`

## Lovelace-Karte

Kopiere `dist/recipe-hub-card.js` nach `/config/www/recipe-hub-card.js` (oder binde das Repo in HACS als Custom-Repository ein) und füge eine Panel-View hinzu:

```yaml
type: panel
title: Rezepte
path: rezepte
icon: mdi:book-open-variant
cards:
  - type: custom:recipe-hub-card
    # Optional bei Reverse-Proxy / HTTPS:
    # api_url: /recipes-api
```
