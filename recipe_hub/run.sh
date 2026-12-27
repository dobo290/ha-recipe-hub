#!/bin/sh
set -eu

export RECIPE_HUB_FAV_FILE="/data/favorites.json"
export RECIPE_HUB_PORT="8775"

if [ -f /data/options.json ]; then
  PORT=$(python3 -c "import json; print(json.load(open('/data/options.json')).get('port', 8775))" 2>/dev/null || echo "8775")
  export RECIPE_HUB_PORT="$PORT"
fi

exec python3 /app/recipe-hub.py
