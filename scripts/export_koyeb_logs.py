#!/usr/bin/env python3
"""
Exporte les logs runtime Koyeb via l'API REST (/v1/streams/logs/query),
les archive en .txt.gz et génère un rapport comportemental (Markdown + JSON)
séparant vrais utilisateurs humains, bots connus, crawlers déguisés et scanners.

Peut aussi analyser un fichier de logs local (.txt ou .txt.gz) via --from-file.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

KOYEB_API_BASE = "https://app.koyeb.com"
UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")

LINE_RE = re.compile(
    r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(\d{3})\] (\w+) in (\w+): (.*)$"
)
REQ_RE = re.compile(
    r"^\[(👤 USER|🤖 BOT)\] \[(\w+)\] ([^\s|]+)(?: \| Query: '(.*?)')? \| Prov: (.*?) \| UA: (.*)$"
)
OUTBOUND_RE = re.compile(
    r"\[OUTBOUND\] op=(\S+) mode=(\S+) ctx=(\S+) lang=(\S+) from='(.*?)' to='(.*?)' bot=(\w+)"
)

KNOWN_LANGS = frozenset({
    "fr", "en", "de", "es", "it", "pt", "nl", "pl", "cs", "sk", "hu", "ro",
    "bg", "hr", "sl", "sr", "uk", "ru", "sv", "da", "fi", "no", "nb", "el",
    "tr", "lt", "lv", "et", "sq", "bs", "mk", "ca", "eu", "gl", "lb", "ga",
    "mt", "is", "cy", "be", "hi",
})

MAP_SLUGS = frozenset({
    "map", "carte", "karte", "mapa", "mappa", "kaart", "harta", "karta",
    "kartta", "terkep", "zemelapis", "kaarti", "charta",
})

BOT_UA_MARKERS = (
    "bot", "spider", "crawl", "google", "bing", "yandex", "slurp", "ahrefs",
    "petalbot", "duckduckgo", "headless", "puppeteer", "playwright", "selenium",
    "phantomjs", "lightspeed", "dataprovider", "vadum", "atevesearch",
    "research-script", "prefetch proxy", "com.apple.webkit.networking",
    "scanner", "scraper", "scrapy", "censys", "shodan",
    "python-requests", "python-urllib", "aiohttp", "httpx",
    "curl/", "wget/", "go-http-client", "httpclient", "libwww", "okhttp",
    "axios/", "node-fetch", "uptime", "pingdom", "statuscake", "check_http",
)

PROBE_PREFIXES = (
    "/.env", "/.git", "/.svn", "/.hg", "/.aws", "/.ssh", "/.docker",
    "/.npmrc", "/.pypirc", "/.netrc", "/.vite/", "/.htaccess", "/.htpasswd",
    "/.ds_store", "/wp-json", "/wp-content", "/wp-admin", "/wp-login",
    "/wp-includes", "/wordpress", "/xmlrpc.php", "/phpmyadmin", "/pma",
    "/cgi-bin", "/actuator", "/server-status", "/phpinfo", "/terraform.",
)

PROBE_EXACT = frozenset({
    "/firebase-adminsdk.json", "/firebase-key.json", "/firebase-config.json",
    "/gcp-credentials.json", "/service-account.json",
    "/application_default_credentials.json", "/credentials.json",
    "/key.json", "/keyfile.json",
    "/docker-compose.yml", "/docker-compose.yaml", "/docker-compose.override.yml",
    "/serverless.yml", "/serverless.yaml",
    "/config.json", "/config.js", "/runtime-config.js", "/env.js",
    "/asset-manifest.json", "/openapi.json", "/swagger.json",
    "/api/config", "/api/config.json", "/api/config.js", "/api/public-config",
    "/api/appsettings.json", "/api/runtime-config.json",
    "/api/env", "/api/env.js", "/api/.env",
    "/api/swagger.json", "/api/openapi.json", "/api/graphql", "/graphql",
})

PROBE_SUFFIXES = (
    ".php", ".asp", ".aspx", ".jsp", ".cgi",
    ".env", ".bak", ".sql", ".tfstate", ".tfvars", ".pem", ".key",
)

IGNORED_ASSET_PREFIXES = ("/static/", "/.well-known/", "/apple-touch-icon")


def _api_get_json(url: str, token: str, retries: int = 4) -> dict:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
        "User-Agent": "liniabus-log-exporter/1.0",
    }
    last_err: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read().decode("utf-8", errors="replace")[:500]
            except Exception:
                pass
            last_err = RuntimeError(f"HTTP {e.code} on {url}: {body}")
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(2 ** (attempt + 1))
                continue
            raise last_err
        except Exception as e:
            last_err = e
            if attempt < retries - 1:
                time.sleep(2 ** (attempt + 1))
                continue
            raise
    raise last_err or RuntimeError(f"Failed to fetch {url}")


def resolve_service_id(token: str, service_ref: str) -> str:
    ref = (service_ref or "").strip()
    if not ref:
        raise ValueError("KOYEB_SERVICE est vide.")
    if UUID_RE.match(ref):
        return ref

    if "/" in ref:
        app_name, service_name = ref.split("/", 1)
    else:
        app_name, service_name = None, ref

    app_id = None
    if app_name:
        offset = 0
        while True:
            qs = urllib.parse.urlencode({"limit": 100, "offset": offset})
            data = _api_get_json(f"{KOYEB_API_BASE}/v1/apps?{qs}", token)
            apps = data.get("apps") or []
            for a in apps:
                if a.get("name") == app_name:
                    app_id = a.get("id")
                    break
            if app_id or len(apps) < 100:
                break
            offset += 100
        if not app_id:
            raise RuntimeError(f"Application Koyeb introuvable : {app_name!r}")

    offset = 0
    while True:
        params: dict[str, object] = {"limit": 100, "offset": offset}
        if app_id:
            params["app_id"] = app_id
        qs = urllib.parse.urlencode(params)
        data = _api_get_json(f"{KOYEB_API_BASE}/v1/services?{qs}", token)
        services = data.get("services") or []
        for s in services:
            if s.get("name") == service_name:
                sid = s.get("id")
                if sid:
                    return sid
        if len(services) < 100:
            break
        offset += 100

    raise RuntimeError(f"Service Koyeb introuvable : {service_ref!r}")


def fetch_koyeb_logs(
    token: str,
    service_id: str,
    start_dt: datetime,
    end_dt: datetime,
    limit: int = 100,
    max_pages: int = 600,
) -> list[str]:
    cur_start = start_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    cur_end = end_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    lines: list[str] = []
    seen_windows: set[tuple[str, str]] = set()
    recent_keys: set[tuple[str, str]] = set()

    for _ in range(max_pages):
        win = (cur_start, cur_end)
        if win in seen_windows:
            break
        seen_windows.add(win)

        qs = urllib.parse.urlencode({
            "type": "runtime",
            "service_id": service_id,
            "start": cur_start,
            "end": cur_end,
            "order": "asc",
            "limit": limit,
        })
        payload = _api_get_json(f"{KOYEB_API_BASE}/v1/streams/logs/query?{qs}", token)
        entries = payload.get("data")
        if entries is None:
            entries = payload.get("logs") or []

        if not entries:
            break

        for item in entries:
            msg = (item.get("msg") or "").rstrip("\r\n")
            if not msg:
                continue
            created = str(item.get("created_at") or item.get("timestamp") or "")
            key = (created, msg)
            if key in recent_keys:
                continue
            recent_keys.add(key)
            if len(recent_keys) > 2000:
                recent_keys = {key}
            lines.append(msg)

        pag = payload.get("pagination") or {}
        if not pag.get("has_more"):
            break
        next_start = pag.get("next_start")
        next_end = pag.get("next_end")
        if not next_start and not next_end:
            break
        if next_start:
            cur_start = str(next_start)
        if next_end:
            cur_end = str(next_end)

    return lines


def _is_probe_path(path: str) -> bool:
    p = (path or "").strip().lower()
    if not p or p.startswith("/static/"):
        return False
    if p in PROBE_EXACT:
        return True
    if any(p.startswith(pref) for pref in PROBE_PREFIXES):
        return True
    if "/.env" in p or "/.git/" in p or "/.svn/" in p or "/.hg/" in p:
        return True
    if any(p.endswith(suf) for suf in PROBE_SUFFIXES):
        return True
    return False


def _is_known_bot_ua(ua: str) -> bool:
    u = (ua or "").strip().lower()
    if not u or u == "inconnu":
        return True
    return any(m in u for m in BOT_UA_MARKERS)


def _extract_lang_and_kind(path: str) -> tuple[str | None, str]:
    p = path.strip()
    if p == "/":
        return ("fr", "home")
    if p.startswith("/api/"):
        parts = p.split("/")
        ep = "/".join(parts[:4]) if len(parts) > 3 and parts[2] == "features" else "/".join(parts[:3])
        return (None, f"api:{ep}")
    if p.startswith("/go/"):
        return (None, "outbound")
    if p.startswith("/download/"):
        return (None, "download")
    if p in ("/robots.txt", "/sitemap.xml", "/llms.txt", "/favicon.ico", "/ads.txt") or p.startswith("/sitemap"):
        return (None, "meta")

    parts = [x for x in p.split("/") if x]
    lang = "fr"
    rest = parts
    if parts and parts[0] in KNOWN_LANGS:
        lang = parts[0]
        rest = parts[1:]

    if not rest:
        return (lang, "home")
    first = rest[0]
    if first == "bus":
        return (lang, "bus_route" if len(rest) >= 2 else "bus_index")
    if first in MAP_SLUGS:
        return (lang, "map")
    return (lang, f"other:{first}")


def _short_device(ua: str) -> str:
    u = ua.lower()
    if "iphone" in u or "ipad" in u:
        os_name = "iOS"
    elif "android" in u:
        os_name = "Android"
    elif "mac os x" in u or "macintosh" in u:
        os_name = "macOS"
    elif "windows" in u:
        os_name = "Windows"
    elif "linux" in u:
        os_name = "Linux"
    else:
        os_name = "Autre"

    if "samsungbrowser" in u:
        br = "Samsung"
    elif "edg/" in u:
        br = "Edge"
    elif "firefox/" in u:
        br = "Firefox"
    elif "crios/" in u or "chrome/" in u:
        br = "Chrome"
    elif "safari/" in u:
        br = "Safari"
    else:
        br = "Autre"
    return f"{os_name} / {br}"


def _collapse_search_queries(queries: list[str]) -> list[str]:
    """Regroupe les préfixes d'autocomplétion successifs (ex: kr -> kra -> krakow => krakow)."""
    cleaned = [q.strip() for q in queries if q and q.strip() and q.strip() != "{search_term_string}"]
    if not cleaned:
        return []
    result: list[str] = []
    for q in cleaned:
        if not result:
            result.append(q)
            continue
        prev = result[-1]
        ql, pl = q.lower(), prev.lower()
        # Même saisie en cours (ajout, suppression ou correction rapide)
        if ql.startswith(pl) or pl.startswith(ql) or (len(ql) >= 2 and len(pl) >= 2 and ql[:2] == pl[:2]):
            if len(q) >= len(prev):
                result[-1] = q
            elif not pl.startswith(ql):
                result[-1] = q
        else:
            result.append(q)
    # Dédupliquer en gardant l'ordre
    deduped: list[str] = []
    seen: set[str] = set()
    for item in result:
        k = item.lower()
        if k not in seen:
            seen.add(k)
            deduped.append(item)
    return deduped


def analyze_logs(raw_lines: list[str]) -> dict:
    events: list[dict] = []
    outbounds: list[dict] = []
    errors: list[dict] = []

    for raw in raw_lines:
        line = raw.rstrip("\r\n")
        if not line:
            continue
        m = LINE_RE.match(line)
        if not m:
            continue
        ts_str, _, level, _, msg = m.groups()
        ts = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
        if level not in ("INFO", "DEBUG"):
            errors.append({"ts": ts_str, "level": level, "msg": msg[:200]})
        om = OUTBOUND_RE.search(msg)
        if om:
            op, mode, ctx, lang, frm, to, is_bot_str = om.groups()
            outbounds.append({
                "ts": ts_str,
                "operator": op,
                "mode": mode,
                "ctx": ctx,
                "lang": lang,
                "from": frm,
                "to": to,
                "bot": is_bot_str.lower() == "true",
            })
            continue
        rm = REQ_RE.match(msg)
        if not rm:
            continue
        tag, method, path, query, prov, ua = rm.groups()
        lang, kind = _extract_lang_and_kind(path)
        events.append({
            "ts": ts,
            "ts_str": ts_str,
            "tag": tag,
            "method": method,
            "path": path,
            "query": query or "",
            "prov": prov,
            "ua": ua,
            "lang": lang,
            "kind": kind,
        })

    total_http = len(events)
    time_start = events[0]["ts_str"] if events else None
    time_end = events[-1]["ts_str"] if events else None

    raw_bot_count = sum(1 for e in events if e["tag"] == "🤖 BOT")
    raw_user_events = [e for e in events if e["tag"] == "👤 USER"]

    # Classer les événements tagués [👤 USER]
    classified_counts = Counter()
    bot_ua_breakdown = Counter(e["ua"] for e in events if e["tag"] == "🤖 BOT")

    # 1. Filtrer les assets silencieux, sondes et bots UA évidents
    candidate_events: list[dict] = []
    for e in raw_user_events:
        p = e["path"]
        if p == "/favicon.ico" or any(p.startswith(pref) for pref in IGNORED_ASSET_PREFIXES):
            classified_counts["browser_assets"] += 1
            continue
        if _is_probe_path(p):
            classified_counts["scanners_probes"] += 1
            continue
        if _is_known_bot_ua(e["ua"]):
            classified_counts["undetected_bots_ua"] += 1
            continue
        candidate_events.append(e)

    # 2. Identifier les pools de scrapers sans JS (UA qui fait >= 3 reqs sur >= 3 langues sans aucun /api/ ni referer externe)
    ua_global: dict[str, list[dict]] = defaultdict(list)
    for e in candidate_events:
        ua_global[e["ua"]].append(e)

    nojs_scraper_uas: set[str] = set()
    bus_count_by_device: Counter[str] = Counter()
    bus_langs_by_device: dict[str, set[str]] = defaultdict(set)
    for ua, evs in ua_global.items():
        has_api = any(x["path"].startswith("/api/") for x in evs)
        has_ext = any(x["prov"] not in ("Direct / Inconnu", "Navigation interne") for x in evs)
        langs = {x["lang"] for x in evs if x["lang"]}
        if not has_api and not has_ext and len(evs) >= 3 and len(langs) >= 3:
            nojs_scraper_uas.add(ua)
        dev = _short_device(ua)
        for x in evs:
            if x["kind"] == "bus_route" and x["prov"] == "Direct / Inconnu":
                bus_count_by_device[dev] += 1
                if x["lang"]:
                    bus_langs_by_device[dev].add(x["lang"])
    headless_bus_devices = {
        dev for dev, cnt in bus_count_by_device.items() if cnt >= 3 and len(bus_langs_by_device[dev]) >= 3
    }

    # 3. Découper par sessions (gap > 10 min par UA) et classer chaque session
    human_active_sessions: list[dict] = []
    human_bounce_sessions: list[dict] = []

    for ua, evs in ua_global.items():
        if ua in nojs_scraper_uas:
            classified_counts["scrapers_nojs_pool"] += len(evs)
            continue

        evs.sort(key=lambda x: x["ts"])
        sessions: list[list[dict]] = [[evs[0]]]
        for ev in evs[1:]:
            if (ev["ts"] - sessions[-1][-1]["ts"]).total_seconds() > 300:
                sessions.append([ev])
            else:
                sessions[-1].append(ev)

        for s in sessions:
            dur = (s[-1]["ts"] - s[0]["ts"]).total_seconds()
            paths = [x["path"] for x in s]
            ext_provs = [x["prov"] for x in s if x["prov"] not in ("Direct / Inconnu", "Navigation interne")]
            searches = [x["query"] for x in s if x["kind"] == "api:/api/search_stops" and x["query"].strip()]
            bus_pages = [x for x in s if x["kind"] == "bus_route"]
            has_robots_or_sitemap = any(x["path"] in ("/robots.txt", "/sitemap.xml", "/llms.txt", "/ads.txt") for x in s)
            has_template_query = any(x["query"] == "{search_term_string}" for x in s)
            distinct_home_langs = {x["lang"] for x in s if x["kind"] == "home" and x["lang"]}
            has_meeting = any(x["kind"] == "api:/api/features/meeting_point" for x in s)
            valid_go = [x for x in s if x["path"].startswith("/go/") and len(x["path"]) > 4]
            cities = []
            for x in s:
                if x["path"].startswith("/api/stop_info/"):
                    cid = x["path"].split("/api/stop_info/", 1)[1]
                    if cid not in cities:
                        cities.append(cid)
            trips = [x["path"].split("/api/trip_details/", 1)[1] for x in s if x["path"].startswith("/api/trip_details/")]

            # Règles de détection des sessions automatisées restantes
            if has_template_query or (len(distinct_home_langs) >= 4 and not searches and not ext_provs):
                classified_counts["scanners_probes"] += len(s)
                continue

            if len(bus_pages) >= 2 and not searches and not ext_provs:
                classified_counts["headless_crawlers"] += len(s)
                continue

            if has_robots_or_sitemap and not searches and not ext_provs:
                classified_counts["other_crawlers"] += len(s)
                continue

            # Requête unique ou paire / -> /en/ sans referer externe ni interaction JS
            non_meta = [x for x in s if x["kind"] != "meta"]
            only_home_redirect = (
                not ext_provs
                and not searches
                and not cities
                and not trips
                and not valid_go
                and len(non_meta) <= 2
                and all(x["kind"] == "home" for x in non_meta)
            )
            if only_home_redirect:
                classified_counts["direct_noise_or_probes"] += len(s)
                continue

            # Est-ce une session humaine active ?
            is_active = bool(searches or cities or trips or valid_go or has_meeting) or (
                bool(ext_provs) and len(non_meta) >= 2 and len({x["path"] for x in non_meta}) >= 2
            )

            if is_active:
                # Exclure les sessions automatiques sans recherche qui ne font que charger une page /bus/ unique sans aucun autre clic
                if (
                    not ext_provs
                    and not searches
                    and not valid_go
                    and not has_meeting
                    and len(bus_pages) >= 1
                    and len(cities) <= 1
                    and len(trips) <= 1
                    and (
                        all(x["prov"] == "Direct / Inconnu" for x in s)
                        or (s[0]["prov"] == "Direct / Inconnu" and _short_device(ua) in headless_bus_devices)
                    )
                ):
                    classified_counts["headless_crawlers"] += len(s)
                    continue

                classified_counts["human_active"] += len(s)
                entry = s[0]
                human_active_sessions.append({
                    "start": s[0]["ts_str"],
                    "end": s[-1]["ts_str"],
                    "duration_s": int(dur),
                    "requests": len(s),
                    "device": _short_device(ua),
                    "entry_path": entry["path"],
                    "entry_lang": entry["lang"] or next((x["lang"] for x in s if x["lang"]), "fr"),
                    "source": ext_provs[0] if ext_provs else "Direct",
                    "searches": _collapse_search_queries(searches),
                    "cities": [c.replace("CITY_", "") for c in cities],
                    "trips_clicked": len(trips),
                    "outbound_clicks": [x["path"] for x in valid_go],
                    "meeting_point_used": has_meeting,
                })
            elif ext_provs:
                classified_counts["human_bounces"] += len(s)
                entry = s[0]
                human_bounce_sessions.append({
                    "start": entry["ts_str"],
                    "device": _short_device(ua),
                    "entry_path": entry["path"],
                    "entry_lang": entry["lang"] or "fr",
                    "source": ext_provs[0],
                    "requests": len(s),
                })
            else:
                classified_counts["direct_noise_or_probes"] += len(s)

    human_active_sessions.sort(key=lambda x: x["start"])
    human_bounce_sessions.sort(key=lambda x: x["start"])

    # Statistiques agrégées humaines
    google_active = sum(1 for s in human_active_sessions if "google." in s["source"].lower())
    google_bounces = sum(1 for s in human_bounce_sessions if "google." in s["source"].lower())
    google_total = google_active + google_bounces
    google_engagement_pct = round((google_active / google_total) * 100, 1) if google_total else 0.0

    human_cities = Counter()
    human_langs = Counter()
    human_searches = Counter()
    human_entries = Counter()
    for s in human_active_sessions:
        for c in s["cities"]:
            human_cities[c] += 1
        human_langs[s["entry_lang"]] += 1
        for q in s["searches"]:
            human_searches[q] += 1
        human_entries[s["entry_path"]] += 1
    for s in human_bounce_sessions:
        human_langs[s["entry_lang"]] += 1
        human_entries[s["entry_path"]] += 1

    human_outbounds = [o for o in outbounds if not o["bot"]]
    meeting_point_total = sum(1 for s in human_active_sessions if s["meeting_point_used"])
    gtfs_downloads_total = sum(1 for e in events if e["path"] == "/download/gtfs_unifie")

    total_human_reqs = classified_counts["human_active"] + classified_counts["human_bounces"]
    total_disguised_bots = len(raw_user_events) - total_human_reqs - classified_counts["browser_assets"]

    return {
        "window": {
            "start_utc": time_start,
            "end_utc": time_end,
            "total_lines": len(raw_lines),
            "total_http_requests": total_http,
            "errors_and_warnings": len(errors),
        },
        "traffic_split": {
            "raw_bot_requests": raw_bot_count,
            "raw_user_requests": len(raw_user_events),
            "estimated_human_requests": total_human_reqs,
            "estimated_disguised_bot_requests": max(0, total_disguised_bots),
            "breakdown_of_raw_user": dict(classified_counts),
        },
        "humans_summary": {
            "total_sessions": len(human_active_sessions) + len(human_bounce_sessions),
            "active_sessions": len(human_active_sessions),
            "search_engine_bounces": len(human_bounce_sessions),
            "google_sessions": google_total,
            "google_engaged": google_active,
            "google_engagement_pct": google_engagement_pct,
            "outbound_clicks": len(human_outbounds),
            "meeting_point_sessions": meeting_point_total,
            "gtfs_download_hits_all": gtfs_downloads_total,
            "top_cities": human_cities.most_common(15),
            "top_searches": human_searches.most_common(15),
            "languages": human_langs.most_common(15),
            "entry_pages": human_entries.most_common(15),
        },
        "active_sessions": human_active_sessions,
        "bounce_sessions": human_bounce_sessions,
        "outbound_events": human_outbounds,
        "top_known_bots": bot_ua_breakdown.most_common(8),
        "errors_sample": errors[:15],
    }


def render_markdown(report: dict, label_date: str) -> str:
    w = report["window"]
    t = report["traffic_split"]
    h = report["humans_summary"]
    total = max(w["total_http_requests"], 1)

    lines = [
        f"# Rapport Logs Liniabus — {label_date}",
        "",
        f"- **Fenêtre (UTC)** : `{w['start_utc'] or 'N/A'}` → `{w['end_utc'] or 'N/A'}`",
        f"- **Requêtes HTTP** : **{w['total_http_requests']}** | **Erreurs/Warnings** : **{w['errors_and_warnings']}**",
        f"- **Trafic humain estimé** : **{h['total_sessions']} visites** (**{h['active_sessions']} actives**, **{h['search_engine_bounces']} rebonds Google/externe**) — {t['estimated_human_requests']} req ({t['estimated_human_requests'] / total * 100:.1f} %)",
        f"- **Bots & scanners** : {t['raw_bot_requests']} `[🤖 BOT]` + {t['estimated_disguised_bot_requests']} bots/scanners non filtrés",
        f"- **Engagement Google** : **{h['google_engaged']}/{h['google_sessions']}** ({h['google_engagement_pct']} %)",
        f"- **Clics sortants opérateurs (`/go/`)** : **{h['outbound_clicks']}** | **Point de rencontre** : **{h['meeting_point_sessions']}**",
        "",
        "## Sessions humaines actives",
        "",
    ]

    if report["active_sessions"]:
        lines.extend([
            "| Heure UTC | Appareil | Entrée | Source | Recherches | Villes explorées | Trajets | Durée | Sortant |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: | :--- |",
        ])
        for s in report["active_sessions"]:
            src = "Google" if "google." in s["source"].lower() else s["source"]
            q_str = ", ".join(s["searches"]) if s["searches"] else "—"
            c_str = ", ".join(s["cities"]) if s["cities"] else "—"
            go_str = ", ".join(s["outbound_clicks"]) if s["outbound_clicks"] else "—"
            dur_s = s["duration_s"]
            dur_fmt = f"{dur_s // 60}m {dur_s % 60:02d}s" if dur_s >= 60 else f"{dur_s}s"
            lines.append(
                f"| `{s['start'][11:]}` | {s['device']} | `{s['entry_path']}` | {src} | {q_str} | {c_str} | {s['trips_clicked']} | {dur_fmt} | {go_str} |"
            )
    else:
        lines.append("_Aucune session humaine active détectée sur cette période._")

    if report["outbound_events"]:
        lines.extend(["", "## Clics sortants opérateurs (`[OUTBOUND]`)", ""])
        for o in report["outbound_events"]:
            lines.append(
                f"- `{o['ts']}` — **{o['operator']}** (`{o['mode']}`, `{o['lang']}`) : `{o['from']}` → `{o['to']}`"
            )

    if report["bounce_sessions"]:
        lines.extend(["", "## Rebonds externes (1 page vue, 0 interaction)", ""])
        for b in report["bounce_sessions"]:
            src = "Google" if "google." in b["source"].lower() else b["source"]
            lines.append(f"- `{b['start'][11:]}` — {b['device']} — `{b['entry_path']}` ({src})")

    lines.extend(["", "## Synthèse", ""])
    if h["top_cities"]:
        cities_fmt = ", ".join(f"**{c}** ({n})" for c, n in h["top_cities"][:10])
        lines.append(f"- **Villes explorées** : {cities_fmt}")
    if h["languages"]:
        langs_fmt = ", ".join(f"`{lg}` ({n})" for lg, n in h["languages"])
        lines.append(f"- **Langues (humains)** : {langs_fmt}")
    if h["entry_pages"]:
        entries_fmt = ", ".join(f"`{p}` ({n})" for p, n in h["entry_pages"][:10])
        lines.append(f"- **Pages d’entrée (humains)** : {entries_fmt}")

    bd = t["breakdown_of_raw_user"]
    if bd:
        bd_fmt = ", ".join(f"`{k}`={v}" for k, v in sorted(bd.items(), key=lambda kv: -kv[1]))
        lines.append(f"- **Ventilation `[👤 USER]`** : {bd_fmt}")

    if report["errors_sample"]:
        lines.extend(["", "## Erreurs / Warnings", ""])
        for err in report["errors_sample"]:
            lines.append(f"- `{err['ts']}` **[{err['level']}]** `{err['msg']}`")

    return "\n".join(lines) + "\n"


def read_local_lines(path: Path) -> list[str]:
    if path.suffix == ".gz":
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
            return [line.rstrip("\r\n") for line in f if line.strip()]
    with path.open("r", encoding="utf-8", errors="replace") as f:
        return [line.rstrip("\r\n") for line in f if line.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(description="Exporte et analyse les logs Koyeb de Liniabus.")
    parser.add_argument("--from-file", type=Path, help="Analyser un fichier de logs local (.txt ou .txt.gz) sans appeler Koyeb.")
    parser.add_argument("--service", default=os.environ.get("KOYEB_SERVICE", "liniabus/liniabus"), help="Nom (<app>/<service>) ou UUID du service Koyeb.")
    parser.add_argument("--hours", type=float, default=24.0, help="Nombre d'heures à exporter (défaut: 24).")
    parser.add_argument("--start", help="Début ISO-8601 UTC (optionnel, remplace --hours).")
    parser.add_argument("--end", help="Fin ISO-8601 UTC (optionnel, défaut: maintenant).")
    parser.add_argument("--limit", type=int, default=100, help="Taille de page API Koyeb (défaut: 100).")
    parser.add_argument("--output-dir", type=Path, default=Path("logs_export"), help="Répertoire de sortie.")
    parser.add_argument("--summary-file", type=Path, help="Fichier où écrire le résumé Markdown (ex: $GITHUB_STEP_SUMMARY).")
    args = parser.parse_args()

    now_utc = datetime.now(timezone.utc)
    if args.from_file:
        raw_lines = read_local_lines(args.from_file)
        label_date = now_utc.strftime("%Y-%m-%d")
    else:
        token = os.environ.get("KOYEB_API_TOKEN", "").strip()
        if not token:
            print("Erreur : KOYEB_API_TOKEN est requis (ou utilise --from-file).", file=sys.stderr)
            return 2

        end_dt = (
            datetime.fromisoformat(args.end.replace("Z", "+00:00"))
            if args.end
            else now_utc
        )
        start_dt = (
            datetime.fromisoformat(args.start.replace("Z", "+00:00"))
            if args.start
            else end_dt - timedelta(hours=args.hours)
        )
        label_date = end_dt.strftime("%Y-%m-%d")

        print(f"Résolution du service Koyeb '{args.service}'...")
        service_id = resolve_service_id(token, args.service)
        print(f"Service ID : {service_id}")
        print(f"Récupération des logs runtime ({start_dt.isoformat()} -> {end_dt.isoformat()})...")
        raw_lines = fetch_koyeb_logs(token, service_id, start_dt, end_dt, limit=args.limit)
        print(f"Logs récupérés : {len(raw_lines)} lignes")

    report = analyze_logs(raw_lines)
    if report["window"]["end_utc"]:
        label_date = report["window"]["end_utc"][:10]
    markdown = render_markdown(report, label_date)

    args.output_dir.mkdir(parents=True, exist_ok=True)

    gz_path = args.output_dir / f"liniabus_logs_{label_date}.txt.gz"
    with gzip.open(gz_path, "wt", encoding="utf-8") as gz:
        gz.write("\n".join(raw_lines) + ("\n" if raw_lines else ""))

    json_path = args.output_dir / f"report_{label_date}.json"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    md_path = args.output_dir / f"report_{label_date}.md"
    md_path.write_text(markdown, encoding="utf-8")

    if args.summary_file:
        with args.summary_file.open("a", encoding="utf-8") as sf:
            sf.write(markdown)

    print(f"Fichiers générés dans {args.output_dir}:")
    print(f"  - {gz_path.name} ({gz_path.stat().st_size} octets)")
    print(f"  - {json_path.name}")
    print(f"  - {md_path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
