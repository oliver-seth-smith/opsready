from __future__ import annotations

import threading
import unittest

from opsready.metrics import MetricRegistry


class FakeClock:
    def __init__(self, value: float = 100.0) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


class MetricRegistryTests(unittest.TestCase):
    def test_initial_snapshot_contains_gauges_and_metadata(self) -> None:
        clock = FakeClock()
        metrics = MetricRegistry(
            service_name='orders"api',
            version="1.2\\dev",
            environment="test\nblue",
            failure_injection_enabled=True,
            clock=clock,
        )
        clock.value = 112.5

        rendered = metrics.render()

        self.assertIn("opsready_http_requests_in_progress 0\n", rendered)
        self.assertIn("opsready_ready 1\n", rendered)
        self.assertIn("opsready_failure_injection_enabled 1\n", rendered)
        self.assertIn("opsready_process_uptime_seconds 12.5\n", rendered)
        self.assertIn('service="orders\\"api"', rendered)
        self.assertIn('version="1.2\\\\dev"', rendered)
        self.assertIn('environment="test\\nblue"', rendered)
        self.assertTrue(rendered.endswith("\n"))

    def test_counter_and_histogram_are_rendered(self) -> None:
        metrics = MetricRegistry(duration_buckets=(0.1, 0.5, 1.0))
        metrics.observe_request("get", "/api/v1/work", 200, 0.05)
        metrics.observe_request("GET", "/api/v1/work", 200, 0.5)
        metrics.observe_request("GET", "/api/v1/work", 500, 2.0)

        rendered = metrics.render()

        self.assertIn(
            'opsready_http_requests_total{method="GET",route="/api/v1/work",status="200"} 2',
            rendered,
        )
        self.assertIn(
            'opsready_http_requests_total{method="GET",route="/api/v1/work",status="500"} 1',
            rendered,
        )
        self.assertIn(
            'opsready_http_request_duration_seconds_bucket'
            '{method="GET",route="/api/v1/work",outcome="success",le="0.1"} 1',
            rendered,
        )
        self.assertIn(
            'opsready_http_request_duration_seconds_bucket'
            '{method="GET",route="/api/v1/work",outcome="success",le="0.5"} 2',
            rendered,
        )
        self.assertIn(
            'opsready_http_request_duration_seconds_bucket'
            '{method="GET",route="/api/v1/work",outcome="success",le="+Inf"} 2',
            rendered,
        )
        self.assertIn(
            'opsready_http_request_duration_seconds_count{method="GET",route="/api/v1/work",outcome="success"} 2',
            rendered,
        )
        self.assertIn(
            'opsready_http_request_duration_seconds_sum{method="GET",route="/api/v1/work",outcome="success"} 0.55',
            rendered,
        )
        self.assertIn(
            'opsready_http_request_duration_seconds_count{method="GET",route="/api/v1/work",outcome="error"} 1',
            rendered,
        )
        self.assertIn(
            'opsready_http_request_duration_seconds_sum{method="GET",route="/api/v1/work",outcome="error"} 2',
            rendered,
        )

    def test_negative_duration_is_clamped_to_zero(self) -> None:
        metrics = MetricRegistry(duration_buckets=(0.1,))
        metrics.observe_request("GET", "/", 200, -3)
        rendered = metrics.render()
        self.assertIn(
            'opsready_http_request_duration_seconds_sum{method="GET",route="/",outcome="success"} 0',
            rendered,
        )
        self.assertIn(
            'opsready_http_request_duration_seconds_bucket{method="GET",route="/",outcome="success",le="0.1"} 1',
            rendered,
        )

    def test_request_lifecycle_changes_in_progress_gauge(self) -> None:
        metrics = MetricRegistry()
        metrics.request_started()
        metrics.request_started()
        self.assertEqual(metrics.in_progress, 2)
        metrics.request_finished("GET", "/", 200, 0.01)
        self.assertEqual(metrics.in_progress, 1)
        metrics.request_finished("GET", "/", 200, 0.01)
        self.assertEqual(metrics.in_progress, 0)

    def test_unbalanced_request_finish_is_rejected(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "without request_started"):
            MetricRegistry().request_finished("GET", "/", 200, 0.1)

    def test_wait_for_idle_is_notified_by_last_request(self) -> None:
        metrics = MetricRegistry()
        metrics.request_started()
        waiting = threading.Event()
        result: list[bool] = []

        def wait() -> None:
            waiting.set()
            result.append(metrics.wait_for_idle(1.0))

        thread = threading.Thread(target=wait)
        thread.start()
        self.assertTrue(waiting.wait(0.5))
        metrics.request_finished("GET", "/", 200, 0.01)
        thread.join(1.0)
        self.assertEqual(result, [True])

    def test_wait_for_idle_can_time_out(self) -> None:
        metrics = MetricRegistry()
        metrics.request_started()
        self.assertFalse(metrics.wait_for_idle(0))
        metrics.request_finished("GET", "/", 200, 0)

    def test_readiness_gauge_can_be_lowered(self) -> None:
        metrics = MetricRegistry()
        metrics.set_ready(False)
        self.assertFalse(metrics.is_ready)
        self.assertIn("opsready_ready 0\n", metrics.render())

    def test_updates_are_thread_safe(self) -> None:
        metrics = MetricRegistry(duration_buckets=(1.0,))
        workers = 8
        iterations = 200

        def observe() -> None:
            for _ in range(iterations):
                metrics.request_started()
                metrics.request_finished("GET", "/health/live", 200, 0.001)

        threads = [threading.Thread(target=observe) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        rendered = metrics.render()
        expected = workers * iterations
        self.assertIn(
            'opsready_http_requests_total{method="GET",route="/health/live",status="200"} '
            + str(expected),
            rendered,
        )
        self.assertEqual(metrics.in_progress, 0)

    def test_histogram_bucket_validation(self) -> None:
        for buckets in ((), (0,), (-1, 1), (1, 1), (2, 1), (float("inf"),)):
            with self.subTest(buckets=buckets):
                with self.assertRaises(ValueError):
                    MetricRegistry(duration_buckets=buckets)


if __name__ == "__main__":
    unittest.main()
