#!/usr/bin/env python3
"""Small bounded load generator used for smoke and incident demonstrations."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass


@dataclass(frozen=True)
class Result:
    status: int
    duration_ms: float


def percentile(values: list[float], quantile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(quantile * len(ordered)) - 1)
    return ordered[index]


def request_once(url: str, timeout: float) -> Result:
    started = time.perf_counter()
    request = urllib.request.Request(url, headers={"User-Agent": "opsready-load-test/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            response.read()
            status = response.status
    except urllib.error.HTTPError as error:
        error.read()
        status = error.code
    except (TimeoutError, urllib.error.URLError):
        status = 0
    return Result(status=status, duration_ms=(time.perf_counter() - started) * 1000)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--path", default="/api/v1/work?delay_ms=20")
    parser.add_argument("--requests", type=int, default=100)
    parser.add_argument("--concurrency", type=int, default=10)
    parser.add_argument("--timeout", type=float, default=6.0)
    parser.add_argument("--expect-status", type=int, default=200)
    args = parser.parse_args()
    if not 1 <= args.requests <= 100_000:
        parser.error("--requests must be between 1 and 100000")
    if not 1 <= args.concurrency <= 500:
        parser.error("--concurrency must be between 1 and 500")
    if not args.path.startswith("/"):
        parser.error("--path must start with /")
    return args


def main() -> int:
    args = parse_args()
    target = args.url.rstrip("/") + args.path
    started = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as executor:
        results = list(executor.map(lambda _: request_once(target, args.timeout), range(args.requests)))
    elapsed = time.perf_counter() - started
    statuses = Counter(result.status for result in results)
    latencies = [result.duration_ms for result in results]
    unexpected = sum(count for status, count in statuses.items() if status != args.expect_status)
    report = {
        "target": target,
        "requests": args.requests,
        "concurrency": args.concurrency,
        "elapsed_seconds": round(elapsed, 3),
        "requests_per_second": round(args.requests / elapsed, 2),
        "status_counts": dict(sorted(statuses.items())),
        "latency_ms": {
            "p50": round(percentile(latencies, 0.50), 2),
            "p95": round(percentile(latencies, 0.95), 2),
            "p99": round(percentile(latencies, 0.99), 2),
            "max": round(max(latencies), 2),
        },
        "unexpected_statuses": unexpected,
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 1 if unexpected else 0


if __name__ == "__main__":
    raise SystemExit(main())
