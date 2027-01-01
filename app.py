# -*- coding: utf-8 -*-
"""Serveur Flask principal de Liniabus : routage multilingue SSR, SEO, API GTFS et sécurité."""

import heapq
import itertools
import json
import logging
import math
import os
from pathlib import Path
import random
import re
import sqlite3
import threading
import unicodedata
from contextlib import closing
from datetime import date, timedelta
from urllib.parse import urlencode, urlparse
from xml.sax.saxutils import escape as xml_escape

from flask import Flask, Response, abort, jsonify, redirect, render_template, request, send_from_directory
from flask_caching import Cache
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_talisman import Talisman
from werkzeug.middleware.proxy_fix import ProxyFix

from config_data import (
    BASE_URL,
    COUNTRY_NAMES_EN,
    COUNTRY_NAMES_FR,
    DEFAULT_LANG,
    DEFAULT_OPERATOR_STYLE,
    LANDING_BG_CITIES,
    OG_LOCALES,
    OPERATORS,
    SEARCH_SYNONYMS,
    SEO_CONFIG,
    SITEMAP_TOP_ROUTE_HUBS,
    SUPPORTED_LANGS,
    TOP_HUBS,
    URL_SLUGS,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
GTFS_DATA_PATH = os.path.join(BASE_DIR, "output_gtfs", "unified")
TRANSLATIONS_PATH = os.path.join(BASE_DIR, "translations.json")

# --- CHARGEMENT DES TRADUCTIONS ---
try:
    with open(TRANSLATIONS_PATH, "r", encoding="utf-8") as f:
        TRANSLATIONS = json.load(f)
except Exception as e:
    logging.error(f"Erreur de chargement du fichier de traduction JSON ({TRANSLATIONS_PATH}): {e}")
    TRANSLATIONS = {DEFAULT_LANG: {}}

app = Flask(__name__)
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 86400

# ProxyFix appliqué avant les extensions dépendant de l'IP / du schéma
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)

cors_origins = ["https://liniabus.eu", "https://www.liniabus.eu"]
koyeb_public_domain = os.environ.get("KOYEB_PUBLIC_DOMAIN", "").strip()
if koyeb_public_domain:
    cors_origins.append(f"https://{koyeb_public_domain}")
CORS(app, resources={r"/api/*": {"origins": cors_origins}})

# Rate Limiting
limiter = Limiter(
    get_remote_address,
    app=app,
    default_limits=["10000 per day", "1000 per hour"],
    storage_uri="memory://",
)

img_src_origins = [
    "'self'",
    "data:",
    "blob:",
    "https://liniabus.eu",
    "https://www.liniabus.eu",
    "https://*.tile.openstreetmap.org",
    "https://tile.openstreetmap.org",
]
if koyeb_public_domain:
    img_src_origins.append(f"https://{koyeb_public_domain}")

# --- ANALYTICS (UMAMI CLOUD) & AFFILIATION (AWIN) VIA VARIABLES D'ENV ---
UMAMI_WEBSITE_ID = os.environ.get("UMAMI_WEBSITE_ID", "b5b52579-8878-43ab-8d24-9d105f2f3874").strip()
UMAMI_SCRIPT_URL = os.environ.get("UMAMI_SCRIPT_URL", "https://cloud.umami.is/script.js").strip()
UMAMI_DOMAINS = os.environ.get("UMAMI_DOMAINS", "liniabus.eu,www.liniabus.eu").strip()
AWIN_PUBLISHER_ID = os.environ.get("AWIN_PUBLISHER_ID", "").strip()


def _origin_from_url(url: str) -> str | None:
    try:
        parsed = urlparse(url)
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    except Exception:
        pass
    return None


script_src_origins = [
    "'self'",
    "'unsafe-inline'",
    "https://cdn.jsdelivr.net",
    "https://unpkg.com",
    "https://cloud.umami.is",
]
custom_umami_script_origin = _origin_from_url(UMAMI_SCRIPT_URL)
if custom_umami_script_origin and custom_umami_script_origin not in script_src_origins:
    script_src_origins.append(custom_umami_script_origin)

connect_src_origins = [
    "'self'",
    "https://unpkg.com",
    "https://router.project-osrm.org",
    "https://cloud.umami.is",
    "https://gateway.umami.is",
    "https://api-gateway.umami.dev",
]

csp = {
    "default-src": "'self'",
    "script-src": script_src_origins,
    "style-src": [
        "'self'",
        "'unsafe-inline'",
        "https://fonts.googleapis.com",
        "https://cdn.jsdelivr.net",
        "https://unpkg.com",
    ],
    "img-src": img_src_origins,
    "font-src": ["'self'", "https://fonts.gstatic.com", "https://cdn.jsdelivr.net"],
    "connect-src": connect_src_origins,
    "worker-src": ["'self'", "blob:"],
    "child-src": ["'self'", "blob:"],
}
Talisman(app, content_security_policy=csp, force_https=False)

cache = Cache(
    app,
    config={
        "CACHE_TYPE": "SimpleCache",
        "CACHE_DEFAULT_TIMEOUT": 3600,
        "CACHE_THRESHOLD": 5000,
    },
)

log_level_str = os.environ.get("LOG_LEVEL", "INFO").upper()
log_level = getattr(logging, log_level_str, logging.INFO)
app.logger.setLevel(log_level)

BAD_BOTS = (
    "semrushbot", "ahrefsbot", "mj12bot", "dotbot",
    "petalbot", "rogerbot", "blexbot", "megaindex",
    "yandex", "barkrowler", "serpstatbot", "backlinksextendedbot",
    "serankingbacklinksbot",
    "lightspeed", "vadum-scanner", "research-script",
    "sqlmap", "nikto", "nmap", "masscan", "zgrab",
    "wpscan", "nuclei", "dirbuster", "gobuster", "feroxbuster", "ffuf",
)

BOT_KEYWORDS = (
    "bot", "spider", "crawl", "google", "bing", "yandex", "slurp", "ahrefs", "petalbot", "duckduckgo",
    "headless", "puppeteer", "playwright", "selenium", "phantomjs",
    "lightspeed", "dataprovider", "vadum", "atevesearch", "research-script",
    "prefetch proxy", "com.apple.webkit.networking",
    "scanner", "scraper", "scrapy", "censys", "shodan",
    "python-requests", "python-urllib", "aiohttp", "httpx",
    "curl/", "wget/", "go-http-client", "httpclient", "libwww", "okhttp", "axios/", "node-fetch",
    "uptime", "pingdom", "statuscake", "check_http",
)

PROBE_PATH_PREFIXES = (
    "/.env", "/.git", "/.svn", "/.hg", "/.aws", "/.ssh", "/.docker",
    "/.npmrc", "/.pypirc", "/.netrc", "/.vite/", "/.htaccess", "/.htpasswd", "/.ds_store",
    "/wp-json", "/wp-content", "/wp-admin", "/wp-login", "/wp-includes", "/wordpress",
    "/xmlrpc.php", "/phpmyadmin", "/pma", "/cgi-bin",
    "/actuator", "/server-status", "/phpinfo", "/terraform.",
)

PROBE_EXACT_PATHS = frozenset({
    "/firebase-adminsdk.json", "/firebase-key.json", "/firebase-config.json",
    "/gcp-credentials.json", "/service-account.json", "/application_default_credentials.json",
    "/credentials.json", "/key.json", "/keyfile.json",
    "/docker-compose.yml", "/docker-compose.yaml", "/docker-compose.override.yml",
    "/serverless.yml", "/serverless.yaml",
    "/config.json", "/config.js", "/runtime-config.js", "/env.js",
    "/asset-manifest.json", "/openapi.json", "/swagger.json",
    "/api/config", "/api/config.json", "/api/config.js", "/api/public-config",
    "/api/appsettings.json", "/api/runtime-config.json",
    "/api/env", "/api/env.js", "/api/.env",
    "/api/swagger.json", "/api/openapi.json", "/api/graphql", "/graphql",
})

PROBE_PATH_SUFFIXES = (
    ".php", ".asp", ".aspx", ".jsp", ".cgi",
    ".env", ".bak", ".sql", ".tfstate", ".tfvars", ".pem", ".key",
)

LOG_IGNORED_PREFIXES = (
    "/static/", "/.well-known/", "/apple-touch-icon",
)


def _is_probe_path(path: str) -> bool:
    p = (path or "").strip().lower()
    if not p or p.startswith("/static/"):
        return False
    if p in PROBE_EXACT_PATHS:
        return True
    if any(p.startswith(pref) for pref in PROBE_PATH_PREFIXES):
        return True
    if "/.env" in p or "/.git/" in p or "/.svn/" in p or "/.hg/" in p:
        return True
    if any(p.endswith(suf) for suf in PROBE_PATH_SUFFIXES):
        return True
    return False


def _is_bot_request(user_agent: str | None = None) -> bool:
    raw_ua = request.headers.get("User-Agent", "") if user_agent is None else user_agent
    ua = (raw_ua or "").strip().lower()
    if not ua or ua == "inconnu":
        return True
    return any(k in ua for k in BOT_KEYWORDS)

SPECIAL_CHAR_MAP = str.maketrans({
    "İ": "i", "I": "i", "ı": "i",
    "Ł": "l", "ł": "l",
    "Ø": "o", "ø": "o",
    "Đ": "d", "đ": "d",
    "ß": "ss",
    "Æ": "ae", "æ": "ae",
    "Œ": "oe", "œ": "oe",
})

ROUTE_SEPARATORS = {
    "fr": "-vers-", "en": "-to-", "de": "-nach-", "es": "-a-",
    "it": "-verso-", "pt": "-para-", "nl": "-naar-", "pl": "-do-",
    "cs": "-do-", "hu": "-ba-", "ro": "-spre-", "bg": "-do-",
    "ru": "-v-", "tr": "-a-", "uk": "-v-", "sv": "-till-",
    "da": "-til-", "fi": "-naan-", "no": "-til-", "el": "-pros-",
    "hr": "-do-", "sr": "-do-", "sk": "-do-", "sl": "-v-",
    "et": "-sse-", "lv": "-uz-", "lt": "-i-", "ca": "-a-",
    "sq": "-ne-", "lb": "-op-", "mk": "-do-", "hi": "-to-",
    "be": "-u-",
}

ALL_ROUTE_SEPARATORS = list(dict.fromkeys(ROUTE_SEPARATORS.values()))

# Table de préfixes -> operator_id construite depuis OPERATORS (plus long préfixe en premier)
_OPERATOR_PREFIXES = sorted(
    [(pref, op_id) for op_id, cfg in OPERATORS.items() for pref in cfg.get("prefixes", [])],
    key=lambda x: len(x[0]),
    reverse=True,
)


def _sanitize_log(value: str) -> str:
    return str(value).replace("\r", "").replace("\n", "")


@app.before_request
def handle_redirection():
    host = request.host
    canonical_host = os.environ.get("CANONICAL_HOST", "").strip()
    if canonical_host and host and host != canonical_host and ("koyeb.app" in host or "mistral.run" in host):
        new_url = request.url.replace(host, canonical_host, 1)
        return redirect(new_url, code=301)
    if host and "onrender.com" in host:
        new_url = request.url.replace(host, "www.liniabus.eu", 1)
        return redirect(new_url, code=301)


@app.before_request
def block_bad_bots():
    if _is_probe_path(request.path):
        abort(403)
    user_agent = request.headers.get("User-Agent", "").lower()
    if any(bot in user_agent for bot in BAD_BOTS):
        abort(403)


@app.before_request
def log_request_info():
    if (
        request.method == "HEAD"
        or request.path == "/favicon.ico"
        or any(request.path.startswith(pref) for pref in LOG_IGNORED_PREFIXES)
    ):
        return

    raw_ua = request.headers.get("User-Agent", "")
    is_bot = _is_bot_request(raw_ua)
    if is_bot and not app.logger.isEnabledFor(logging.DEBUG):
        return

    referer = _sanitize_log(request.referrer or "Direct / Inconnu")
    if "liniabus.eu" in referer:
        referer = "Navigation interne"

    user_agent = _sanitize_log(raw_ua or "Inconnu")
    visitor_tag = "[🤖 BOT]" if is_bot else "[👤 USER]"

    search_query = _sanitize_log(request.args.get("query") or request.args.get("q") or "")
    query_log = f" | Query: '{search_query}'" if search_query else ""
    safe_path = _sanitize_log(request.path)

    log_fn = app.logger.debug if is_bot else app.logger.info
    log_fn(f"{visitor_tag} [{request.method}] {safe_path}{query_log} | Prov: {referer} | UA: {user_agent}")


def normalize_search_text(text: str) -> str:
    if not text:
        return ""
    s = str(text).translate(SPECIAL_CHAR_MAP).lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[\s\-_/'()]+", " ", s)
    return s.strip()


def simple_slugify(text: str) -> str:
    if not text:
        return ""
    s = str(text).translate(SPECIAL_CHAR_MAP).lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


def get_operator_from_id(item_id: str | None) -> str:
    if not item_id or not isinstance(item_id, str):
        return "other"
    for pref, op_id in _OPERATOR_PREFIXES:
        if item_id.startswith(pref):
            return op_id
    return "other"


def _db_file_path() -> str:
    return os.path.join(GTFS_DATA_PATH, "gtfs.sqlite")


def get_db() -> sqlite3.Connection:
    db_path = _db_file_path()
    # Mode lecture seule + immutable avec URI portable (Linux, macOS, Windows, chemins avec espaces)
    db_uri = f"{Path(db_path).resolve().as_uri()}?mode=ro&immutable=1"
    conn = sqlite3.connect(db_uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


# --- INDEX MÉMOIRE LÉGER DES ARRÊTS, HUBS & SYNONYMES (RECHARGÉ SI LA BDD CHANGE) ---

_INDEX_LOCK = threading.Lock()
_STOP_INDEX_CACHE: dict | None = None
_STOP_INDEX_MTIME: float | None = None

# Pré-normalisation des synonymes une seule fois au chargement du module
_NORMALIZED_SYNONYMS: list[tuple[str, list[str]]] = []
for _syn_key, _syn_val in SEARCH_SYNONYMS.items():
    _norm_k = normalize_search_text(_syn_key)
    if not _norm_k:
        continue
    _targets = _syn_val if isinstance(_syn_val, list) else [_syn_val]
    _norm_targets = [normalize_search_text(t) for t in _targets if normalize_search_text(t)]
    if _norm_targets:
        _NORMALIZED_SYNONYMS.append((_norm_k, _norm_targets))


def _pt_in_ring(x: float, y: float, ring: list) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi + 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _pt_in_geojson_geom(lon: float, lat: float, geom: dict) -> bool:
    gtype = geom.get("type")
    coords = geom.get("coordinates", [])
    if gtype == "Polygon":
        return bool(coords) and _pt_in_ring(lon, lat, coords[0]) and not any(_pt_in_ring(lon, lat, h) for h in coords[1:])
    if gtype == "MultiPolygon":
        for poly in coords:
            if poly and _pt_in_ring(lon, lat, poly[0]) and not any(_pt_in_ring(lon, lat, h) for h in poly[1:]):
                return True
    return False


def _pt_seg_dist_sq(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx = bx - ax
    dy = by - ay
    denom = dx * dx + dy * dy
    if denom == 0.0:
        return (px - ax) ** 2 + (py - ay) ** 2
    t = ((px - ax) * dx + (py - ay) * dy) / denom
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    cx = ax + t * dx
    cy = ay + t * dy
    return (px - cx) ** 2 + (py - cy) ** 2


def _assign_stop_regions(stops_list: list[dict]) -> None:
    """Associe chaque ville à sa région européenne (NUTS-2 + Ukraine/Moldavie/Bosnie/Andorre/Biélorussie)."""
    geojson_path = os.path.join(BASE_DIR, "static", "europe_regions.geojson")
    if not os.path.exists(geojson_path):
        for s in stops_list:
            s["region_id"] = None
        return

    try:
        with open(geojson_path, "r", encoding="utf-8") as f:
            gj = json.load(f)
    except Exception as e:
        app.logger.warning(f"Impossible de charger europe_regions.geojson : {e}")
        for s in stops_list:
            s["region_id"] = None
        return

    regions = []
    for ft in gj.get("features", []):
        geom = ft.get("geometry") or {}
        rid = (ft.get("properties") or {}).get("id")
        if not rid:
            continue
        rings = []
        if geom.get("type") == "Polygon" and geom.get("coordinates"):
            rings = [geom["coordinates"][0]]
        elif geom.get("type") == "MultiPolygon":
            rings = [poly[0] for poly in geom.get("coordinates", []) if poly]
        if not rings:
            continue
        xs = [c[0] for r in rings for c in r]
        ys = [c[1] for r in rings for c in r]
        regions.append((min(xs), max(xs), min(ys), max(ys), rid, geom, rings))

    # Tolérance côtière (~0.22° ≈ 18-24 km) mesurée au plus proche segment du contour simplifié
    coast_pad = 0.22
    coast_pad_sq = coast_pad * coast_pad

    for s in stops_list:
        lat = s.get("stop_lat")
        lon = s.get("stop_lon")
        if lat is None or lon is None:
            s["region_id"] = None
            continue

        matched_rid = None
        for x0, x1, y0, y1, rid, geom, _ in regions:
            if x0 <= lon <= x1 and y0 <= lat <= y1 and _pt_in_geojson_geom(lon, lat, geom):
                matched_rid = rid
                break

        if matched_rid is None:
            best_d_sq = coast_pad_sq
            for x0, x1, y0, y1, rid, _, rings in regions:
                if (x0 - coast_pad) <= lon <= (x1 + coast_pad) and (y0 - coast_pad) <= lat <= (y1 + coast_pad):
                    for ring in rings:
                        n = len(ring)
                        for i in range(n - 1):
                            ax, ay = ring[i][0], ring[i][1]
                            bx, by = ring[i + 1][0], ring[i + 1][1]
                            d_sq = _pt_seg_dist_sq(lon, lat, ax, ay, bx, by)
                            if d_sq < best_d_sq:
                                best_d_sq = d_sq
                                matched_rid = rid

        s["region_id"] = matched_rid


def _load_stop_index() -> dict:
    global _STOP_INDEX_CACHE, _STOP_INDEX_MTIME
    db_path = _db_file_path()
    try:
        mtime = os.path.getmtime(db_path)
    except OSError:
        return {
            "stops_by_id": {},
            "stops_by_slug": {},
            "stops_list": [],
            "hub_key_to_stop": {},
            "stop_id_to_hub_key": {},
            "has_operator_col": False,
            "has_stop_count_col": False,
            "has_days_mask_col": False,
            "has_trip_schedule_cols": False,
            "has_pickup_col": False,
            "has_direct_links": False,
            "has_line_changes": False,
            "feed_min_date": None,
            "feed_max_date": None,
            "bitset_days": 0,
            "built_at": None,
            "has_prev_snapshot": False,
            "active_operator_ids": [],
            "edge_shapes": {},
            "road_adj": {},
            "road_snap": {},
        }

    if _STOP_INDEX_CACHE is not None and _STOP_INDEX_MTIME == mtime:
        return _STOP_INDEX_CACHE

    with _INDEX_LOCK:
        if _STOP_INDEX_CACHE is not None and _STOP_INDEX_MTIME == mtime:
            return _STOP_INDEX_CACHE

        stops_by_id: dict[str, dict] = {}
        stops_by_slug: dict[str, dict] = {}
        stops_by_search: dict[str, dict] = {}
        stops_list: list[dict] = []

        with closing(get_db()) as conn:
            stop_cols = {r[1] for r in conn.execute("PRAGMA table_info(stops)").fetchall()}
            route_cols = {r[1] for r in conn.execute("PRAGMA table_info(routes)").fetchall()}
            trip_cols = {r[1] for r in conn.execute("PRAGMA table_info(trips)").fetchall()}
            st_cols = {r[1] for r in conn.execute("PRAGMA table_info(stop_times)").fetchall()}

            has_slug_col = "stop_slug" in stop_cols and "stop_name_search" in stop_cols
            select_sql = (
                "SELECT stop_id, stop_name, stop_lat, stop_lon, stop_slug, stop_name_search FROM stops"
                if has_slug_col
                else "SELECT stop_id, stop_name, stop_lat, stop_lon FROM stops"
            )

            for row in conn.execute(select_sql):
                sid = row["stop_id"]
                sname = row["stop_name"] or ""
                sslug = row["stop_slug"] if has_slug_col else simple_slugify(sname)
                ssearch = row["stop_name_search"] if has_slug_col else normalize_search_text(sname)
                entry = {
                    "stop_id": sid,
                    "stop_name": sname,
                    "stop_lat": float(row["stop_lat"]) if row["stop_lat"] is not None else None,
                    "stop_lon": float(row["stop_lon"]) if row["stop_lon"] is not None else None,
                    "stop_slug": sslug,
                    "stop_name_search": ssearch,
                }
                stops_by_id[sid] = entry
                if sslug and sslug not in stops_by_slug:
                    stops_by_slug[sslug] = entry
                if ssearch and ssearch not in stops_by_search:
                    stops_by_search[ssearch] = entry
                stops_list.append(entry)

            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            has_operator_col = "operator_id" in route_cols
            has_stop_count_col = "stop_count" in trip_cols
            has_days_mask_col = "days_mask" in trip_cols
            has_trip_schedule_cols = "avg_daily_departures" in trip_cols and "valid_from" in trip_cols
            has_pickup_col = "pickup_type" in st_cols
            has_direct_links = "direct_links" in tables
            has_line_changes = "line_changes" in tables

            meta_map: dict[str, str] = {}
            if "metadata" in tables:
                for mrow in conn.execute("SELECT key, value FROM metadata").fetchall():
                    meta_map[mrow[0]] = mrow[1]

            edge_shapes: dict[tuple[str, str], str] = {}
            if "edge_shapes" in tables:
                for erow in conn.execute("SELECT stop_a, stop_b, polyline FROM edge_shapes").fetchall():
                    if erow[0] and erow[1] and erow[2]:
                        edge_shapes[(erow[0], erow[1])] = erow[2]

            active_operator_ids: list[str] = []
            if has_operator_col:
                raw_ops = [
                    r[0]
                    for r in conn.execute(
                        "SELECT DISTINCT operator_id FROM routes WHERE operator_id IS NOT NULL"
                    ).fetchall()
                    if r[0]
                ]
                active_operator_ids = sorted(
                    raw_ops,
                    key=lambda op: (
                        -(OPERATORS.get(op, DEFAULT_OPERATOR_STYLE).get("priority", 0)),
                        OPERATORS.get(op, DEFAULT_OPERATOR_STYLE).get("name", op),
                    ),
                )

        _assign_stop_regions(stops_list)

        # Graphe routier en mémoire (issu d'edge_shapes), pondéré par la longueur routière réelle de la polyline
        # avec pénalité sur les tronçons à fort détour (ex. boucles côtières Szczecin->Stralsund->Rostock)
        road_adj: dict[str, list[tuple[str, float]]] = {}
        for (a_id, b_id), poly in edge_shapes.items():
            sa = stops_by_id.get(a_id)
            sb = stops_by_id.get(b_id)
            if not sa or not sb or sa["stop_lat"] is None or sb["stop_lat"] is None:
                continue
            dkm = _approx_km([sa["stop_lat"], sa["stop_lon"]], [sb["stop_lat"], sb["stop_lon"]])
            pts = _decode_edge_polyline(poly) if poly else []
            if len(pts) >= 2:
                plen = sum(_approx_km(pts[i], pts[i + 1]) for i in range(len(pts) - 1))
            else:
                plen = dkm
            ratio = plen / max(dkm, 0.5)
            penalty = 1.0 + max(0.0, ratio - 1.30) * 2.5
            # Pénalise également les demi-tours / antennes aller-retour (> 5 km) dans un tronçon
            if len(pts) >= 3:
                for i in range(1, len(pts) - 1):
                    v1x = pts[i][0] - pts[i - 1][0]
                    v1y = pts[i][1] - pts[i - 1][1]
                    v2x = pts[i + 1][0] - pts[i][0]
                    v2y = pts[i + 1][1] - pts[i][1]
                    l1 = math.hypot(v1x, v1y)
                    l2 = math.hypot(v2x, v2y)
                    if l1 > 0.05 and l2 > 0.05 and (v1x * v2x + v1y * v2y) / (l1 * l2) < -0.75:
                        penalty *= 2.0
                        break
            w = max(plen, dkm) * penalty
            road_adj.setdefault(a_id, []).append((b_id, w))
            road_adj.setdefault(b_id, []).append((a_id, w))

        road_snap: dict[str, str] = {}
        if road_adj:
            # Identifie les composantes majeures (>= 50 nœuds, ex. le réseau routier paneuropéen)
            seen_comp: set[str] = set()
            road_main_nodes: set[str] = set()
            for start_nid in road_adj:
                if start_nid in seen_comp:
                    continue
                q = [start_nid]
                seen_comp.add(start_nid)
                qi = 0
                while qi < len(q):
                    u = q[qi]
                    qi += 1
                    for v, _ in road_adj.get(u, ()):
                        if v not in seen_comp:
                            seen_comp.add(v)
                            q.append(v)
                if len(q) >= 50:
                    road_main_nodes.update(q)
            if not road_main_nodes:
                road_main_nodes = set(road_adj.keys())

            grid_nodes: dict[tuple[int, int], list[str]] = {}
            main_node_coords: list[tuple[str, float, float]] = []
            for nid in road_main_nodes:
                sm = stops_by_id[nid]
                cell = (int(math.floor(sm["stop_lat"])), int(math.floor(sm["stop_lon"])))
                grid_nodes.setdefault(cell, []).append(nid)
                main_node_coords.append((nid, sm["stop_lat"], sm["stop_lon"]))

            for sid, sm in stops_by_id.items():
                if sid in road_main_nodes or sm["stop_lat"] is None or sm["stop_lon"] is None:
                    continue
                gx, gy = int(math.floor(sm["stop_lat"])), int(math.floor(sm["stop_lon"]))
                best_nid = None
                best_d = 75.0
                p = [sm["stop_lat"], sm["stop_lon"]]
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        for cand in grid_nodes.get((gx + dx, gy + dy), ()):
                            cm = stops_by_id[cand]
                            d = _approx_km(p, [cm["stop_lat"], cm["stop_lon"]])
                            if d < best_d:
                                best_d = d
                                best_nid = cand
                if best_nid is None:
                    # Repli régional jusqu'à 350 km (ex. Ukraine orientale) pour suivre le tronc autoroutier
                    best_d = 350.0
                    for cand, clat, clon in main_node_coords:
                        if abs(clat - p[0]) > 4.0 or abs(clon - p[1]) > 6.0:
                            continue
                        d = _approx_km(p, [clat, clon])
                        if d < best_d:
                            best_d = d
                            best_nid = cand
                if best_nid:
                    road_snap[sid] = best_nid

        # Résolution dynamique des TOP_HUBS contre la BDD réelle (zéro UUID cassé !)
        hub_key_to_stop: dict[str, dict] = {}
        stop_id_to_hub_key: dict[str, str] = {}
        for hub_key, hub_data in TOP_HUBS.items():
            canonical = hub_data.get("canonical_name") or hub_data.get("name", "")
            cand_slug = simple_slugify(canonical)
            cand_search = normalize_search_text(canonical)

            resolved = (
                stops_by_id.get(f"CITY_{cand_slug}")
                or stops_by_id.get(f"CITY_{hub_key}")
                or stops_by_slug.get(cand_slug)
                or stops_by_search.get(cand_search)
                or stops_by_id.get(f"CITY_{cand_slug}-airport")
            )
            if not resolved and hub_data.get("id"):
                resolved = stops_by_id.get(hub_data["id"])

            if resolved:
                hub_key_to_stop[hub_key] = resolved
                if resolved["stop_id"] not in stop_id_to_hub_key:
                    stop_id_to_hub_key[resolved["stop_id"]] = hub_key

        index = {
            "stops_by_id": stops_by_id,
            "stops_by_slug": stops_by_slug,
            "stops_list": stops_list,
            "hub_key_to_stop": hub_key_to_stop,
            "stop_id_to_hub_key": stop_id_to_hub_key,
            "has_operator_col": has_operator_col,
            "has_stop_count_col": has_stop_count_col,
            "has_days_mask_col": has_days_mask_col,
            "has_trip_schedule_cols": has_trip_schedule_cols,
            "has_pickup_col": has_pickup_col,
            "has_direct_links": has_direct_links,
            "has_line_changes": has_line_changes,
            "feed_min_date": meta_map.get("feed_min_date"),
            "feed_max_date": meta_map.get("feed_max_date"),
            "bitset_days": int(meta_map.get("bitset_days", "0") or 0),
            "built_at": meta_map.get("built_at"),
            "has_prev_snapshot": meta_map.get("has_prev_snapshot") == "1",
            "active_operator_ids": active_operator_ids,
            "edge_shapes": edge_shapes,
            "road_adj": road_adj,
            "road_snap": road_snap,
        }
        _STOP_INDEX_CACHE = index
        _STOP_INDEX_MTIME = mtime
        app.logger.info(
            f"Index GTFS chargé en mémoire : {len(stops_list)} villes, "
            f"{len(hub_key_to_stop)}/{len(TOP_HUBS)} hubs résolus."
        )
        return index


def find_city_by_slug(slug_input: str) -> tuple[str | None, dict | None]:
    slug_norm = slug_input.lower().strip()
    idx = _load_stop_index()
    for internal_key, data in TOP_HUBS.items():
        slugs = data.get("slugs", {})
        if slug_norm == internal_key or slug_norm in slugs.values():
            resolved_stop = idx["hub_key_to_stop"].get(internal_key)
            if resolved_stop:
                return internal_key, {
                    "id": resolved_stop["stop_id"],
                    "name": data.get("name") or resolved_stop["stop_name"],
                    "canonical_name": resolved_stop["stop_name"],
                    "slugs": slugs,
                }
            return None, None
    return None, None


def try_find_stop_by_slug(slug: str) -> dict | None:
    slug_norm = slug.lower().strip()
    idx = _load_stop_index()
    stop = idx["stops_by_slug"].get(slug_norm)
    if not stop:
        return None
    return {
        "id": stop["stop_id"],
        "name": stop["stop_name"],
        "canonical_name": stop["stop_name"],
        "slugs": {"default": stop["stop_slug"]},
    }


def resolve_city_slug(slug: str) -> tuple[str | None, dict | None, bool]:
    """Résout un slug de ville : retourne (hub_key, city_info, is_generic_city)."""
    hub_key, city_info = find_city_by_slug(slug)
    if city_info:
        return hub_key, city_info, False
    generic = try_find_stop_by_slug(slug)
    if generic:
        return None, generic, True
    return None, None, False


def get_translated_slug(page_key: str, lang: str) -> str:
    if page_key in URL_SLUGS:
        return URL_SLUGS[page_key].get(lang, URL_SLUGS[page_key].get("en", page_key))
    return page_key


def normalize_lang(lang_code: str | None) -> str:
    if not lang_code:
        return DEFAULT_LANG
    lang_code = lang_code.lower()
    return lang_code if lang_code in SUPPORTED_LANGS else DEFAULT_LANG


def get_route_separator(lang_code: str) -> str:
    return ROUTE_SEPARATORS.get(lang_code, "-to-")


def parse_route_slug(slug: str, lang_code: str | None = None):
    """Analyse un slug 'ville-a-<sep>-ville-b' en vérifiant que les deux villes existent réellement."""
    current_lang = normalize_lang(lang_code)
    preferred_sep = get_route_separator(current_lang)
    seps_to_try = [preferred_sep] + [s for s in ALL_ROUTE_SEPARATORS if s != preferred_sep]

    for sep in seps_to_try:
        if sep not in slug:
            continue
        # Teste toutes les positions possibles du séparateur (gère ex. madrid-a-a-coruna)
        start = 0
        while True:
            pos = slug.find(sep, start)
            if pos == -1:
                break
            part_a = slug[:pos]
            part_b = slug[pos + len(sep) :]
            start = pos + 1
            if not part_a or not part_b:
                continue
            _, city_a, _ = resolve_city_slug(part_a)
            if not city_a:
                continue
            _, city_b, _ = resolve_city_slug(part_b)
            if city_b and city_a["id"] != city_b["id"]:
                return part_a, part_b, sep
    return None, None, None


def translate_text(lang: str, key: str, **t_kwargs) -> str:
    dict_lang = TRANSLATIONS.get(lang) or {}
    fallback_fr = TRANSLATIONS.get(DEFAULT_LANG) or {}
    fallback_en = TRANSLATIONS.get("en") or {}

    lookup_key = key
    if "count" in t_kwargs:
        count = t_kwargs["count"]
        plural_key = f"{key}_one" if count == 1 else f"{key}_other"
        if plural_key in dict_lang or plural_key in fallback_fr or plural_key in fallback_en:
            lookup_key = plural_key

    text = dict_lang.get(lookup_key)
    if text is None:
        text = fallback_fr.get(lookup_key)
    if text is None:
        text = fallback_en.get(lookup_key)
    if text is None:
        text = dict_lang.get(key) or fallback_fr.get(key) or fallback_en.get(key) or key

    for k, v in t_kwargs.items():
        text = text.replace(f"{{{k}}}", str(v))
    return text


def build_lang_urls(page_key: str, path_slug: str | None = None) -> dict[str, str]:
    urls: dict[str, str] = {}
    is_city_page = page_key == "city"
    city_data = TOP_HUBS.get(path_slug) if (is_city_page and path_slug) else None

    for lang in SUPPORTED_LANGS:
        if is_city_page and city_data:
            local_slug = city_data["slugs"].get(lang, city_data["slugs"].get("default"))
            current_slug = f"bus/{local_slug}"
        elif path_slug is not None and not is_city_page:
            current_slug = path_slug
        else:
            current_slug = get_translated_slug(page_key, lang)

        prefix = BASE_URL if lang == DEFAULT_LANG else f"{BASE_URL}/{lang}"
        if current_slug and current_slug != "home":
            urls[lang] = f"{prefix}/{current_slug}"
        else:
            urls[lang] = f"{prefix}/"

    urls["x-default"] = urls.get("en", urls.get(DEFAULT_LANG, BASE_URL + "/"))
    return urls


def get_og_locales(lang: str) -> tuple[str | None, list[str]]:
    og_locale = OG_LOCALES.get(lang, OG_LOCALES.get(DEFAULT_LANG))
    og_locale_alternates = [OG_LOCALES[l] for l in SUPPORTED_LANGS if l in OG_LOCALES and l != lang]
    return og_locale, og_locale_alternates


def get_seo_meta(page_key: str, lang: str, path_slug: str | None = None) -> dict:
    lang = normalize_lang(lang)
    page_conf = SEO_CONFIG.get(page_key, {})
    lang_conf = page_conf.get(lang) or page_conf.get(DEFAULT_LANG, {})

    lang_urls = build_lang_urls(page_key, path_slug=path_slug)
    current_url = lang_urls.get(lang, BASE_URL + "/")

    title = lang_conf.get("title", "Liniabus")
    description = lang_conf.get(
        "description",
        "Liniabus — Carte interactive des bus directs longue distance en Europe.",
    )
    og_locale, og_locale_alternates = get_og_locales(lang)

    return {
        "page_title": title,
        "page_description": description,
        "canonical_url": current_url,
        "og_title": title,
        "og_description": description,
        "og_url": current_url,
        "og_locale": og_locale,
        "og_locale_alternates": og_locale_alternates,
        "hreflang_urls": lang_urls,
    }


def get_structured_data(page_key: str, lang: str, current_url: str) -> str | None:
    data = []
    if page_key == "home":
        data.append({
            "@context": "https://schema.org",
            "@type": "Organization",
            "name": "Liniabus",
            "url": BASE_URL + "/",
            "logo": BASE_URL + "/static/logo.png",
        })
        prefix = BASE_URL if lang == DEFAULT_LANG else f"{BASE_URL}/{lang}"
        data.append({
            "@context": "https://schema.org",
            "@type": "WebSite",
            "name": "Liniabus - European Direct Bus Map",
            "url": BASE_URL + "/",
            "potentialAction": {
                "@type": "SearchAction",
                "target": f"{prefix}/{get_translated_slug('map', lang)}?q={{search_term_string}}",
                "query-input": "required name=search_term_string",
            },
        })
    if page_key == "map":
        data.append({
            "@context": "https://schema.org",
            "@type": "WebApplication",
            "name": "Liniabus",
            "description": "Interactive European direct bus map by travel time, with travel date, weekend, round-trip, and multi-origin filters, plus two-city direct meeting point explorer.",
            "url": current_url,
            "applicationCategory": "TravelApplication",
            "provider": {"@type": "Organization", "name": "Liniabus", "url": BASE_URL + "/"},
            "areaServed": {"@type": "AdministrativeArea", "name": "Europe"},
        })
    if page_key == "about":
        data.append({
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": translate_text(lang, "faq_free_q"),
                    "acceptedAnswer": {"@type": "Answer", "text": translate_text(lang, "faq_free_a")},
                },
                {
                    "@type": "Question",
                    "name": translate_text(lang, "faq_countries_q"),
                    "acceptedAnswer": {"@type": "Answer", "text": translate_text(lang, "faq_countries_a")},
                },
                {
                    "@type": "Question",
                    "name": translate_text(lang, "faq_update_q"),
                    "acceptedAnswer": {"@type": "Answer", "text": translate_text(lang, "faq_update_a")},
                },
                {
                    "@type": "Question",
                    "name": translate_text(lang, "faq_data_q"),
                    "acceptedAnswer": {"@type": "Answer", "text": translate_text(lang, "faq_data_a")},
                },
            ],
        })
    if page_key == "data":
        idx_meta = _load_stop_index()
        ds_obj: dict = {
            "@context": "https://schema.org",
            "@type": "Dataset",
            "name": f"{translate_text(lang, 'data_page_title')} — Liniabus",
            "description": translate_text(lang, "data_page_lead"),
            "url": current_url,
            "isAccessibleForFree": True,
            "inLanguage": lang,
            "creator": {"@type": "Organization", "name": "Liniabus", "url": BASE_URL + "/"},
            "spatialCoverage": {"@type": "Place", "name": "Europe"},
            "distribution": [
                {
                    "@type": "DataDownload",
                    "encodingFormat": "application/zip",
                    "contentUrl": f"{BASE_URL}/download/gtfs_unifie",
                },
                {
                    "@type": "DataDownload",
                    "encodingFormat": "application/json",
                    "contentUrl": f"{BASE_URL}/api/network_stats",
                },
            ],
        }
        if idx_meta.get("feed_min_date") and idx_meta.get("feed_max_date"):
            ds_obj["temporalCoverage"] = f"{idx_meta['feed_min_date']}/{idx_meta['feed_max_date']}"
        if idx_meta.get("built_at"):
            ds_obj["dateModified"] = idx_meta["built_at"]
        data.append(ds_obj)
    if page_key in {"home", "map", "about", "data", "legal"}:
        items = [{"@type": "ListItem", "position": 1, "name": "Liniabus", "item": BASE_URL + "/"}]
        if page_key == "data":
            about_url = build_lang_urls("about").get(lang, BASE_URL + "/a-propos")
            items.append({
                "@type": "ListItem",
                "position": 2,
                "name": translate_text(lang, "nav_info"),
                "item": about_url,
            })
            items.append({
                "@type": "ListItem",
                "position": 3,
                "name": "Data",
                "item": current_url,
            })
        elif page_key != "home":
            name_map = {"map": "Map", "about": "About", "legal": "Legal"}
            items.append({
                "@type": "ListItem",
                "position": 2,
                "name": name_map.get(page_key, page_key.title()),
                "item": current_url,
            })
        data.append({"@context": "https://schema.org", "@type": "BreadcrumbList", "itemListElement": items})

    if not data:
        return None
    try:
        return json.dumps(data, ensure_ascii=False)
    except Exception:
        return None


# --- REQUÊTES BDD GTFS ---


def get_stop_info_and_routes(stop_id_input: str) -> dict:
    try:
        idx = _load_stop_index()
        s_id = str(stop_id_input)
        with closing(get_db()) as conn:
            stop_row = conn.execute(
                "SELECT stop_id, stop_name, stop_lat, stop_lon FROM stops WHERE stop_id = ?",
                (s_id,),
            ).fetchone()

            if not stop_row:
                return {"error": f"L'arrêt avec l'ID '{s_id}' n'a pas été trouvé."}

            stop_details = {
                "stop_id": stop_row["stop_id"],
                "stop_name": stop_row["stop_name"] or "",
                "stop_lat": float(stop_row["stop_lat"]) if stop_row["stop_lat"] is not None else None,
                "stop_lon": float(stop_row["stop_lon"]) if stop_row["stop_lon"] is not None else None,
            }

            op_expr = "COALESCE(r.operator_id, '') as operator_id" if idx["has_operator_col"] else "'' as operator_id"
            count_expr = (
                "t.stop_count as stop_count"
                if idx["has_stop_count_col"]
                else "(SELECT COUNT(*) FROM stop_times WHERE trip_id = t.trip_id) as stop_count"
            )
            non_terminus_filter = (
                "CAST(st.stop_sequence AS INTEGER) < t.stop_count"
                if idx["has_stop_count_col"]
                else "EXISTS (SELECT 1 FROM stop_times st2 WHERE st2.trip_id = st.trip_id AND CAST(st2.stop_sequence AS INTEGER) > CAST(st.stop_sequence AS INTEGER))"
            )
            days_expr = "COALESCE(t.days_mask, 127) as days_mask" if idx.get("has_days_mask_col") else "127 as days_mask"
            if idx.get("has_trip_schedule_cols"):
                sched_expr = (
                    "COALESCE(t.departures_per_week, 0) as departures_per_week, "
                    "COALESCE(t.avg_daily_departures, 0) as avg_daily_departures, "
                    "t.first_departure_min, t.last_departure_min, COALESCE(t.is_seasonal, 0) as is_seasonal"
                )
                order_expr = "departures_per_week DESC, stop_count DESC"
            else:
                sched_expr = (
                    "0 as departures_per_week, 0 as avg_daily_departures, "
                    "NULL as first_departure_min, NULL as last_departure_min, 0 as is_seasonal"
                )
                order_expr = "stop_count DESC"

            pickup_filter = "AND COALESCE(st.pickup_type, 0) != 1" if idx.get("has_pickup_col") else ""

            query = f"""
                SELECT
                    t.trip_id,
                    t.route_id,
                    MIN(CAST(st.stop_sequence AS INTEGER)) as origin_seq,
                    COALESCE(t.trip_headsign, '') as trip_headsign,
                    COALESCE(r.route_long_name, '') as route_long_name,
                    COALESCE(r.route_short_name, '') as route_short_name,
                    {op_expr},
                    {count_expr},
                    {days_expr},
                    {sched_expr}
                FROM stop_times st
                JOIN trips t ON st.trip_id = t.trip_id
                JOIN routes r ON t.route_id = r.route_id
                WHERE st.stop_id = ?
                  AND {non_terminus_filter}
                  {pickup_filter}
                GROUP BY t.trip_id
                ORDER BY {order_expr}
            """
            routes_cursor = conn.execute(query, (s_id,))
            passing_routes = []
            seen_routes = set()
            route_op_counts: dict[tuple[str, str], int] = {}
            trip_origin_seq: dict[str, int] = {}

            for row in routes_cursor:
                route_id = row["route_id"]
                headsign = row["trip_headsign"]
                long_name = row["route_long_name"]
                short_name = row["route_short_name"]
                display_name = headsign or long_name or short_name or "Itinéraire sans nom"
                operator = row["operator_id"] or get_operator_from_id(route_id)

                uniq_key = (route_id, display_name, operator)
                rk = (route_id, operator)
                if uniq_key not in seen_routes and route_op_counts.get(rk, 0) < 2:
                    seen_routes.add(uniq_key)
                    route_op_counts[rk] = route_op_counts.get(rk, 0) + 1
                    t_id = row["trip_id"]
                    trip_origin_seq[t_id] = int(row["origin_seq"])
                    passing_routes.append({
                        "trip_id": t_id,
                        "route_id": route_id,
                        "display_name": display_name,
                        "operator": operator,
                        "departures_per_week": round(float(row["departures_per_week"]), 1) if row["departures_per_week"] else 0.0,
                        "avg_daily_departures": round(float(row["avg_daily_departures"]), 1) if row["avg_daily_departures"] else 0.0,
                        "first_departure_min": int(row["first_departure_min"]) if row["first_departure_min"] is not None else None,
                        "last_departure_min": int(row["last_departure_min"]) if row["last_departure_min"] is not None else None,
                        "days_mask": int(row["days_mask"]) if row["days_mask"] is not None else 127,
                        "is_seasonal": bool(row["is_seasonal"]),
                        "origin": "",
                        "terminus": "",
                        "all_stops": [],
                        "stops_count": 0,
                        "downstream_stops": [],
                        "downstream_count": 0,
                    })

            # Charge en une passe tous les arrêts de chaque ligne complète (amont + aval)
            if trip_origin_seq:
                t_ids = list(trip_origin_seq.keys())
                all_by_trip: dict[str, list[str]] = {t_id: [] for t_id in t_ids}
                downstream_by_trip: dict[str, list[str]] = {t_id: [] for t_id in t_ids}
                chunk_size = 400
                for start in range(0, len(t_ids), chunk_size):
                    chunk = t_ids[start : start + chunk_size]
                    placeholders = ",".join("?" for _ in chunk)
                    ds_rows = conn.execute(
                        f"""
                        SELECT st.trip_id, CAST(st.stop_sequence AS INTEGER) as seq, s.stop_name
                        FROM stop_times st
                        JOIN stops s ON st.stop_id = s.stop_id
                        WHERE st.trip_id IN ({placeholders})
                        ORDER BY st.trip_id, seq
                        """,
                        chunk,
                    )
                    for ds_r in ds_rows:
                        tid = ds_r["trip_id"]
                        sname = ds_r["stop_name"] or ""
                        if not sname:
                            continue
                        if not all_by_trip[tid] or all_by_trip[tid][-1] != sname:
                            all_by_trip[tid].append(sname)
                        if ds_r["seq"] > trip_origin_seq[tid]:
                            if not downstream_by_trip[tid] or downstream_by_trip[tid][-1] != sname:
                                downstream_by_trip[tid].append(sname)

                filtered_routes = []
                for route_entry in passing_routes:
                    tid = route_entry["trip_id"]
                    ds_list = downstream_by_trip.get(tid, [])
                    all_list = all_by_trip.get(tid, [])
                    if not ds_list or len(all_list) < 2:
                        continue
                    route_entry["origin"] = all_list[0]
                    route_entry["terminus"] = all_list[-1]
                    route_entry["all_stops"] = all_list
                    route_entry["stops_count"] = len(all_list)
                    route_entry["downstream_stops"] = ds_list
                    route_entry["downstream_count"] = len(ds_list)
                    filtered_routes.append(route_entry)
                passing_routes = filtered_routes

            if not passing_routes:
                return {"stop_info": stop_details, "routes": [], "message": "Aucun itinéraire pour cet arrêt."}
            return {"stop_info": stop_details, "routes": passing_routes}

    except Exception as e:
        app.logger.error(f"SQL Error in get_stop_info: {e}")
        return {"error": "Erreur serveur lors de la récupération des données GTFS."}


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw or not isinstance(raw, str):
        return None
    raw = raw.strip()
    if len(raw) != 10:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _date_offset_in_feed(idx: dict, raw_date: str | None) -> tuple[int | None, str | None]:
    """Valide une date ISO contre [feed_min_date, feed_max_date] et retourne (offset, erreur)."""
    if not raw_date:
        return None, None
    dt = _parse_iso_date(raw_date)
    if dt is None:
        return None, "Format de date invalide (attendu YYYY-MM-DD)."
    min_d = _parse_iso_date(idx.get("feed_min_date"))
    max_d = _parse_iso_date(idx.get("feed_max_date"))
    if min_d is None or max_d is None:
        return None, None
    if dt < min_d or dt > max_d:
        return None, f"Date hors validité GTFS ({min_d.isoformat()} → {max_d.isoformat()})."
    return (dt - min_d).days, None


def _blob_has_offset(blob: bytes | None, offset: int) -> bool:
    if not blob or offset < 0:
        return False
    byte_i = offset >> 3
    if byte_i >= len(blob):
        return False
    return bool((blob[byte_i] >> (offset & 7)) & 1)


def _get_upcoming_weekends(idx: dict) -> list[tuple[str, str]]:
    """Retourne tous les week-ends (ven→dim, ou sam→dim pour le samedi en cours) dans la validité du GTFS."""
    min_d = _parse_iso_date(idx.get("feed_min_date"))
    max_d = _parse_iso_date(idx.get("feed_max_date"))
    if min_d is None or max_d is None:
        return []
    ref = max(date.today(), min_d)
    if ref > max_d:
        return []

    weekends: list[tuple[str, str]] = []
    wd = ref.weekday()
    if wd == 5:  # Samedi en cours : sam -> dim, puis vendredis suivants
        sat_ret = ref + timedelta(days=1)
        if sat_ret <= max_d:
            weekends.append((ref.isoformat(), sat_ret.isoformat()))
        first_fri = ref + timedelta(days=6)
    elif wd == 6:  # Dimanche : vendredi suivant
        first_fri = ref + timedelta(days=5)
    else:  # Lundi..Vendredi : vendredi à venir
        first_fri = ref + timedelta(days=(4 - wd))

    cur_fri = first_fri
    while cur_fri + timedelta(days=2) <= max_d:
        if cur_fri >= min_d:
            weekends.append((cur_fri.isoformat(), (cur_fri + timedelta(days=2)).isoformat()))
        cur_fri += timedelta(days=7)

    return weekends


def _get_upcoming_weekend_dates(idx: dict) -> tuple[str, str] | None:
    """Retourne (depart_iso, retour_iso) du prochain week-end dans la validité du GTFS."""
    wks = _get_upcoming_weekends(idx)
    return wks[0] if wks else None


def _resolve_weekend_param(idx: dict, weekend: bool | str | None) -> tuple[tuple[str, str] | None, str | None]:
    """Résout weekend=True (prochain week-end) ou weekend='YYYY-MM-DD' (date de départ choisie)."""
    if not weekend:
        return None, None
    if weekend is True or str(weekend).strip().lower() in {"1", "true", "yes"}:
        wk = _get_upcoming_weekend_dates(idx)
        if wk is None:
            return None, "Aucun week-end disponible dans la période de validité GTFS."
        return wk, None

    dep_d = _parse_iso_date(str(weekend).strip())
    if dep_d is None:
        return None, "Date de week-end invalide (attendu YYYY-MM-DD)."
    min_d = _parse_iso_date(idx.get("feed_min_date"))
    max_d = _parse_iso_date(idx.get("feed_max_date"))
    if min_d is None or max_d is None:
        return None, "Validité GTFS indisponible."
    if dep_d.weekday() == 4:
        ret_d = dep_d + timedelta(days=2)
    elif dep_d.weekday() == 5:
        ret_d = dep_d + timedelta(days=1)
    else:
        return None, "Un week-end doit débuter un vendredi ou un samedi."
    if dep_d < min_d or ret_d > max_d:
        return None, f"Week-end hors validité GTFS ({min_d.isoformat()} → {max_d.isoformat()})."
    return (dep_d.isoformat(), ret_d.isoformat()), None


def _get_feed_meta_public(idx: dict) -> dict:
    weekends = _get_upcoming_weekends(idx)
    first_wk = weekends[0] if weekends else None
    raw_min = _parse_iso_date(idx.get("feed_min_date"))
    raw_max = _parse_iso_date(idx.get("feed_max_date"))
    today_d = date.today()
    effective_min = raw_min
    if raw_min and raw_max and today_d > raw_min:
        effective_min = min(today_d, raw_max)
    return {
        "min_date": effective_min.isoformat() if effective_min else idx.get("feed_min_date"),
        "max_date": idx.get("feed_max_date"),
        "built_at": idx.get("built_at"),
        "has_prev_snapshot": bool(idx.get("has_prev_snapshot")),
        "weekend_depart": first_wk[0] if first_wk else None,
        "weekend_return": first_wk[1] if first_wk else None,
        "weekends": [{"depart": d, "return": r} for d, r in weekends],
    }


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def _decode_edge_polyline(encoded: str, prec: int = 10000) -> list[list[float]]:
    """Décode une polyline Google Encoded Polyline (edge_shapes) vers [[lat, lon], ...]."""
    pts: list[list[float]] = []
    idx = 0
    lat = 0
    lon = 0
    n = len(encoded)
    while idx < n:
        shift = 0
        res = 0
        while idx < n:
            b = ord(encoded[idx]) - 63
            idx += 1
            res |= (b & 0x1F) << shift
            shift += 5
            if b < 0x20:
                break
        lat += ~(res >> 1) if (res & 1) else (res >> 1)

        shift = 0
        res = 0
        while idx < n:
            b = ord(encoded[idx]) - 63
            idx += 1
            res |= (b & 0x1F) << shift
            shift += 5
            if b < 0x20:
                break
        lon += ~(res >> 1) if (res & 1) else (res >> 1)

        pts.append([round(lat / prec, 5), round(lon / prec, 5)])
    return pts


def _approx_km(p: list[float], q: list[float]) -> float:
    cos_lat = math.cos(math.radians((p[0] + q[0]) * 0.5))
    return math.hypot((p[0] - q[0]) * 111.32, (p[1] - q[1]) * 111.32 * cos_lat)


def _closest_on_shape(pts: list[list[float]], target: list[float]) -> tuple[int, float, list[float], float]:
    tx, ty = target[0], target[1]
    cos_lat = math.cos(math.radians(tx))
    best_d2 = 1e18
    best_i = 0
    best_t = 0.0
    best_p = pts[0]
    for i in range(len(pts) - 1):
        ax, ay = pts[i][0], pts[i][1]
        bx, by = pts[i + 1][0], pts[i + 1][1]
        dx = bx - ax
        dy = by - ay
        l2 = dx * dx + dy * dy
        if l2 > 1e-12:
            t = ((tx - ax) * dx + (ty - ay) * dy) / l2
            if t < 0.0:
                t = 0.0
            elif t > 1.0:
                t = 1.0
        else:
            t = 0.0
        px = ax + t * dx
        py = ay + t * dy
        d2 = (tx - px) ** 2 + ((ty - py) * cos_lat) ** 2
        if d2 < best_d2:
            best_d2 = d2
            best_i = i
            best_t = t
            best_p = [round(px, 5), round(py, 5)]
    return best_i, best_t, best_p, math.sqrt(best_d2) * 111.32


def _find_road_graph_path(
    start_id: str,
    goal_id: str,
    stops_by_id: dict,
    road_adj: dict[str, list[tuple[str, float]]],
    road_snap: dict[str, str],
) -> list[str] | None:
    """Trouve le plus court chemin routier (A*) sur le graphe edge_shapes entre deux arrêts."""
    if not road_adj or start_id == goal_id:
        return None
    s_node = road_snap.get(start_id, start_id) if (start_id in road_snap or start_id in road_adj) else None
    g_node = road_snap.get(goal_id, goal_id) if (goal_id in road_snap or goal_id in road_adj) else None
    if not s_node or not g_node or s_node == g_node:
        return None
    sm = stops_by_id.get(s_node)
    gm = stops_by_id.get(g_node)
    raw_a = stops_by_id.get(start_id)
    raw_b = stops_by_id.get(goal_id)
    if not sm or not gm or sm["stop_lat"] is None or gm["stop_lat"] is None:
        return None
    if raw_a and raw_b and raw_a["stop_lat"] is not None and raw_b["stop_lat"] is not None:
        raw_dkm = _approx_km([raw_a["stop_lat"], raw_a["stop_lon"]], [raw_b["stop_lat"], raw_b["stop_lon"]])
        tail_km = (
            (0.0 if s_node == start_id else _approx_km([raw_a["stop_lat"], raw_a["stop_lon"]], [sm["stop_lat"], sm["stop_lon"]]))
            + (0.0 if g_node == goal_id else _approx_km([raw_b["stop_lat"], raw_b["stop_lon"]], [gm["stop_lat"], gm["stop_lon"]]))
        )
        if raw_dkm > 0 and tail_km >= raw_dkm * 0.75:
            return None

    glat, glon = gm["stop_lat"], gm["stop_lon"]
    direct = _approx_km([sm["stop_lat"], sm["stop_lon"]], [glat, glon])
    max_dist = max(direct * 2.25, direct + 80.0)
    pq: list[tuple[float, float, str]] = [(direct, 0.0, s_node)]
    g_score: dict[str, float] = {s_node: 0.0}
    parent: dict[str, str] = {}

    while pq:
        _f, g, u = heapq.heappop(pq)
        if u == g_node:
            path = [u]
            while u in parent:
                u = parent[u]
                path.append(u)
            path.reverse()
            return path
        if g > g_score.get(u, 1e18):
            continue
        for v, w in road_adj.get(u, ()):
            ng = g + w
            if ng > max_dist or ng >= g_score.get(v, 1e18):
                continue
            sv = stops_by_id.get(v)
            if not sv or sv["stop_lat"] is None:
                continue
            h = _approx_km([sv["stop_lat"], sv["stop_lon"]], [glat, glon])
            if ng + h <= max_dist:
                g_score[v] = ng
                parent[v] = u
                heapq.heappush(pq, (ng + h, ng, v))
    return None


def _repair_trip_shape_points(
    raw_shape_points: list[list[float]],
    ordered_stops: list[dict],
    edge_shapes: dict[tuple[str, str], str],
    stops_by_id: dict | None = None,
    road_adj: dict[str, list[tuple[str, float]]] | None = None,
    road_snap: dict[str, str] | None = None,
) -> list[list[float]]:
    """
    Garantit qu'un tracé de ligne (/api/trip_details) suit la route de bout en bout sans saut droit :
    conserve la shape GTFS haute résolution sur chaque tronçon sain et remplace tout tronçon manquant
    ou comportant un saut en ligne droite par la géométrie routière pré-calculée (edge_shapes ou chemin A*).
    """
    valid_stops = [
        s for s in ordered_stops
        if s.get("stop_lat") is not None and s.get("stop_lon") is not None
    ]
    if len(valid_stops) < 2:
        return raw_shape_points

    has_raw = len(raw_shape_points) >= 3
    repaired: list[list[float]] = []

    for sa, sb in zip(valid_stops, valid_stops[1:]):
        a_id, b_id = sa["stop_id"], sb["stop_id"]
        pa = [float(sa["stop_lat"]), float(sa["stop_lon"])]
        pb = [float(sb["stop_lat"]), float(sb["stop_lon"])]
        if a_id == b_id:
            continue
        dkm = _approx_km(pa, pb)
        chosen: list[list[float]] | None = None

        if has_raw:
            ia, ta, proj_a, da = _closest_on_shape(raw_shape_points, pa)
            ib, tb, proj_b, db = _closest_on_shape(raw_shape_points, pb)
            if da <= 22.0 and db <= 22.0 and abs((ia + ta) - (ib + tb)) > 1e-4:
                if (ia + ta) < (ib + tb):
                    inner = [proj_a] + raw_shape_points[ia + 1 : ib + 1] + [proj_b]
                else:
                    inner = [proj_b] + raw_shape_points[ib + 1 : ia + 1] + [proj_a]
                    inner.reverse()
                trim_km = 0.8 if dkm < 25.0 else 3.0
                while len(inner) > 2 and _approx_km(inner[0], pa) < trim_km:
                    inner.pop(0)
                while len(inner) > 2 and _approx_km(inner[-1], pb) < trim_km:
                    inner.pop()
                cand = [pa] + inner + [pb]
                if len(cand) >= 3:
                    slen = sum(_approx_km(cand[i], cand[i + 1]) for i in range(len(cand) - 1))
                    max_step = max(_approx_km(cand[i], cand[i + 1]) for i in range(len(cand) - 1))
                    bad_detour = dkm > 15.0 and slen > max(dkm * 2.2, dkm + 50.0)
                    bad_jump = (
                        max_step > 25.0
                        or (dkm >= 4.0 and max_step > dkm * 0.78)
                    )
                    if not bad_detour and not bad_jump:
                        chosen = cand

        if chosen is None and edge_shapes:
            ekey = (a_id, b_id) if a_id < b_id else (b_id, a_id)
            poly = edge_shapes.get(ekey)
            if poly:
                pts = _decode_edge_polyline(poly)
                if len(pts) >= 2:
                    if a_id > b_id:
                        pts.reverse()
                    pts[0] = pa
                    pts[-1] = pb
                    chosen = pts

        if chosen is None and edge_shapes and road_adj and stops_by_id and dkm > 5.0:
            path_nodes = _find_road_graph_path(a_id, b_id, stops_by_id, road_adj, road_snap or {})
            if path_nodes and len(path_nodes) >= 2:
                stitched: list[list[float]] = []
                if path_nodes[0] != a_id:
                    stitched.append(pa)
                for u, v in zip(path_nodes, path_nodes[1:]):
                    ek = (u, v) if u < v else (v, u)
                    poly = edge_shapes.get(ek)
                    if poly:
                        seg = _decode_edge_polyline(poly)
                        if u > v:
                            seg.reverse()
                    else:
                        su, sv = stops_by_id.get(u), stops_by_id.get(v)
                        seg = [[su["stop_lat"], su["stop_lon"]], [sv["stop_lat"], sv["stop_lon"]]] if (su and sv) else []
                    if seg:
                        if not stitched:
                            stitched.extend(seg)
                        else:
                            stitched.extend(seg[1:])
                if path_nodes[-1] != b_id:
                    stitched.append(pb)
                if len(stitched) >= 3:
                    stitched[0] = pa
                    stitched[-1] = pb
                    chosen = stitched

        if chosen is None:
            chosen = [pa, pb]

        if not repaired:
            repaired.extend(chosen)
        else:
            repaired.extend(chosen[1:])

    return repaired if len(repaired) >= 2 else raw_shape_points


def get_trip_details_and_shape(trip_id_input: str) -> dict:
    try:
        idx = _load_stop_index()
        t_id = str(trip_id_input)
        op_expr = "COALESCE(r.operator_id, '') as operator_id" if idx["has_operator_col"] else "'' as operator_id"
        days_expr = "COALESCE(t.days_mask, 127) as days_mask" if idx.get("has_days_mask_col") else "127 as days_mask"
        sched_expr = (
            "t.valid_from, t.valid_to, t.avg_daily_departures, t.departures_per_week, "
            "t.first_departure_min, t.last_departure_min, COALESCE(t.is_seasonal, 0) as is_seasonal"
            if idx.get("has_trip_schedule_cols")
            else "NULL as valid_from, NULL as valid_to, NULL as avg_daily_departures, NULL as departures_per_week, "
                 "NULL as first_departure_min, NULL as last_departure_min, 0 as is_seasonal"
        )

        with closing(get_db()) as conn:
            trip_row = conn.execute(
                f"""
                SELECT
                    t.trip_id,
                    t.shape_id,
                    t.route_id,
                    COALESCE(t.trip_headsign, '') as trip_headsign,
                    COALESCE(r.route_long_name, '') as route_long_name,
                    COALESCE(r.route_short_name, '') as route_short_name,
                    {op_expr},
                    {days_expr},
                    {sched_expr}
                FROM trips t
                LEFT JOIN routes r ON t.route_id = r.route_id
                WHERE t.trip_id = ?
                """,
                (t_id,),
            ).fetchone()

            if not trip_row:
                return {"error": "Voyage non trouvé."}

            shape_id = trip_row["shape_id"]
            operator = trip_row["operator_id"] or get_operator_from_id(trip_row["route_id"])
            display_name = (
                trip_row["trip_headsign"]
                or trip_row["route_long_name"]
                or trip_row["route_short_name"]
                or ""
            )

            stops_query = """
                SELECT
                    s.stop_id, s.stop_name, s.stop_lat, s.stop_lon, st.stop_sequence, st.arrival_time, st.departure_time
                FROM stop_times st
                JOIN stops s ON st.stop_id = s.stop_id
                WHERE st.trip_id = ?
                ORDER BY CAST(st.stop_sequence AS INTEGER)
            """
            ordered_stops = []
            for row in conn.execute(stops_query, (t_id,)):
                ordered_stops.append({
                    "stop_id": row["stop_id"],
                    "stop_name": row["stop_name"] or "",
                    "stop_lat": float(row["stop_lat"]) if row["stop_lat"] is not None else None,
                    "stop_lon": float(row["stop_lon"]) if row["stop_lon"] is not None else None,
                    "arrival_time": row["arrival_time"],
                    "departure_time": row["departure_time"],
                })

            trip_shape_points = []
            if shape_id:
                shape_query = """
                    SELECT shape_pt_lat, shape_pt_lon
                    FROM shapes
                    WHERE shape_id = ?
                    ORDER BY shape_pt_sequence
                """
                for row in conn.execute(shape_query, (str(shape_id),)):
                    if row["shape_pt_lat"] is not None and row["shape_pt_lon"] is not None:
                        trip_shape_points.append([float(row["shape_pt_lat"]), float(row["shape_pt_lon"])])

            trip_shape_points = _repair_trip_shape_points(
                trip_shape_points,
                ordered_stops,
                idx.get("edge_shapes") or {},
                stops_by_id=idx.get("stops_by_id"),
                road_adj=idx.get("road_adj"),
                road_snap=idx.get("road_snap"),
            )

            combined_days_mask = int(trip_row["days_mask"]) if trip_row["days_mask"] is not None else 127
            valid_from = trip_row["valid_from"]
            valid_to = trip_row["valid_to"]
            avg_daily = float(trip_row["avg_daily_departures"]) if trip_row["avg_daily_departures"] is not None else None
            per_week = float(trip_row["departures_per_week"]) if trip_row["departures_per_week"] is not None else None
            first_dep = int(trip_row["first_departure_min"]) if trip_row["first_departure_min"] is not None else None
            last_dep = int(trip_row["last_departure_min"]) if trip_row["last_departure_min"] is not None else None
            is_seasonal = bool(trip_row["is_seasonal"])

            if idx.get("has_days_mask_col") and trip_row["route_id"]:
                extra_cols = (
                    ", valid_from, valid_to, avg_daily_departures, departures_per_week, "
                    "first_departure_min, last_departure_min, is_seasonal"
                    if idx.get("has_trip_schedule_cols")
                    else ""
                )
                sib_rows = conn.execute(
                    f"""
                    SELECT days_mask{extra_cols}
                    FROM trips
                    WHERE route_id = ? AND COALESCE(trip_headsign, '') = ?
                    """,
                    (trip_row["route_id"], trip_row["trip_headsign"] or ""),
                ).fetchall()
                if len(sib_rows) > 1:
                    agg = 0
                    sum_daily = 0.0
                    sum_week = 0.0
                    all_seasonal = True
                    for mr in sib_rows:
                        if mr["days_mask"] is not None:
                            agg |= int(mr["days_mask"])
                        if idx.get("has_trip_schedule_cols"):
                            if mr["valid_from"] and (not valid_from or mr["valid_from"] < valid_from):
                                valid_from = mr["valid_from"]
                            if mr["valid_to"] and (not valid_to or mr["valid_to"] > valid_to):
                                valid_to = mr["valid_to"]
                            if mr["avg_daily_departures"] is not None:
                                sum_daily = max(sum_daily, float(mr["avg_daily_departures"]))
                            if mr["departures_per_week"] is not None:
                                sum_week = max(sum_week, float(mr["departures_per_week"]))
                            if mr["first_departure_min"] is not None:
                                f_m = int(mr["first_departure_min"])
                                first_dep = f_m if first_dep is None else min(first_dep, f_m)
                            if mr["last_departure_min"] is not None:
                                l_m = int(mr["last_departure_min"])
                                last_dep = l_m if last_dep is None else max(last_dep, l_m)
                            if not mr["is_seasonal"]:
                                all_seasonal = False
                    if agg > 0:
                        combined_days_mask = agg
                    if idx.get("has_trip_schedule_cols"):
                        avg_daily = round(sum_daily, 1) if sum_daily else avg_daily
                        per_week = round(sum_week, 1) if sum_week else per_week
                        is_seasonal = all_seasonal

            return {
                "trip_id": t_id,
                "display_name": display_name,
                "stops": ordered_stops,
                "shape_points": trip_shape_points,
                "operator": operator,
                "days_mask": combined_days_mask,
                "valid_from": valid_from,
                "valid_to": valid_to,
                "avg_daily_departures": avg_daily,
                "departures_per_week": per_week,
                "first_departure_min": first_dep,
                "last_departure_min": last_dep,
                "is_seasonal": is_seasonal,
            }
    except Exception as e:
        app.logger.error(f"SQL Error in get_trip_details: {e}")
        return {"error": "Erreur serveur lors de la récupération des données de voyage."}


def get_ssr_connected_stops(stop_id: str, current_lang: str, source_slug: str | None = None) -> list[dict]:
    """Récupère les villes connectées en direct pour le maillage interne SEO (A vers B)."""
    idx = _load_stop_index()
    stop_id_str = str(stop_id)

    if not source_slug:
        hub_key = idx["stop_id_to_hub_key"].get(stop_id_str)
        if hub_key:
            hub_data = TOP_HUBS[hub_key]
            source_slug = hub_data["slugs"].get(current_lang, hub_data["slugs"].get("default"))
        elif stop_id_str in idx["stops_by_id"]:
            source_slug = idx["stops_by_id"][stop_id_str]["stop_slug"]
        else:
            source_slug = "depart"

    try:
        with closing(get_db()) as conn:
            if idx.get("has_direct_links"):
                cursor = conn.execute(
                    """
                    SELECT dl.dest_stop_id AS stop_id, s.stop_name
                    FROM direct_links dl
                    JOIN stops s ON dl.dest_stop_id = s.stop_id
                    WHERE dl.origin_stop_id = ?
                    GROUP BY dl.dest_stop_id
                    ORDER BY MAX(dl.departures_per_week) DESC, s.stop_name
                    LIMIT 80
                    """,
                    (stop_id_str,),
                )
            else:
                cursor = conn.execute(
                    """
                    SELECT DISTINCT s.stop_id, s.stop_name
                    FROM stop_times st1
                    JOIN stop_times st2 ON st1.trip_id = st2.trip_id
                    JOIN stops s ON st2.stop_id = s.stop_id
                    WHERE st1.stop_id = ? AND st2.stop_id != ?
                      AND CAST(st1.stop_sequence AS INTEGER) < CAST(st2.stop_sequence AS INTEGER)
                    ORDER BY s.stop_name
                    LIMIT 80
                    """,
                    (stop_id_str, stop_id_str),
                )
            results = []
            sep = get_route_separator(current_lang)
            prefix = BASE_URL if current_lang == DEFAULT_LANG else f"{BASE_URL}/{current_lang}"

            for row in cursor:
                s_id = row["stop_id"]
                s_name = row["stop_name"] or ""
                hub_key = idx["stop_id_to_hub_key"].get(s_id)
                if hub_key:
                    hub_data = TOP_HUBS[hub_key]
                    city_slug = hub_data["slugs"].get(current_lang, hub_data["slugs"].get("default"))
                else:
                    stop_entry = idx["stops_by_id"].get(s_id)
                    city_slug = stop_entry["stop_slug"] if stop_entry else simple_slugify(s_name)

                if not city_slug:
                    continue
                results.append({"name": s_name, "url": f"{prefix}/bus/{source_slug}{sep}{city_slug}"})
            return results
    except Exception as e:
        app.logger.error(f"Erreur SSR connected_stops : {e}")
        return []


# --- RENDU DE PAGE ---


_NETWORK_STATS_LOCK = threading.Lock()
_NETWORK_STATS_CACHE: dict | None = None
_NETWORK_STATS_MTIME: float | None = None


def _fmt_hm(total_min: int | float | None) -> str:
    if total_min is None:
        return "—"
    m_int = max(0, int(round(total_min)))
    h, m = divmod(m_int, 60)
    return f"{h}h{m:02d}" if h else f"{m} min"


def _get_network_data_stats() -> dict:
    """Calcule et met en cache les grands chiffres du réseau GTFS (invalidé automatiquement si gtfs.sqlite change)."""
    global _NETWORK_STATS_CACHE, _NETWORK_STATS_MTIME
    db_path = _db_file_path()
    try:
        mtime = os.path.getmtime(db_path) if os.path.exists(db_path) else None
    except OSError:
        mtime = None

    with _NETWORK_STATS_LOCK:
        if _NETWORK_STATS_CACHE is not None and _NETWORK_STATS_MTIME == mtime:
            return _NETWORK_STATS_CACHE

        idx = _load_stop_index()
        stops_by_id = idx["stops_by_id"]
        hub_excluded_ops = {op_id for op_id, cfg in OPERATORS.items() if cfg.get("exclude_from_meeting_point")}

        empty_stats = {
            "summary": {
                "cities_count": len(stops_by_id),
                "countries_count": 0,
                "regions_count": 0,
                "routes_count": 0,
                "trips_count": 0,
                "links_count": 0,
                "unique_od_count": 0,
                "undirected_pairs_count": 0,
                "direct_single_bus_links": 0,
                "seasonal_links_count": 0,
                "operators_count": len(idx.get("active_operator_ids") or []),
                "international_pct": 0.0,
                "avg_direct_duration_label": "—",
                "feed_min_date": idx.get("feed_min_date"),
                "feed_max_date": idx.get("feed_max_date"),
                "built_at": idx.get("built_at"),
            },
            "top_hubs_direct": [],
            "top_hubs_all": [],
            "longest_lines": [],
            "busiest_intl_corridors": [],
            "busiest_domestic_corridors": [],
            "operators_breakdown": [],
            "duration_buckets": [],
            "top_countries": [],
            "records": {},
        }
        if not idx.get("has_direct_links") or not os.path.exists(db_path):
            _NETWORK_STATS_CACHE = empty_stats
            _NETWORK_STATS_MTIME = mtime
            return empty_stats

        cc_by_stop: dict[str, str] = {}
        regions_set: set[str] = set()
        cc_cities: dict[str, int] = {}
        for sid, s in stops_by_id.items():
            rid = s.get("region_id") or ""
            if rid:
                regions_set.add(rid)
                cc = rid[:2].upper()
                cc_by_stop[sid] = cc
                cc_cities[cc] = cc_cities.get(cc, 0) + 1

        with closing(get_db()) as conn:
            routes_count = int(conn.execute("SELECT COUNT(*) FROM routes").fetchone()[0])
            trips_count = int(conn.execute("SELECT COUNT(*) FROM trips").fetchone()[0])
            links_count = int(conn.execute("SELECT COUNT(*) FROM direct_links").fetchone()[0])
            unique_od_count = int(
                conn.execute("SELECT COUNT(*) FROM (SELECT DISTINCT origin_stop_id, dest_stop_id FROM direct_links)").fetchone()[0]
            )
            undirected_pairs_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM (SELECT DISTINCT MIN(origin_stop_id, dest_stop_id), MAX(origin_stop_id, dest_stop_id) FROM direct_links)"
                ).fetchone()[0]
            )
            seasonal_links_count = int(conn.execute("SELECT COUNT(*) FROM direct_links WHERE is_seasonal = 1").fetchone()[0])

            # International share
            intl_links = 0
            for r in conn.execute("SELECT origin_stop_id, dest_stop_id FROM direct_links"):
                c1 = cc_by_stop.get(r[0])
                c2 = cc_by_stop.get(r[1])
                if c1 and c2 and c1 != c2:
                    intl_links += 1
            international_pct = round(intl_links * 100.0 / links_count, 1) if links_count else 0.0

            # Clause SQL d'exclusion des opérateurs à correspondance hub (ex. Sindbad)
            if hub_excluded_ops:
                excl_ph = ",".join("?" for _ in hub_excluded_ops)
                excl_params = tuple(sorted(hub_excluded_ops))
                direct_where = f"operator_id NOT IN ({excl_ph})"
                direct_where_l = f"l.operator_id NOT IN ({excl_ph})"
                direct_where_t = f"t.operator_id NOT IN ({excl_ph})"
            else:
                excl_params = ()
                direct_where = "1=1"
                direct_where_l = "1=1"
                direct_where_t = "1=1"

            direct_single_bus_links = int(
                conn.execute(f"SELECT COUNT(*) FROM direct_links WHERE {direct_where}", excl_params).fetchone()[0]
            )
            avg_direct_min = conn.execute(
                f"SELECT AVG(min_duration_min) FROM direct_links WHERE {direct_where} AND min_duration_min IS NOT NULL",
                excl_params,
            ).fetchone()[0]

            # Opérateurs par ville (pour afficher les pastilles sur les hubs)
            ops_per_stop: dict[str, list[str]] = {}
            for r in conn.execute("SELECT DISTINCT origin_stop_id, operator_id FROM direct_links"):
                ops_per_stop.setdefault(r[0], []).append(r[1])
            for sid in ops_per_stop:
                ops_per_stop[sid].sort(
                    key=lambda op: (-(OPERATORS.get(op, DEFAULT_OPERATOR_STYLE).get("priority", 0)), op)
                )

            def _build_hubs(where_sql: str, params: tuple, filter_ops_set: set[str] | None = None) -> list[dict]:
                rows = conn.execute(
                    f"""
                    SELECT origin_stop_id, COUNT(DISTINCT dest_stop_id) AS dests
                    FROM direct_links
                    WHERE {where_sql}
                    GROUP BY origin_stop_id
                    ORDER BY dests DESC
                    LIMIT 10
                    """,
                    params,
                ).fetchall()
                max_d = rows[0]["dests"] if rows else 1
                out = []
                for rank, r in enumerate(rows, start=1):
                    sid = r["origin_stop_id"]
                    s = stops_by_id.get(sid) or {}
                    city_ops = [op for op in ops_per_stop.get(sid, []) if not filter_ops_set or op not in filter_ops_set]
                    out.append({
                        "rank": rank,
                        "stop_id": sid,
                        "name": s.get("stop_name") or sid,
                        "cc": cc_by_stop.get(sid, ""),
                        "destinations": int(r["dests"]),
                        "pct": round(r["dests"] * 100.0 / max_d, 1),
                        "operators": city_ops,
                    })
                return out

            top_hubs_direct = _build_hubs(direct_where, excl_params, filter_ops_set=hub_excluded_ops)
            top_hubs_all = _build_hubs("1=1", ())

            # Top 10 lignes directes les plus longues (1 par route_id distincte, hors hubs)
            long_rows = conn.execute(
                f"""
                SELECT t.route_id, l.origin_stop_id, l.dest_stop_id, l.operator_id,
                       l.distance_km, l.min_duration_min, l.sample_trip_id, t.stop_count
                FROM direct_links l
                JOIN trips t ON l.sample_trip_id = t.trip_id
                WHERE {direct_where_l} AND l.min_duration_min IS NOT NULL AND l.distance_km > 0
                ORDER BY l.distance_km DESC
                LIMIT 250
                """,
                excl_params,
            ).fetchall()
            longest_lines = []
            seen_routes: set[str] = set()
            seen_od_long: set[tuple[str, str]] = set()
            for r in long_rows:
                rid = r["route_id"]
                pair = (min(r["origin_stop_id"], r["dest_stop_id"]), max(r["origin_stop_id"], r["dest_stop_id"]))
                if rid in seen_routes or pair in seen_od_long:
                    continue
                seen_routes.add(rid)
                seen_od_long.add(pair)
                o = stops_by_id.get(r["origin_stop_id"]) or {}
                d = stops_by_id.get(r["dest_stop_id"]) or {}
                longest_lines.append({
                    "rank": len(longest_lines) + 1,
                    "origin_id": r["origin_stop_id"],
                    "origin_name": o.get("stop_name") or r["origin_stop_id"],
                    "origin_cc": cc_by_stop.get(r["origin_stop_id"], ""),
                    "dest_id": r["dest_stop_id"],
                    "dest_name": d.get("stop_name") or r["dest_stop_id"],
                    "dest_cc": cc_by_stop.get(r["dest_stop_id"], ""),
                    "trip_id": r["sample_trip_id"],
                    "operator_id": r["operator_id"],
                    "distance_km": int(round(r["distance_km"])),
                    "duration_min": int(r["min_duration_min"]),
                    "duration_label": _fmt_hm(r["min_duration_min"]),
                    "stop_count": int(r["stop_count"] or 0),
                })
                if len(longest_lines) >= 10:
                    break
            max_km = longest_lines[0]["distance_km"] if longest_lines else 1
            for item in longest_lines:
                item["pct"] = round(item["distance_km"] * 100.0 / max_km, 1)

            # Top 10 corridors les plus fréquents (internationaux & nationaux >= 60 km, hors aéroports/aires)
            corr_rows = conn.execute(
                f"""
                SELECT origin_stop_id, dest_stop_id,
                       SUM(departures_per_week) AS tot_wk,
                       MIN(min_duration_min) AS dur,
                       MAX(distance_km) AS dist,
                       GROUP_CONCAT(DISTINCT operator_id) AS ops_csv
                FROM direct_links
                WHERE {direct_where} AND min_duration_min IS NOT NULL
                GROUP BY origin_stop_id, dest_stop_id
                ORDER BY tot_wk DESC
                LIMIT 500
                """,
                excl_params,
            ).fetchall()

            def _is_airport_or_rest(name: str) -> bool:
                low = (name or "").lower()
                return any(w in low for w in ("airport", "aéroport", "flughafen", "tempo", "service", "autohof", "aire de"))

            busiest_intl: list[dict] = []
            busiest_dom: list[dict] = []
            seen_intl: set[tuple[str, str]] = set()
            seen_dom: set[tuple[str, str]] = set()
            for r in corr_rows:
                oid, did = r["origin_stop_id"], r["dest_stop_id"]
                o = stops_by_id.get(oid) or {}
                d = stops_by_id.get(did) or {}
                on, dn = o.get("stop_name") or oid, d.get("stop_name") or did
                if _is_airport_or_rest(on) or _is_airport_or_rest(dn):
                    continue
                c1, c2 = cc_by_stop.get(oid, ""), cc_by_stop.get(did, "")
                pair = (min(oid, did), max(oid, did))
                ops_list = sorted(
                    [op for op in (r["ops_csv"] or "").split(",") if op],
                    key=lambda op: (-(OPERATORS.get(op, DEFAULT_OPERATOR_STYLE).get("priority", 0)), op),
                )
                entry = {
                    "origin_id": oid,
                    "origin_name": on,
                    "origin_cc": c1,
                    "dest_id": did,
                    "dest_name": dn,
                    "dest_cc": c2,
                    "per_week": int(round(r["tot_wk"] or 0)),
                    "per_day": int(round((r["tot_wk"] or 0) / 7.0)),
                    "duration_label": _fmt_hm(r["dur"]),
                    "distance_km": int(round(r["dist"] or 0)),
                    "operators": ops_list,
                }
                if c1 and c2 and c1 != c2:
                    if pair not in seen_intl and len(busiest_intl) < 10:
                        seen_intl.add(pair)
                        entry["rank"] = len(busiest_intl) + 1
                        busiest_intl.append(entry)
                elif (r["dist"] or 0) >= 60:
                    if pair not in seen_dom and len(busiest_dom) < 10:
                        seen_dom.add(pair)
                        entry["rank"] = len(busiest_dom) + 1
                        busiest_dom.append(entry)
                if len(busiest_intl) >= 10 and len(busiest_dom) >= 10:
                    break

            for lst in (busiest_intl, busiest_dom):
                max_w = lst[0]["per_week"] if lst else 1
                for item in lst:
                    item["pct"] = round(item["per_week"] * 100.0 / max_w, 1)

            # Répartition par opérateur
            routes_by_op = {
                r[0]: int(r[1])
                for r in conn.execute("SELECT operator_id, COUNT(*) FROM routes GROUP BY operator_id").fetchall()
            }
            op_rows = conn.execute(
                """
                SELECT operator_id,
                       COUNT(*) AS links,
                       COUNT(DISTINCT origin_stop_id) AS cities,
                       MAX(distance_km) AS max_km,
                       AVG(min_duration_min) AS avg_dur
                FROM direct_links
                GROUP BY operator_id
                ORDER BY cities DESC, links DESC
                """
            ).fetchall()
            max_op_cities = op_rows[0]["cities"] if op_rows else 1
            operators_breakdown = []
            for r in op_rows:
                op_id = r["operator_id"]
                cfg = OPERATORS.get(op_id, DEFAULT_OPERATOR_STYLE)
                operators_breakdown.append({
                    "id": op_id,
                    "name": cfg.get("name", op_id),
                    "cities_count": int(r["cities"]),
                    "routes_count": routes_by_op.get(op_id, 0),
                    "links_count": int(r["links"]),
                    "max_distance_km": int(round(r["max_km"] or 0)),
                    "avg_duration_label": _fmt_hm(r["avg_dur"]),
                    "hub_transfer_note": bool(cfg.get("hub_transfer_note")),
                    "pct_cities": round(r["cities"] * 100.0 / max_op_cities, 1),
                    "color": cfg.get("color", "#6b7280"),
                    "badge_bg": cfg.get("badge_bg", "rgba(107, 114, 128, 0.12)"),
                    "badge_text": cfg.get("badge_text", "#4b5563"),
                    "badge_dark_bg": cfg.get("badge_dark_bg", "rgba(148, 163, 184, 0.16)"),
                    "badge_dark_text": cfg.get("badge_dark_text", "#cbd5e1"),
                })

            # Répartition des durées (trajets directs sans correspondance, aux 4 couleurs exactes de la carte)
            bucket_defs = [
                ("lt3", "< 3h", "#059669", "min_duration_min < 180"),
                ("3to6", "3–6h", "#0d9488", "min_duration_min >= 180 AND min_duration_min < 360"),
                ("6to10", "6–10h", "#2563eb", "min_duration_min >= 360 AND min_duration_min < 600"),
                ("gt10", "> 10h", "#4338ca", "min_duration_min >= 600"),
            ]
            tot_dur = max(
                1,
                int(
                    conn.execute(
                        f"SELECT COUNT(*) FROM direct_links WHERE {direct_where} AND min_duration_min IS NOT NULL",
                        excl_params,
                    ).fetchone()[0]
                ),
            )
            duration_buckets = []
            for key, label, color, cond in bucket_defs:
                cnt = int(
                    conn.execute(
                        f"SELECT COUNT(*) FROM direct_links WHERE {direct_where} AND {cond}",
                        excl_params,
                    ).fetchone()[0]
                )
                duration_buckets.append({
                    "key": key,
                    "label": label,
                    "color": color,
                    "count": cnt,
                    "pct": round(cnt * 100.0 / tot_dur, 1),
                })

            # Top 12 pays par nombre de villes desservies
            sorted_ccs = sorted(cc_cities.items(), key=lambda x: (-x[1], x[0]))[:12]
            max_cc = sorted_ccs[0][1] if sorted_ccs else 1
            top_countries = [
                {"rank": i + 1, "cc": cc, "cities_count": cnt, "pct": round(cnt * 100.0 / max_cc, 1)}
                for i, (cc, cnt) in enumerate(sorted_ccs)
            ]

            # Records insolites
            records: dict = {}
            ms_row = conn.execute(
                f"""
                SELECT t.trip_id, t.trip_headsign, t.stop_count, t.operator_id,
                       (SELECT st.stop_id FROM stop_times st WHERE st.trip_id = t.trip_id ORDER BY st.stop_sequence ASC LIMIT 1) AS first_stop
                FROM trips t
                WHERE {direct_where_t}
                ORDER BY t.stop_count DESC
                LIMIT 1
                """,
                excl_params,
            ).fetchone()
            if ms_row:
                records["most_stops_line"] = {
                    "trip_id": ms_row["trip_id"],
                    "name": ms_row["trip_headsign"],
                    "stop_count": int(ms_row["stop_count"]),
                    "operator_id": ms_row["operator_id"],
                    "origin_id": ms_row["first_stop"],
                }

            max_ops_cnt = max((len(v) for v in ops_per_stop.values()), default=0)
            if max_ops_cnt >= 2:
                multi_cities = [
                    {
                        "stop_id": sid,
                        "name": (stops_by_id.get(sid) or {}).get("stop_name") or sid,
                        "operators": ops,
                    }
                    for sid, ops in ops_per_stop.items()
                    if len(ops) == max_ops_cnt
                ]
                multi_cities.sort(key=lambda c: c["name"])
                records["max_operators_in_city"] = {
                    "count": max_ops_cnt,
                    "cities": multi_cities[:8],
                }

            if hub_excluded_ops:
                hub_row = conn.execute(
                    f"""
                    SELECT origin_stop_id, dest_stop_id, operator_id, distance_km, min_duration_min
                    FROM direct_links
                    WHERE operator_id IN ({excl_ph}) AND min_duration_min IS NOT NULL
                    ORDER BY distance_km DESC
                    LIMIT 1
                    """,
                    excl_params,
                ).fetchone()
                if hub_row:
                    records["longest_hub_link"] = {
                        "origin_id": hub_row["origin_stop_id"],
                        "origin_name": (stops_by_id.get(hub_row["origin_stop_id"]) or {}).get("stop_name") or hub_row["origin_stop_id"],
                        "dest_name": (stops_by_id.get(hub_row["dest_stop_id"]) or {}).get("stop_name") or hub_row["dest_stop_id"],
                        "operator_id": hub_row["operator_id"],
                        "distance_km": int(round(hub_row["distance_km"])),
                        "duration_label": _fmt_hm(hub_row["min_duration_min"]),
                    }

        result = {
            "summary": {
                "cities_count": len(stops_by_id),
                "countries_count": len(cc_cities),
                "regions_count": len(regions_set),
                "routes_count": routes_count,
                "trips_count": trips_count,
                "links_count": links_count,
                "unique_od_count": unique_od_count,
                "undirected_pairs_count": undirected_pairs_count,
                "direct_single_bus_links": direct_single_bus_links,
                "seasonal_links_count": seasonal_links_count,
                "operators_count": len(operators_breakdown),
                "international_pct": international_pct,
                "avg_direct_duration_label": _fmt_hm(avg_direct_min),
                "feed_min_date": idx.get("feed_min_date"),
                "feed_max_date": idx.get("feed_max_date"),
                "built_at": idx.get("built_at"),
            },
            "top_hubs_direct": top_hubs_direct,
            "top_hubs_all": top_hubs_all,
            "longest_lines": longest_lines,
            "busiest_intl_corridors": busiest_intl,
            "busiest_domestic_corridors": busiest_dom,
            "operators_breakdown": operators_breakdown,
            "duration_buckets": duration_buckets,
            "top_countries": top_countries,
            "records": records,
        }
        _NETWORK_STATS_CACHE = result
        _NETWORK_STATS_MTIME = mtime
        return result


@app.route("/api/network_stats")
@cache.cached(timeout=3600)
def api_network_stats():
    return jsonify(_get_network_data_stats())


_OVERVIEW_MAP_LOCK = threading.Lock()
_OVERVIEW_MAP_CACHE: dict | None = None
_OVERVIEW_MAP_MTIME: float | None = None


def _encode_poly_1e4(pts: list[tuple[float, float]]) -> str:
    out: list[str] = []
    prev_la = 0
    prev_lo = 0
    for lat, lon in pts:
        la = int(round(lat * 10000))
        lo = int(round(lon * 10000))
        for v in (la - prev_la, lo - prev_lo):
            v = ~(v << 1) if v < 0 else (v << 1)
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1F)) + 63))
                v >>= 5
            out.append(chr(v + 63))
        prev_la, prev_lo = la, lo
    return "".join(out)


def _get_network_overview_map() -> dict:
    """Retourne la géométrie allégée du réseau complet (régions desservies + tronçons routiers + grands hubs) pour /data."""
    global _OVERVIEW_MAP_CACHE, _OVERVIEW_MAP_MTIME
    db_path = _db_file_path()
    try:
        mtime = os.path.getmtime(db_path) if os.path.exists(db_path) else None
    except OSError:
        mtime = None

    with _OVERVIEW_MAP_LOCK:
        if _OVERVIEW_MAP_CACHE is not None and _OVERVIEW_MAP_MTIME == mtime:
            return _OVERVIEW_MAP_CACHE

        idx = _load_stop_index()
        stops_by_id = idx["stops_by_id"]
        edge_shapes = idx.get("edge_shapes") or {}
        active_ops = [op_id for op_id in (idx.get("active_operator_ids") or []) if op_id in OPERATORS]
        op_bit = {op_id: (1 << i) for i, op_id in enumerate(active_ops)}

        regions: dict[str, dict] = {}
        edges_mask: dict[tuple[str, str], int] = {}
        fallback_edges: list[list] = []
        hubs: list[list] = []

        if idx.get("has_direct_links") and os.path.exists(db_path):
            with closing(get_db()) as conn:
                # 1. Opérateurs actifs par ville -> agrégation par région NUTS-2
                ops_by_stop: dict[str, int] = {}
                for sid, op_id in conn.execute("SELECT DISTINCT origin_stop_id, operator_id FROM direct_links"):
                    b = op_bit.get(op_id, 0)
                    if b:
                        ops_by_stop[sid] = ops_by_stop.get(sid, 0) | b
                for sid, op_id in conn.execute("SELECT DISTINCT dest_stop_id, operator_id FROM direct_links"):
                    b = op_bit.get(op_id, 0)
                    if b:
                        ops_by_stop[sid] = ops_by_stop.get(sid, 0) | b

                for sid, s in stops_by_id.items():
                    rid = s.get("region_id")
                    if not rid:
                        continue
                    smask = ops_by_stop.get(sid, 0)
                    if not smask:
                        continue
                    reg = regions.get(rid)
                    if reg is None:
                        reg = {"c": 0, "m": 0, "o": {}}
                        regions[rid] = reg
                    reg["c"] += 1
                    reg["m"] |= smask
                    for op_id, b in op_bit.items():
                        if smask & b:
                            reg["o"][op_id] = reg["o"].get(op_id, 0) + 1

                # 2. Attribution des tronçons routiers (edge_shapes) par opérateur via les arrêts consécutifs
                consec_missing_by_op: dict[tuple[str, str], int] = {}
                hub_ops = {op_id for op_id, cfg in OPERATORS.items() if cfg.get("exclude_from_meeting_point")}
                for op_id, a, b in conn.execute(
                    """
                    SELECT DISTINCT t.operator_id,
                           CASE WHEN st1.stop_id < st2.stop_id THEN st1.stop_id ELSE st2.stop_id END,
                           CASE WHEN st1.stop_id < st2.stop_id THEN st2.stop_id ELSE st1.stop_id END
                    FROM stop_times st1
                    JOIN stop_times st2 ON st1.trip_id = st2.trip_id AND st2.stop_sequence = st1.stop_sequence + 1
                    JOIN trips t ON st1.trip_id = t.trip_id
                    """
                ):
                    if a == b:
                        continue
                    bit = op_bit.get(op_id, 0)
                    if not bit:
                        continue
                    key = (a, b)
                    if key in edge_shapes:
                        edges_mask[key] = edges_mask.get(key, 0) | bit
                    elif op_id not in hub_ops and op_id != "flixbus":
                        consec_missing_by_op[key] = consec_missing_by_op.get(key, 0) | bit

                # Pour les réseaux à hubs (ex. Sindbad), tague aussi les tronçons edge_shapes reliant deux villes desservies
                for h_op in hub_ops:
                    h_bit = op_bit.get(h_op, 0)
                    if not h_bit:
                        continue
                    h_stops = {sid for sid, m in ops_by_stop.items() if m & h_bit}
                    for key in edge_shapes:
                        if key[0] in h_stops and key[1] in h_stops:
                            edges_mask[key] = edges_mask.get(key, 0) | h_bit

                # Ajoute les rares tronçons consécutifs courts (< 150 km) des opérateurs régionaux absents d'edge_shapes
                for (a, b), mask in consec_missing_by_op.items():
                    sa, sb = stops_by_id.get(a), stops_by_id.get(b)
                    if not sa or not sb or sa["stop_lat"] is None or sb["stop_lat"] is None:
                        continue
                    if _approx_km([sa["stop_lat"], sa["stop_lon"]], [sb["stop_lat"], sb["stop_lon"]]) <= 150.0:
                        poly = _encode_poly_1e4([(sa["stop_lat"], sa["stop_lon"]), (sb["stop_lat"], sb["stop_lon"])])
                        fallback_edges.append([poly, mask])

                # 3. Top 30 hubs majeurs (points cliquables sur la carte)
                hub_where = (
                    f"operator_id NOT IN ({','.join('?' for _ in hub_ops)})" if hub_ops else "1=1"
                )
                hub_params = tuple(sorted(hub_ops)) if hub_ops else ()
                for r in conn.execute(
                    f"""
                    SELECT origin_stop_id, COUNT(DISTINCT dest_stop_id) AS dests
                    FROM direct_links
                    WHERE {hub_where}
                    GROUP BY origin_stop_id
                    ORDER BY dests DESC
                    LIMIT 30
                    """,
                    hub_params,
                ):
                    sid = r["origin_stop_id"]
                    s = stops_by_id.get(sid)
                    if s and s.get("stop_lat") is not None and s.get("stop_lon") is not None:
                        hubs.append([
                            round(float(s["stop_lat"]), 4),
                            round(float(s["stop_lon"]), 4),
                            s["stop_name"],
                            sid,
                            int(r["dests"]),
                            ops_by_stop.get(sid, 0),
                        ])

        # Construit la liste finale [poly, op_mask] (tous les edge_shapes actifs)
        all_bit = (1 << len(active_ops)) - 1
        edges_out = [[edge_shapes[k], m] for k, m in edges_mask.items() if m]
        # Ajoute d'éventuels connecteurs routiers restants du cache pour la vue "Tous"
        for k, poly in edge_shapes.items():
            if k not in edges_mask and all_bit:
                edges_out.append([poly, 0])
        edges_out.extend(fallback_edges)

        result = {
            "operators": active_ops,
            "regions": regions,
            "edges": edges_out,
            "hubs": hubs,
        }
        _OVERVIEW_MAP_CACHE = result
        _OVERVIEW_MAP_MTIME = mtime
        return result


@app.route("/api/network_overview_map")
@cache.cached(timeout=3600)
def api_network_overview_map():
    return jsonify(_get_network_overview_map())


def _render_page(
    page_key: str,
    lang_code: str | None,
    template_name: str,
    path_slug: str | None = None,
    robots_meta: str = "index,follow",
    **kwargs,
):
    current_lang = normalize_lang(lang_code)

    if "seo_meta_override" in kwargs:
        seo_meta = kwargs.pop("seo_meta_override")
        structured_jsonld = None
    else:
        seo_meta = get_seo_meta(page_key, current_lang, path_slug=path_slug)
        structured_jsonld = get_structured_data(
            page_key, current_lang, seo_meta.get("canonical_url", BASE_URL + "/")
        )

    def translate(key, **t_kwargs):
        return translate_text(current_lang, key, **t_kwargs)

    def get_url(page_key_target):
        if page_key_target == "features":
            page_key_target = "map"
        if page_key_target == "home":
            return "/" if current_lang == DEFAULT_LANG else f"/{current_lang}/"
        slug = get_translated_slug(page_key_target, current_lang)
        return f"/{slug}" if current_lang == DEFAULT_LANG else f"/{current_lang}/{slug}"

    # Fusionne les clés FR en fallback puis celles de la langue courante pour window.TRANSLATIONS
    dict_lang = dict(TRANSLATIONS.get(DEFAULT_LANG, {}))
    dict_lang.update(TRANSLATIONS.get(current_lang, {}))

    # Liste légère des opérateurs exposée au frontend (couleurs, noms)
    operators_public = {
        op_id: {
            "id": cfg["id"],
            "name": cfg["name"],
            "color": cfg["color"],
            "dark_color": cfg.get("dark_color") or cfg["color"],
            "hover": cfg["hover"],
            "badge_bg": cfg.get("badge_bg"),
            "badge_text": cfg.get("badge_text"),
            "badge_dark_bg": cfg.get("badge_dark_bg"),
            "badge_dark_text": cfg.get("badge_dark_text"),
            "hub_transfer_note": bool(cfg.get("hub_transfer_note")),
            "exclude_from_meeting_point": bool(cfg.get("exclude_from_meeting_point")),
            "booking_url": (cfg.get("booking_urls") or {}).get(
                current_lang, (cfg.get("booking_urls") or {}).get("default")
            ),
        }
        for op_id, cfg in OPERATORS.items()
    }
    operators_public["other"] = {
        "id": DEFAULT_OPERATOR_STYLE["id"],
        "name": DEFAULT_OPERATOR_STYLE["name"],
        "color": DEFAULT_OPERATOR_STYLE["color"],
        "dark_color": DEFAULT_OPERATOR_STYLE.get("dark_color") or DEFAULT_OPERATOR_STYLE["color"],
        "hover": DEFAULT_OPERATOR_STYLE["hover"],
        "badge_bg": DEFAULT_OPERATOR_STYLE.get("badge_bg"),
        "badge_text": DEFAULT_OPERATOR_STYLE.get("badge_text"),
        "badge_dark_bg": DEFAULT_OPERATOR_STYLE.get("badge_dark_bg"),
        "badge_dark_text": DEFAULT_OPERATOR_STYLE.get("badge_dark_text"),
        "booking_url": None,
    }

    idx = _load_stop_index()
    active_op_ids = [op_id for op_id in (idx.get("active_operator_ids") or []) if op_id in OPERATORS]
    if not active_op_ids:
        active_op_ids = sorted(
            OPERATORS.keys(),
            key=lambda op: (-(OPERATORS[op].get("priority", 0)), OPERATORS[op].get("name", op)),
        )
    covered_operators = [
        {"id": op_id, "name": OPERATORS[op_id]["name"]}
        for op_id in active_op_ids
    ]
    covered_operators_text = ", ".join(op["name"] for op in covered_operators)

    feed_meta_pub = _get_feed_meta_public(idx)
    built_at_display = None
    built_d = _parse_iso_date(feed_meta_pub.get("built_at"))
    if built_d:
        built_at_display = built_d.strftime("%d/%m/%Y")

    context = {
        "current_lang": current_lang,
        "supported_langs": SUPPORTED_LANGS,
        "operators_config": operators_public,
        "covered_operators": covered_operators,
        "covered_operators_text": covered_operators_text,
        "built_at_display": built_at_display,
        "feed_meta": feed_meta_pub,
        "robots_meta": robots_meta,
        "page_title": seo_meta["page_title"],
        "page_description": seo_meta["page_description"],
        "canonical_url": seo_meta.get("canonical_url"),
        "og_title": seo_meta["og_title"],
        "og_description": seo_meta["og_description"],
        "og_url": seo_meta["og_url"],
        "og_locale": seo_meta.get("og_locale"),
        "og_locale_alternates": seo_meta.get("og_locale_alternates", []),
        "hreflang_urls": seo_meta.get("hreflang_urls", {}),
        "structured_data_jsonld": structured_jsonld,
        "t": translate,
        "t_dict": dict_lang,
        "url_for_page": get_url,
        "umami_website_id": "" if _is_bot_request() else UMAMI_WEBSITE_ID,
        "umami_script_url": UMAMI_SCRIPT_URL,
        "umami_domains": UMAMI_DOMAINS,
    }
    if template_name == "landing.html":
        context["landing_bg_city"] = random.choice(LANDING_BG_CITIES)
        suggested = []
        for hub_key in ("paris", "lyon", "brussels", "berlin", "milan"):
            stop_entry = idx["hub_key_to_stop"].get(hub_key)
            hub_cfg = TOP_HUBS.get(hub_key)
            if stop_entry and hub_cfg:
                label = hub_cfg["name"] if current_lang == DEFAULT_LANG else hub_cfg.get("canonical_name", hub_cfg["name"])
                suggested.append({"id": stop_entry["stop_id"], "name": label})
        context["suggested_cities"] = suggested
    if template_name == "data.html":
        stats = _get_network_data_stats()
        context["network_stats"] = stats
        context["country_names"] = COUNTRY_NAMES_FR if current_lang == "fr" else COUNTRY_NAMES_EN
        sep_ch = "\u202f" if current_lang in {"fr", "cs", "sk", "pl", "sv", "fi", "et", "lv", "lt", "uk", "ru", "be", "bg"} else ","

        def fmt_num(val) -> str:
            try:
                return f"{int(round(val)):,}".replace(",", sep_ch)
            except (TypeError, ValueError):
                return str(val)

        context["fmt_num"] = fmt_num
    context.update(kwargs)
    return render_template(template_name, **context)


def city_seo_page(url_slug: str, lang_code: str | None = None):
    """Génère la page SEO d'une ville spécifique."""
    current_lang = normalize_lang(lang_code)
    internal_key, city_info, is_generic_city = resolve_city_slug(url_slug)

    if not city_info:
        abort(404)

    city_name = city_info["name"] if current_lang == DEFAULT_LANG else city_info.get("canonical_name", city_info["name"])
    stop_id = city_info["id"]

    title = translate_text(current_lang, "seo_city_title", city=city_name)
    desc = translate_text(current_lang, "seo_city_desc", city=city_name)

    if not is_generic_city and internal_key:
        lang_urls = build_lang_urls("city", path_slug=internal_key)
    else:
        current_path = f"bus/{url_slug}"
        lang_urls = {
            lang: (f"{BASE_URL}/{current_path}" if lang == DEFAULT_LANG else f"{BASE_URL}/{lang}/{current_path}")
            for lang in SUPPORTED_LANGS
        }
        lang_urls["x-default"] = lang_urls.get("en", lang_urls[DEFAULT_LANG])

    current_url = lang_urls.get(current_lang, BASE_URL + "/")
    og_locale, og_locale_alternates = get_og_locales(current_lang)

    custom_seo = {
        "page_title": title,
        "page_description": desc,
        "canonical_url": current_url,
        "og_title": title,
        "og_description": desc,
        "og_url": current_url,
        "og_locale": og_locale,
        "og_locale_alternates": og_locale_alternates,
        "hreflang_urls": lang_urls,
    }

    connected_dests = get_ssr_connected_stops(stop_id, current_lang, url_slug)

    return _render_page(
        page_key="city",
        lang_code=current_lang,
        template_name="map.html",
        path_slug=f"bus/{url_slug}",
        seo_meta_override=custom_seo,
        preloaded_stop_id=stop_id,
        preloaded_stop_name=city_name,
        connected_destinations=connected_dests,
    )


def route_a_to_b_page(slug_a: str, slug_b: str, lang_code: str | None = None):
    current_lang = normalize_lang(lang_code)
    _, city_a, _ = resolve_city_slug(slug_a)
    _, city_b, _ = resolve_city_slug(slug_b)

    if not city_a or not city_b or city_a["id"] == city_b["id"]:
        abort(404)

    if current_lang == DEFAULT_LANG:
        name_a, name_b = city_a["name"], city_b["name"]
    else:
        name_a = city_a.get("canonical_name", city_a["name"])
        name_b = city_b.get("canonical_name", city_b["name"])
    title = translate_text(current_lang, "seo_route_title", city_a=name_a, city_b=name_b)
    desc = translate_text(current_lang, "seo_route_desc", city_a=name_a, city_b=name_b)

    lang_urls: dict[str, str] = {}
    for lang in SUPPORTED_LANGS:
        sep = get_route_separator(lang)
        slug_a_lang = city_a["slugs"].get(lang, city_a["slugs"].get("default")) if "slugs" in city_a else simple_slugify(name_a)
        slug_b_lang = city_b["slugs"].get(lang, city_b["slugs"].get("default")) if "slugs" in city_b else simple_slugify(name_b)
        prefix = BASE_URL if lang == DEFAULT_LANG else f"{BASE_URL}/{lang}"
        lang_urls[lang] = f"{prefix}/bus/{slug_a_lang}{sep}{slug_b_lang}"

    lang_urls["x-default"] = lang_urls.get("en", lang_urls[DEFAULT_LANG])
    current_url = lang_urls.get(current_lang, BASE_URL + "/")
    og_locale, og_locale_alternates = get_og_locales(current_lang)

    custom_seo = {
        "page_title": title,
        "page_description": desc,
        "canonical_url": current_url,
        "og_title": title,
        "og_description": desc,
        "og_url": current_url,
        "og_locale": og_locale,
        "og_locale_alternates": og_locale_alternates,
        "hreflang_urls": lang_urls,
    }

    return _render_page(
        page_key="route_a_b",
        lang_code=current_lang,
        template_name="map.html",
        seo_meta_override=custom_seo,
        preloaded_start_id=city_a["id"],
        preloaded_end_id=city_b["id"],
        city_a_name=name_a,
        city_b_name=name_b,
    )


# --- ROUTES ---


@app.route("/")
def index():
    # Respecte le choix explicite de l'utilisateur (cookie linia_lang) et ne redirige jamais les bots SEO
    is_bot = _is_bot_request()
    preferred_cookie = request.cookies.get("linia_lang", "").lower()

    if not is_bot and not preferred_cookie:
        detected_lang = request.accept_languages.best_match(SUPPORTED_LANGS)
        if detected_lang and detected_lang != DEFAULT_LANG:
            return redirect(f"/{detected_lang}/")

    return _render_page("home", DEFAULT_LANG, "landing.html")


@app.route("/download/gtfs_unifie")
def download_unified_gtfs():
    try:
        static_downloads_path = os.path.join(app.root_path, "static", "downloads")
        return send_from_directory(static_downloads_path, "gtfs_unifie.zip", as_attachment=True)
    except Exception as e:
        app.logger.error(f"Erreur téléchargement GTFS: {e}")
        abort(404)


def _clean_track_text(value: str | None, max_len: int = 80) -> str:
    if not value:
        return ""
    cleaned = re.sub(r"[\r\n\t]+", " ", str(value)).strip()
    return cleaned[:max_len]


def _build_awin_clickref(ctx: str, origin: str, dest: str, lang: str) -> str:
    parts = [ctx or "direct"]
    if origin:
        parts.append(simple_slugify(origin)[:16])
    if dest:
        parts.append(simple_slugify(dest)[:16])
    if lang:
        parts.append(lang[:5])
    raw = "_".join(p for p in parts if p)
    return re.sub(r"[^a-zA-Z0-9_-]", "", raw)[:50]


def _resolve_operator_outbound_url(
    operator_id: str, lang: str, origin: str, dest: str, ctx: str
) -> tuple[str | None, str]:
    """Résout l'URL de redirection opérateur (directe par défaut, ou affiliée Awin si configurée)."""
    cfg = OPERATORS.get(operator_id)
    if not cfg:
        return None, "none"
    booking_urls = cfg.get("booking_urls") or {}
    target_url = booking_urls.get(lang) or booking_urls.get("default")
    if not target_url:
        return None, "none"

    publisher_id = os.environ.get("AWIN_PUBLISHER_ID", AWIN_PUBLISHER_ID).strip()
    if publisher_id:
        op_prefix = re.sub(r"[^A-Z0-9]", "_", operator_id.upper())
        lang_upper = re.sub(r"[^A-Z0-9]", "_", lang.upper())
        awin_mid = (
            os.environ.get(f"{op_prefix}_AWIN_MID_{lang_upper}", "").strip()
            or os.environ.get(f"{op_prefix}_AWIN_MID_DEFAULT", "").strip()
        )
        if awin_mid:
            clickref = _build_awin_clickref(ctx, origin, dest, lang)
            params = {
                "awinmid": awin_mid,
                "awinaffid": publisher_id,
                "ued": target_url,
            }
            if clickref:
                params["clickref"] = clickref
            return f"https://www.awin1.com/cread.php?{urlencode(params)}", "affiliate"

    return target_url, "direct"


@app.route("/go/<operator_id>", methods=["GET"])
def outbound_operator_redirect(operator_id: str):
    """Redirection sortante propre vers l'opérateur (prête pour Awin, sans traitement d'IP)."""
    op_key = (operator_id or "").strip().lower()
    if op_key not in OPERATORS:
        abort(404)

    lang = normalize_lang(request.args.get("lang"))
    origin = _clean_track_text(request.args.get("from"), max_len=80)
    dest = _clean_track_text(request.args.get("to"), max_len=80)
    ctx_raw = (request.args.get("ctx") or "direct").strip().lower()
    ctx = ctx_raw if ctx_raw in {"direct", "line", "meeting", "other"} else "direct"

    target_url, mode = _resolve_operator_outbound_url(op_key, lang, origin, dest, ctx)
    if not target_url:
        abort(404)

    app.logger.info(
        f"[OUTBOUND] op={op_key} mode={mode} ctx={ctx} lang={lang} "
        f"from='{origin}' to='{dest}' bot={_is_bot_request()}"
    )

    resp = redirect(target_url, code=302)
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return resp


@app.route("/<path:path>", strict_slashes=False)
def universal_router(path: str):
    parts = [p for p in path.strip("/").split("/") if p]
    if not parts:
        return index()

    # Évite le contenu dupliqué /fr/... -> redirection 301 vers l'URL canonique sans préfixe /fr
    if parts[0] == DEFAULT_LANG:
        rest = "/".join(parts[1:])
        target = f"/{rest}" if rest else "/"
        if request.query_string:
            target = f"{target}?{request.query_string.decode('utf-8', errors='ignore')}"
        return redirect(target, code=301)

    if len(parts) == 1 and parts[0] in SUPPORTED_LANGS:
        return _render_page("home", parts[0], "landing.html")

    if len(parts) == 2 and parts[0] == "bus":
        _, single_city, _ = resolve_city_slug(parts[1])
        if single_city:
            return city_seo_page(parts[1], DEFAULT_LANG)
        slug_a, slug_b, _ = parse_route_slug(parts[1], DEFAULT_LANG)
        if slug_a and slug_b:
            return route_a_to_b_page(slug_a, slug_b, DEFAULT_LANG)
        return city_seo_page(parts[1], DEFAULT_LANG)

    if len(parts) == 3 and parts[0] in SUPPORTED_LANGS and parts[1] == "bus":
        _, single_city, _ = resolve_city_slug(parts[2])
        if single_city:
            return city_seo_page(parts[2], parts[0])
        slug_a, slug_b, _ = parse_route_slug(parts[2], parts[0])
        if slug_a and slug_b:
            return route_a_to_b_page(slug_a, slug_b, parts[0])
        return city_seo_page(parts[2], parts[0])

    if len(parts) == 1:
        slug = parts[0]
        for page_key, translations in URL_SLUGS.items():
            if slug == translations.get(DEFAULT_LANG, page_key):
                if page_key == "features":
                    target = f"/{get_translated_slug('map', DEFAULT_LANG)}"
                    if request.query_string:
                        target = f"{target}?{request.query_string.decode('utf-8', errors='ignore')}"
                    return redirect(target, code=301)
                return _render_page(page_key, DEFAULT_LANG, f"{page_key}.html")

    if len(parts) == 2 and parts[0] in SUPPORTED_LANGS:
        lang = parts[0]
        slug = parts[1]
        for page_key, translations in URL_SLUGS.items():
            expected_slug = translations.get(lang, translations.get("en", page_key))
            if slug == expected_slug:
                if page_key == "features":
                    target = f"/{lang}/{get_translated_slug('map', lang)}"
                    if request.query_string:
                        target = f"{target}?{request.query_string.decode('utf-8', errors='ignore')}"
                    return redirect(target, code=301)
                return _render_page(page_key, lang, f"{page_key}.html")

    abort(404)


@app.errorhandler(404)
def page_not_found(e):
    path_parts = [p for p in request.path.strip("/").split("/") if p]
    lang = path_parts[0] if path_parts and path_parts[0] in SUPPORTED_LANGS else DEFAULT_LANG
    desc_404 = translate_text(lang, "err_404_not_found")
    title_404 = "404 - Liniabus"

    seo_meta_override = {
        "page_title": title_404,
        "page_description": desc_404,
        "canonical_url": None,
        "og_title": title_404,
        "og_description": desc_404,
        "og_url": BASE_URL + "/",
        "og_locale": OG_LOCALES.get(lang, OG_LOCALES.get(DEFAULT_LANG)),
        "og_locale_alternates": [],
        "hreflang_urls": {},
    }

    return (
        _render_page(
            "error_404",
            lang,
            "404.html",
            robots_meta="noindex, nofollow",
            seo_meta_override=seo_meta_override,
        ),
        404,
    )


@app.route("/robots.txt")
def robots_txt():
    return send_from_directory(app.static_folder, "robots.txt")


@app.route("/llms.txt")
def llms_txt():
    static_llms = os.path.join(app.static_folder, "llms.txt")
    if os.path.exists(static_llms):
        return send_from_directory(app.static_folder, "llms.txt", mimetype="text/plain; charset=utf-8")
    guide_path = os.path.join(BASE_DIR, "guide.txt")
    if os.path.exists(guide_path):
        return send_from_directory(BASE_DIR, "guide.txt", mimetype="text/plain; charset=utf-8")
    abort(404)


def _get_direct_hub_pairs(hub_keys: list[str]) -> list[tuple[str, str]]:
    """Retourne les paires (hub_a, hub_b) ayant réellement au moins un trajet direct en BDD."""
    idx = _load_stop_index()
    valid_hubs = [(k, idx["hub_key_to_stop"][k]["stop_id"]) for k in hub_keys if k in idx["hub_key_to_stop"]]
    if len(valid_hubs) < 2:
        return []

    stop_to_hub = {sid: k for k, sid in valid_hubs}
    stop_ids = list(stop_to_hub.keys())
    placeholders = ",".join("?" for _ in stop_ids)
    connected_pairs: set[tuple[str, str]] = set()

    try:
        with closing(get_db()) as conn:
            query = f"""
                SELECT DISTINCT st1.stop_id, st2.stop_id
                FROM stop_times st1
                JOIN stop_times st2 ON st1.trip_id = st2.trip_id
                WHERE st1.stop_id IN ({placeholders})
                  AND st2.stop_id IN ({placeholders})
                  AND st1.stop_id != st2.stop_id
            """
            for r in conn.execute(query, stop_ids + stop_ids):
                ha, hb = stop_to_hub.get(r[0]), stop_to_hub.get(r[1])
                if ha and hb and ha != hb:
                    connected_pairs.add((ha, hb))
    except Exception as e:
        app.logger.error(f"Erreur calcul paires directes sitemap : {e}")
        return list(itertools.permutations([k for k, _ in valid_hubs], 2))

    return sorted(connected_pairs)


@app.route("/sitemap.xml")
@cache.cached(timeout=86400)
def sitemap():
    idx = _load_stop_index()
    pages = ["home", "map", "about", "data", "legal"]
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>\n',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">\n',
    ]
    seen_locs: set[str] = set()

    def append_url_group(urls: dict[str, str]):
        alt_lines = "".join(
            f'    <xhtml:link rel="alternate" hreflang="{xml_escape(alt_l)}" href="{xml_escape(alt_u)}" />\n'
            for alt_l, alt_u in urls.items()
        )
        for lang in SUPPORTED_LANGS:
            loc = urls.get(lang)
            if not loc or loc in seen_locs:
                continue
            seen_locs.add(loc)
            parts.append(f"  <url>\n    <loc>{xml_escape(loc)}</loc>\n{alt_lines}  </url>\n")

    for page in pages:
        append_url_group(build_lang_urls(page))

    # N'inclure que les hubs réellement présents en base GTFS
    for city_key in TOP_HUBS.keys():
        if city_key not in idx["hub_key_to_stop"]:
            continue
        append_url_group(build_lang_urls("city", path_slug=city_key))

    # Trajets directs A vers B vérifiés parmi les grands hubs européens
    for key_a, key_b in _get_direct_hub_pairs(SITEMAP_TOP_ROUTE_HUBS):
        lang_urls: dict[str, str] = {}
        for lang in SUPPORTED_LANGS:
            sep = get_route_separator(lang)
            slug_a = TOP_HUBS[key_a]["slugs"].get(lang, TOP_HUBS[key_a]["slugs"].get("default"))
            slug_b = TOP_HUBS[key_b]["slugs"].get(lang, TOP_HUBS[key_b]["slugs"].get("default"))
            prefix = BASE_URL if lang == DEFAULT_LANG else f"{BASE_URL}/{lang}"
            lang_urls[lang] = f"{prefix}/bus/{slug_a}{sep}{slug_b}"
        lang_urls["x-default"] = lang_urls.get("en", lang_urls[DEFAULT_LANG])
        append_url_group(lang_urls)

    parts.append("</urlset>\n")
    return Response("".join(parts), mimetype="application/xml")


# --- API ENDPOINTS ---


@app.route("/api/search_stops", methods=["GET"])
@limiter.limit("20 per second")
def api_search_stops():
    raw_query = (request.args.get("query") or request.args.get("q") or "").strip()
    if len(raw_query) < 2:
        return jsonify([]), 200

    norm_query = normalize_search_text(raw_query)
    if len(norm_query) < 2:
        return jsonify([]), 200

    # Cibles de recherche issues des synonymes pré-normalisés (distingue exact vs préfixe)
    exact_synonym_targets: set[str] = set()
    prefix_synonym_targets: set[str] = set()
    for syn_key, targets in _NORMALIZED_SYNONYMS:
        if syn_key == norm_query:
            exact_synonym_targets.update(targets)
        elif syn_key.startswith(norm_query):
            prefix_synonym_targets.update(targets)

    try:
        idx = _load_stop_index()
        hub_stop_ids = set(idx["stop_id_to_hub_key"].keys())
        scored: list[tuple[int, int, int, str, dict]] = []

        for stop in idx["stops_list"]:
            s_search = stop["stop_name_search"]
            rank = None

            if s_search == norm_query:
                rank = 0  # Match exact sur le nom de la ville
            elif s_search in exact_synonym_targets:
                rank = 1  # Match exact d'un synonyme (ex. "londres" -> London, "hanovre" -> Hanover)
            elif s_search.startswith(norm_query):
                rank = 2  # Préfixe direct du nom de la ville (ex. "pa" -> Paris, "am" -> Amsterdam)
            elif s_search in prefix_synonym_targets or any(s_search.startswith(t) for t in exact_synonym_targets):
                rank = 3  # Préfixe d'un synonyme (ex. "brux" -> Brussels, "londr" -> London)
            elif f" {norm_query}" in s_search:
                rank = 4  # Début de mot secondaire
            elif norm_query in s_search:
                rank = 5  # Sous-chaîne

            if rank is not None:
                is_hub_penalty = 0 if stop["stop_id"] in hub_stop_ids else 1
                scored.append((rank, is_hub_penalty, len(s_search), s_search, stop))

        scored.sort(key=lambda x: (x[0], x[1], x[2], x[3]))
        results = [{"stop_id": s["stop_id"], "stop_name": s["stop_name"]} for _, _, _, _, s in scored[:10]]
        return jsonify(results)
    except Exception as e:
        app.logger.error(f"Search error: {e}")
        return jsonify({"error": "Internal search error"}), 500


@app.route("/api/stop_info/<stop_id>", methods=["GET"])
@cache.cached(timeout=3600)
def api_get_stop_info(stop_id: str):
    try:
        data = get_stop_info_and_routes(stop_id)
        if "error" in data:
            return jsonify(data), 404
        return jsonify(data)
    except Exception:
        return jsonify({"error": "Server error"}), 500


@app.route("/api/trip_details/<trip_id>", methods=["GET"])
@cache.cached(timeout=3600)
def api_get_trip_details(trip_id: str):
    try:
        data = get_trip_details_and_shape(trip_id)
        if "error" in data:
            return jsonify(data), 404
        return jsonify(data)
    except Exception:
        return jsonify({"error": "Server error"}), 500


@app.route("/api/connected_stops/<stop_id>", methods=["GET"])
@cache.cached(timeout=3600)
def api_get_connected_stops(stop_id: str):
    try:
        idx = _load_stop_index()
        stops_by_id = idx["stops_by_id"]

        if idx.get("has_direct_links"):
            with closing(get_db()) as conn:
                rows = conn.execute(
                    """
                    SELECT
                        dest_stop_id, operator_id, min_duration_min, distance_km,
                        departures_per_week, avg_daily_departures,
                        first_departure_min, last_departure_min,
                        days_mask, valid_from, valid_to, is_seasonal, has_return, sample_trip_id
                    FROM direct_links
                    WHERE origin_stop_id = ?
                    """,
                    (str(stop_id),),
                ).fetchall()

            stop_map: dict[str, dict] = {}
            for row in rows:
                d_id = row["dest_stop_id"]
                s_meta = stops_by_id.get(d_id)
                if not s_meta:
                    continue
                entry = stop_map.get(d_id)
                dur = row["min_duration_min"]
                if entry is None:
                    stop_map[d_id] = {
                        "stop_id": d_id,
                        "stop_name": s_meta["stop_name"],
                        "stop_lat": s_meta["stop_lat"],
                        "stop_lon": s_meta["stop_lon"],
                        "sample_trip_id": row["sample_trip_id"],
                        "operators_set": {row["operator_id"] or "other"},
                        "duration_min": dur,
                        "distance_km": row["distance_km"],
                        "departures_per_week": float(row["departures_per_week"]),
                        "avg_daily_departures": float(row["avg_daily_departures"]),
                        "first_departure_min": row["first_departure_min"],
                        "last_departure_min": row["last_departure_min"],
                        "days_mask": int(row["days_mask"]),
                        "valid_from": row["valid_from"],
                        "valid_to": row["valid_to"],
                        "is_seasonal": bool(row["is_seasonal"]),
                        "has_return": bool(row["has_return"]),
                    }
                else:
                    entry["operators_set"].add(row["operator_id"] or "other")
                    entry["departures_per_week"] = round(entry["departures_per_week"] + float(row["departures_per_week"]), 1)
                    entry["avg_daily_departures"] = round(entry["avg_daily_departures"] + float(row["avg_daily_departures"]), 1)
                    entry["days_mask"] |= int(row["days_mask"])
                    entry["has_return"] = entry["has_return"] or bool(row["has_return"])
                    entry["is_seasonal"] = entry["is_seasonal"] and bool(row["is_seasonal"])
                    if dur is not None and (entry["duration_min"] is None or dur < entry["duration_min"]):
                        entry["duration_min"] = dur
                        entry["sample_trip_id"] = row["sample_trip_id"]
                    if row["first_departure_min"] is not None:
                        entry["first_departure_min"] = (
                            row["first_departure_min"]
                            if entry["first_departure_min"] is None
                            else min(entry["first_departure_min"], row["first_departure_min"])
                        )
                    if row["last_departure_min"] is not None:
                        entry["last_departure_min"] = (
                            row["last_departure_min"]
                            if entry["last_departure_min"] is None
                            else max(entry["last_departure_min"], row["last_departure_min"])
                        )

            results = []
            for data in stop_map.values():
                data["operators"] = sorted(data.pop("operators_set")) or ["other"]
                results.append(data)
            results.sort(key=lambda x: x["stop_name"])
            return jsonify(results)

        op_expr = "COALESCE(r.operator_id, '') as operator_id" if idx["has_operator_col"] else "'' as operator_id"
        route_join = "LEFT JOIN routes r ON t.route_id = r.route_id" if idx["has_operator_col"] else ""
        query = f"""
            SELECT
                s.stop_id, s.stop_name, s.stop_lat, s.stop_lon, t.route_id, st1.trip_id,
                {op_expr}
            FROM stop_times st1
            JOIN stop_times st2 ON st1.trip_id = st2.trip_id
            JOIN stops s ON st2.stop_id = s.stop_id
            JOIN trips t ON st1.trip_id = t.trip_id
            {route_join}
            WHERE st1.stop_id = ? AND st2.stop_id != ?
              AND CAST(st1.stop_sequence AS INTEGER) < CAST(st2.stop_sequence AS INTEGER)
        """
        with closing(get_db()) as conn:
            stop_map = {}
            for row in conn.execute(query, (str(stop_id), str(stop_id))):
                s_id = row["stop_id"]
                if s_id not in stop_map:
                    stop_map[s_id] = {
                        "stop_id": s_id,
                        "stop_name": row["stop_name"] or "",
                        "stop_lat": float(row["stop_lat"]) if row["stop_lat"] is not None else None,
                        "stop_lon": float(row["stop_lon"]) if row["stop_lon"] is not None else None,
                        "sample_trip_id": row["trip_id"],
                        "operators_set": set(),
                    }
                op = row["operator_id"] or get_operator_from_id(row["route_id"])
                if op:
                    stop_map[s_id]["operators_set"].add(op)

            results = []
            for data in stop_map.values():
                data["operators"] = sorted(data.pop("operators_set")) or ["other"]
                results.append(data)
            results.sort(key=lambda x: x["stop_name"])
            return jsonify(results)
    except Exception as e:
        app.logger.error(f"Erreur API connected_stops : {e}")
        return jsonify({"error": "Erreur interne."}), 500


def _build_network_edges_from_trips(
    conn: sqlite3.Connection,
    stops_by_id: dict,
    origins_by_id: dict,
    dest_entries: dict,
    edge_shapes: dict[tuple[str, str], str] | None = None,
    road_adj: dict[str, list[tuple[str, float]]] | None = None,
    road_snap: dict[str, str] | None = None,
) -> list[list]:
    """Reconstruit les arêtes dédupliquées du réseau de bus direct uniquement sur les tracés orientés filtrés."""
    trip_ids = sorted({e["sample_trip_id"] for e in dest_entries.values() if e.get("sample_trip_id")})
    if not trip_ids:
        return []

    dest_dur_by_stop = {sid: (e["duration_min"] if e["duration_min"] is not None else 999999) for sid, e in dest_entries.items()}
    origin_set = set(origins_by_id.keys())
    valid_dest_set = set(dest_entries.keys())

    # Chargement par lots (< 500 paramètres SQLite)
    stops_by_trip: dict[str, list[str]] = {}
    for i in range(0, len(trip_ids), 400):
        chunk = trip_ids[i : i + 400]
        ph = ",".join("?" for _ in chunk)
        for row in conn.execute(
            f"SELECT trip_id, stop_id FROM stop_times WHERE trip_id IN ({ph}) ORDER BY trip_id, stop_sequence",
            chunk,
        ):
            stops_by_trip.setdefault(row[0], []).append(row[1])

    edge_map: dict[tuple[str, str], list] = {}
    for tid, seq_stops in stops_by_trip.items():
        # Trouve la première origine sur ce trajet orienté, puis trace vers l'aval jusqu'au dernier arrêt retenu
        start_idx = None
        for pos, sid in enumerate(seq_stops):
            if sid in origin_set:
                start_idx = pos
                break
        if start_idx is None:
            continue

        last_valid_idx = start_idx
        for pos in range(start_idx + 1, len(seq_stops)):
            if seq_stops[pos] in valid_dest_set:
                last_valid_idx = pos
        if last_valid_idx <= start_idx:
            continue

        # Durée minimale d'une destination retenue à cet arrêt ou plus loin en aval :
        # empêche un segment vers un arrêt intermédiaire filtré d'hériter la durée de l'arrêt précédent
        # et de laisser une ligne « coupée dans le vide » lors d'un filtre de durée maximale.
        n_sub = last_valid_idx - start_idx + 1
        downstream_min_dur = [999999] * n_sub
        running_min = 999999
        for pos in range(last_valid_idx, start_idx, -1):
            d_cur = dest_dur_by_stop.get(seq_stops[pos])
            if d_cur is not None and d_cur < running_min:
                running_min = d_cur
            downstream_min_dur[pos - start_idx] = running_min

        prev_id = seq_stops[start_idx]
        prev_meta = stops_by_id.get(prev_id)
        if not prev_meta or prev_meta["stop_lat"] is None or prev_meta["stop_lon"] is None:
            continue

        for pos in range(start_idx + 1, last_valid_idx + 1):
            cur_id = seq_stops[pos]
            cur_meta = stops_by_id.get(cur_id)
            if not cur_meta or cur_meta["stop_lat"] is None or cur_meta["stop_lon"] is None:
                continue
            if prev_id != cur_id:
                ekey = (prev_id, cur_id) if prev_id < cur_id else (cur_id, prev_id)
                e_dur = downstream_min_dur[pos - start_idx]
                existing = edge_map.get(ekey)
                if existing is None:
                    edge_map[ekey] = [
                        round(prev_meta["stop_lat"], 4),
                        round(prev_meta["stop_lon"], 4),
                        round(cur_meta["stop_lat"], 4),
                        round(cur_meta["stop_lon"], 4),
                        e_dur,
                    ]
                elif e_dur < existing[4]:
                    existing[4] = e_dur
            prev_id = cur_id
            prev_meta = cur_meta

    # Décompose les tronçons sans géométrie routière (> 5 km, ex. sauts entre antennes Sindbad ou segments courts)
    # en segments atomiques sur le graphe routier européen (Dijkstra groupé par nœud hub) : zéro ligne droite !
    if edge_shapes and road_adj:
        unrouted_candidates: list[tuple[tuple[str, str], str, str, str, str, int, float]] = []
        node_freq: dict[str, int] = {}
        snap = road_snap or {}
        for ekey, e in list(edge_map.items()):
            if ekey in edge_shapes:
                continue
            a_id, b_id = ekey
            dkm = _approx_km([e[0], e[1]], [e[2], e[3]])
            if dkm <= 5.0:
                continue
            sa = snap.get(a_id, a_id) if (a_id in snap or a_id in road_adj) else None
            sb = snap.get(b_id, b_id) if (b_id in snap or b_id in road_adj) else None
            if not sa or not sb or sa == sb:
                continue
            raw_a = stops_by_id.get(a_id)
            raw_b = stops_by_id.get(b_id)
            sma = stops_by_id.get(sa)
            smb = stops_by_id.get(sb)
            if not raw_a or not raw_b or not sma or not smb:
                continue
            if any(m["stop_lat"] is None for m in (raw_a, raw_b, sma, smb)):
                continue
            tail_km = (
                (0.0 if sa == a_id else _approx_km([raw_a["stop_lat"], raw_a["stop_lon"]], [sma["stop_lat"], sma["stop_lon"]]))
                + (0.0 if sb == b_id else _approx_km([raw_b["stop_lat"], raw_b["stop_lon"]], [smb["stop_lat"], smb["stop_lon"]]))
            )
            if tail_km >= dkm * 0.75:
                continue
            ref_km = max(dkm, _approx_km([sma["stop_lat"], sma["stop_lon"]], [smb["stop_lat"], smb["stop_lon"]]))
            unrouted_candidates.append((ekey, a_id, b_id, sa, sb, e[4], ref_km))
            node_freq[sa] = node_freq.get(sa, 0) + 1
            node_freq[sb] = node_freq.get(sb, 0) + 1

        unrouted_by_src: dict[str, list[tuple[tuple[str, str], str, str, str, int, float]]] = {}
        for ekey, a_id, b_id, sa, sb, e_dur, ref_km in unrouted_candidates:
            # Groupe par le nœud le plus fréquent pour réduire le nombre de Dijkstras sur les étoiles de hubs
            if node_freq.get(sb, 0) > node_freq.get(sa, 0):
                unrouted_by_src.setdefault(sb, []).append((ekey, b_id, a_id, sa, e_dur, ref_km))
            else:
                unrouted_by_src.setdefault(sa, []).append((ekey, a_id, b_id, sb, e_dur, ref_km))

        def _add_atomic_edge(u: str, v: str, dur_val: int) -> None:
            if u == v:
                return
            su = stops_by_id.get(u)
            sv = stops_by_id.get(v)
            if not su or not sv or su["stop_lat"] is None or sv["stop_lat"] is None:
                return
            ak = (u, v) if u < v else (v, u)
            ex = edge_map.get(ak)
            if ex is None:
                edge_map[ak] = [
                    round(su["stop_lat"], 4),
                    round(su["stop_lon"], 4),
                    round(sv["stop_lat"], 4),
                    round(sv["stop_lon"], 4),
                    dur_val,
                ]
            elif dur_val < ex[4]:
                ex[4] = dur_val

        for src_node, items in unrouted_by_src.items():
            targets_needed = {it[3] for it in items}
            max_needed = max(max(it[5] * 2.25, it[5] + 80.0) for it in items)
            pq: list[tuple[float, str]] = [(0.0, src_node)]
            dist_map: dict[str, float] = {src_node: 0.0}
            parent: dict[str, str] = {}
            found_targets: set[str] = set()
            while pq and len(found_targets) < len(targets_needed):
                d_u, u = heapq.heappop(pq)
                if d_u > dist_map.get(u, 1e18):
                    continue
                if u in targets_needed:
                    found_targets.add(u)
                if d_u > max_needed:
                    continue
                for v, w in road_adj.get(u, ()):
                    nd = d_u + w
                    if nd <= max_needed and nd < dist_map.get(v, 1e18):
                        dist_map[v] = nd
                        parent[v] = u
                        heapq.heappush(pq, (nd, v))

            for ekey, a_id, b_id, sb, e_dur, ref_km in items:
                if sb not in dist_map:
                    continue
                if dist_map[sb] > max(ref_km * 2.25, ref_km + 80.0):
                    continue
                path = [sb]
                cur = sb
                while cur in parent:
                    cur = parent[cur]
                    path.append(cur)
                if path[-1] != src_node:
                    continue
                path.reverse()
                edge_map.pop(ekey, None)
                if src_node != a_id:
                    _add_atomic_edge(a_id, src_node, e_dur)
                for u, v in zip(path, path[1:]):
                    _add_atomic_edge(u, v, e_dur)
                if sb != b_id:
                    _add_atomic_edge(sb, b_id, e_dur)

    edges = []
    for ekey, e in edge_map.items():
        dur_val = e[4] if e[4] < 999999 else None
        poly = edge_shapes.get(ekey) if edge_shapes else None
        if poly:
            edges.append([e[0], e[1], e[2], e[3], dur_val, poly])
        else:
            edges.append([e[0], e[1], e[2], e[3], dur_val])
    edges.sort(key=lambda e: -(e[4] if e[4] is not None else 999999))
    return edges


def _sort_operator_ids(op_ids) -> list[str]:
    return sorted(
        set(op_ids),
        key=lambda op: (
            -(OPERATORS.get(op, DEFAULT_OPERATOR_STYLE).get("priority", 0)),
            OPERATORS.get(op, DEFAULT_OPERATOR_STYLE).get("name", op),
        ),
    )


def _parse_operators_query_param() -> list[str]:
    raw = (request.args.get("operators") or request.args.get("operator") or "").strip().lower()
    if not raw or raw == "all":
        return []
    valid = []
    for part in raw.split(","):
        op = part.strip()
        if op and op != "all" and (op in OPERATORS or op == "other") and op not in valid:
            valid.append(op)
    return _sort_operator_ids(valid)


def _compute_isochrone_for_stops(
    stop_ids: list[str],
    date_str: str | None = None,
    weekday: int | None = None,
    roundtrip: bool = False,
    weekend: bool | str = False,
    operators: list[str] | None = None,
    exclude_operators: set[str] | None = None,
) -> tuple[dict | None, str | None]:
    """
    Calcule les destinations directes orientées depuis 1 à 4 villes de départ via la table pré-calculée direct_links.
    Supporte le filtre à une date précise (bornée à la validité GTFS), le mode 'Ce week-end' (aller ven/sam + retour dim),
    le filtre 'Aller-retour direct possible' et le filtre multi-opérateurs.
    """
    op_filter = set(operators) if operators else None
    excluded_ops = set(exclude_operators) if exclude_operators else None
    idx = _load_stop_index()
    stops_by_id = idx["stops_by_id"]

    # Déduplique et limite à 4 villes de départ
    clean_ids: list[str] = []
    origins: list[dict] = []
    for raw_sid in stop_ids:
        sid = str(raw_sid).strip()
        if not sid or sid in clean_ids:
            continue
        meta = stops_by_id.get(sid)
        if meta:
            clean_ids.append(sid)
            origins.append({
                "stop_id": meta["stop_id"],
                "stop_name": meta["stop_name"],
                "stop_lat": meta["stop_lat"],
                "stop_lon": meta["stop_lon"],
                "region_id": meta.get("region_id"),
            })
        if len(clean_ids) >= 4:
            break

    if not origins:
        return None, "Arrêt introuvable."

    date_off: int | None = None
    wk_dep_str: str | None = None
    wk_ret_str: str | None = None
    wk_dep_off: int | None = None
    wk_ret_off: int | None = None

    is_weekend_active = bool(weekend)
    if is_weekend_active:
        wk, wk_err = _resolve_weekend_param(idx, weekend)
        if wk_err or wk is None:
            return None, wk_err or "Aucun week-end disponible dans la période de validité GTFS."
        wk_dep_str, wk_ret_str = wk
        wk_dep_off, _ = _date_offset_in_feed(idx, wk_dep_str)
        wk_ret_off, _ = _date_offset_in_feed(idx, wk_ret_str)
        roundtrip = True
    elif date_str:
        date_off, err = _date_offset_in_feed(idx, date_str)
        if err:
            return None, err

    origin_set = set(clean_ids)
    origins_by_id = {o["stop_id"]: o for o in origins}
    ph = ",".join("?" for _ in clean_ids)

    dest_map: dict[str, dict] = {}
    available_ops_set: set[str] = set()

    with closing(get_db()) as conn:
        # En mode week-end ou filtre opérateur + aller-retour, charge les retours (dest -> origin)
        return_blobs_any: dict[tuple[str, str], list[bytes]] = {}
        return_blobs_by_op: dict[tuple[str, str, str], bytes] = {}
        op_return_pairs: set[tuple[str, str]] = set()
        if idx.get("has_direct_links"):
            if weekend and wk_ret_off is not None:
                for rrow in conn.execute(
                    f"SELECT origin_stop_id, dest_stop_id, operator_id, active_dates_blob FROM direct_links WHERE dest_stop_id IN ({ph})",
                    clean_ids,
                ):
                    r_op = rrow["operator_id"] or "other"
                    if excluded_ops and r_op in excluded_ops:
                        continue
                    return_blobs_any.setdefault((rrow["origin_stop_id"], rrow["dest_stop_id"]), []).append(rrow["active_dates_blob"])
                    return_blobs_by_op[(rrow["origin_stop_id"], rrow["dest_stop_id"], r_op)] = rrow["active_dates_blob"]
            elif roundtrip and (op_filter or excluded_ops):
                if op_filter:
                    op_ph = ",".join("?" for _ in op_filter)
                    ret_sql = f"SELECT origin_stop_id, dest_stop_id FROM direct_links WHERE dest_stop_id IN ({ph}) AND operator_id IN ({op_ph})"
                    ret_params = [*clean_ids, *sorted(op_filter)]
                else:
                    ex_ph = ",".join("?" for _ in excluded_ops)  # type: ignore[arg-type]
                    ret_sql = f"SELECT origin_stop_id, dest_stop_id FROM direct_links WHERE dest_stop_id IN ({ph}) AND operator_id NOT IN ({ex_ph})"
                    ret_params = [*clean_ids, *sorted(excluded_ops)]  # type: ignore[arg-type]
                for rrow in conn.execute(ret_sql, ret_params):
                    op_return_pairs.add((rrow["origin_stop_id"], rrow["dest_stop_id"]))

        if idx.get("has_direct_links"):
            rows = conn.execute(
                f"""
                SELECT
                    origin_stop_id, dest_stop_id, operator_id,
                    min_duration_min, distance_km,
                    departures_per_week, avg_daily_departures,
                    first_departure_min, last_departure_min,
                    days_mask, valid_from, valid_to, active_dates_blob,
                    is_seasonal, has_return, sample_trip_id
                FROM direct_links
                WHERE origin_stop_id IN ({ph})
                """,
                clean_ids,
            ).fetchall()

            for row in rows:
                o_id = row["origin_stop_id"]
                d_id = row["dest_stop_id"]
                if d_id in origin_set:
                    continue
                d_meta = stops_by_id.get(d_id)
                if not d_meta:
                    continue

                op = row["operator_id"] or "other"
                if excluded_ops and op in excluded_ops:
                    continue
                if roundtrip and not row["has_return"]:
                    continue

                blob = row["active_dates_blob"]
                if weekend and wk_dep_off is not None and wk_ret_off is not None:
                    if not _blob_has_offset(blob, wk_dep_off):
                        continue
                    ret_list = return_blobs_any.get((d_id, o_id))
                    if not ret_list or not any(_blob_has_offset(rb, wk_ret_off) for rb in ret_list):
                        continue
                elif date_off is not None:
                    if not _blob_has_offset(blob, date_off):
                        continue
                elif weekday is not None and 0 <= weekday <= 6:
                    if (int(row["days_mask"]) & (1 << weekday)) == 0:
                        continue

                available_ops_set.add(op)

                if op_filter and op not in op_filter:
                    continue
                if op_filter and weekend and wk_ret_off is not None:
                    has_op_ret = any(
                        (rb := return_blobs_by_op.get((d_id, o_id, fop))) is not None
                        and _blob_has_offset(rb, wk_ret_off)
                        for fop in op_filter
                    )
                    if not has_op_ret:
                        continue
                elif (op_filter or excluded_ops) and roundtrip and (d_id, o_id) not in op_return_pairs:
                    continue

                dur = row["min_duration_min"]
                dur_sort = dur if dur is not None else 999999
                o_name = origins_by_id[o_id]["stop_name"]
                row_has_return = bool(
                    (d_id, o_id) in op_return_pairs
                    if (op_filter and roundtrip and not weekend)
                    else row["has_return"]
                )

                entry = dest_map.get(d_id)
                if entry is None:
                    entry = {
                        "stop_id": d_id,
                        "stop_name": d_meta["stop_name"],
                        "stop_lat": d_meta["stop_lat"],
                        "stop_lon": d_meta["stop_lon"],
                        "region_id": d_meta.get("region_id"),
                        "duration_min": dur,
                        "distance_km": row["distance_km"],
                        "days_mask": int(row["days_mask"]),
                        "valid_from": row["valid_from"],
                        "valid_to": row["valid_to"],
                        "is_seasonal": bool(row["is_seasonal"]),
                        "has_return": row_has_return,
                        "operators_set": {op},
                        "sample_trip_id": row["sample_trip_id"],
                        "best_origin_id": o_id,
                        "best_origin_name": o_name,
                        "_best_dur": dur_sort,
                        "_origin_stats": {},
                        "_by_operator": {},
                    }
                    dest_map[d_id] = entry
                else:
                    entry["operators_set"].add(op)
                    entry["days_mask"] |= int(row["days_mask"])
                    entry["has_return"] = entry["has_return"] or row_has_return
                    entry["is_seasonal"] = entry["is_seasonal"] and bool(row["is_seasonal"])
                    if row["valid_from"] and (not entry["valid_from"] or row["valid_from"] < entry["valid_from"]):
                        entry["valid_from"] = row["valid_from"]
                    if row["valid_to"] and (not entry["valid_to"] or row["valid_to"] > entry["valid_to"]):
                        entry["valid_to"] = row["valid_to"]
                    if dur_sort < entry["_best_dur"]:
                        entry["_best_dur"] = dur_sort
                        entry["duration_min"] = dur
                        entry["distance_km"] = row["distance_km"]
                        entry["sample_trip_id"] = row["sample_trip_id"]
                        entry["best_origin_id"] = o_id
                        entry["best_origin_name"] = o_name

                # Cumule les fréquences et plages horaires par origine (multi-opérateurs depuis la même ville)
                ostat = entry["_origin_stats"].get(o_id)
                if ostat is None:
                    entry["_origin_stats"][o_id] = {
                        "avg_daily_departures": float(row["avg_daily_departures"]),
                        "departures_per_week": float(row["departures_per_week"]),
                        "first_departure_min": row["first_departure_min"],
                        "last_departure_min": row["last_departure_min"],
                    }
                else:
                    ostat["avg_daily_departures"] = round(ostat["avg_daily_departures"] + float(row["avg_daily_departures"]), 1)
                    ostat["departures_per_week"] = round(ostat["departures_per_week"] + float(row["departures_per_week"]), 1)
                    if row["first_departure_min"] is not None:
                        ostat["first_departure_min"] = (
                            row["first_departure_min"]
                            if ostat["first_departure_min"] is None
                            else min(ostat["first_departure_min"], row["first_departure_min"])
                        )
                    if row["last_departure_min"] is not None:
                        ostat["last_departure_min"] = (
                            row["last_departure_min"]
                            if ostat["last_departure_min"] is None
                            else max(ostat["last_departure_min"], row["last_departure_min"])
                        )

                # Détail dédié par opérateur (permet de basculer entre opérateurs sur un même lien direct)
                op_entry = entry["_by_operator"].get(op)
                if op_entry is None:
                    entry["_by_operator"][op] = {
                        "operator": op,
                        "duration_min": dur,
                        "distance_km": row["distance_km"],
                        "days_mask": int(row["days_mask"]),
                        "valid_from": row["valid_from"],
                        "valid_to": row["valid_to"],
                        "is_seasonal": bool(row["is_seasonal"]),
                        "avg_daily_departures": float(row["avg_daily_departures"]),
                        "departures_per_week": float(row["departures_per_week"]),
                        "first_departure_min": row["first_departure_min"],
                        "last_departure_min": row["last_departure_min"],
                        "has_return": row_has_return,
                        "sample_trip_id": row["sample_trip_id"],
                        "best_origin_id": o_id,
                        "best_origin_name": o_name,
                        "_best_dur": dur_sort,
                    }
                else:
                    op_entry["days_mask"] |= int(row["days_mask"])
                    op_entry["has_return"] = op_entry["has_return"] or row_has_return
                    op_entry["is_seasonal"] = op_entry["is_seasonal"] and bool(row["is_seasonal"])
                    if row["valid_from"] and (not op_entry["valid_from"] or row["valid_from"] < op_entry["valid_from"]):
                        op_entry["valid_from"] = row["valid_from"]
                    if row["valid_to"] and (not op_entry["valid_to"] or row["valid_to"] > op_entry["valid_to"]):
                        op_entry["valid_to"] = row["valid_to"]
                    if dur_sort < op_entry["_best_dur"]:
                        op_entry["_best_dur"] = dur_sort
                        op_entry["duration_min"] = dur
                        op_entry["distance_km"] = row["distance_km"]
                        op_entry["avg_daily_departures"] = float(row["avg_daily_departures"])
                        op_entry["departures_per_week"] = float(row["departures_per_week"])
                        op_entry["first_departure_min"] = row["first_departure_min"]
                        op_entry["last_departure_min"] = row["last_departure_min"]
                        op_entry["sample_trip_id"] = row["sample_trip_id"]
                        op_entry["best_origin_id"] = o_id
                        op_entry["best_origin_name"] = o_name

        edges = _build_network_edges_from_trips(
            conn,
            stops_by_id,
            origins_by_id,
            dest_map,
            edge_shapes=idx.get("edge_shapes"),
            road_adj=idx.get("road_adj"),
            road_snap=idx.get("road_snap"),
        )

    destinations = []
    for entry in dest_map.values():
        best_stats = entry["_origin_stats"].get(entry["best_origin_id"], {})
        ordered_ops = _sort_operator_ids(entry["operators_set"]) or ["other"]
        by_op_public = {}
        for op_key in ordered_ops:
            op_val = entry["_by_operator"].get(op_key)
            if op_val:
                by_op_public[op_key] = {k: v for k, v in op_val.items() if not k.startswith("_")}
        destinations.append({
            "stop_id": entry["stop_id"],
            "stop_name": entry["stop_name"],
            "stop_lat": entry["stop_lat"],
            "stop_lon": entry["stop_lon"],
            "region_id": entry["region_id"],
            "duration_min": entry["duration_min"],
            "distance_km": entry["distance_km"],
            "days_mask": entry["days_mask"] or 127,
            "valid_from": entry["valid_from"],
            "valid_to": entry["valid_to"],
            "is_seasonal": entry["is_seasonal"],
            "avg_daily_departures": best_stats.get("avg_daily_departures", 0.0),
            "departures_per_week": best_stats.get("departures_per_week", 0.0),
            "first_departure_min": best_stats.get("first_departure_min"),
            "last_departure_min": best_stats.get("last_departure_min"),
            "has_return": entry["has_return"],
            "operators": ordered_ops,
            "by_operator": by_op_public,
            "sample_trip_id": entry["sample_trip_id"],
            "best_origin_id": entry["best_origin_id"],
            "best_origin_name": entry["best_origin_name"],
        })

    destinations.sort(key=lambda d: (d["duration_min"] if d["duration_min"] is not None else 999999, d["stop_name"]))
    return {
        "origin": origins[0],
        "origins": origins,
        "feed_min_date": idx.get("feed_min_date"),
        "feed_max_date": idx.get("feed_max_date"),
        "available_operators": _sort_operator_ids(available_ops_set),
        "active_filters": {
            "date": date_str if not is_weekend_active else None,
            "weekday": weekday,
            "roundtrip": roundtrip,
            "weekend": is_weekend_active,
            "weekend_depart": wk_dep_str,
            "weekend_return": wk_ret_str,
            "operators": _sort_operator_ids(op_filter) if op_filter else [],
            "operator": next(iter(op_filter)) if (op_filter and len(op_filter) == 1) else None,
        },
        "destinations": destinations,
        "edges": edges,
    }, None


def _compute_isochrone_for_stop(stop_id: str) -> dict | None:
    res, _ = _compute_isochrone_for_stops([stop_id])
    return res


def _parse_iso_query_args() -> tuple[str | None, int | None, bool, bool | str, list[str]]:
    date_str = (request.args.get("date") or "").strip() or None
    raw_wd = (request.args.get("weekday") or "").strip()
    weekday = int(raw_wd) if raw_wd.isdigit() and 0 <= int(raw_wd) <= 6 else None
    roundtrip = (request.args.get("roundtrip") or "").strip().lower() in {"1", "true", "yes"}
    raw_wk = (request.args.get("weekend") or "").strip()
    if raw_wk.lower() in {"1", "true", "yes"}:
        weekend: bool | str = True
    elif raw_wk and _parse_iso_date(raw_wk) is not None:
        weekend = raw_wk
    else:
        weekend = False
    operators = _parse_operators_query_param()
    return date_str, weekday, roundtrip, weekend, operators


@app.route("/api/features/isochrone", methods=["GET"])
@cache.cached(timeout=3600, query_string=True)
def api_features_isochrone_multi():
    raw_ids = (request.args.get("stop_ids") or request.args.get("stop_id") or "").strip()
    stop_ids = [s.strip() for s in raw_ids.split(",") if s.strip()][:4]
    if not stop_ids:
        return jsonify({"error": "Au moins une ville de départ est requise."}), 400
    try:
        date_str, weekday, roundtrip, weekend, operators = _parse_iso_query_args()
        result, err = _compute_isochrone_for_stops(
            stop_ids,
            date_str=date_str,
            weekday=weekday,
            roundtrip=roundtrip,
            weekend=weekend,
            operators=operators,
        )
        if err:
            status = 404 if err == "Arrêt introuvable." else 400
            return jsonify({"error": err}), status
        return jsonify(result)
    except Exception as e:
        app.logger.error(f"Erreur API features/isochrone : {e}")
        return jsonify({"error": "Erreur interne."}), 500


@app.route("/api/features/isochrone/<stop_id>", methods=["GET"])
@cache.cached(timeout=3600, query_string=True)
def api_features_isochrone(stop_id: str):
    try:
        date_str, weekday, roundtrip, weekend, operators = _parse_iso_query_args()
        result, err = _compute_isochrone_for_stops(
            [stop_id],
            date_str=date_str,
            weekday=weekday,
            roundtrip=roundtrip,
            weekend=weekend,
            operators=operators,
        )
        if err:
            status = 404 if err == "Arrêt introuvable." else 400
            return jsonify({"error": err}), status
        return jsonify(result)
    except Exception as e:
        app.logger.error(f"Erreur API features/isochrone : {e}")
        return jsonify({"error": "Erreur interne."}), 500


@app.route("/api/features/meeting_point", methods=["GET"])
@cache.cached(timeout=3600, query_string=True)
def api_features_meeting_point():
    stop_a = (request.args.get("stop_a") or "").strip()
    stop_b = (request.args.get("stop_b") or "").strip()
    if not stop_a or not stop_b or stop_a == stop_b:
        return jsonify({"error": "Deux villes distinctes sont requises."}), 400
    try:
        date_str, weekday, roundtrip, weekend, operators = _parse_iso_query_args()
        # Le mode Point de rencontre exclut les opérateurs à correspondance hub (ex. Sindbad)
        # pour garantir uniquement des trajets 100 % directs.
        meeting_excluded_ops = {
            op_id for op_id, cfg in OPERATORS.items() if cfg.get("exclude_from_meeting_point")
        }
        iso_a, err_a = _compute_isochrone_for_stops(
            [stop_a],
            date_str=date_str,
            weekday=weekday,
            roundtrip=roundtrip,
            weekend=weekend,
            operators=operators,
            exclude_operators=meeting_excluded_ops,
        )
        iso_b, err_b = _compute_isochrone_for_stops(
            [stop_b],
            date_str=date_str,
            weekday=weekday,
            roundtrip=roundtrip,
            weekend=weekend,
            operators=operators,
            exclude_operators=meeting_excluded_ops,
        )
        if err_a or err_b or iso_a is None or iso_b is None:
            err = err_a or err_b or "Ville introuvable."
            status = 404 if "introuvable" in err.lower() else 400
            return jsonify({"error": err}), status

        map_a = {d["stop_id"]: d for d in iso_a["destinations"]}
        map_b = {d["stop_id"]: d for d in iso_b["destinations"]}

        direct_ab = map_a.get(stop_b)
        common_ids = (set(map_a.keys()) & set(map_b.keys())) - {stop_a, stop_b}

        meetings = []
        for cid in common_ids:
            da = map_a[cid]
            db = map_b[cid]
            dur_a = da["duration_min"]
            dur_b = db["duration_min"]
            max_dur = max(dur_a, dur_b) if (dur_a is not None and dur_b is not None) else (dur_a if dur_a is not None else dur_b)
            tot_dur = (dur_a + dur_b) if (dur_a is not None and dur_b is not None) else max_dur
            bal_diff = abs(dur_a - dur_b) if (dur_a is not None and dur_b is not None) else 999999
            meetings.append({
                "stop_id": cid,
                "stop_name": da["stop_name"],
                "stop_lat": da["stop_lat"],
                "stop_lon": da["stop_lon"],
                "region_id": da.get("region_id"),
                "duration_a": dur_a,
                "distance_a": da["distance_km"],
                "days_mask_a": da["days_mask"],
                "avg_daily_a": da.get("avg_daily_departures"),
                "per_week_a": da.get("departures_per_week"),
                "first_dep_a": da.get("first_departure_min"),
                "last_dep_a": da.get("last_departure_min"),
                "operators_a": da["operators"],
                "sample_trip_a": da["sample_trip_id"],
                "duration_b": dur_b,
                "distance_b": db["distance_km"],
                "days_mask_b": db["days_mask"],
                "avg_daily_b": db.get("avg_daily_departures"),
                "per_week_b": db.get("departures_per_week"),
                "first_dep_b": db.get("first_departure_min"),
                "last_dep_b": db.get("last_departure_min"),
                "operators_b": db["operators"],
                "sample_trip_b": db["sample_trip_id"],
                "max_duration": max_dur,
                "total_duration": tot_dur,
                "balance_diff": bal_diff,
                "common_days_mask": da["days_mask"] & db["days_mask"],
                "has_return": bool(da.get("has_return") and db.get("has_return")),
            })

        meetings.sort(key=lambda m: (m["max_duration"] if m["max_duration"] is not None else 999999, m["total_duration"] if m["total_duration"] is not None else 999999, m["stop_name"]))

        # Arêtes routières dédupliquées pour tous les points de rencontre communs
        idx = _load_stop_index()
        stops_by_id = idx["stops_by_id"]
        edge_shapes = idx.get("edge_shapes")
        dest_entries_a = {
            m["stop_id"]: {"duration_min": m["duration_a"], "sample_trip_id": m["sample_trip_a"]}
            for m in meetings if m.get("sample_trip_a")
        }
        dest_entries_b = {
            m["stop_id"]: {"duration_min": m["duration_b"], "sample_trip_id": m["sample_trip_b"]}
            for m in meetings if m.get("sample_trip_b")
        }
        road_adj = idx.get("road_adj")
        road_snap = idx.get("road_snap")
        with closing(get_db()) as conn:
            edges_a = _build_network_edges_from_trips(
                conn,
                stops_by_id,
                {stop_a: iso_a["origin"]},
                dest_entries_a,
                edge_shapes=edge_shapes,
                road_adj=road_adj,
                road_snap=road_snap,
            ) if dest_entries_a else []
            edges_b = _build_network_edges_from_trips(
                conn,
                stops_by_id,
                {stop_b: iso_b["origin"]},
                dest_entries_b,
                edge_shapes=edge_shapes,
                road_adj=road_adj,
                road_snap=road_snap,
            ) if dest_entries_b else []

        meeting_avail_ops = _sort_operator_ids(
            (iso_a.get("available_operators") or []) + (iso_b.get("available_operators") or [])
        )

        return jsonify({
            "origin_a": iso_a["origin"],
            "origin_b": iso_b["origin"],
            "feed_min_date": iso_a.get("feed_min_date"),
            "feed_max_date": iso_a.get("feed_max_date"),
            "available_operators": meeting_avail_ops,
            "direct_ab": {
                "duration_min": direct_ab["duration_min"],
                "days_mask": direct_ab["days_mask"],
                "sample_trip_id": direct_ab["sample_trip_id"],
            } if direct_ab else None,
            "meetings": meetings,
            "edges_a": edges_a,
            "edges_b": edges_b,
        })
    except Exception as e:
        app.logger.error(f"Erreur API features/meeting_point : {e}")
        return jsonify({"error": "Erreur interne."}), 500


def _query_line_changes(stop_ids: list[str], operators: list[str] | None = None) -> dict:
    idx = _load_stop_index()
    clean_ids = [s for s in stop_ids if s in idx["stops_by_id"]][:4]
    out = {
        "built_at": idx.get("built_at"),
        "has_prev_snapshot": bool(idx.get("has_prev_snapshot")),
        "new": [],
        "seasonal": [],
        "removed": [],
    }
    if not clean_ids or not idx.get("has_line_changes"):
        return out

    ph = ",".join("?" for _ in clean_ids)
    params: list[str] = list(clean_ids)
    op_clause = ""
    if operators:
        op_ph = ",".join("?" for _ in operators)
        op_clause = f" AND operator_id IN ({op_ph})"
        params.extend(operators)
    seen: dict[str, set[tuple[str, str]]] = {"new": set(), "seasonal": set(), "removed": set()}
    with closing(get_db()) as conn:
        rows = conn.execute(
            f"""
            SELECT origin_stop_id, dest_stop_id, dest_name, operator_id, change_type, valid_from, valid_to, detected_at
            FROM line_changes
            WHERE origin_stop_id IN ({ph}){op_clause}
            ORDER BY valid_from ASC, dest_name ASC
            """,
            params,
        ).fetchall()

    for r in rows:
        ctype = r["change_type"]
        if ctype not in seen:
            continue
        dedup_key = (r["dest_stop_id"], r["operator_id"])
        if dedup_key in seen[ctype]:
            continue
        seen[ctype].add(dedup_key)
        origin_meta = idx["stops_by_id"].get(r["origin_stop_id"], {})
        out[ctype].append({
            "origin_stop_id": r["origin_stop_id"],
            "origin_name": origin_meta.get("stop_name", r["origin_stop_id"]),
            "dest_stop_id": r["dest_stop_id"],
            "dest_name": r["dest_name"],
            "operator": r["operator_id"],
            "valid_from": r["valid_from"],
            "valid_to": r["valid_to"],
            "detected_at": r["detected_at"],
        })
    return out


@app.route("/api/line_changes", methods=["GET"])
@cache.cached(timeout=3600, query_string=True)
def api_line_changes_multi():
    raw_ids = (request.args.get("stop_ids") or request.args.get("stop_id") or "").strip()
    stop_ids = [s.strip() for s in raw_ids.split(",") if s.strip()][:4]
    if not stop_ids:
        return jsonify({"error": "Au moins une ville est requise."}), 400
    operators = _parse_operators_query_param()
    try:
        return jsonify(_query_line_changes(stop_ids, operators=operators))
    except Exception as e:
        app.logger.error(f"Erreur API line_changes : {e}")
        return jsonify({"error": "Erreur interne."}), 500


@app.route("/api/line_changes/<stop_id>", methods=["GET"])
@cache.cached(timeout=3600)
def api_line_changes_single(stop_id: str):
    try:
        return jsonify(_query_line_changes([stop_id]))
    except Exception as e:
        app.logger.error(f"Erreur API line_changes : {e}")
        return jsonify({"error": "Erreur interne."}), 500


if __name__ == "__main__":
    app.logger.info("--- DÉMARRAGE MODE DÉVELOPPEMENT ---")
    is_debug = os.environ.get("FLASK_DEBUG", "0") == "1" or os.environ.get("FLASK_ENV") == "development"
    app.run(debug=is_debug, host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
