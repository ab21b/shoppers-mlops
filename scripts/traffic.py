"""Генератор трафика через Ingress: живые запросы с нашими признаками, пока Airflow выкатывает модель.

    uv run python scripts/traffic.py                    # 5 запросов/с, до Ctrl C
    uv run python scripts/traffic.py --rps 10 --seconds 120 --bad 0.05   # 5% заведомо плохих (BounceRates=-1): 422 на графике

Каждые 5 секунд печатает: сколько запросов, сколько ошибок, какие версии модели ответили. При выкате с preStop
ошибок быть не должно (errors=0), а версия в строке должна перейти со старой на новую.
"""

import argparse
import collections
import random
import time
import urllib.error
import urllib.request
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "tests" / "fixtures" / "sessions_sample.csv"


def rows() -> list[dict]:
    df = pd.read_csv(SAMPLE).drop(columns="Revenue")
    df["Weekend"] = df["Weekend"].astype(bool)
    return df.to_dict("records")


def one(url: str, host: str, row: dict) -> tuple[int, str]:
    import json

    req = urllib.request.Request(f"{url}/v1/predict", data=json.dumps(row).encode(),
                                 headers={"Content-Type": "application/json", "Host": host})  # fmt: skip
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())["model_version"]
    except urllib.error.HTTPError as e:
        return e.code, "-"
    except Exception as e:  # обрыв соединения, таймаут
        return 0, type(e).__name__


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1")
    ap.add_argument("--host", default="shoppers.localhost")
    ap.add_argument("--rps", type=float, default=5)
    ap.add_argument("--seconds", type=float, default=0, help="0 = до Ctrl C")
    ap.add_argument("--bad", type=float, default=0.0, help="доля заведомо плохих запросов")
    args = ap.parse_args()

    data = rows()
    stats: collections.Counter = collections.Counter()
    versions: collections.Counter = collections.Counter()
    start = last = time.time()
    try:
        while not args.seconds or time.time() - start < args.seconds:
            row = dict(random.choice(data))
            if random.random() < args.bad:
                row["BounceRates"] = -1
            code, version = one(args.url, args.host, row)
            stats["ok" if code == 200 else "errors"] += 1
            versions[version if code == 200 else f"HTTP{code}:{version}"] += 1
            if time.time() - last >= 5:
                summary = f"ok={stats['ok']} errors={stats['errors']} versions={dict(versions)}"
                print(f"{time.strftime('%H:%M:%S')} {summary}", flush=True)
                stats.clear()
                versions.clear()
                last = time.time()
            time.sleep(1 / args.rps)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
