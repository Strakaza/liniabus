#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pipeline ETL GTFS multi-opérateurs pour Linia (100 % bus, direct_links orientés, calendrier exact, SQLite + ZIP GTFS)."""

import argparse
import csv
import gzip
import io
import json
import logging
import math
import os
import re
import shutil
import sqlite3
import sys
import unicodedata
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests

from config_data import DEFAULT_OPERATOR_STYLE, GTFS_SOURCES, OPERATORS

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)

OUTPUT_DIR = "output_gtfs"
UNIFIED_DIR = os.path.join(OUTPUT_DIR, "unified")
SNAPSHOTS_DIR = os.path.join(OUTPUT_DIR, "snapshots")
STATIC_DOWNLOADS_DIR = os.path.join("static", "downloads")

# Types GTFS 100 % bus / autocar (3 = Bus standard, 200-209 = Coach Service, 700-799 = Bus Service étendu)
BUS_ROUTE_TYPES = {"3"} | {str(t) for t in range(200, 210)} | {str(t) for t in range(700, 800)}

# Tolérance Douglas-Peucker en degrés (~0.0025° ≈ 200-280 m à latitude européenne, < 0.5 px à l'échelle du réseau)
SHAPE_SIMPLIFY_EPSILON = 0.0025
CITY_CLUSTER_MAX_KM = 50.0
NEAR_TERM_DAYS = 35  # Fenêtre glissante proche pour days_mask (évite de confondre lignes estivales et lignes actives)

# Table d'alias canoniques non ambigus (clé normalisée -> nom canonique unique)
# Note : les homonymes géographiques (Valence FR / Valencia ES, Vienne FR / Vienna AT,
# Fribourg CH / Freiburg DE) ne sont volontairement pas fusionnés à l'aveugle.
CITY_CANONICAL_PREFIXES = {
    "berlin": "Berlin",
    "paris": "Paris",
    "london": "London",
    "londres": "London",
    "rome": "Rome",
    "roma": "Rome",
    "madrid": "Madrid",
    "barcelona": "Barcelona",
    "barcelone": "Barcelona",
    "munich": "Munich",
    "munchen": "Munich",
    "muenchen": "Munich",
    "milan": "Milan",
    "milano": "Milan",
    "amsterdam": "Amsterdam",
    "vienna": "Vienna",
    "wien": "Vienna",
    "prague": "Prague",
    "praha": "Prague",
    "warsaw": "Warsaw",
    "warszawa": "Warsaw",
    "varsovie": "Warsaw",
    "brussels": "Brussels",
    "bruxelles": "Brussels",
    "brussel": "Brussels",
    "budapest": "Budapest",
    "lyon": "Lyon",
    "marseille": "Marseille",
    "toulouse": "Toulouse",
    "bordeaux": "Bordeaux",
    "lille": "Lille",
    "strasbourg": "Strasbourg",
    "frankfurt": "Frankfurt",
    "francfort": "Frankfurt",
    "hamburg": "Hamburg",
    "hambourg": "Hamburg",
    "cologne": "Cologne",
    "koln": "Cologne",
    "koeln": "Cologne",
    "naples": "Naples",
    "napoli": "Naples",
    "turin": "Turin",
    "torino": "Turin",
    "florence": "Florence",
    "firenze": "Florence",
    "venice": "Venice",
    "venezia": "Venice",
    "venise": "Venice",
    "genoa": "Genoa",
    "genova": "Genoa",
    "bologna": "Bologna",
    "verona": "Verona",
    "padua": "Padua",
    "padova": "Padua",
    "palermo": "Palermo",
    "catania": "Catania",
    "messina": "Messina",
    "bari": "Bari",
    "lisbon": "Lisbon",
    "lisboa": "Lisbon",
    "lisbonne": "Lisbon",
    "porto": "Porto",
    "stockholm": "Stockholm",
    "copenhagen": "Copenhagen",
    "copenhague": "Copenhagen",
    "kobenhavn": "Copenhagen",
    "koebenhavn": "Copenhagen",
    "oslo": "Oslo",
    "helsinki": "Helsinki",
    "zurich": "Zurich",
    "zuerich": "Zurich",
    "geneva": "Geneva",
    "geneve": "Geneva",
    "genf": "Geneva",
    "nantes": "Nantes",
    "rennes": "Rennes",
    "montpellier": "Montpellier",
    "nice": "Nice",
    "bremen": "Bremen",
    "hanover": "Hanover",
    "hannover": "Hanover",
    "stuttgart": "Stuttgart",
    "leipzig": "Leipzig",
    "dresden": "Dresden",
    "nuremberg": "Nuremberg",
    "nurnberg": "Nuremberg",
    "nuernberg": "Nuremberg",
    "dusseldorf": "Düsseldorf",
    "duesseldorf": "Düsseldorf",
    "dortmund": "Dortmund",
    "essen": "Essen",
    "duisburg": "Duisburg",
    "bochum": "Bochum",
    "wuppertal": "Wuppertal",
    "bielefeld": "Bielefeld",
    "bonn": "Bonn",
    "munster": "Münster",
    "muenster": "Münster",
    "krakow": "Krakow",
    "cracovie": "Krakow",
    "wroclaw": "Wrocław",
    "lodz": "Łódź",
    "poznan": "Poznań",
    "gdansk": "Gdańsk",
    "szczecin": "Szczecin",
    "katowice": "Katowice",
    "seville": "Seville",
    "sevilla": "Seville",
    "valencia": "Valencia",
    "zaragoza": "Zaragoza",
    "malaga": "Malaga",
    "bilbao": "Bilbao",
    "alicante": "Alicante",
    "granada": "Granada",
    "cordoba": "Cordoba",
    "murcia": "Murcia",
    "bucharest": "Bucharest",
    "bucuresti": "Bucharest",
    "belgrade": "Belgrade",
    "beograd": "Belgrade",
    "zagreb": "Zagreb",
    "bratislava": "Bratislava",
    "ljubljana": "Ljubljana",
    "luxembourg": "Luxembourg",
    "athens": "Athens",
    "athina": "Athens",
    "kyiv": "Kyiv",
    "kiev": "Kyiv",
    "istanbul": "Istanbul",
    "ankara": "Ankara",
    "izmir": "Izmir",
    "antalya": "Antalya",
    "bursa": "Bursa",
    "adana": "Adana",
    "gaziantep": "Gaziantep",
    "konya": "Konya",
    "kayseri": "Kayseri",
    "trabzon": "Trabzon",
    "diyarbakir": "Diyarbakır",
    "eskisehir": "Eskişehir",
    "samsun": "Samsun",
    "denizli": "Denizli",
    "mersin": "Mersin",
    "sanliurfa": "Şanlıurfa",
    "bodrum": "Bodrum",
    "fethiye": "Fethiye",
    "marmaris": "Marmaris",
    "kusadasi": "Kuşadası",
    "edirne": "Edirne",
}

# Villes dont le nom est aussi un préfixe courant d'autres communes (ex. Porto Cesareo, Porto San Giorgio) :
# correspondance exacte uniquement (jamais par préfixe).
EXACT_ONLY_CANONICAL_CITIES = {"porto"}

# Villes distinctes dont le premier mot coïncide avec un grand hub (vérifiées avant le découpage)
DISTINCT_MULTIWORD_CITIES = {
    "milano marittima": "Milano Marittima",
    "frankfurt oder": "Frankfurt (Oder)",
    "frankfurt hahn": "Frankfurt-Hahn",
}

_SORTED_CANONICAL_PREFIXES = sorted(CITY_CANONICAL_PREFIXES.items(), key=lambda x: len(x[0]), reverse=True)
_SORTED_DISTINCT_MULTIWORD = sorted(DISTINCT_MULTIWORD_CITIES.items(), key=lambda x: len(x[0]), reverse=True)

# Détection des arrêts aéroports (conservés distincts du centre-ville, mais terminaux/quais fusionnés ensemble)
AIRPORT_PATTERN = re.compile(r"\b(airport|euroairport|a[eé]roport|flughafen|aeroporto|lotnisko)\b", re.IGNORECASE)

# Suffixes de gares / terminaux routiers à retirer pour les villes (hors aéroports)
SUFFIXES_TO_REMOVE = [
    " central bus terminal", " central bus station", " central coach station", " central station",
    " autobusni terminal zet", " autobusni kolodvor", " autobusni terminal", " kolodvor",
    " dworzec autobusowy", " dworzec glowny", " dworzec główny", " dworzec",
    " fernbusterminal", " trafikterminal", " bussterminal", " busterminal",
    " færge terminal", " ferry terminal", " harbour terminal", " bus terminal",
    " bus station", " coach station", " tcdd train station", " train station",
    " rest station", " other rest station", " otogar tesis", " otogar",
    " flixbus stop", " bus stop", " autostazione", " stazione fs", " stazione",
    " gare routière", " gare routiere", " gare", " bahnhof", " hbf", " zob", " p+r",
    " terminal", " station",
    " central", " center", " centre",
    " sud", " nord", " est", " ouest", " south", " north", " east", " west",
]

SPECIAL_CHAR_MAP = str.maketrans({
    "İ": "i", "I": "i", "ı": "i",
    "Ł": "l", "ł": "l",
    "Ø": "o", "ø": "o",
    "Đ": "d", "đ": "d",
    "ß": "ss",
    "Æ": "ae", "æ": "ae",
    "Œ": "oe", "œ": "oe",
})


def normalize_search_text(text: str) -> str:
    if not text:
        return ""
    s = str(text).translate(SPECIAL_CHAR_MAP).lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[\s\-_/'()]+", " ", s)
    return s.strip()


def make_slug(text: str) -> str:
    if not text:
        return ""
    s = str(text).translate(SPECIAL_CHAR_MAP).lower()
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


def clean_display_name(name: str) -> str:
    if not name or not isinstance(name, str):
        return ""
    cleaned = name.strip()
    if not cleaned or cleaned.lower() in {"none", "nan", "null"}:
        return ""
    for sep in (" > ", " → ", " -> ", " - "):
        if sep in cleaned:
            parts = [p.strip() for p in cleaned.split(sep) if p.strip()]
            if len(parts) > 2:
                return f"{parts[0]}{sep}{parts[-1]}"
            return cleaned
    return cleaned


def _normalize_airport_name(stop_name: str) -> str:
    """Normalise un arrêt aéroport en fusionnant ses terminaux/quais tout en restant distinct du centre-ville."""
    s = stop_name.strip()

    # Retrait des morceaux après ":" (ex. "Birmingham Airport: Stop H")
    if ":" in s:
        left = s.split(":", 1)[0].strip()
        if AIRPORT_PATTERN.search(left):
            s = left

    # Gestion des parenthèses : garde le contenu uniquement s'il nomme l'aéroport lui-même
    # ex. "Milan (Malpensa Airport Terminal 1)" -> "Milan Malpensa Airport Terminal 1"
    # mais "Frankfurt Airport (P36, Terminal 1)" -> "Frankfurt Airport"
    def _handle_paren(match: re.Match) -> str:
        inner = match.group(1).strip()
        if AIRPORT_PATTERN.search(inner):
            return " " + inner
        return ""

    s = re.sub(r"\s*\(([^)]*)\)", _handle_paren, s)

    # Retire les suffixes après virgule (ex. ", Terminal 1/2", ", Park&Ride") sauf si la partie droite nomme l'aéroport
    if "," in s:
        parts = [p.strip() for p in s.split(",") if p.strip()]
        kept = []
        for idx, part in enumerate(parts):
            if idx == 0:
                kept.append(part)
            elif AIRPORT_PATTERN.search(part):
                # Evite "Gdansk, Gdansk Airport" -> "Gdansk Airport"
                if normalize_search_text(part).startswith(normalize_search_text(kept[0])):
                    kept = [part]
                else:
                    kept.append(part)
        s = " ".join(kept)

    # Retire les mentions de terminaux, quais, park&ride, codes de portes/métro
    s = re.sub(r"\s*[-–—]\s*(ingliston\s+park\s*&\s*ride|el\s+prat|t\d+[a-z]?|terminal\b.*|stop\b.*|stand\b.*|platform\b.*|gate\b.*|bus\s+station.*|departures?.*|arrivals?.*)$", "", s, flags=re.I)
    s = re.sub(r"\s*[-–—]\s*[A-Z]{3}\b", "", s)
    s = re.sub(r"\b(north|south|east|west)\s+terminal\b.*$", "", s, flags=re.I)
    s = re.sub(r"\bterminal\s*[a-z0-9/\-]*.*$", "", s, flags=re.I)
    s = re.sub(r"\b(central\s+)?bus\s+station\b.*$", "", s, flags=re.I)
    s = re.sub(r"\b(stop|stand|platform|quai|gate|bay)\s+[a-z0-9]+\b.*$", "", s, flags=re.I)
    s = re.sub(r"\bpark\s*&\s*ride\b.*$", "", s, flags=re.I)
    s = re.sub(r"\b(departures?|arrivals?)\b.*$", "", s, flags=re.I)
    s = re.sub(r"\bM\d+\b", "", s)
    s = re.sub(r"\s+(FR|DE|CH|IT|ES|NL|BE|UK|CGN|BER|BGY|GRO|MXP|LIN|FCO|CIA)\s*$", "", s)

    # Normalise les tirets de liaison ("Paris - Charles de Gaulle Airport" -> "Paris Charles de Gaulle Airport")
    s = re.sub(r"\s+[-–—]\s+", " ", s)
    s = re.sub(r"\bAeroport\b", "Airport", s, flags=re.I)
    s = re.sub(r"\bAéroport\b", "Airport", s, flags=re.I)
    s = re.sub(r"\bEuroairport\b", "EuroAirport", s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip(" -–—,:")
    return s or stop_name.strip()


def get_city_name(stop_name: str) -> str:
    if not stop_name or not isinstance(stop_name, str):
        return "Unknown"

    raw_norm = normalize_search_text(stop_name)
    for mw_norm, mw_canonical in _SORTED_DISTINCT_MULTIWORD:
        if raw_norm == mw_norm or raw_norm.startswith(mw_norm + " "):
            if AIRPORT_PATTERN.search(stop_name):
                return _normalize_airport_name(stop_name)
            return mw_canonical

    # Les arrêts aéroports restent distincts du centre-ville, avec fusion de leurs terminaux
    if AIRPORT_PATTERN.search(stop_name):
        return _normalize_airport_name(stop_name)

    cleaned = stop_name.strip()
    for sep in (" - ", " (", ", ", ": ", " – ", " — ", " | "):
        if sep in cleaned:
            candidate = cleaned.split(sep)[0].strip()
            if len(candidate) >= 2:
                cleaned = candidate

    # Retire d'éventuels numéros de quais/terminaux en fin de nom ("Stop 18", "Terminal 2")
    cleaned = re.sub(r"\s+(terminal|stop|stand|platform|quai)\s+[a-z0-9/]+$", "", cleaned, flags=re.I).strip()

    norm = normalize_search_text(cleaned)
    for prefix_norm, canonical in _SORTED_CANONICAL_PREFIXES:
        if norm == prefix_norm:
            return canonical
        if prefix_norm not in EXACT_ONLY_CANONICAL_CITIES and norm.startswith(prefix_norm + " "):
            return canonical

    # Suppression itérative des suffixes de gare / direction
    changed = True
    while changed:
        changed = False
        lower_c = cleaned.lower()
        for suffix in SUFFIXES_TO_REMOVE:
            if lower_c.endswith(suffix):
                candidate = cleaned[: len(cleaned) - len(suffix)].strip(" -–—,")
                if len(candidate) >= 2:
                    cleaned = candidate
                    changed = True
                    break

    norm_after = normalize_search_text(cleaned)
    if norm_after in CITY_CANONICAL_PREFIXES:
        return CITY_CANONICAL_PREFIXES[norm_after]

    return cleaned or "Unknown"


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def safe_extract_zip(zip_source, temp_dir: str) -> str:
    """Extrait un ZIP en empêchant le Path Traversal et retourne le dossier contenant stops.txt."""
    if os.path.exists(temp_dir):
        shutil.rmtree(temp_dir)
    os.makedirs(temp_dir, exist_ok=True)
    base_dir = os.path.abspath(temp_dir)

    with zipfile.ZipFile(zip_source) as zf:
        for member in zf.namelist():
            member_path = os.path.abspath(os.path.join(base_dir, member))
            if os.path.commonpath([base_dir, member_path]) != base_dir:
                raise ValueError(f"Tentative de Path Traversal détectée dans le ZIP : {member}")
            zf.extract(member, base_dir)

    for root, _, files in os.walk(base_dir):
        if "stops.txt" in files or "trips.txt" in files:
            return root
    return base_dir


def download_and_extract(source_key: str, source_cfg: dict) -> str | None:
    temp_dir = os.path.join(OUTPUT_DIR, f"temp_{source_key}")
    local_path = source_cfg.get("local_path")
    if local_path:
        logger.info(f"Extraction locale de {source_key} ({local_path})...")
        try:
            return safe_extract_zip(local_path, temp_dir)
        except Exception as e:
            logger.error(f"Erreur extraction locale {source_key}: {e}")
            return None

    url = source_cfg.get("url")
    logger.info(f"Téléchargement de {source_key} ({url})...")
    try:
        response = requests.get(url, timeout=180)
        response.raise_for_status()
        return safe_extract_zip(io.BytesIO(response.content), temp_dir)
    except Exception as e:
        logger.error(f"Erreur téléchargement {source_key}: {e}")
        return None


def iter_gtfs_rows(gtfs_dir: str, filename: str):
    """Itère sur les lignes d'un fichier GTFS en gérant UTF-8 BOM et les en-têtes avec espaces."""
    file_path = os.path.join(gtfs_dir, filename)
    if not os.path.exists(file_path) or os.path.getsize(file_path) == 0:
        return
    with open(file_path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            return
        clean_fields = [name.strip() if name else "" for name in reader.fieldnames]
        reader.fieldnames = clean_fields
        for row in reader:
            yield {k: (v.strip() if isinstance(v, str) else "") for k, v in row.items() if k}


def prefix_id(val: str, prefix: str) -> str:
    return f"{prefix}{val}" if val else ""


def parse_gtfs_date(raw: str) -> date | None:
    if not raw or len(raw) != 8 or not raw.isdigit():
        return None
    try:
        return date(int(raw[:4]), int(raw[4:6]), int(raw[6:8]))
    except ValueError:
        return None


def parse_gtfs_minutes(raw: str) -> int | None:
    if not raw:
        return None
    parts = raw.split(":")
    if len(parts) < 2:
        return None
    try:
        return int(parts[0]) * 60 + int(parts[1])
    except ValueError:
        return None


def get_service_bitsets(
    gtfs_dir: str,
    prefix: str,
    ref_date: date,
    max_date: date,
) -> dict[str, int] | None:
    """
    Calcule le bitset exact des dates actives pour chaque service_id dans [ref_date, max_date].
    Bit k = 1 <=> service actif à ref_date + k jours.
    Retourne None s'il n'existe aucun fichier calendrier.
    """
    cal_rows = list(iter_gtfs_rows(gtfs_dir, "calendar.txt"))
    cal_date_rows = list(iter_gtfs_rows(gtfs_dir, "calendar_dates.txt"))

    if not cal_rows and not cal_date_rows:
        return None

    total_days = (max_date - ref_date).days + 1
    added_bits: dict[str, int] = defaultdict(int)
    removed_bits: dict[str, int] = defaultdict(int)

    for row in cal_date_rows:
        sid = prefix_id(row.get("service_id", ""), prefix)
        exc = row.get("exception_type", "")
        dt = parse_gtfs_date(row.get("date", ""))
        if not sid or not dt or dt < ref_date or dt > max_date:
            continue
        off = (dt - ref_date).days
        if exc == "1":
            added_bits[sid] |= 1 << off
        elif exc == "2":
            removed_bits[sid] |= 1 << off

    # Pré-calcul des 7 masques de jours de semaine sur [0 .. total_days-1] pour expansion ultra-rapide O(1)
    wd_masks = [0] * 7
    ref_wd = ref_date.weekday()
    for off in range(total_days):
        wd_masks[(ref_wd + off) % 7] |= 1 << off

    weekday_cols = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    service_bits: dict[str, int] = {}

    for row in cal_rows:
        sid = prefix_id(row.get("service_id", ""), prefix)
        d_start = parse_gtfs_date(row.get("start_date", ""))
        d_end = parse_gtfs_date(row.get("end_date", ""))
        if not sid or not d_start or not d_end:
            continue
        ov_start = max(d_start, ref_date)
        ov_end = min(d_end, max_date)
        if ov_start > ov_end:
            continue

        row_wd_mask = 0
        for i, col in enumerate(weekday_cols):
            if row.get(col, "1") == "1":
                row_wd_mask |= wd_masks[i]
        if not row_wd_mask:
            continue

        s_off = (ov_start - ref_date).days
        e_off = (ov_end - ref_date).days
        range_mask = ((1 << (e_off - s_off + 1)) - 1) << s_off
        bits = row_wd_mask & range_mask
        if bits:
            service_bits[sid] = service_bits.get(sid, 0) | bits

    # Application des exceptions calendar_dates (ajouts et suppressions)
    for sid, add_b in added_bits.items():
        service_bits[sid] = service_bits.get(sid, 0) | add_b

    valid_services: dict[str, int] = {}
    for sid, bits in service_bits.items():
        rem_b = removed_bits.get(sid, 0)
        if rem_b:
            bits &= ~rem_b
        if bits:
            valid_services[sid] = bits

    return valid_services


_ZONE_CACHE: dict[str, ZoneInfo | None] = {}
_TZ_OFFSET_CACHE: dict[tuple[str, str, date, int], int] = {}


def _get_zone(tz_name: str | None) -> ZoneInfo | None:
    if not tz_name:
        return None
    key = tz_name.strip()
    if not key:
        return None
    if key in _ZONE_CACHE:
        return _ZONE_CACHE[key]
    try:
        z = ZoneInfo(key)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        z = None
    _ZONE_CACHE[key] = z
    return z


def _convert_gtfs_min_to_local(
    raw_min: int,
    agency_tz: str,
    stop_tz: str,
    svc_date: date,
) -> tuple[int, int]:
    """Convertit une minute GTFS (exprimée en agency_timezone) vers l'heure locale réelle de l'arrêt (DST inclus).

    Retourne (minute_du_jour_locale [0..1439], decalage_jours_local).
    """
    if not stop_tz or stop_tz == agency_tz:
        return raw_min % 1440, raw_min // 1440

    hour_bucket = raw_min // 60
    ckey = (agency_tz, stop_tz, svc_date, hour_bucket)
    offset_min = _TZ_OFFSET_CACHE.get(ckey)
    if offset_min is None:
        z_src = _get_zone(agency_tz)
        z_dst = _get_zone(stop_tz)
        if z_src is None or z_dst is None:
            offset_min = 0
        else:
            # Conformément à la spec GTFS : origine = midi - 12h du jour de service dans agency_timezone
            base_dt = datetime(svc_date.year, svc_date.month, svc_date.day, 12, 0, tzinfo=z_src) - timedelta(hours=12)
            sample_src = base_dt + timedelta(hours=hour_bucket)
            sample_dst = sample_src.astimezone(z_dst)
            dst_total = (sample_dst.date() - svc_date).days * 1440 + sample_dst.hour * 60 + sample_dst.minute
            offset_min = dst_total - hour_bucket * 60
        _TZ_OFFSET_CACHE[ckey] = offset_min

    local_total = raw_min + offset_min
    return local_total % 1440, local_total // 1440


def _bitset_days_mask(bits: int, wd_masks: list[int], window_mask: int | None = None) -> int:
    scoped = (bits & window_mask) if window_mask is not None else bits
    if not scoped:
        return 0
    out = 0
    for wd in range(7):
        if scoped & wd_masks[wd]:
            out |= 1 << wd
    return out


def _bitset_first_offset(bits: int) -> int:
    return (bits & -bits).bit_length() - 1


def _bitset_last_offset(bits: int) -> int:
    return bits.bit_length() - 1


def _perpendicular_distance_sq(pt: tuple[float, float], start: tuple[float, float], end: tuple[float, float]) -> float:
    x0, y0 = pt
    x1, y1 = start
    x2, y2 = end
    dx = x2 - x1
    dy = y2 - y1
    denom = dx * dx + dy * dy
    if denom == 0.0:
        return (x0 - x1) ** 2 + (y0 - y1) ** 2
    t = ((x0 - x1) * dx + (y0 - y1) * dy) / denom
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    proj_x = x1 + t * dx
    proj_y = y1 + t * dy
    return (x0 - proj_x) ** 2 + (y0 - proj_y) ** 2


def simplify_polyline_dp(points: list[tuple[float, float]], epsilon: float) -> list[tuple[float, float]]:
    """Algorithme de Douglas-Peucker itératif (sans limite de récursion)."""
    n = len(points)
    if n <= 2:
        return points

    eps_sq = epsilon * epsilon
    keep = bytearray(n)
    keep[0] = 1
    keep[n - 1] = 1

    stack = [(0, n - 1)]
    while stack:
        start_idx, end_idx = stack.pop()
        max_dist_sq = -1.0
        max_idx = start_idx
        start_pt = points[start_idx]
        end_pt = points[end_idx]

        for i in range(start_idx + 1, end_idx):
            d_sq = _perpendicular_distance_sq(points[i], start_pt, end_pt)
            if d_sq > max_dist_sq:
                max_dist_sq = d_sq
                max_idx = i

        if max_dist_sq > eps_sq and max_idx != start_idx:
            keep[max_idx] = 1
            stack.append((start_idx, max_idx))
            stack.append((max_idx, end_idx))

    return [points[i] for i in range(n) if keep[i]]


def is_bus_route_type(raw_type: str) -> bool:
    if not raw_type:
        return True
    return raw_type.strip() in BUS_ROUTE_TYPES


def aggregate_stops_by_city(
    raw_stops: dict[str, dict],
    stop_usage_counts: dict[str, int],
) -> tuple[dict[str, dict], dict[str, str]]:
    """Agrège les arrêts physiques en villes/aéroports uniques (clustering géo 50 km + IDs déterministes CITY_<slug>)."""
    logger.info("Agrégation des arrêts par ville et aéroport (clustering géo 50 km + IDs déterministes)...")

    grouped_by_slug: dict[str, list[dict]] = defaultdict(list)
    for sid, sdata in raw_stops.items():
        lat = sdata["stop_lat"]
        lon = sdata["stop_lon"]
        if lat is None or lon is None or (lat == 0.0 and lon == 0.0):
            continue
        city_name = get_city_name(sdata["stop_name"])
        slug = make_slug(city_name)
        if not slug:
            continue
        sdata["city_name"] = city_name
        sdata["city_slug"] = slug
        sdata["usage"] = stop_usage_counts.get(sid, 0)
        grouped_by_slug[slug].append(sdata)

    city_stops: dict[str, dict] = {}
    stop_mapping: dict[str, str] = {}

    for slug, members in sorted(grouped_by_slug.items()):
        members.sort(
            key=lambda s: (
                -s["operator_priority"],
                -s["usage"],
                1 if s["city_name"].isupper() else 0,
                s["stop_id"],
            )
        )

        clusters: list[list[dict]] = []
        for s in members:
            placed = False
            for cluster in clusters:
                anchor = cluster[0]
                if haversine_km(s["stop_lat"], s["stop_lon"], anchor["stop_lat"], anchor["stop_lon"]) <= CITY_CLUSTER_MAX_KM:
                    cluster.append(s)
                    placed = True
                    break
            if not placed:
                clusters.append([s])

        clusters.sort(key=lambda c: (-sum(x["usage"] for x in c), -len(c), c[0]["stop_id"]))

        for idx, cluster in enumerate(clusters):
            master = cluster[0]
            det_id = f"CITY_{slug}" if idx == 0 else f"CITY_{slug}_{idx + 1}"

            best_name = master["city_name"]
            if best_name.isupper():
                for candidate in cluster:
                    if not candidate["city_name"].isupper():
                        best_name = candidate["city_name"]
                        break
                if best_name.isupper():
                    best_name = best_name.title()

            if len(clusters) > 1:
                country_hint = None
                for candidate in cluster:
                    m_cc = re.search(r"\(([A-Z]{2})\)", candidate.get("stop_name", ""))
                    if m_cc:
                        country_hint = m_cc.group(1)
                        break
                if country_hint and f"({country_hint})" not in best_name:
                    best_name = f"{best_name} ({country_hint})"

            tz_counts = Counter(c.get("stop_timezone", "") for c in cluster if c.get("stop_timezone"))
            best_tz = tz_counts.most_common(1)[0][0] if tz_counts else ""

            city_stops[det_id] = {
                "stop_id": det_id,
                "stop_name": best_name,
                "stop_lat": round(master["stop_lat"], 5),
                "stop_lon": round(master["stop_lon"], 5),
                "location_type": "0",
                "parent_station": "",
                "stop_slug": slug if idx == 0 else f"{slug}-{idx + 1}",
                "stop_name_search": normalize_search_text(best_name),
                "stop_timezone": best_tz,
            }
            for item in cluster:
                stop_mapping[item["stop_id"]] = det_id

    logger.info(f"Agrégation terminée : {len(raw_stops)} arrêts physiques -> {len(city_stops)} villes/aéroports uniques.")
    return city_stops, stop_mapping


def load_source(source_key: str, source_cfg: dict, ref_date: date, max_date: date) -> dict | None:
    gtfs_dir = download_and_extract(source_key, source_cfg)
    if not gtfs_dir:
        return None

    prefix = source_cfg["prefix"]
    operator_id = source_cfg["operator"]
    op_meta = OPERATORS.get(operator_id, DEFAULT_OPERATOR_STYLE)
    op_priority = op_meta.get("priority", 10)

    # 1. Agences
    agencies: dict[str, dict] = {}
    for row in iter_gtfs_rows(gtfs_dir, "agency.txt"):
        raw_aid = row.get("agency_id") or "default"
        aid = prefix_id(raw_aid, prefix)
        agencies[aid] = {
            "agency_id": aid,
            "agency_name": row.get("agency_name") or op_meta["name"],
            "agency_url": row.get("agency_url", ""),
            "agency_timezone": row.get("agency_timezone", "UTC"),
            "agency_lang": row.get("agency_lang", ""),
            "agency_phone": row.get("agency_phone", ""),
            "agency_fare_url": row.get("agency_fare_url", ""),
            "agency_email": row.get("agency_email", ""),
            "operator_id": operator_id,
        }

    # 2. Routes (100 % bus/autocar)
    routes: dict[str, dict] = {}
    excluded_non_bus = 0
    default_aid = next(iter(agencies.keys()), prefix_id("default", prefix))
    for row in iter_gtfs_rows(gtfs_dir, "routes.txt"):
        r_type = row.get("route_type", "")
        if not is_bus_route_type(r_type):
            excluded_non_bus += 1
            continue
        rid = prefix_id(row.get("route_id", ""), prefix)
        if not rid:
            continue
        raw_aid = row.get("agency_id", "")
        aid = prefix_id(raw_aid, prefix) if raw_aid else default_aid
        if aid not in agencies:
            aid = default_aid
        routes[rid] = {
            "route_id": rid,
            "agency_id": aid,
            "route_short_name": row.get("route_short_name", ""),
            "route_long_name": row.get("route_long_name", ""),
            "route_type": r_type or "3",
            "operator_id": operator_id,
        }

    if excluded_non_bus:
        logger.info(f"{source_key}: {excluded_non_bus} route(s) non-bus exclue(s) (ex. train/ferry).")

    # 3. Calendriers exacts (bitset par service_id)
    service_bitsets = get_service_bitsets(gtfs_dir, prefix, ref_date, max_date)
    fallback_bits = (1 << min(90, (max_date - ref_date).days + 1)) - 1

    # 4. Trips valides (bus + calendrier actif)
    trips: dict[str, dict] = {}
    total_trips = 0
    for row in iter_gtfs_rows(gtfs_dir, "trips.txt"):
        total_trips += 1
        rid = prefix_id(row.get("route_id", ""), prefix)
        if rid not in routes:
            continue
        sid = prefix_id(row.get("service_id", ""), prefix)
        if service_bitsets is not None and sid not in service_bitsets:
            continue
        tid = prefix_id(row.get("trip_id", ""), prefix)
        if not tid:
            continue
        trips[tid] = {
            "trip_id": tid,
            "route_id": rid,
            "service_id": sid,
            "trip_headsign": row.get("trip_headsign", ""),
            "shape_id": prefix_id(row.get("shape_id", ""), prefix),
            "operator_id": operator_id,
            "date_bits": service_bitsets[sid] if service_bitsets is not None else fallback_bits,
        }

    if service_bitsets is not None:
        logger.info(f"{source_key}: {len(trips)} trajets bus valides sur {total_trips}.")
    else:
        logger.warning(f"{source_key}: aucun calendrier GTFS trouvé, conservation des {len(trips)} trajets bus.")

    if not trips:
        logger.warning(f"{source_key}: 0 trajet actif retenu (flux potentiellement expiré).")
        return None

    # 5. Stop times (uniquement pour les trips retenus)
    stop_times_by_trip: dict[str, list[tuple[int, str, str, str]]] = defaultdict(list)
    used_raw_stops: set[str] = set()
    stop_usage: dict[str, int] = defaultdict(int)
    for row in iter_gtfs_rows(gtfs_dir, "stop_times.txt"):
        tid = prefix_id(row.get("trip_id", ""), prefix)
        if tid not in trips:
            continue
        stid = prefix_id(row.get("stop_id", ""), prefix)
        if not stid:
            continue
        try:
            seq = int(row.get("stop_sequence", "0"))
        except ValueError:
            continue
        stop_times_by_trip[tid].append((seq, stid, row.get("arrival_time", ""), row.get("departure_time", "")))
        used_raw_stops.add(stid)
        stop_usage[stid] += 1

    # 6. Stops
    stops: dict[str, dict] = {}
    for row in iter_gtfs_rows(gtfs_dir, "stops.txt"):
        stid = prefix_id(row.get("stop_id", ""), prefix)
        if stid not in used_raw_stops:
            continue
        try:
            lat = float(row["stop_lat"])
            lon = float(row["stop_lon"])
            if not (math.isfinite(lat) and math.isfinite(lon)):
                continue
        except (ValueError, KeyError):
            continue
        stops[stid] = {
            "stop_id": stid,
            "stop_name": row.get("stop_name", ""),
            "stop_lat": lat,
            "stop_lon": lon,
            "stop_timezone": (row.get("stop_timezone") or "").strip(),
            "operator_priority": op_priority,
        }

    return {
        "gtfs_dir": gtfs_dir,
        "prefix": prefix,
        "operator_id": operator_id,
        "agencies": agencies,
        "routes": routes,
        "trips": trips,
        "stop_times_by_trip": stop_times_by_trip,
        "stops": stops,
        "stop_usage": stop_usage,
    }


def load_and_simplify_shapes(sources_data: list[dict], valid_shape_ids: set[str]) -> list[tuple[str, float, float, int]]:
    """Stream shapes.txt de chaque source pour les shape_id utilisés et simplifie via Douglas-Peucker."""
    if not valid_shape_ids:
        return []

    logger.info(f"Chargement et simplification Douglas-Peucker de {len(valid_shape_ids)} shapes...")
    raw_points_count = 0
    simplified_rows: list[tuple[str, float, float, int]] = []
    seen_shapes: set[str] = set()

    for src in sources_data:
        prefix = src["prefix"]
        gtfs_dir = src["gtfs_dir"]
        shapes_pts: dict[str, list[tuple[int, float, float]]] = defaultdict(list)

        for row in iter_gtfs_rows(gtfs_dir, "shapes.txt"):
            sh_id = prefix_id(row.get("shape_id", ""), prefix)
            if sh_id not in valid_shape_ids or sh_id in seen_shapes:
                continue
            try:
                lat = float(row["shape_pt_lat"])
                lon = float(row["shape_pt_lon"])
                seq = int(row.get("shape_pt_sequence", "0"))
                if not (math.isfinite(lat) and math.isfinite(lon)):
                    continue
            except (ValueError, KeyError):
                continue
            shapes_pts[sh_id].append((seq, lat, lon))
            raw_points_count += 1

        for sh_id, pts_with_seq in shapes_pts.items():
            seen_shapes.add(sh_id)
            pts_with_seq.sort(key=lambda x: x[0])
            coords = [(p[1], p[2]) for p in pts_with_seq]
            simp = simplify_polyline_dp(coords, SHAPE_SIMPLIFY_EPSILON)
            for idx, (lat, lon) in enumerate(simp, start=1):
                simplified_rows.append((sh_id, round(lat, 5), round(lon, 5), idx))

    if raw_points_count:
        ratio = (1.0 - len(simplified_rows) / raw_points_count) * 100.0
        logger.info(
            f"Shapes simplifiés : {raw_points_count:,} -> {len(simplified_rows):,} points (-{ratio:.1f} %)."
        )
    return simplified_rows


def _load_previous_snapshot(snapshot_path: str) -> dict | None:
    if not snapshot_path or not os.path.exists(snapshot_path):
        return None
    try:
        with gzip.open(snapshot_path, "rt", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.warning(f"Impossible de lire le snapshot précédent ({snapshot_path}): {e}")
        return None


def _save_snapshot(snapshot_path: str, built_at_str: str, direct_links_rows: list[tuple], city_stops_map: dict[str, dict]) -> None:
    os.makedirs(os.path.dirname(snapshot_path), exist_ok=True)
    links_dict = {}
    for row in direct_links_rows:
        orig, dest, op_id = row[0], row[1], row[2]
        valid_from, valid_to, is_seasonal = row[10], row[11], row[13]
        dest_name = city_stops_map.get(dest, {}).get("stop_name", dest)
        links_dict[f"{op_id}|{orig}|{dest}"] = [dest_name, valid_from, valid_to, int(is_seasonal)]

    payload = {"built_at": built_at_str, "links": links_dict}
    tmp_path = snapshot_path + ".tmp"
    with gzip.open(tmp_path, "wt", encoding="utf-8", compresslevel=6) as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp_path, snapshot_path)


def write_sqlite(
    db_path: str,
    metadata: dict[str, str],
    agencies: list[dict],
    stops: list[dict],
    routes: list[dict],
    trips: list[dict],
    stop_times: list[tuple[str, str, str, str, int]],
    shapes: list[tuple[str, float, float, int]],
    direct_links: list[tuple],
    line_changes: list[tuple],
) -> None:
    tmp_db = db_path + ".tmp"
    if os.path.exists(tmp_db):
        os.remove(tmp_db)

    logger.info(f"Création de la base SQLite {db_path}...")
    conn = sqlite3.connect(tmp_db)
    try:
        conn.execute("PRAGMA journal_mode = OFF")
        conn.execute("PRAGMA synchronous = OFF")
        conn.executescript(
            """
            CREATE TABLE metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE agency (
                agency_id TEXT PRIMARY KEY,
                agency_name TEXT,
                agency_url TEXT,
                agency_timezone TEXT,
                agency_lang TEXT,
                agency_phone TEXT,
                agency_fare_url TEXT,
                agency_email TEXT,
                operator_id TEXT
            );
            CREATE TABLE stops (
                stop_id TEXT PRIMARY KEY,
                stop_name TEXT NOT NULL,
                stop_lat REAL NOT NULL,
                stop_lon REAL NOT NULL,
                location_type TEXT,
                parent_station TEXT,
                stop_slug TEXT NOT NULL,
                stop_name_search TEXT NOT NULL
            );
            CREATE TABLE routes (
                route_id TEXT PRIMARY KEY,
                agency_id TEXT,
                route_short_name TEXT,
                route_long_name TEXT,
                route_type TEXT,
                operator_id TEXT
            );
            CREATE TABLE trips (
                trip_id TEXT PRIMARY KEY,
                route_id TEXT NOT NULL,
                service_id TEXT,
                trip_headsign TEXT,
                shape_id TEXT,
                stop_count INTEGER NOT NULL,
                operator_id TEXT,
                days_mask INTEGER NOT NULL DEFAULT 127,
                valid_from TEXT,
                valid_to TEXT,
                avg_daily_departures REAL NOT NULL DEFAULT 1.0,
                departures_per_week REAL NOT NULL DEFAULT 7.0,
                first_departure_min INTEGER,
                last_departure_min INTEGER,
                is_seasonal INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE stop_times (
                trip_id TEXT NOT NULL,
                stop_id TEXT NOT NULL,
                arrival_time TEXT,
                departure_time TEXT,
                stop_sequence INTEGER NOT NULL
            );
            CREATE TABLE shapes (
                shape_id TEXT NOT NULL,
                shape_pt_lat REAL NOT NULL,
                shape_pt_lon REAL NOT NULL,
                shape_pt_sequence INTEGER NOT NULL,
                PRIMARY KEY (shape_id, shape_pt_sequence)
            ) WITHOUT ROWID;
            CREATE TABLE direct_links (
                origin_stop_id TEXT NOT NULL,
                dest_stop_id TEXT NOT NULL,
                operator_id TEXT NOT NULL,
                min_duration_min INTEGER,
                distance_km INTEGER,
                departures_per_week REAL NOT NULL,
                avg_daily_departures REAL NOT NULL,
                first_departure_min INTEGER,
                last_departure_min INTEGER,
                days_mask INTEGER NOT NULL DEFAULT 127,
                valid_from TEXT NOT NULL,
                valid_to TEXT NOT NULL,
                active_dates_blob BLOB NOT NULL,
                is_seasonal INTEGER NOT NULL DEFAULT 0,
                has_return INTEGER NOT NULL DEFAULT 0,
                sample_trip_id TEXT NOT NULL,
                PRIMARY KEY (origin_stop_id, dest_stop_id, operator_id)
            ) WITHOUT ROWID;
            CREATE TABLE line_changes (
                origin_stop_id TEXT NOT NULL,
                dest_stop_id TEXT NOT NULL,
                dest_name TEXT NOT NULL,
                operator_id TEXT NOT NULL,
                change_type TEXT NOT NULL,
                valid_from TEXT,
                valid_to TEXT,
                detected_at TEXT NOT NULL
            );
            """
        )

        conn.executemany("INSERT INTO metadata VALUES (?, ?)", list(metadata.items()))
        conn.executemany(
            "INSERT INTO agency VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    a["agency_id"], a["agency_name"], a["agency_url"], a["agency_timezone"],
                    a["agency_lang"], a["agency_phone"], a["agency_fare_url"], a["agency_email"],
                    a["operator_id"],
                )
                for a in agencies
            ],
        )
        conn.executemany(
            "INSERT INTO stops VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    s["stop_id"], s["stop_name"], s["stop_lat"], s["stop_lon"],
                    s["location_type"], s["parent_station"], s["stop_slug"], s["stop_name_search"],
                )
                for s in stops
            ],
        )
        conn.executemany(
            "INSERT INTO routes VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    r["route_id"], r["agency_id"], r["route_short_name"],
                    r["route_long_name"], r["route_type"], r["operator_id"],
                )
                for r in routes
            ],
        )
        conn.executemany(
            "INSERT INTO trips VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    t["trip_id"], t["route_id"], t["service_id"],
                    t["trip_headsign"], t["shape_id"], t["stop_count"], t["operator_id"],
                    t.get("days_mask", 127), t.get("valid_from"), t.get("valid_to"),
                    t.get("avg_daily_departures", 1.0), t.get("departures_per_week", 7.0),
                    t.get("first_departure_min"), t.get("last_departure_min"),
                    t.get("is_seasonal", 0),
                )
                for t in trips
            ],
        )
        conn.executemany("INSERT INTO stop_times VALUES (?, ?, ?, ?, ?)", stop_times)
        if shapes:
            conn.executemany("INSERT INTO shapes VALUES (?, ?, ?, ?)", shapes)
        if direct_links:
            conn.executemany(
                "INSERT INTO direct_links VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                direct_links,
            )
        if line_changes:
            conn.executemany(
                "INSERT INTO line_changes VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                line_changes,
            )

        conn.executescript(
            """
            CREATE INDEX idx_stops_name ON stops (stop_name);
            CREATE INDEX idx_stops_slug ON stops (stop_slug);
            CREATE INDEX idx_stops_search ON stops (stop_name_search);
            CREATE INDEX idx_routes_agency ON routes (agency_id);
            CREATE INDEX idx_trips_route ON trips (route_id);
            CREATE INDEX idx_trips_shape ON trips (shape_id);
            CREATE INDEX idx_st_stop_trip ON stop_times (stop_id, trip_id);
            CREATE INDEX idx_st_trip_seq ON stop_times (trip_id, stop_sequence);
            CREATE INDEX idx_dl_dest_orig ON direct_links (dest_stop_id, origin_stop_id);
            CREATE INDEX idx_lc_origin ON line_changes (origin_stop_id, change_type);
            ANALYZE;
            VACUUM;
            """
        )
        conn.commit()
    except Exception:
        conn.close()
        if os.path.exists(tmp_db):
            os.remove(tmp_db)
        raise
    else:
        conn.close()

    os.replace(tmp_db, db_path)
    db_mb = os.path.getsize(db_path) / (1024 * 1024)
    logger.info(f"Base SQLite créée avec succès : {db_path} ({db_mb:.2f} Mo).")


def write_gtfs_zip(
    zip_path: str,
    agencies: list[dict],
    stops: list[dict],
    routes: list[dict],
    trips: list[dict],
    stop_times: list[tuple[str, str, str, str, int]],
    shapes: list[tuple[str, float, float, int]],
) -> None:
    """Crée une archive GTFS standard (.txt uniquement, sans gtfs.sqlite)."""
    os.makedirs(os.path.dirname(zip_path), exist_ok=True)
    tmp_zip = zip_path + ".tmp"
    if os.path.exists(tmp_zip):
        os.remove(tmp_zip)

    def write_csv_member(zf: zipfile.ZipFile, filename: str, headers: list[str], rows_iter) -> None:
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(headers)
        writer.writerows(rows_iter)
        zf.writestr(filename, buf.getvalue().encode("utf-8"))

    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        write_csv_member(
            zf,
            "agency.txt",
            ["agency_id", "agency_name", "agency_url", "agency_timezone", "agency_lang", "agency_phone", "agency_fare_url", "agency_email"],
            (
                [a["agency_id"], a["agency_name"], a["agency_url"], a["agency_timezone"], a["agency_lang"], a["agency_phone"], a["agency_fare_url"], a["agency_email"]]
                for a in agencies
            ),
        )
        write_csv_member(
            zf,
            "stops.txt",
            ["stop_id", "stop_name", "stop_lat", "stop_lon", "location_type", "parent_station"],
            (
                [s["stop_id"], s["stop_name"], s["stop_lat"], s["stop_lon"], s["location_type"], s["parent_station"]]
                for s in stops
            ),
        )
        write_csv_member(
            zf,
            "routes.txt",
            ["route_id", "agency_id", "route_short_name", "route_long_name", "route_type"],
            (
                [r["route_id"], r["agency_id"], r["route_short_name"], r["route_long_name"], r["route_type"]]
                for r in routes
            ),
        )
        write_csv_member(
            zf,
            "trips.txt",
            ["route_id", "service_id", "trip_id", "trip_headsign", "shape_id"],
            (
                [t["route_id"], t["service_id"], t["trip_id"], t["trip_headsign"], t["shape_id"]]
                for t in trips
            ),
        )
        write_csv_member(
            zf,
            "stop_times.txt",
            ["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence"],
            (
                [st[0], st[2], st[3], st[1], st[4]]
                for st in stop_times
            ),
        )
        if shapes:
            write_csv_member(
                zf,
                "shapes.txt",
                ["shape_id", "shape_pt_lat", "shape_pt_lon", "shape_pt_sequence"],
                shapes,
            )

    os.replace(tmp_zip, zip_path)
    zip_mb = os.path.getsize(zip_path) / (1024 * 1024)
    logger.info(f"Archive GTFS standard créée : {zip_path} ({zip_mb:.2f} Mo).")


def build(sources: dict[str, dict], prev_snapshot_override: str | None = None, save_snapshot: bool = True) -> None:
    logger.info("=== DÉBUT DU PIPELINE GTFS LINIA (100 % BUS, MULTI-OPÉRATEURS, ORIENTÉ) ===")
    os.makedirs(UNIFIED_DIR, exist_ok=True)
    os.makedirs(STATIC_DOWNLOADS_DIR, exist_ok=True)

    today = date.today()
    max_horizon = today + timedelta(days=365)
    horizon_days = (max_horizon - today).days + 1
    horizon_mask = (1 << horizon_days) - 1

    loaded_sources: list[dict] = []
    for key, cfg in sources.items():
        data = load_source(key, cfg, today, max_horizon)
        if data:
            loaded_sources.append(data)

    if not loaded_sources:
        raise RuntimeError("Aucune donnée GTFS valide n'a pu être chargée.")

    all_raw_stops: dict[str, dict] = {}
    all_stop_usage: dict[str, int] = defaultdict(int)
    all_agencies: dict[str, dict] = {}
    all_routes: dict[str, dict] = {}
    all_trips: dict[str, dict] = {}
    all_stop_times_by_trip: dict[str, list[tuple[int, str, str, str]]] = {}

    for src in loaded_sources:
        all_raw_stops.update(src["stops"])
        for sid, cnt in src["stop_usage"].items():
            all_stop_usage[sid] += cnt
        all_agencies.update(src["agencies"])
        all_routes.update(src["routes"])
        all_trips.update(src["trips"])
        all_stop_times_by_trip.update(src["stop_times_by_trip"])

    # Agrégation des arrêts par ville et aéroport (IDs déterministes CITY_<slug>)
    city_stops_map, stop_mapping = aggregate_stops_by_city(all_raw_stops, all_stop_usage)

    # Nettoyage des séquences d'arrêts + pré-calcul des temps en minutes
    cleaned_trip_stops: dict[str, list[tuple[str, str, str, int, int | None, int | None]]] = {}
    global_date_bits = 0

    for tid, st_rows in all_stop_times_by_trip.items():
        st_rows.sort(key=lambda x: x[0])
        deduped: list[tuple[str, str, str, int, int | None, int | None]] = []
        prev_city = None
        for _, raw_sid, arr_t, dep_t in st_rows:
            mapped_sid = stop_mapping.get(raw_sid)
            if not mapped_sid:
                continue
            if mapped_sid != prev_city:
                arr_m = parse_gtfs_minutes(arr_t)
                dep_m = parse_gtfs_minutes(dep_t)
                deduped.append((mapped_sid, arr_t, dep_t, len(deduped) + 1, arr_m, dep_m))
                prev_city = mapped_sid
        if len(deduped) >= 2:
            cleaned_trip_stops[tid] = deduped
            global_date_bits |= all_trips[tid]["date_bits"]

    logger.info(f"Trajets valides (>= 2 arrêts distincts) : {len(cleaned_trip_stops)} / {len(all_trips)}.")

    if not global_date_bits:
        raise RuntimeError("Aucune date de circulation active trouvée dans les flux GTFS.")

    # Bornes réelles de validité du GTFS (ancrées sur les vraies dates actives !)
    min_global_off = _bitset_first_offset(global_date_bits)
    max_global_off = _bitset_last_offset(global_date_bits)
    feed_min_date = today + timedelta(days=min_global_off)
    feed_max_date = today + timedelta(days=max_global_off)
    feed_span_days = (feed_max_date - feed_min_date).days + 1
    feed_mask = (1 << feed_span_days) - 1
    bitset_nbytes = (feed_span_days + 7) // 8

    # Masques de jours de semaine et fenêtre glissante proche (35 jours depuis feed_min_date)
    wd_masks = [0] * 7
    min_wd = feed_min_date.weekday()
    for off in range(feed_span_days):
        wd_masks[(min_wd + off) % 7] |= 1 << off
    near_days_eff = min(NEAR_TERM_DAYS, feed_span_days)
    near_window_mask = (1 << near_days_eff) - 1

    logger.info(
        f"Validité réelle des données GTFS : {feed_min_date.isoformat()} → {feed_max_date.isoformat()} "
        f"({feed_span_days} jours, bitset {bitset_nbytes} octets/lien)."
    )

    # 1. Déduplication ORIENTÉE par opérateur (conserve séparément A→B et B→A !)
    #    En parallèle, on agrège sur les corridors conservés les fréquences, horaires et dates réelles.
    trip_ids_sorted = sorted(
        cleaned_trip_stops.keys(),
        key=lambda tid: (
            all_trips[tid]["operator_id"],
            -len(cleaned_trip_stops[tid]),
            0 if all_trips[tid].get("shape_id") else 1,
            tid,
        ),
    )

    kept_corridor_trip: dict[tuple[str, str], dict] = {}
    corridor_agg: dict[tuple[str, str], dict] = {}
    trip_to_rep_tid: dict[str, str] = {}

    final_trips: list[dict] = []
    final_stop_times: list[tuple[str, str, str, str, int]] = []
    used_city_ids: set[str] = set()
    used_route_ids: set[str] = set()
    used_shape_ids: set[str] = set()

    for tid in trip_ids_sorted:
        trip = all_trips[tid]
        op_id = trip["operator_id"]
        seq_stops = cleaned_trip_stops[tid]
        stop_id_list = [s[0] for s in seq_stops]
        # Signature STRICTEMENT ORIENTÉE : ne fusionne plus aller et retour !
        sig = "|".join(stop_id_list)
        canon_key = (op_id, sig)

        shifted_bits = (trip["date_bits"] >> min_global_off) & feed_mask
        if not shifted_bits:
            continue

        route = all_routes[trip["route_id"]]
        agency_tz = (all_agencies.get(route.get("agency_id", ""), {}) or {}).get("agency_timezone") or "UTC"
        trip_first_off = _bitset_first_offset(trip["date_bits"])
        trip_svc_date = today + timedelta(days=trip_first_off)
        first_stop_tz = city_stops_map[stop_id_list[0]].get("stop_timezone") or agency_tz

        dep0_m = seq_stops[0][5] if seq_stops[0][5] is not None else seq_stops[0][4]
        if dep0_m is not None:
            dep0_tod, dep0_shift = _convert_gtfs_min_to_local(dep0_m, agency_tz, first_stop_tz, trip_svc_date)
        else:
            dep0_tod, dep0_shift = None, 0
        if dep0_shift > 0:
            trip_dep_bits = (shifted_bits << dep0_shift) & feed_mask
        elif dep0_shift < 0:
            trip_dep_bits = shifted_bits >> (-dep0_shift)
        else:
            trip_dep_bits = shifted_bits
        if not trip_dep_bits:
            trip_dep_bits = shifted_bits

        existing = kept_corridor_trip.get(canon_key)
        if existing is not None:
            rep_tid = existing["trip_id"]
            trip_to_rep_tid[tid] = rep_tid
            agg = corridor_agg[canon_key]
            agg["bits"] |= trip_dep_bits
            agg["total_runs"] += trip_dep_bits.bit_count()
            if dep0_tod is not None:
                if agg["first_dep"] is None or dep0_tod < agg["first_dep"]:
                    agg["first_dep"] = dep0_tod
                if agg["last_dep"] is None or dep0_tod > agg["last_dep"]:
                    agg["last_dep"] = dep0_tod
            continue

        kept_corridor_trip[canon_key] = trip
        trip_to_rep_tid[tid] = tid
        corridor_agg[canon_key] = {
            "bits": trip_dep_bits,
            "total_runs": trip_dep_bits.bit_count(),
            "first_dep": dep0_tod,
            "last_dep": dep0_tod,
        }

        headsign = clean_display_name(trip.get("trip_headsign", ""))
        first_city = city_stops_map[stop_id_list[0]]["stop_name"]
        last_city = city_stops_map[stop_id_list[-1]]["stop_name"]
        if len(headsign) < 2:
            if first_city and last_city and first_city != last_city:
                headsign = f"{first_city} - {last_city}"
            else:
                headsign = clean_display_name(route.get("route_long_name", "")) or f"{first_city} - {last_city}"

        trip["trip_headsign"] = headsign
        trip["stop_count"] = len(seq_stops)
        final_trips.append(trip)
        used_route_ids.add(trip["route_id"])
        if trip.get("shape_id"):
            used_shape_ids.add(trip["shape_id"])

        for mapped_sid, arr_t, dep_t, seq_num, _, _ in seq_stops:
            final_stop_times.append((tid, mapped_sid, arr_t, dep_t, seq_num))
            used_city_ids.add(mapped_sid)

    # Finalise les statistiques horaires/calendaires de chaque trajet représentatif
    for canon_key, trip in kept_corridor_trip.items():
        agg = corridor_agg[canon_key]
        bits = agg["bits"]
        near_mask = _bitset_days_mask(bits, wd_masks, near_window_mask)
        full_mask = _bitset_days_mask(bits, wd_masks) or 127
        f_off = _bitset_first_offset(bits)
        l_off = _bitset_last_offset(bits)
        active_days = max(1, bits.bit_count())
        span_weeks = max(1.0, (l_off - f_off + 1) / 7.0)
        is_seas = 1 if (near_mask == 0 or (f_off > 14 and (l_off - f_off + 1) < feed_span_days * 0.6)) else 0

        trip["days_mask"] = near_mask if near_mask else full_mask
        trip["valid_from"] = (feed_min_date + timedelta(days=f_off)).isoformat()
        trip["valid_to"] = (feed_min_date + timedelta(days=l_off)).isoformat()
        trip["avg_daily_departures"] = round(agg["total_runs"] / active_days, 1)
        trip["departures_per_week"] = round(agg["total_runs"] / span_weeks, 1)
        trip["first_departure_min"] = agg["first_dep"]
        trip["last_departure_min"] = agg["last_dep"]
        trip["is_seasonal"] = is_seas

    logger.info(f"Déduplication orientée par opérateur : {len(cleaned_trip_stops)} -> {len(final_trips)} tracés uniques.")

    # 2. Construction de la table pré-calculée direct_links sur TOUS les 43k+ trajets réels (strictement orientée !)
    logger.info("Agrégation des liaisons directes orientées (direct_links : fréquences, horaires, dates exactes)...")
    link_agg: dict[tuple[str, str, str], list] = {}
    # Structure list pour rapidité/mémoire sur ~55k liens :
    # [0: min_dur, 1: bits, 2: total_runs, 3: first_dep, 4: last_dep, 5: sample_trip_id, 6: sample_dur]
    for tid, seq_stops in cleaned_trip_stops.items():
        rep_tid = trip_to_rep_tid.get(tid)
        if not rep_tid:
            continue
        trip = all_trips[tid]
        op_id = trip["operator_id"]
        base_bits = (trip["date_bits"] >> min_global_off) & feed_mask
        if not base_bits:
            continue
        route = all_routes[trip["route_id"]]
        agency_tz = (all_agencies.get(route.get("agency_id", ""), {}) or {}).get("agency_timezone") or "UTC"
        trip_svc_date = today + timedelta(days=_bitset_first_offset(trip["date_bits"]))

        n = len(seq_stops)
        for i in range(n - 1):
            o_sid, _, _, _, o_arr, o_dep = seq_stops[i]
            t_start = o_dep if o_dep is not None else o_arr
            if t_start is not None:
                o_tz = city_stops_map[o_sid].get("stop_timezone") or agency_tz
                dep_tod, dep_shift = _convert_gtfs_min_to_local(t_start, agency_tz, o_tz, trip_svc_date)
                if dep_shift > 0:
                    orig_bits = (base_bits << dep_shift) & feed_mask
                elif dep_shift < 0:
                    orig_bits = base_bits >> (-dep_shift)
                else:
                    orig_bits = base_bits
                if not orig_bits:
                    orig_bits = base_bits
            else:
                dep_tod = None
                orig_bits = base_bits
            runs = orig_bits.bit_count()

            for j in range(i + 1, n):
                d_sid, _, _, _, d_arr, d_dep = seq_stops[j]
                if o_sid == d_sid:
                    continue
                t_end = d_arr if d_arr is not None else d_dep
                dur = (t_end - t_start) if (t_start is not None and t_end is not None and t_end > t_start) else None

                lkey = (o_sid, d_sid, op_id)
                cur = link_agg.get(lkey)
                if cur is None:
                    link_agg[lkey] = [
                        dur,
                        orig_bits,
                        runs,
                        dep_tod,
                        dep_tod,
                        rep_tid,
                        dur if dur is not None else 999999,
                    ]
                else:
                    cur[1] |= orig_bits
                    cur[2] += runs
                    if dur is not None:
                        if cur[0] is None or dur < cur[0]:
                            cur[0] = dur
                        if dur < cur[6]:
                            cur[6] = dur
                            cur[5] = rep_tid
                    if dep_tod is not None:
                        if cur[3] is None or dep_tod < cur[3]:
                            cur[3] = dep_tod
                        if cur[4] is None or dep_tod > cur[4]:
                            cur[4] = dep_tod

    # Ensemble des paires (origin, dest) pour pré-calculer has_return en O(1)
    directed_od_set = {(k[0], k[1]) for k in link_agg.keys()}

    direct_links_rows: list[tuple] = []
    seasonal_count = 0
    for (o_sid, d_sid, op_id), vals in link_agg.items():
        min_dur, bits, total_runs, first_dep, last_dep, sample_tid, _ = vals
        if not bits:
            continue
        o_meta = city_stops_map[o_sid]
        d_meta = city_stops_map[d_sid]
        dist_km = round(haversine_km(o_meta["stop_lat"], o_meta["stop_lon"], d_meta["stop_lat"], d_meta["stop_lon"]))

        f_off = _bitset_first_offset(bits)
        l_off = _bitset_last_offset(bits)
        valid_from = (feed_min_date + timedelta(days=f_off)).isoformat()
        valid_to = (feed_min_date + timedelta(days=l_off)).isoformat()

        near_mask = _bitset_days_mask(bits, wd_masks, near_window_mask)
        full_mask = _bitset_days_mask(bits, wd_masks) or 127
        days_mask = near_mask if near_mask else full_mask

        active_days = max(1, bits.bit_count())
        span_weeks = max(1.0, (l_off - f_off + 1) / 7.0)
        avg_daily = round(total_runs / active_days, 1)
        per_week = round(total_runs / span_weeks, 1)

        # Ligne saisonnière : inactive sur les 35 prochains jours OU démarre > 14j plus tard et couvre < 60 % du flux
        is_seasonal = 1 if (near_mask == 0 or (f_off > 14 and (l_off - f_off + 1) < feed_span_days * 0.6)) else 0
        if is_seasonal:
            seasonal_count += 1

        has_return = 1 if (d_sid, o_sid) in directed_od_set else 0
        blob = bits.to_bytes(bitset_nbytes, "little")

        direct_links_rows.append((
            o_sid,
            d_sid,
            op_id,
            min_dur,
            dist_km,
            per_week,
            avg_daily,
            first_dep,
            last_dep,
            days_mask,
            valid_from,
            valid_to,
            blob,
            is_seasonal,
            has_return,
            sample_tid,
        ))

    logger.info(
        f"Table direct_links prête : {len(direct_links_rows):,} liaisons directes orientées "
        f"({seasonal_count:,} saisonnières)."
    )

    # 3. Comparaison avec le snapshot mensuel précédent pour repérer les lignes nouvelles / supprimées / saisonnières
    built_at_iso = datetime.now().strftime("%Y-%m-%d")
    default_snapshot_path = os.path.join(SNAPSHOTS_DIR, "previous_links.json.gz")
    snapshot_read_path = prev_snapshot_override or default_snapshot_path
    prev_snapshot = _load_previous_snapshot(snapshot_read_path)
    has_prev_snapshot = bool(prev_snapshot and isinstance(prev_snapshot.get("links"), dict))

    line_changes_rows: list[tuple] = []
    current_keys: set[str] = set()

    for row in direct_links_rows:
        o_sid, d_sid, op_id = row[0], row[1], row[2]
        valid_from, valid_to, is_seas = row[10], row[11], row[13]
        key_str = f"{op_id}|{o_sid}|{d_sid}"
        current_keys.add(key_str)
        dest_name = city_stops_map[d_sid]["stop_name"]

        if has_prev_snapshot and key_str not in prev_snapshot["links"]:
            line_changes_rows.append((o_sid, d_sid, dest_name, op_id, "new", valid_from, valid_to, built_at_iso))
        elif is_seas:
            line_changes_rows.append((o_sid, d_sid, dest_name, op_id, "seasonal", valid_from, valid_to, built_at_iso))

    if has_prev_snapshot:
        for key_str, meta in prev_snapshot["links"].items():
            if key_str not in current_keys:
                parts = key_str.split("|", 2)
                if len(parts) == 3:
                    op_id, o_sid, d_sid = parts
                    dest_name = meta[0] if isinstance(meta, list) and meta else d_sid
                    v_from = meta[1] if isinstance(meta, list) and len(meta) > 1 else None
                    v_to = meta[2] if isinstance(meta, list) and len(meta) > 2 else None
                    line_changes_rows.append((o_sid, d_sid, dest_name, op_id, "removed", v_from, v_to, built_at_iso))

    logger.info(
        f"Évolutions détectées (line_changes) : {len(line_changes_rows):,} entrées "
        f"(snapshot précédent={'oui' if has_prev_snapshot else 'non'})."
    )

    final_stops = [city_stops_map[sid] for sid in sorted(used_city_ids)]
    final_routes = [all_routes[rid] for rid in sorted(used_route_ids)]
    used_agency_ids = {r["agency_id"] for r in final_routes}
    final_agencies = [all_agencies[aid] for aid in sorted(used_agency_ids) if aid in all_agencies]

    logger.info(
        f"Bilan final : {len(final_agencies)} agence(s), {len(final_stops)} villes/aéroports, "
        f"{len(final_routes)} routes, {len(final_trips)} tracés orientés, {len(final_stop_times)} stop_times."
    )

    final_shapes = load_and_simplify_shapes(loaded_sources, used_shape_ids)

    metadata = {
        "feed_min_date": feed_min_date.isoformat(),
        "feed_max_date": feed_max_date.isoformat(),
        "bitset_days": str(feed_span_days),
        "bitset_bytes": str(bitset_nbytes),
        "built_at": built_at_iso,
        "has_prev_snapshot": "1" if has_prev_snapshot else "0",
    }

    db_path = os.path.join(UNIFIED_DIR, "gtfs.sqlite")
    write_sqlite(
        db_path,
        metadata,
        final_agencies,
        final_stops,
        final_routes,
        final_trips,
        final_stop_times,
        final_shapes,
        direct_links_rows,
        line_changes_rows,
    )

    zip_path = os.path.join(STATIC_DOWNLOADS_DIR, "gtfs_unifie.zip")
    write_gtfs_zip(zip_path, final_agencies, final_stops, final_routes, final_trips, final_stop_times, final_shapes)

    if save_snapshot:
        # Ne remplace le snapshot précédent que s'il n'existe pas ou date d'un autre mois/jour
        prev_date = prev_snapshot.get("built_at") if prev_snapshot else None
        if not prev_snapshot or prev_date != built_at_iso:
            _save_snapshot(default_snapshot_path, built_at_iso, direct_links_rows, city_stops_map)
            logger.info(f"Snapshot mensuel enregistré : {default_snapshot_path}")

    for key in sources:
        tmp_dir = os.path.join(OUTPUT_DIR, f"temp_{key}")
        if os.path.exists(tmp_dir):
            shutil.rmtree(tmp_dir, ignore_errors=True)

    logger.info("=== PIPELINE GTFS TERMINÉ AVEC SUCCÈS ===")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Compile les flux GTFS bus européens de Linia en SQLite et ZIP.")
    parser.add_argument(
        "--local-zip",
        action="append",
        default=[],
        metavar="SOURCE_KEY=CHEMIN_ZIP",
        help="Remplace une source distante par une archive locale (ex. --local-zip flixbus_eu=gtfs_generic_eu.zip).",
    )
    parser.add_argument(
        "--previous-snapshot",
        default=None,
        metavar="CHEMIN_SNAPSHOT_GZ",
        help="Chemin explicite vers un snapshot précédent pour calculer les nouveautés/suppressions.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    sources = {k: dict(v) for k, v in GTFS_SOURCES.items()}

    if args.local_zip:
        selected: dict[str, dict] = {}
        for item in args.local_zip:
            if "=" not in item:
                logger.error(f"Format --local-zip invalide (attendu cle=chemin) : {item}")
                sys.exit(2)
            key, path = item.split("=", 1)
            cfg = dict(sources.get(key, {"operator": "other", "prefix": f"{key.upper()}_"}))
            cfg["local_path"] = path
            selected[key] = cfg
        sources = selected

    build(sources, prev_snapshot_override=args.previous_snapshot)


if __name__ == "__main__":
    main()
