"""A tiny, thread-safe Prometheus exposition implementation.

The service intentionally has no runtime dependencies, so this module
implements only the metric types it needs: a labeled counter, a labeled
histogram, and a handful of gauges.  Route labels are supplied by the HTTP
router (not copied from arbitrary URLs), which keeps cardinality bounded.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import threading
import time
from typing import Callable


DEFAULT_DURATION_BUCKETS = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
)


def _escape_label(value: object) -> str:
    """Escape a Prometheus label value according to the text format."""

    return (
        str(value)
        .replace("\\", "\\\\")
        .replace("\n", "\\n")
        .replace('"', '\\"')
    )


def _labels(**labels: object) -> str:
    pairs = (f'{name}="{_escape_label(value)}"' for name, value in labels.items())
    return "{" + ",".join(pairs) + "}"


def _number(value: float | int) -> str:
    if isinstance(value, int):
        return str(value)
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"
    return format(value, ".12g")


@dataclass(slots=True)
class _Histogram:
    bucket_counts: list[int]
    count: int = 0
    total: float = 0.0


@dataclass(slots=True)
class MetricRegistry:
    """Own all process-local metrics and render Prometheus text format."""

    service_name: str = "opsready"
    version: str = "unknown"
    environment: str = "development"
    failure_injection_enabled: bool = False
    duration_buckets: tuple[float, ...] = DEFAULT_DURATION_BUCKETS
    clock: Callable[[], float] = time.monotonic
    _request_counts: dict[tuple[str, str, str], int] = field(
        init=False, default_factory=dict
    )
    _durations: dict[tuple[str, str, str], _Histogram] = field(
        init=False, default_factory=dict
    )
    _in_progress: int = field(init=False, default=0)
    _ready: bool = field(init=False, default=True)
    _started_at: float = field(init=False)
    _condition: threading.Condition = field(init=False)

    def __post_init__(self) -> None:
        buckets = tuple(float(bucket) for bucket in self.duration_buckets)
        if not buckets:
            raise ValueError("duration_buckets must not be empty")
        if any(not math.isfinite(bucket) or bucket <= 0 for bucket in buckets):
            raise ValueError("duration_buckets must contain positive finite values")
        if tuple(sorted(set(buckets))) != buckets:
            raise ValueError("duration_buckets must be unique and strictly increasing")
        self.duration_buckets = buckets
        self._condition = threading.Condition(threading.RLock())
        self._started_at = self.clock()

    @property
    def in_progress(self) -> int:
        with self._condition:
            return self._in_progress

    @property
    def is_ready(self) -> bool:
        with self._condition:
            return self._ready

    def set_ready(self, ready: bool) -> None:
        with self._condition:
            self._ready = bool(ready)

    def request_started(self) -> None:
        with self._condition:
            self._in_progress += 1

    def request_finished(
        self, method: str, route: str, status: int, duration_seconds: float
    ) -> None:
        """Atomically finish a request and update its counter and histogram."""

        with self._condition:
            if self._in_progress <= 0:
                raise RuntimeError("request_finished called without request_started")
            self._in_progress -= 1
            self._observe_locked(method, route, status, duration_seconds)
            if self._in_progress == 0:
                self._condition.notify_all()

    def observe_request(
        self, method: str, route: str, status: int, duration_seconds: float
    ) -> None:
        """Record a completed request without changing the in-progress gauge.

        This is useful when importing an already-completed observation and
        keeps the metric primitive independently testable.
        """

        with self._condition:
            self._observe_locked(method, route, status, duration_seconds)

    def _observe_locked(
        self, method: str, route: str, status: int, duration_seconds: float
    ) -> None:
        method = str(method).upper()
        route = str(route)
        status_label = str(int(status))
        outcome = "success" if 200 <= int(status) < 400 else "error"
        duration = max(0.0, float(duration_seconds))

        counter_key = (method, route, status_label)
        self._request_counts[counter_key] = self._request_counts.get(counter_key, 0) + 1

        histogram_key = (method, route, outcome)
        histogram = self._durations.get(histogram_key)
        if histogram is None:
            histogram = _Histogram([0] * len(self.duration_buckets))
            self._durations[histogram_key] = histogram
        histogram.count += 1
        histogram.total += duration
        for index, boundary in enumerate(self.duration_buckets):
            if duration <= boundary:
                histogram.bucket_counts[index] += 1

    def wait_for_idle(self, timeout_seconds: float) -> bool:
        """Wait up to ``timeout_seconds`` for all active requests to finish."""

        timeout = max(0.0, float(timeout_seconds))
        with self._condition:
            return self._condition.wait_for(
                lambda: self._in_progress == 0, timeout=timeout
            )

    def render(self) -> str:
        """Return a consistent Prometheus 0.0.4 text-format snapshot."""

        with self._condition:
            request_counts = sorted(self._request_counts.items())
            durations = [
                (
                    key,
                    tuple(histogram.bucket_counts),
                    histogram.count,
                    histogram.total,
                )
                for key, histogram in sorted(self._durations.items())
            ]
            in_progress = self._in_progress
            ready = int(self._ready)
            uptime = max(0.0, self.clock() - self._started_at)

        lines = [
            "# HELP opsready_http_requests_total Total HTTP requests completed.",
            "# TYPE opsready_http_requests_total counter",
        ]
        for (method, route, status), count in request_counts:
            lines.append(
                "opsready_http_requests_total"
                + _labels(method=method, route=route, status=status)
                + f" {count}"
            )

        lines.extend(
            (
                "# HELP opsready_http_request_duration_seconds HTTP request duration in seconds.",
                "# TYPE opsready_http_request_duration_seconds histogram",
            )
        )
        for (method, route, outcome), bucket_counts, count, total in durations:
            for boundary, bucket_count in zip(
                self.duration_buckets, bucket_counts, strict=True
            ):
                lines.append(
                    "opsready_http_request_duration_seconds_bucket"
                    + _labels(
                        method=method,
                        route=route,
                        outcome=outcome,
                        le=_number(boundary),
                    )
                    + f" {bucket_count}"
                )
            lines.append(
                "opsready_http_request_duration_seconds_bucket"
                + _labels(method=method, route=route, outcome=outcome, le="+Inf")
                + f" {count}"
            )
            lines.append(
                "opsready_http_request_duration_seconds_sum"
                + _labels(method=method, route=route, outcome=outcome)
                + f" {_number(total)}"
            )
            lines.append(
                "opsready_http_request_duration_seconds_count"
                + _labels(method=method, route=route, outcome=outcome)
                + f" {count}"
            )

        lines.extend(
            (
                "# HELP opsready_http_requests_in_progress HTTP requests currently being handled.",
                "# TYPE opsready_http_requests_in_progress gauge",
                f"opsready_http_requests_in_progress {in_progress}",
                "# HELP opsready_ready Whether this process is ready to receive traffic.",
                "# TYPE opsready_ready gauge",
                f"opsready_ready {ready}",
                "# HELP opsready_failure_injection_enabled Whether intentional failures are enabled.",
                "# TYPE opsready_failure_injection_enabled gauge",
                "opsready_failure_injection_enabled "
                + str(int(self.failure_injection_enabled)),
                "# HELP opsready_process_uptime_seconds Process uptime in seconds.",
                "# TYPE opsready_process_uptime_seconds gauge",
                f"opsready_process_uptime_seconds {_number(uptime)}",
                "# HELP opsready_build_info Static build and deployment information.",
                "# TYPE opsready_build_info gauge",
                "opsready_build_info"
                + _labels(
                    service=self.service_name,
                    version=self.version,
                    environment=self.environment,
                )
                + " 1",
            )
        )
        return "\n".join(lines) + "\n"
