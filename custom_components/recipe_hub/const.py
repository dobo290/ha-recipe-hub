"""Constants for Recipe Hub."""

DOMAIN = "recipe_hub"
VERSION = "1.1.0"
STORAGE_VERSION = 1
STORAGE_KEY = "recipe_hub_favorites"

CONF_MEALIE_URL = "mealie_url"
CONF_MEALIE_TOKEN = "mealie_token"
CONF_TANDOOR_URL = "tandoor_url"
CONF_TANDOOR_TOKEN = "tandoor_token"

STATIC_URL_PATH = "/recipe_hub_static"
CARD_JS_URL = f"{STATIC_URL_PATH}/recipe-hub-card.js?v={VERSION}"
