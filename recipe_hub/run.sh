#!/bin/sh
set -eu

export RECIPE_HUB_FAV_FILE="/data/favorites.json"
export RECIPE_HUB_PORT="8775"

if [ -f /data/options.json ]; then
  eval "$(python3 -c "
import json, shlex
d = json.load(open('/data/options.json'))
for k, env in [
    ('port', 'RECIPE_HUB_PORT'),
    ('mealie_url', 'MEALIE_URL'),
    ('mealie_token', 'MEALIE_TOKEN'),
    ('tandoor_url', 'TANDOOR_URL'),
    ('tandoor_token', 'TANDOOR_TOKEN'),
]:
    v = d.get(k, '')
    if v not in (None, ''):
        print(f'export {env}={shlex.quote(str(v))}')
" 2>/dev/null || true)"
fi

exec python3 /app/recipe-hub.py
