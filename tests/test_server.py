from __future__ import annotations

from contextlib import redirect_stdout
import http.client
import io
import json
import logging
import re
import socket
import threading
import time
import unittest
import uuid

from opsready.config import Config
from opsready.server import run, running_server


class ServerIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.log_stream = io.StringIO()
        self.logger = logging.Logger(f"opsready.test.{id(self)}", logging.DEBUG)
        handler = logging.StreamHandler(self.log_stream)
        handler.setFormatter(logging.Formatter("%(message)s"))
        self.logger.addHandler(handler)
        self.config = Config(
            host="127.0.0.1",
            port=0,
            service_name="opsready-test",
            environment="integration",
            version="test-sha",
            max_delay_ms=500,
            shutdown_timeout_seconds=1.0,
        )
        self.server_context = running_server(self.config, logger=self.logger)
        self.server = self.server_context.__enter__()
        self.addCleanup(self.server_context.__exit__, None, None, None)

    def request(
        self,
        path: str,
        *,
        method: str = "GET",
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.server.bound_port, timeout=2
        )
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            body = response.read()
            response_headers = {key.lower(): value for key, value in response.getheaders()}
            return response.status, response_headers, body
        finally:
            connection.close()

    def json_request(self, path: str, **kwargs: object) -> tuple[int, dict[str, str], dict]:
        status, headers, body = self.request(path, **kwargs)
        return status, headers, json.loads(body)

    def test_root_describes_service_and_endpoints(self) -> None:
        status, headers, payload = self.json_request("/")

        self.assertEqual(status, 200)
        self.assertEqual(payload["service"], "opsready-test")
        self.assertEqual(payload["version"], "test-sha")
        self.assertEqual(payload["endpoints"]["liveness"], "/health/live")
        self.assertEqual(payload["endpoints"]["readiness"], "/health/ready")
        self.assertEqual(payload["endpoints"]["metrics"], "/metrics")
        self.assertEqual(headers["content-type"], "application/json; charset=utf-8")

    def test_status_reports_deployment_metadata_and_uptime(self) -> None:
        status, _, payload = self.json_request("/api/v1/status")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["environment"], "integration")
        self.assertEqual(payload["version"], "test-sha")
        self.assertGreaterEqual(len(payload["hostname"]), 1)
        self.assertLessEqual(len(payload["hostname"]), 255)
        self.assertGreaterEqual(payload["uptime_seconds"], 0)

    def test_liveness_and_readiness_have_distinct_semantics(self) -> None:
        live_status, _, live = self.json_request("/health/live")
        ready_status, _, ready = self.json_request("/health/ready")
        self.assertEqual((live_status, live["status"]), (200, "alive"))
        self.assertEqual((ready_status, ready["status"]), (200, "ready"))

        self.server.mark_not_ready()
        live_status, _, live = self.json_request("/health/live")
        ready_status, _, ready = self.json_request("/health/ready")
        self.assertEqual((live_status, live["status"]), (200, "alive"))
        self.assertEqual((ready_status, ready["status"]), (503, "not_ready"))

    def test_every_response_has_security_headers(self) -> None:
        status, headers, _ = self.request("/does-not-exist")
        self.assertEqual(status, 404)
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertEqual(headers["x-frame-options"], "DENY")
        self.assertEqual(headers["referrer-policy"], "no-referrer")
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertIn("default-src 'none'", headers["content-security-policy"])
        self.assertEqual(headers["cross-origin-resource-policy"], "same-origin")
        self.assertEqual(headers["server"], "OpsReady")

    def test_request_id_is_generated_and_returned_in_body_and_header(self) -> None:
        status, headers, payload = self.json_request("/api/v1/status")
        self.assertEqual(status, 200)
        self.assertEqual(payload["request_id"], headers["x-request-id"])
        uuid.UUID(payload["request_id"])

    def test_valid_request_id_is_propagated(self) -> None:
        request_id = "deploy-42:canary.1"
        status, headers, payload = self.json_request(
            "/health/live", headers={"X-Request-ID": request_id}
        )
        self.assertEqual(status, 200)
        self.assertEqual(headers["x-request-id"], request_id)
        self.assertEqual(payload["request_id"], request_id)

    def test_invalid_request_id_is_replaced(self) -> None:
        status, headers, payload = self.json_request(
            "/health/live", headers={"X-Request-ID": "contains spaces"}
        )
        self.assertEqual(status, 200)
        self.assertNotEqual(headers["x-request-id"], "contains spaces")
        self.assertEqual(payload["request_id"], headers["x-request-id"])
        uuid.UUID(headers["x-request-id"])

    def test_head_returns_headers_without_a_body(self) -> None:
        status, headers, body = self.request("/api/v1/status", method="HEAD")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")
        self.assertGreater(int(headers["content-length"]), 0)

    def test_unsupported_method_returns_405_and_allow_header(self) -> None:
        status, headers, payload = self.json_request("/", method="POST")
        self.assertEqual(status, 405)
        self.assertEqual(headers["allow"], "GET, HEAD")
        self.assertEqual(headers["connection"], "close")
        self.assertEqual(payload["error"]["code"], "method_not_allowed")

    def test_uncommon_method_uses_the_same_safe_error_path(self) -> None:
        status, headers, payload = self.json_request("/", method="TRACE")
        self.assertEqual(status, 405)
        self.assertEqual(headers["allow"], "GET, HEAD")
        self.assertEqual(headers["connection"], "close")
        self.assertEqual(headers["content-type"], "application/json; charset=utf-8")
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertEqual(payload["error"]["code"], "method_not_allowed")

    def test_framed_body_cannot_be_reparsed_as_a_second_request(self) -> None:
        second_request = b"GET /api/v1/status HTTP/1.1\r\nHost: localhost\r\n\r\n"
        first_request = (
            b"GET / HTTP/1.1\r\n"
            b"Host: localhost\r\n"
            + f"Content-Length: {len(second_request)}\r\n".encode()
            + b"\r\n"
        )

        with socket.create_connection(("127.0.0.1", self.server.bound_port), timeout=2) as client:
            client.settimeout(2)
            client.sendall(first_request + second_request)
            received = bytearray()
            while True:
                try:
                    chunk = client.recv(4096)
                except ConnectionResetError:
                    break
                if not chunk:
                    break
                received.extend(chunk)

        response = bytes(received)
        self.assertTrue(response.startswith(b"HTTP/1.1 400"), response)
        self.assertEqual(response.count(b"HTTP/1.1"), 1)
        self.assertIn(b"Connection: close\r\n", response)
        self.assertIn(b'"code":"request_body_not_supported"', response)
        self.assertNotIn(b'"status":"ok"', response)

    def test_arbitrary_methods_share_bounded_metrics_and_logs(self) -> None:
        methods = ["BREW", "PROPFIND", "COPY", "X" * 200]
        for method in methods:
            status, _, _ = self.request("/", method=method)
            self.assertEqual(status, 405)

        self.assertTrue(self.server.metrics.wait_for_idle(0.5))
        _, _, body = self.request("/metrics")
        rendered = body.decode()
        self.assertIn(
            'opsready_http_requests_total{method="UNSUPPORTED",route="/",status="405"} 4',
            rendered,
        )
        for method in methods:
            self.assertNotIn(f'method="{method}"', rendered)

        deadline = time.monotonic() + 0.5
        while len(self.log_stream.getvalue().splitlines()) < len(methods) and time.monotonic() < deadline:
            time.sleep(0.001)
        events = [json.loads(line) for line in self.log_stream.getvalue().splitlines() if line]
        unsupported_events = [event for event in events if event["status"] == 405]
        self.assertEqual(len(unsupported_events), len(methods))
        self.assertTrue(all(len(event["method"]) <= 32 for event in unsupported_events))

    def test_unknown_route_has_a_stable_error_shape(self) -> None:
        status, _, payload = self.json_request("/missing?possibly=secret")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "not_found")
        self.assertIn("request_id", payload)

    def test_work_succeeds_and_honors_bounded_delay(self) -> None:
        started = time.monotonic()
        status, _, payload = self.json_request("/api/v1/work?delay_ms=20&fail=false")
        elapsed = time.monotonic() - started
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["delay_ms"], 20)
        self.assertGreaterEqual(elapsed, 0.015)

    def test_work_rejects_invalid_or_unsafe_query_values(self) -> None:
        cases = {
            "/api/v1/work?delay_ms=-1": "invalid_delay",
            "/api/v1/work?delay_ms=501": "invalid_delay",
            "/api/v1/work?delay_ms=slow": "invalid_delay",
            "/api/v1/work?fail=perhaps": "invalid_fail",
            "/api/v1/work?unknown=true": "unknown_query_parameter",
            "/api/v1/work?delay_ms=1&delay_ms=2": "duplicate_query_parameter",
        }
        for path, error_code in cases.items():
            with self.subTest(path=path):
                status, _, payload = self.json_request(path)
                self.assertEqual(status, 400)
                self.assertEqual(payload["error"]["code"], error_code)

    def test_failure_injection_is_disabled_by_default(self) -> None:
        status, _, payload = self.json_request("/api/v1/work?fail=true")
        self.assertEqual(status, 403)
        self.assertEqual(payload["error"]["code"], "failure_injection_disabled")

    def test_failure_can_only_be_injected_when_explicitly_enabled(self) -> None:
        enabled_config = Config(
            host="127.0.0.1",
            port=0,
            failure_injection_enabled=True,
            max_delay_ms=10,
            shutdown_timeout_seconds=1,
        )
        with running_server(enabled_config, logger=self.logger) as enabled:
            connection = http.client.HTTPConnection(
                "127.0.0.1", enabled.bound_port, timeout=2
            )
            try:
                connection.request("GET", "/api/v1/work?fail=true")
                response = connection.getresponse()
                payload = json.loads(response.read())
            finally:
                connection.close()
            self.assertEqual(response.status, 503)
            self.assertEqual(payload["error"]["code"], "injected_failure")
            self.assertTrue(enabled.metrics.wait_for_idle(0.5))
            self.assertIn(
                "opsready_failure_injection_enabled 1", enabled.metrics.render()
            )

    def test_metrics_expose_completed_request_counter_and_histogram(self) -> None:
        self.json_request("/health/live")
        self.assertTrue(self.server.metrics.wait_for_idle(0.5))
        status, headers, body = self.request("/metrics")
        rendered = body.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertEqual(
            headers["content-type"], "text/plain; version=0.0.4; charset=utf-8"
        )
        self.assertIn(
            'opsready_http_requests_total{method="GET",route="/health/live",status="200"} 1',
            rendered,
        )
        self.assertIn(
            'opsready_http_request_duration_seconds_count{method="GET",route="/health/live",outcome="success"} 1',
            rendered,
        )
        self.assertIn(
            'opsready_build_info{service="opsready-test",version="test-sha",environment="integration"} 1',
            rendered,
        )

    def test_unknown_paths_use_bounded_metric_label(self) -> None:
        self.request("/users/123456")
        self.assertTrue(self.server.metrics.wait_for_idle(0.5))
        _, _, body = self.request("/metrics")
        rendered = body.decode()
        self.assertIn('route="/not_found"', rendered)
        self.assertNotIn('route="/users/123456"', rendered)

    def test_concurrent_work_is_visible_in_in_progress_gauge(self) -> None:
        result: list[int] = []

        def do_work() -> None:
            status, _, _ = self.request("/api/v1/work?delay_ms=150")
            result.append(status)

        worker = threading.Thread(target=do_work)
        worker.start()
        deadline = time.monotonic() + 1
        while self.server.metrics.in_progress == 0 and time.monotonic() < deadline:
            time.sleep(0.002)
        self.assertEqual(self.server.metrics.in_progress, 1)

        _, _, body = self.request("/metrics")
        match = re.search(r"opsready_http_requests_in_progress (\d+)", body.decode())
        self.assertIsNotNone(match)
        # The delayed work and the scrape itself are both active at snapshot time.
        self.assertGreaterEqual(int(match.group(1)), 2)  # type: ignore[union-attr]
        worker.join(1)
        self.assertEqual(result, [200])

    def test_initiate_shutdown_marks_not_ready_and_drains_active_work(self) -> None:
        result: list[int] = []

        worker = threading.Thread(
            target=lambda: result.append(
                self.request("/api/v1/work?delay_ms=100")[0]
            )
        )
        worker.start()
        deadline = time.monotonic() + 1
        while self.server.metrics.in_progress == 0 and time.monotonic() < deadline:
            time.sleep(0.002)

        self.server.initiate_shutdown()
        self.assertFalse(self.server.metrics.is_ready)
        self.assertTrue(self.server.metrics.wait_for_idle(1.0))
        worker.join(1)
        self.assertEqual(result, [200])

    def test_existing_keepalive_connection_cannot_start_work_during_drain(self) -> None:
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.server.bound_port, timeout=2
        )
        try:
            connection.request("GET", "/health/live")
            initial = connection.getresponse()
            initial.read()
            self.assertEqual(initial.status, 200)

            self.server.initiate_shutdown()
            connection.request("GET", "/api/v1/work?delay_ms=1")
            draining = connection.getresponse()
            payload = json.loads(draining.read())
            self.assertEqual(draining.status, 503)
            self.assertEqual(draining.getheader("Connection"), "close")
            self.assertEqual(payload["error"]["code"], "shutting_down")
        finally:
            connection.close()

    def test_access_log_is_one_structured_json_event(self) -> None:
        status, _, _ = self.json_request(
            "/health/live", headers={"X-Request-ID": "log-test-1"}
        )
        self.assertEqual(status, 200)
        # The client can finish reading the final response bytes a few
        # instructions before the server thread emits its completion event.
        deadline = time.monotonic() + 0.5
        while not self.log_stream.getvalue().strip() and time.monotonic() < deadline:
            time.sleep(0.001)
        events = [
            json.loads(line)
            for line in self.log_stream.getvalue().splitlines()
            if line.strip()
        ]
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["event"], "http_request")
        self.assertEqual(event["request_id"], "log-test-1")
        self.assertEqual(event["method"], "GET")
        self.assertEqual(event["route"], "/health/live")
        self.assertEqual(event["status"], 200)
        self.assertEqual(event["level"], "INFO")
        self.assertIsInstance(event["duration_ms"], float)
        self.assertRegex(event["timestamp"], r"^\d{4}-\d{2}-\d{2}T")


class RunContractTests(unittest.TestCase):
    def test_cli_runner_refuses_a_non_main_thread_with_guidance(self) -> None:
        output = io.StringIO()
        result: list[int] = []

        def invoke() -> None:
            with redirect_stdout(output):
                result.append(run(Config(port=0)))

        thread = threading.Thread(target=invoke)
        thread.start()
        thread.join(1)

        self.assertFalse(thread.is_alive())
        self.assertEqual(result, [2])
        event = json.loads(output.getvalue())
        self.assertEqual(event["event"], "main_thread_required")
        self.assertIn("running_server", event["error"])


if __name__ == "__main__":
    unittest.main()
