#!/usr/bin/env python3
"""
Agrège les rapports quotidiens (reports/report_YYYY-MM-DD.json) archivés dans
Strakaza/liniabus-logs sur les 7 derniers jours, déduplique les chevauchements,
écarte les crawlers headless résiduels et génère un bilan hebdomadaire
(weekly/<YYYY-Www>.md et weekly/<YYYY-Www>.json) avec comparaison S-1.

Python 3.11+ stdlib uniquement.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPORT_FILE_RE = re.compile(r"^report_(\d{4}-\d{2}-\d{2})\.json$")
WEEKLY_FILE_RE = re.compile(r"^(\d{4})-W(\d{2})\.json$")


def _delta_str(cur: int | float, prev: int | float | None, is_pct_points: bool = False) -> str:
    if prev is None:
        return ""
    diff = cur - prev
    if is_pct_points:
        sign = "+" if diff > 0 else ""
        return f" ({sign}{diff:.1f} pts vs S-1)"
    sign = "+" if diff > 0 else ""
    if prev > 0:
        pct = (diff / prev) * 100
        return f" ({sign}{int(diff)}, {sign}{pct:.0f} % vs S-1)"
    return f" ({sign}{int(diff)} vs S-1)"


def _select_reports(reports_dir: Path, end_day: date, days: int) -> list[tuple[date, Path]]:
    start_day = end_day - timedelta(days=days - 1)
    found: list[tuple[date, Path]] = []
    if not reports_dir.exists():
        return found
    for p in sorted(reports_dir.iterdir()):
        m = REPORT_FILE_RE.match(p.name)
        if not m:
            continue
        d = date.fromisoformat(m.group(1))
        if start_day <= d <= end_day:
            found.append((d, p))
    return found


def _load_previous_weekly(weekly_dir: Path, current_week_id: str) -> dict | None:
    if not weekly_dir.exists():
        return None
    candidates: list[tuple[str, Path]] = []
    for p in sorted(weekly_dir.iterdir()):
        m = WEEKLY_FILE_RE.match(p.name)
        if not m:
            continue
        wid = f"{m.group(1)}-W{m.group(2)}"
        if wid < current_week_id:
            candidates.append((wid, p))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0])
    try:
        return json.loads(candidates[-1][1].read_text(encoding="utf-8"))
    except Exception:
        return None


def _is_empty_direct_noise(s: dict) -> bool:
    return (
        s.get("source") == "Direct"
        and not s.get("searches")
        and not s.get("cities")
        and not s.get("trips_clicked")
        and not s.get("outbound_clicks")
        and not s.get("meeting_point_used")
    )


def _is_single_direct_bus(s: dict) -> bool:
    return (
        s.get("source") == "Direct"
        and not s.get("searches")
        and not s.get("outbound_clicks")
        and not s.get("meeting_point_used")
        and "/bus/" in (s.get("entry_path") or "")
        and len(s.get("cities") or []) <= 1
        and int(s.get("trips_clicked") or 0) <= 1
    )


def aggregate_week(report_files: list[tuple[date, Path]]) -> dict:
    active_by_key: dict[tuple[str, str, str], dict] = {}
    bounce_by_key: dict[tuple[str, str, str], dict] = {}
    outbound_by_key: dict[tuple[str, str, str, str], dict] = {}
    errors_by_key: dict[tuple[str, str, str], dict] = {}

    win_starts: list[str] = []
    win_ends: list[str] = []
    total_http_raw = 0
    raw_bot_total = 0
    disguised_bot_total = 0
    gtfs_hits_total = 0
    daily_source_files: list[str] = []

    for day, path in report_files:
        daily_source_files.append(day.isoformat())
        data = json.loads(path.read_text(encoding="utf-8"))
        w = data.get("window") or {}
        if w.get("start_utc"):
            win_starts.append(w["start_utc"])
        if w.get("end_utc"):
            win_ends.append(w["end_utc"])
        total_http_raw += int(w.get("total_http_requests") or 0)

        ts = data.get("traffic_split") or {}
        raw_bot_total += int(ts.get("raw_bot_requests") or 0)
        disguised_bot_total += int(ts.get("estimated_disguised_bot_requests") or 0)

        hs = data.get("humans_summary") or {}
        gtfs_hits_total += int(hs.get("gtfs_download_hits_all") or 0)

        for s in data.get("active_sessions") or []:
            key = (str(s.get("start") or ""), str(s.get("device") or ""), str(s.get("entry_path") or ""))
            prev = active_by_key.get(key)
            if prev is None or int(s.get("requests") or 0) > int(prev.get("requests") or 0):
                active_by_key[key] = s

        for b in data.get("bounce_sessions") or []:
            key = (str(b.get("start") or ""), str(b.get("device") or ""), str(b.get("entry_path") or ""))
            if key not in bounce_by_key:
                bounce_by_key[key] = b

        for o in data.get("outbound_events") or []:
            if o.get("bot"):
                continue
            key = (
                str(o.get("ts") or ""),
                str(o.get("operator") or ""),
                str(o.get("from") or ""),
                str(o.get("to") or ""),
            )
            outbound_by_key[key] = o

        for err in data.get("errors_sample") or []:
            key = (str(err.get("ts") or ""), str(err.get("level") or ""), str(err.get("msg") or ""))
            errors_by_key[key] = err

    # Filtrer les crawlers headless multilingues résiduels (ex. rapports historiques avant durcissement)
    all_active_candidates = list(active_by_key.values())
    bus_langs_by_device: dict[str, set[str]] = defaultdict(set)
    bus_count_by_device: Counter[str] = Counter()
    for s in all_active_candidates:
        if _is_single_direct_bus(s):
            dev = str(s.get("device") or "")
            bus_count_by_device[dev] += 1
            if s.get("entry_lang"):
                bus_langs_by_device[dev].add(str(s["entry_lang"]))

    crawler_devices = {
        dev for dev, cnt in bus_count_by_device.items() if cnt >= 3 and len(bus_langs_by_device[dev]) >= 3
    }

    real_active: list[dict] = []
    filtered_crawler_sessions = 0
    for s in all_active_candidates:
        if _is_empty_direct_noise(s):
            filtered_crawler_sessions += 1
            continue
        if _is_single_direct_bus(s) and str(s.get("device") or "") in crawler_devices:
            filtered_crawler_sessions += 1
            continue
        real_active.append(s)

    real_active.sort(key=lambda x: str(x.get("start") or ""))
    bounces = sorted(bounce_by_key.values(), key=lambda x: str(x.get("start") or ""))
    outbounds = sorted(outbound_by_key.values(), key=lambda x: str(x.get("ts") or ""))
    errors = sorted(errors_by_key.values(), key=lambda x: str(x.get("ts") or ""))

    # Agrégats globaux & par jour
    daily_stats: dict[str, dict] = defaultdict(lambda: {
        "active": 0,
        "bounces": 0,
        "google_active": 0,
        "google_bounces": 0,
        "outbounds": 0,
        "meeting_point": 0,
        "cities": set(),
    })

    cities_counter: Counter[str] = Counter()
    searches_counter: Counter[str] = Counter()
    langs_counter: Counter[str] = Counter()
    devices_counter: Counter[str] = Counter()
    entries_counter: Counter[str] = Counter()
    operators_counter: Counter[str] = Counter()

    google_active = 0
    google_bounces = 0
    meeting_sessions = 0
    total_trips_clicked = 0
    total_duration_s = 0

    for s in real_active:
        day_key = str(s.get("start") or "")[:10] or "inconnu"
        st = daily_stats[day_key]
        st["active"] += 1
        src = str(s.get("source") or "")
        if "google." in src.lower():
            google_active += 1
            st["google_active"] += 1
        if s.get("meeting_point_used"):
            meeting_sessions += 1
            st["meeting_point"] += 1
        total_trips_clicked += int(s.get("trips_clicked") or 0)
        total_duration_s += int(s.get("duration_s") or 0)
        for c in s.get("cities") or []:
            cities_counter[c] += 1
            st["cities"].add(c)
        for q in s.get("searches") or []:
            searches_counter[q.lower()] += 1
        if s.get("entry_lang"):
            langs_counter[str(s["entry_lang"])] += 1
        if s.get("device"):
            devices_counter[str(s["device"])] += 1
        if s.get("entry_path"):
            entries_counter[str(s["entry_path"])] += 1

    for b in bounces:
        day_key = str(b.get("start") or "")[:10] or "inconnu"
        st = daily_stats[day_key]
        st["bounces"] += 1
        src = str(b.get("source") or "")
        if "google." in src.lower():
            google_bounces += 1
            st["google_bounces"] += 1
        if b.get("entry_lang"):
            langs_counter[str(b["entry_lang"])] += 1
        if b.get("device"):
            devices_counter[str(b["device"])] += 1
        if b.get("entry_path"):
            entries_counter[str(b["entry_path"])] += 1

    for o in outbounds:
        day_key = str(o.get("ts") or "")[:10] or "inconnu"
        daily_stats[day_key]["outbounds"] += 1
        operators_counter[str(o.get("operator") or "inconnu")] += 1

    google_total = google_active + google_bounces
    google_engagement_pct = round((google_active / google_total) * 100, 1) if google_total else 0.0
    total_visits = len(real_active) + len(bounces)
    avg_active_duration_s = round(total_duration_s / len(real_active)) if real_active else 0

    daily_rows = []
    for dk in sorted(daily_stats.keys()):
        st = daily_stats[dk]
        g_tot = st["google_active"] + st["google_bounces"]
        g_pct = round((st["google_active"] / g_tot) * 100, 1) if g_tot else 0.0
        daily_rows.append({
            "date": dk,
            "active_sessions": st["active"],
            "bounces": st["bounces"],
            "total_visits": st["active"] + st["bounces"],
            "google_engaged": st["google_active"],
            "google_total": g_tot,
            "google_engagement_pct": g_pct,
            "outbound_clicks": st["outbounds"],
            "meeting_point_sessions": st["meeting_point"],
            "distinct_cities": len(st["cities"]),
        })

    return {
        "source_report_dates": daily_source_files,
        "window": {
            "start_utc": min(win_starts) if win_starts else None,
            "end_utc": max(win_ends) if win_ends else None,
            "days_covered": len(daily_source_files),
            "sum_daily_http_requests": total_http_raw,
            "errors_and_warnings": len(errors),
            "filtered_residual_crawler_sessions": filtered_crawler_sessions,
        },
        "kpis": {
            "total_human_visits": total_visits,
            "active_sessions": len(real_active),
            "external_bounces": len(bounces),
            "google_sessions": google_total,
            "google_engaged": google_active,
            "google_engagement_pct": google_engagement_pct,
            "outbound_clicks": len(outbounds),
            "outbound_by_operator": operators_counter.most_common(),
            "meeting_point_sessions": meeting_sessions,
            "trips_clicked": total_trips_clicked,
            "avg_active_duration_s": avg_active_duration_s,
            "gtfs_download_hits_all": gtfs_hits_total,
        },
        "daily_breakdown": daily_rows,
        "top_cities": cities_counter.most_common(15),
        "top_searches": searches_counter.most_common(15),
        "languages": langs_counter.most_common(15),
        "devices": devices_counter.most_common(15),
        "entry_pages": entries_counter.most_common(15),
        "outbound_events": outbounds,
        "active_sessions": real_active,
        "bounce_sessions": bounces,
        "errors_sample": errors[:20],
    }


def render_weekly_markdown(summary: dict, week_id: str, prev_weekly: dict | None) -> str:
    w = summary["window"]
    k = summary["kpis"]
    pk = (prev_weekly or {}).get("kpis") if prev_weekly else None

    dur_avg = k["avg_active_duration_s"]
    dur_avg_fmt = f"{dur_avg // 60}m {dur_avg % 60:02d}s" if dur_avg >= 60 else f"{dur_avg}s"

    lines = [
        f"# Bilan hebdomadaire Liniabus — {week_id}",
        "",
        f"- **Période (UTC)** : `{w['start_utc'] or 'N/A'}` → `{w['end_utc'] or 'N/A'}` ({w['days_covered']} rapport(s) quotidien(s) agrégé(s))",
        f"- **Visites humaines réelles** : **{k['total_human_visits']}**{_delta_str(k['total_human_visits'], pk.get('total_human_visits') if pk else None)} (**{k['active_sessions']} actives**{_delta_str(k['active_sessions'], pk.get('active_sessions') if pk else None)}, **{k['external_bounces']} rebonds Google/externe**)",
        f"- **Engagement Google** : **{k['google_engaged']}/{k['google_sessions']}** (**{k['google_engagement_pct']} %**{_delta_str(k['google_engagement_pct'], pk.get('google_engagement_pct') if pk else None, is_pct_points=True)})",
        f"- **Conversions opérateurs (`/go/`)** : **{k['outbound_clicks']}**{_delta_str(k['outbound_clicks'], pk.get('outbound_clicks') if pk else None)} | **Point de rencontre** : **{k['meeting_point_sessions']}** | **Trajets consultés** : **{k['trips_clicked']}**",
        f"- **Durée moyenne (sessions actives)** : **{dur_avg_fmt}** | **Erreurs / Warnings** : **{w['errors_and_warnings']}**",
    ]
    if w["filtered_residual_crawler_sessions"]:
        lines.append(
            f"- **Nettoyage crawlers résiduels** : {w['filtered_residual_crawler_sessions']} session(s) automatisée(s) supplémentaire(s) écartée(s)"
        )

    lines.extend(["", "## Évolution jour par jour", ""])
    if summary["daily_breakdown"]:
        lines.extend([
            "| Date (UTC) | Visites | Actives | Rebonds | Engagement Google | Clics `/go/` | Point de rencontre | Villes |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ])
        for row in summary["daily_breakdown"]:
            g_str = f"{row['google_engaged']}/{row['google_total']} ({row['google_engagement_pct']} %)" if row["google_total"] else "—"
            lines.append(
                f"| `{row['date']}` | **{row['total_visits']}** | {row['active_sessions']} | {row['bounces']} | {g_str} | {row['outbound_clicks']} | {row['meeting_point_sessions']} | {row['distinct_cities']} |"
            )
    else:
        lines.append("_Aucune visite humaine détectée sur cette période._")

    lines.extend(["", "## Conversions opérateurs (`[OUTBOUND]`)", ""])
    if summary["outbound_events"]:
        for o in summary["outbound_events"]:
            lines.append(
                f"- `{o['ts']}` — **{o['operator']}** (`{o['mode']}`, ctx=`{o['ctx']}`, `{o['lang']}`) : `{o['from']}` → `{o['to']}`"
            )
    else:
        lines.append("_Aucune conversion opérateur enregistrée sur cette période._")

    lines.extend(["", "## Top indicateurs utilisateurs", ""])
    if summary["top_cities"]:
        lines.append("- **Villes explorées** : " + ", ".join(f"**{c}** ({n})" for c, n in summary["top_cities"][:12]))
    if summary["top_searches"]:
        lines.append("- **Recherches fréquentes** : " + ", ".join(f"`{q}` ({n})" for q, n in summary["top_searches"][:12]))
    if summary["languages"]:
        lines.append("- **Langues** : " + ", ".join(f"`{lg}` ({n})" for lg, n in summary["languages"][:10]))
    if summary["devices"]:
        lines.append("- **Appareils** : " + ", ".join(f"{dev} ({n})" for dev, n in summary["devices"][:10]))
    if summary["entry_pages"]:
        lines.append("- **Pages d’entrée** : " + ", ".join(f"`{p}` ({n})" for p, n in summary["entry_pages"][:10]))

    lines.extend(["", "## Sessions humaines actives", ""])
    sessions = summary["active_sessions"]
    if sessions:
        shown = sessions[:50]
        lines.extend([
            "| Date / Heure UTC | Appareil | Source | Entrée | Recherches | Villes | Trajets | Durée | Sortant |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :---: | :---: | :--- |",
        ])
        for s in shown:
            src = "Google" if "google." in str(s.get("source") or "").lower() else str(s.get("source") or "Direct")
            q_str = ", ".join(s.get("searches") or []) or "—"
            c_str = ", ".join(s.get("cities") or []) or "—"
            if s.get("meeting_point_used"):
                c_str = f"{c_str} (+ meeting)" if c_str != "—" else "meeting point"
            go_str = ", ".join(s.get("outbound_clicks") or []) or "—"
            dur_s = int(s.get("duration_s") or 0)
            dur_fmt = f"{dur_s // 60}m {dur_s % 60:02d}s" if dur_s >= 60 else f"{dur_s}s"
            start_short = str(s.get("start") or "")[5:16]
            lines.append(
                f"| `{start_short}` | {s.get('device', '')} | {src} | `{s.get('entry_path', '')}` | {q_str} | {c_str} | {s.get('trips_clicked', 0)} | {dur_fmt} | {go_str} |"
            )
        if len(sessions) > 50:
            lines.append(f"\n_… {len(sessions) - 50} autres sessions actives omises (voir `weekly/{week_id}.json`)._")
    else:
        lines.append("_Aucune session active sur cette période._")

    if summary["errors_sample"]:
        lines.extend(["", "## Erreurs / Warnings", ""])
        for err in summary["errors_sample"]:
            lines.append(f"- `{err['ts']}` **[{err['level']}]** `{err['msg']}`")

    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Génère le bilan hebdomadaire Liniabus depuis les rapports quotidiens.")
    parser.add_argument("--logs-repo", type=Path, required=True, help="Chemin du dépôt Strakaza/liniabus-logs.")
    parser.add_argument("--days", type=int, default=7, help="Nombre de jours à agréger (défaut: 7).")
    parser.add_argument("--end-date", help="Date de fin YYYY-MM-DD (défaut: aujourd'hui UTC).")
    parser.add_argument("--week-id", help="Identifiant de semaine YYYY-Www (optionnel, calculé automatiquement).")
    parser.add_argument("--summary-file", type=Path, help="Fichier où écrire le résumé Markdown (ex: $GITHUB_STEP_SUMMARY).")
    args = parser.parse_args()

    now_utc = datetime.now(timezone.utc).date()
    end_day = date.fromisoformat(args.end_date) if args.end_date else now_utc

    reports_dir = args.logs_repo / "reports"
    weekly_dir = args.logs_repo / "weekly"
    weekly_dir.mkdir(parents=True, exist_ok=True)

    # Si le lundi matin on agrège la semaine écoulée (jusqu'à aujourd'hui qui couvre dim->lun 03h UTC),
    # nommer la semaine selon (end_day - 1 jour) quand end_day est un lundi afin que le lundi matin génère la semaine qui vient de se clore.
    if args.week_id:
        week_id = args.week_id
    else:
        ref_day = end_day - timedelta(days=1) if end_day.weekday() == 0 else end_day
        iso = ref_day.isocalendar()
        week_id = f"{iso.year}-W{iso.week:02d}"

    selected = _select_reports(reports_dir, end_day, args.days)
    if not selected:
        print(f"Aucun rapport quotidien trouvé dans {reports_dir} sur les {args.days} derniers jours (fin={end_day}).")

    summary = aggregate_week(selected)
    summary["week_id"] = week_id
    summary["generated_at_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    prev_weekly = _load_previous_weekly(weekly_dir, week_id)
    md = render_weekly_markdown(summary, week_id, prev_weekly)

    md_path = weekly_dir / f"{week_id}.md"
    json_path = weekly_dir / f"{week_id}.json"
    md_path.write_text(md, encoding="utf-8")
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.summary_file:
        with args.summary_file.open("a", encoding="utf-8") as sf:
            sf.write(md)

    print(f"Bilan hebdomadaire généré ({len(selected)} rapport(s) agrégé(s)) :")
    print(f"  - {md_path}")
    print(f"  - {json_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
