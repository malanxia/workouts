"""
xunji_download.py - 安全全量下载训记训练数据（带断点续传）。

设计原则（依据 xunji-train skill 的限频文档）:
1. 限频是「同一训练日 15 秒一次」，跨日期不限频。
   因此每个日期只请求一次即可连续下载，默认间隔 INTERVAL 秒保持温和。
2. 同一天绝不重复请求（断点续传：已缓存的日期直接跳过）。
   若失败需要重试同一日期，等待 >= RETRY_WAIT 秒避免触发同日限频。
3. 原始响应按 datestr 缓存为单个 JSON 文件，符合 skill 的缓存原则。

用法:
  python xunji_download.py --probe                     # 二分探测最早有数据日期
  python xunji_download.py --start 2024-01-01          # 从指定日期下载到昨天
  python xunji_download.py --start auto                # probe 后自动全量下载
  python xunji_download.py --merge                     # 合并所有缓存为汇总文件
"""

import argparse
import datetime as dt
import json
import os
import sys
import time

import requests

URL = "https://trains.xunjiapp.cn/api_trains_for_llm_v2"
OUT_DIR = "xunji_raw"
MERGED_FILE = os.path.join(OUT_DIR, "all_trains.json")

# 温和节奏：跨日期不限频，但保持 1s 间隔避免触发未文档化的全局风控
INTERVAL = 1.0
# 同日重复请求会触发 15s 限频，重试等待必须超过它
RETRY_WAIT = 16.0
MAX_RETRY = 5

PROBE_LO = "2018-01-01"  # 二分下界（假定早于首次使用）


def get_api_key():
    key = os.environ.get("XUNJI_API_KEY")
    if key:
        return key
    try:
        ref = os.path.expanduser("~/.workbuddy/skills/xunji-train/reference.md")
        with open(ref, encoding="utf-8") as f:
            for line in f:
                if "xjllm_" in line:
                    # 提取 key 本体（去掉 markdown 反引号等包裹字符）
                    start = line.index("xjllm_")
                    token = ""
                    for ch in line[start:]:
                        if ch.isalnum() or ch == "_":
                            token += ch
                        else:
                            break
                    if token:
                        return token
    except OSError:
        pass
    raise RuntimeError("XUNJI_API_KEY not found")


KEY = get_api_key()
HEADERS = {"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"}


def fetch(datestr, retries=MAX_RETRY):
    """请求单日数据。返回 (status, trains_list 或 None, error_str)。
    trains_list=None 且 error 非空表示失败。"""
    for attempt in range(retries):
        try:
            r = requests.post(
                URL,
                headers=HEADERS,
                json={
                    "schema_version": "train_open_api_v2",
                    "datestr": datestr,
                    "include_full_data": False,
                },
                timeout=30,
            )
        except requests.RequestException as e:
            err = f"network:{e}"
            print(f"  [retry {attempt+1}/{retries}] {datestr} {err}", flush=True)
            time.sleep(RETRY_WAIT)
            continue

        if r.status_code != 200:
            print(
                f"  [retry {attempt+1}/{retries}] {datestr} HTTP {r.status_code}",
                flush=True,
            )
            time.sleep(RETRY_WAIT)
            continue

        try:
            body = r.json()
        except ValueError:
            print(f"  [retry {attempt+1}/{retries}] {datestr} bad JSON", flush=True)
            time.sleep(RETRY_WAIT)
            continue

        res = body.get("res") if isinstance(body, dict) else None
        if isinstance(res, dict):
            return "ok", res.get("trains", []), ""
        # res 是字符串：错误/限频响应（如 too frequent）
        err = str(res)[:200] if res else str(body)[:200]
        # 解析 retry_after（若有）
        wait = RETRY_WAIT
        if isinstance(body, dict) and body.get("retry_after_ms"):
            wait = max(RETRY_WAIT, body["retry_after_ms"] / 1000 + 1)
        print(
            f"  [retry {attempt+1}/{retries}] {datestr} err={err} wait={wait:.0f}s",
            flush=True,
        )
        time.sleep(wait)
    return "fail", None, err


def cache_path(datestr):
    return os.path.join(OUT_DIR, f"{datestr}.json")


def save_day(datestr, trains):
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(cache_path(datestr), "w", encoding="utf-8") as f:
        json.dump({"datestr": datestr, "trains": trains}, f, ensure_ascii=False)


def load_cached(datestr):
    try:
        with open(cache_path(datestr), encoding="utf-8") as f:
            return json.load(f).get("trains", [])
    except OSError:
        return None


def has_data(datestr):
    """单次探测（不缓存），用于二分查找。"""
    status, trains, _ = fetch(datestr, retries=3)
    return status == "ok" and len(trains or []) > 0


def probe():
    """二分查找最早有数据的日期。假定从首次使用至今大体连续。"""
    lo = dt.date.fromisoformat(PROBE_LO)
    hi = dt.date.today()
    if has_data(lo.isoformat()):
        print(f"probe: data exists at lower bound {lo}", flush=True)
        return lo
    print(f"probe: no data at {lo}, binary searching...", flush=True)
    while (hi - lo).days > 1:
        mid = lo + dt.timedelta(days=(hi - lo).days // 2)
        d = mid.isoformat()
        n = None
        status, trains, _ = fetch(d, retries=3)
        n = len(trains or [])
        print(f"probe: {d} -> trains={n}", flush=True)
        time.sleep(INTERVAL)
        if status == "ok" and n > 0:
            hi = mid
        else:
            lo = mid
    print(f"probe: earliest date with data = {hi}", flush=True)
    return hi


def daterange(start, end):
    cur = start
    while cur < end:
        yield cur
        cur += dt.timedelta(days=1)


def download(start, end):
    """下载 [start, end) 的所有日期。end 默认为今天（下载到昨天）。"""
    days = list(daterange(start, end))
    total = len(days)
    print(
        f"download range: {start} ~ {end - dt.timedelta(days=1)} ({total} days)",
        flush=True,
    )

    done = skipped = failed = with_data = 0
    t_start = time.time()
    for i, day in enumerate(days, 1):
        d = day.isoformat()
        cached = load_cached(d)
        if cached is not None:
            skipped += 1
            if cached:
                with_data += 1
            continue
        status, trains, err = fetch(d)
        if status == "ok":
            save_day(d, trains)
            done += 1
            if trains:
                with_data += 1
        else:
            failed += 1
            print(f"  [FAIL] {d}: {err}", flush=True)
        time.sleep(INTERVAL)
        if i % 50 == 0 or i == total:
            elapsed = time.time() - t_start
            eta = elapsed / max(i, 1) * (total - i)
            print(
                f"[progress] {i}/{total} days | new={done} cached={skipped} "
                f"with_data={with_data} failed={failed} | elapsed={elapsed/60:.1f}min eta={eta/60:.1f}min",
                flush=True,
            )

    print(
        f"DONE: total={total} new={done} cached={skipped} "
        f"with_data={with_data} failed={failed}",
        flush=True,
    )
    return failed


def merge():
    """合并所有单日缓存为 all_trains.json。"""
    if not os.path.isdir(OUT_DIR):
        print("no cache dir", flush=True)
        return
    all_days = {}
    count = 0
    for fn in sorted(os.listdir(OUT_DIR)):
        if fn.endswith(".json") and fn != "all_trains.json":
            with open(os.path.join(OUT_DIR, fn), encoding="utf-8") as f:
                day = json.load(f)
                trains = day.get("trains", [])
                if trains:
                    all_days[day["datestr"]] = trains
                    count += len(trains)
    with open(MERGED_FILE, "w", encoding="utf-8") as f:
        json.dump(all_days, f, ensure_ascii=False, indent=1)
    print(f"merged {len(all_days)} days, {count} trains -> {MERGED_FILE}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true", help="只探测最早日期")
    ap.add_argument("--start", default="auto", help="起始日期 YYYY-MM-DD 或 auto")
    ap.add_argument("--merge", action="store_true", help="只合并缓存")
    args = ap.parse_args()

    if args.merge:
        merge()
        return

    if args.probe:
        probe()
        return

    if args.start == "auto":
        start = probe()
        # 从探测起点往前退 3 天兜底，避免二分边界遗漏
        start -= dt.timedelta(days=3)
        print(f"download start (with 3-day margin): {start}", flush=True)
    else:
        start = dt.date.fromisoformat(args.start)

    end = dt.date.today()
    failed = download(start, end)
    merge()
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
