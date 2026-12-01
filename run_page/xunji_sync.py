"""
Sync workout (fitness) data from Xunji (训记) Open API into workouts.

The running data stays with Keep - this script only imports strength /
non-cardio sessions, so there is no overlap with Keep's Run/Ride/Hike tracks.

Usage:
    python run_page/xunji_sync.py 2026-11-27 2026-11-28
    python run_page/xunji_sync.py --days 1              # yesterday only
    python run_page/xunji_sync.py --days 1 --cardio     # also import cardio

Auth: XUNJI_API_KEY env var (falls back to the local skill key for dev only).
"""

import argparse
import datetime as dt
import json
import os
import sys
import time
from collections import namedtuple

import requests

API_URL = "https://trains.xunjiapp.cn/api_trains_for_llm_v2"
# Keep IDs are small integers; offset Xunji IDs so the two sources never collide.
ID_OFFSET = 10**14

CARDIO_TYPE_MAP = {
    "running": "Run",
    "run": "Run",
    "running_outdoor": "Run",
    "cycling": "Ride",
    "ride": "Ride",
    "biking": "Ride",
    "walking": "Hike",
    "hiking": "Hike",
    "swimming": "Swim",
    "swim": "Swim",
}


def get_api_key():
    key = os.getenv("XUNJI_API_KEY")
    if key:
        return key
    # Dev fallback: local skill reference.md. Never commit this to the repo.
    skill_ref = os.path.expanduser("~/.workbuddy/skills/xunji-train/reference.md")
    if os.path.exists(skill_ref):
        with open(skill_ref, encoding="utf-8") as f:
            for line in f:
                if line.startswith("- 请求头: `Authorization: Bearer "):
                    return line.split("Bearer ", 1)[1].split("`", 1)[0]
    raise RuntimeError("XUNJI_API_KEY is not set")


def load_cached_trains(cache_dir="xunji_raw"):
    """Read all daily cache files (YYYY-MM-DD.json) from xunji_download.py.
    Returns a list of (datestr, trains) sorted by date."""
    import glob

    days = []
    for path in sorted(glob.glob(os.path.join(cache_dir, "2*.json"))):
        datestr = os.path.basename(path).replace(".json", "")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        days.append((datestr, data.get("trains", [])))
    return days


def fetch_trains(datestr, api_key, include_full=False):
    resp = requests.post(
        API_URL,
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "schema_version": "train_open_api_v2",
            "datestr": datestr,
            "include_full_data": include_full,
        },
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    res = data.get("res", {})
    return res.get("trains", []) if isinstance(res, dict) else []


def _fmt_ts(ms):
    if not ms:
        return ""
    return dt.datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M:%S")


def _fmt_duration(seconds):
    """H:MM:SS without microseconds (frontend parseMovingTime expects 2-3 parts)."""
    total = int(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


def _to_float(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def cardio_activities(train, movement, index):
    """One cardio movement -> one Run/Ride/Hike/Swim activity."""
    metrics = {}
    for s in movement.get("sets", []):
        if s.get("metrics"):
            metrics = s["metrics"]
            break
    if not metrics:
        metrics = movement.get("metrics", {})

    name = (movement.get("name") or train.get("title") or "").strip()
    mtype = next(
        (CARDIO_TYPE_MAP[k] for k in CARDIO_TYPE_MAP if k in name.lower()),
        "Workout",
    )
    distance_km = _to_float(metrics.get("distance"))
    seconds = _to_float(metrics.get("workoutTime"))
    if not seconds:
        seconds = max(
            (_to_float(train.get("end")) - _to_float(train.get("start"))) / 1000,
            0,
        )

    h = namedtuple(
        "A",
        "id name type distance moving_time elapsed_time start_date "
        "start_date_local location_country summary_polyline average_heartrate "
        "average_speed elevation_gain source start_latlng map",
    )
    return h(
        id=int(train["localid"]) * 10 + index + ID_OFFSET,
        name=name or mtype,
        type=mtype,
        distance=distance_km * 1000,
        moving_time=dt.timedelta(seconds=seconds),
        elapsed_time=dt.timedelta(seconds=seconds),
        start_date=_fmt_ts(train.get("start")),
        start_date_local=_fmt_ts(train.get("start")),
        location_country="",
        summary_polyline="",
        average_heartrate=_to_float(metrics.get("avgHeartRate"), 0) or None,
        average_speed=(distance_km * 1000 / seconds) if seconds else 0.0,
        elevation_gain=None,
        source="xunji",
        start_latlng=None,
        map=None,
    )


def fitness_activity(train):
    """One strength session -> one Workout activity (no distance, no GPS)."""
    seconds = max(
        (_to_float(train.get("end")) - _to_float(train.get("start"))) / 1000,
        0,
    )
    movement_names = [
        m.get("name", "") for m in train.get("movements", []) if m.get("name")
    ]
    title = train.get("title") or ""
    name = title or "/".join(movement_names[:3]) or "Workout"

    h = namedtuple(
        "A",
        "id name type distance moving_time elapsed_time start_date "
        "start_date_local location_country summary_polyline average_heartrate "
        "average_speed elevation_gain source start_latlng map",
    )
    return h(
        id=int(train["localid"]) + ID_OFFSET,
        name=name,
        type="Workout",
        distance=0.0,
        moving_time=dt.timedelta(seconds=seconds),
        elapsed_time=dt.timedelta(seconds=seconds),
        start_date=_fmt_ts(train.get("start")),
        start_date_local=_fmt_ts(train.get("start")),
        location_country="",
        summary_polyline="",
        average_heartrate=None,
        average_speed=0.0,
        elevation_gain=None,
        source="xunji",
        start_latlng=None,
        map=None,
    )


def convert(trains, include_cardio=False):
    result = []
    for train in trains:
        movements = train.get("movements", [])
        cardio = [m for m in movements if m.get("exetype") == "cardio"]
        if include_cardio:
            for i, m in enumerate(cardio):
                result.append(cardio_activities(train, m, i + 1))
        # Non-cardio movements in the same session become one Workout.
        if len(cardio) < len(movements):
            result.append(fitness_activity(train))
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("dates", nargs="*", help="YYYY-MM-DD (one or more)")
    parser.add_argument("--days", type=int, default=0, help="last N days")
    parser.add_argument("--cardio", action="store_true", help="also import cardio")
    parser.add_argument(
        "--from-cache",
        default=None,
        metavar="DIR",
        help="read all days from xunji_raw cache dir instead of calling the API",
    )
    parser.add_argument("--out", default="src/static/activities_xunji.json")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    all_activities = []

    if args.from_cache:
        days = load_cached_trains(args.from_cache)
        for date, trains in days:
            if not trains:
                continue
            acts = convert(trains, include_cardio=args.cardio)
            if acts:
                all_activities.extend(acts)
        print(
            f"from cache: {len(days)} days, {sum(len(t) for _, t in days)} sessions"
            f" -> {len(all_activities)} activities (cardio skipped)"
        )
    else:
        dates = list(args.dates)
        if args.days:
            today = dt.date.today()
            dates += [
                (today - dt.timedelta(days=i)).isoformat()
                for i in range(1, args.days + 1)
            ]
        if not dates:
            parser.error("provide dates, --days, or --from-cache")

        api_key = get_api_key()
        for date in sorted(set(dates)):
            trains = fetch_trains(date, api_key)
            acts = convert(trains, include_cardio=args.cardio)
            print(f"{date}: {len(trains)} sessions -> {len(acts)} activities")
            all_activities.extend(acts)
            time.sleep(15)  # Xunji read rate limit (same-day)

    payload = []
    for a in all_activities:
        payload.append(
            {
                "run_id": a.id,
                "name": a.name,
                "distance": a.distance,
                "moving_time": _fmt_duration(a.moving_time.total_seconds()),
                "type": a.type,
                "start_date": a.start_date,
                "start_date_local": a.start_date_local,
                "location_country": a.location_country,
                "summary_polyline": a.summary_polyline,
                "average_heartrate": a.average_heartrate,
                "average_speed": a.average_speed,
                "elevation_gain": a.elevation_gain,
                "source": a.source,
            }
        )

    if args.dry_run:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=0)
    print(f"wrote {len(payload)} activities to {args.out}")


if __name__ == "__main__":
    main()
