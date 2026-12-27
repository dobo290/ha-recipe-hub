# Recipe Hub für Home Assistant

Durchsuchbare Rezepte-Datenbank als **Home Assistant Add-on** (HAOS / Supervised), **Standalone-systemd-Dienst** (HA Container) und **Lovelace-Frontend-Karte** (`custom:recipe-hub-card`) im dunklen *Glass-Aurora*-Design.

## Features

- **Parallele Suche über 4 deutsche Quellen:** Chefkoch, WMF (Sitemap-Index), Emmi kocht einfach & Gaumenfreundin
- **Sofortanzeige:** Erstes Suchergebnis öffnet sich direkt mit Hero-Foto, Bewertung, Zeit & kcal
- **Zufallsrezept (`🎲 Zufall`):** Filtert nach aktiver Quelle (inkl. `★ Favoriten`)
- **Portionsrechner:** Skaliert Mengen, Bereiche (`10–12`), Dezimalwerte und Brüche (`½`, `1/2`, `1 ½`) live
- **Koch-Checkliste:** Zutaten lassen sich beim Kochen direkt abhaken
- **Persistente Favoriten:** Lokal gespeichert (`/data/favorites.json` im Add-on bzw. `/var/lib/recipe-hub/favorites.json`)
- **Null externe Abhängigkeiten:** Reine Python-3-Standardbibliothek + Vanilla Web Component

## Installation

### 1. Als Home Assistant Add-on (HAOS / Supervised)

1. In Home Assistant öffnen: **Einstellungen → Add-ons → Add-on-Store → ⋮ → Repositories**
2. Repository-URL hinzufügen: `https://github.com/dobo290/ha-recipe-hub`
3. Add-on **Recipe Hub** installieren und starten (Port `8775`).

### 2. Standalone / HA Container (systemd)

```bash
cp recipe_hub/recipe-hub.py /usr/local/bin/recipe-hub.py
cp standalone/recipe-hub.service /etc/systemd/system/recipe-hub.service
systemctl daemon-reload && systemctl enable --now recipe-hub.service
```

Bei Zugriff über **HTTPS** (z. B. Caddy) sollte `/recipes-api/*` als Same-Origin-Proxy auf `127.0.0.1:8775` weitergeleitet werden, um Mixed Content zu vermeiden:

```caddyfile
handle_path /recipes-api/* {
    reverse_proxy 127.0.0.1:8775
}
```

### 3. Lovelace-Karte einbinden

- Über **HACS** als Custom Repository (`Dashboard`) hinzufügen **oder** `dist/recipe-hub-card.js` nach `/config/www/` kopieren und als Modul `/local/recipe-hub-card.js` registrieren.
- Danach als eigene Panel-View anlegen:

```yaml
type: panel
title: Rezepte
path: rezepte
icon: mdi:book-open-variant
cards:
  - type: custom:recipe-hub-card
    # Optional:
    # api_url: /recipes-api
    # default_query: ""
```

## Hinweis zu APIs & Urheberrecht

Dieses Projekt ist für den **privaten Eigengebrauch (Self-Hosting)** gedacht. Rezepte, Texte und Bilder stammen von den jeweiligen Quellseiten (`chefkoch.de`, `wmf.com`, `emmikochteinfach.de`, `gaumenfreundin.de`) und bleiben vollständig Eigentum der jeweiligen Anbieter/Autor:innen. Für eine öffentliche Aufnahme in offizielle Marktplätze sind Nutzungsbedingungen und Urheberrecht der angebundenen Quellen gesondert zu prüfen.

## Lizenz

MIT – siehe [LICENSE](LICENSE).
