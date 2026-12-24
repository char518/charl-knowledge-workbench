"""只读压测：检索链路容量基线（R-54 / 部署指南 §14）。

用法: backend/.venv/bin/python scripts/loadtest.py [--base http://127.0.0.1:8787] [--user admin --password ...]
仅调用 /api/retrieval（不触发 LLM、不写业务数据）。
"""
import argparse
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8787")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="")
    ap.add_argument("--levels", default="1,4,8,16")
    ap.add_argument("--n", type=int, default=40)
    args = ap.parse_args()
    c = httpx.Client(base_url=args.base, timeout=60)
    r = c.post("/api/auth/login", json={"username": args.user, "password": args.password})
    r.raise_for_status()
    headers = {"Authorization": "Bearer " + r.json()["token"]}
    query = {"query": "一线城市普通员工住宿标准是多少？", "topK": 8, "mode": "hybrid"}

    def one(_):
        t0 = time.perf_counter()
        resp = c.post("/api/retrieval", json=query, headers=headers)
        return (time.perf_counter() - t0) * 1000, resp.status_code

    print(f"{'conc':>4} {'ok':>4} {'err':>4} {'QPS':>8} {'P50ms':>8} {'P95ms':>8}")
    for level in [int(x) for x in args.levels.split(",")]:
        lat, errs = [], 0
        t0 = time.perf_counter()
        with ThreadPoolExecutor(max_workers=level) as ex:
            for ms, code in ex.map(one, range(args.n)):
                if code == 200:
                    lat.append(ms)
                else:
                    errs += 1
        wall = time.perf_counter() - t0
        lat.sort()
        p50 = lat[len(lat) // 2] if lat else 0
        p95 = lat[int(len(lat) * 0.95)] if lat else 0
        print(f"{level:>4} {len(lat):>4} {errs:>4} {len(lat)/wall:>8.1f} {p50:>8.1f} {p95:>8.1f}")
    c.close()


if __name__ == "__main__":
    main()
