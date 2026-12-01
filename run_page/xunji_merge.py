"""
Merge Xunji fitness activities into the workouts data.db, then regenerate
activities.json with loadForMapping() so distance=0 workouts are preserved.

This is the bridge between xunji_sync.py and the project's existing pipeline.

Usage:
    .venv/bin/python run_page/xunji_merge.py --xunji src/static/activities_xunji.json \
        --db run_page/data.db --out src/static/activities.json
"""

import argparse
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from generator import Generator  # noqa: E402
from generator.db import init_db, update_or_create_activity  # noqa: E402
from config import JSON_FILE, SQL_FILE  # noqa: E402
from collections import namedtuple  # noqa: E402


def load_xunji(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def to_namedtuple(item):
    keys = [
        "id",
        "name",
        "type",
        "distance",
        "moving_time",
        "elapsed_time",
        "start_date",
        "start_date_local",
        "location_country",
        "summary_polyline",
        "average_heartrate",
        "average_speed",
        "elevation_gain",
        "source",
        "start_latlng",
        "map",
    ]
    d = dict(item)
    d["id"] = d["run_id"]
    # parseMovingTime in frontend expects "H:MM:SS"
    for key in ("moving_time", "elapsed_time"):
        v = d.get(key) or "0:00:00"
        parts = [int(x) for x in str(v).split(":")]
        if len(parts) == 3:
            h, m, s = parts
        elif len(parts) == 2:
            h, m, s = 0, parts[0], parts[1]
        else:
            h = m = s = 0
        d[key] = dt.timedelta(hours=h, minutes=m, seconds=s)
    d["start_latlng"] = None
    d["map"] = namedtuple("map", "summary_polyline")("")
    return namedtuple("ActivityData", keys)(*(d.get(k) for k in keys))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--xunji", default="src/static/activities_xunji.json")
    parser.add_argument("--db", default=SQL_FILE)
    parser.add_argument("--out", default=JSON_FILE)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    # If the sync step produced no file (e.g. Xunji API outage), still rebuild
    # activities.json from the db so existing Workout rows are not lost:
    # keep_sync.py regenerates JSON with load() which drops distance=0 records.
    if os.path.exists(args.xunji):
        items = load_xunji(args.xunji)
    else:
        items = []
        print(f"{args.xunji} not found; rebuilding JSON from existing db only")
    print(f"Xunji activities: {len(items)}")

    if args.dry_run:
        gen = Generator(args.db)
        existing = gen.loadForMapping()
        types = {}
        for a in existing:
            types[a["type"]] = types.get(a["type"], 0) + 1
        print("would insert:")
        for a in items:
            print(f"  {a['type']:8s} {a['name'][:24]:24s} {a['moving_time']}")
        print(f"current db activities: {len(existing)}")
        print(f"current types: {types}")
        return

    session = init_db(args.db)
    added = 0
    for item in items:
        if update_or_create_activity(session, to_namedtuple(item)):
            added += 1
    session.commit()
    print(f"inserted {added} new, {len(items) - added} updated")

    gen = Generator(args.db)
    result = gen.loadForMapping()
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=0)

    types = {}
    for a in result:
        types[a["type"]] = types.get(a["type"], 0) + 1
    print(f"wrote {len(result)} activities to {args.out}")
    print("final types:", types)


if __name__ == "__main__":
    main()
