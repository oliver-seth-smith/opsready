"""OpsReady HTTP server and request routing."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import re
import signal
import socket
import sys
import threading
import time
from typing import Iterator, Mapping, TextIO
from urllib.parse import parse_qs, urlsplit
import uuid

from .config import Config, ConfigurationError
from .metrics import MetricRegistry


JSON_CONTENT_TYPE = "application/json; charset=utf-8"
PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
_REQUEST_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_TRUE_QUERY_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_QUERY_VALUES = frozenset({"0", "false", "no", "off"})
_ROUTES = frozenset(
    {
        "/",
        "/api/v1/status",
        "/api/v1/work",
        "/health/live",
        "/health/ready",
        "/metrics",
    }
)


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace(
        "+00:00", "Z"
    )


def _log_json(logger: logging.Logger, level: int, event: str, **fields: object) -> None:
    record = {"timestamp": _utc_timestamp(), "level": logging.getLevelName(level)}
    record["event"] = event
    record.update(fields)
    logger.log(level, json.dumps(record, separators=(",", ":"), sort_keys=True))


def configure_logging(level: int = logging.INFO, stream: TextIO | None = None) -> logging.Logger:
    """Create the application's one-line JSON logger.

    The function is called only by the executable entrypoint.  Tests and
    embedding applications can inject their own logger into the server.
    """

    logger = logging.getLogger("opsready")
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.handlers.clear()
    logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False
    return logger


@dataclass(frozen=True, slots=True)
class Response:
    status: int
    body: bytes
    content_type: str = JSON_CONTENT_TYPE
    headers: Mapping[str, str] = field(default_factory=dict)


def _json_response(
    status: int, payload: object, *, headers: Mapping[str, str] | None = None
) -> Response:
    body = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    return Response(status, body, JSON_CONTENT_TYPE, headers or {})


class OpsReadyHTTPServer(ThreadingHTTPServer):
    """Threaded HTTP server holding immutable config and process metrics."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        config: Config,
        *,
        metrics: MetricRegistry | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.config = config
        self.metrics = metrics or MetricRegistry(
            service_name=config.service_name,
            version=config.version,
            environment=config.environment,
            failure_injection_enabled=config.failure_injection_enabled,
        )
        self.access_logger = logger or logging.getLogger("opsready.access")
        self.started_at = time.monotonic()
        self._shutdown_started = threading.Event()
        self._shutdown_lock = threading.Lock()
        self._shutdown_thread: threading.Thread | None = None
        super().__init__(server_address, OpsReadyRequestHandler)
        self.metrics.set_ready(True)

    @property
    def bound_host(self) -> str:
        return str(self.server_address[0])

    @property
    def bound_port(self) -> int:
        return int(self.server_address[1])

    @property
    def is_shutting_down(self) -> bool:
        return self._shutdown_started.is_set()

    def mark_not_ready(self) -> None:
        self.metrics.set_ready(False)

    def initiate_shutdown(self) -> None:
        """Stop accepting work without deadlocking a signal-handler thread.

        ``socketserver.shutdown`` must run in a different thread than
        ``serve_forever``.  Starting that thread here makes the method safe to
        call from the main thread's SIGTERM/SIGINT handler.
        """

        with self._shutdown_lock:
            if self._shutdown_started.is_set():
                return
            self._shutdown_started.set()
            self.mark_not_ready()
            self._shutdown_thread = threading.Thread(
                target=self.shutdown,
                name="opsready-shutdown",
                daemon=True,
            )
            self._shutdown_thread.start()

    def close_gracefully(self) -> bool:
        """Drain active handlers up to the configured deadline, then close."""

        self.mark_not_ready()
        drained = self.metrics.wait_for_idle(self.config.shutdown_timeout_seconds)
        self.server_close()
        return drained


class OpsReadyRequestHandler(BaseHTTPRequestHandler):
    """Route HTTP requests without exposing internal implementation details."""

    protocol_version = "HTTP/1.1"
    server_version = "OpsReady"
    sys_version = ""

    # Narrow the type inherited from BaseHTTPRequestHandler for static readers.
    server: OpsReadyHTTPServer

    def version_string(self) -> str:
        return self.server_version

    def handle_expect_100(self) -> bool:
        """Continue dispatch without inviting an unsupported request body.

        The handler rejects every framed body and closes that connection.  Not
        sending an interim ``100 Continue`` lets a compliant client receive the
        final error before transmitting bytes the application will never read.
        """

        return True

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        # BaseHTTPRequestHandler's unstructured stderr log is replaced by the
        # single JSON access event emitted in _handle.
        return

    def do_GET(self) -> None:  # noqa: N802
        self._handle(send_body=True, method_allowed=True)

    def do_HEAD(self) -> None:  # noqa: N802
        self._handle(send_body=False, method_allowed=True)

    def do_POST(self) -> None:  # noqa: N802
        self._handle(send_body=True, method_allowed=False)

    def do_PUT(self) -> None:  # noqa: N802
        self._handle(send_body=True, method_allowed=False)

    def do_PATCH(self) -> None:  # noqa: N802
        self._handle(send_body=True, method_allowed=False)

    def do_DELETE(self) -> None:  # noqa: N802
        self._handle(send_body=True, method_allowed=False)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._handle(send_body=True, method_allowed=False)

    def __getattr__(self, name: str) -> object:
        """Route every otherwise valid HTTP method through the safe 405 path.

        ``BaseHTTPRequestHandler`` dynamically looks for a ``do_<METHOD>``
        attribute.  Providing the fallback here prevents uncommon methods such
        as TRACE or WebDAV verbs from bypassing structured errors, security
        headers, access logs, and metrics via the standard library's HTML 501
        response.
        """

        if name.startswith("do_"):
            return self._handle_unsupported_method
        raise AttributeError(f"{type(self).__name__!s} has no attribute {name!r}")

    def _handle_unsupported_method(self) -> None:
        self._handle(send_body=True, method_allowed=False)

    def _handle(self, *, send_body: bool, method_allowed: bool) -> None:
        started_at = time.perf_counter()
        self.server.metrics.request_started()
        request_id = self._request_id()
        metric_method = self.command if method_allowed else "UNSUPPORTED"
        request_has_body = self._has_request_body_frame()
        if request_has_body or not method_allowed:
            # Bodies are never consumed. Closing is essential: otherwise bytes
            # left on an HTTP/1.1 connection could be parsed as another request.
            self.close_connection = True
        route = "/invalid"
        path = ""
        response = _json_response(
            HTTPStatus.INTERNAL_SERVER_ERROR,
            self._error_payload(
                "internal_error", "The server could not complete the request.", request_id
            ),
        )
        exception_type: str | None = None

        try:
            try:
                target = urlsplit(self.path)
                path = target.path or "/"
            except ValueError:
                response = _json_response(
                    HTTPStatus.BAD_REQUEST,
                    self._error_payload(
                        "invalid_request_target",
                        "The request target is invalid.",
                        request_id,
                    ),
                )
            else:
                route = path if path in _ROUTES else "/not_found"
                if request_has_body and method_allowed:
                    response = _json_response(
                        HTTPStatus.BAD_REQUEST,
                        self._error_payload(
                            "request_body_not_supported",
                            "Request bodies are not supported.",
                            request_id,
                        ),
                    )
                elif not method_allowed:
                    response = _json_response(
                        HTTPStatus.METHOD_NOT_ALLOWED,
                        self._error_payload(
                            "method_not_allowed",
                            "This resource supports GET and HEAD only.",
                            request_id,
                        ),
                        headers={"Allow": "GET, HEAD"},
                    )
                elif self.server.is_shutting_down and path == "/api/v1/work":
                    self.close_connection = True
                    response = _json_response(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        self._error_payload(
                            "shutting_down",
                            "The service is draining and cannot accept new work.",
                            request_id,
                        ),
                    )
                else:
                    response = self._dispatch(path, target.query, request_id)
        except Exception as exc:  # defensive boundary: never leak internals
            exception_type = type(exc).__name__

        try:
            self._write_response(response, request_id=request_id, send_body=send_body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            # The observation still matters even if the client disconnects.
            pass
        finally:
            duration_seconds = max(0.0, time.perf_counter() - started_at)
            self.server.metrics.request_finished(
                metric_method, route, response.status, duration_seconds
            )
            level = (
                logging.ERROR
                if response.status >= 500
                else logging.WARNING
                if response.status >= 400
                else logging.INFO
            )
            log_fields: dict[str, object] = {
                "request_id": request_id,
                "method": self._bounded_log_text(self.command, 32),
                "path": self._bounded_log_text(path, 512),
                "route": route,
                "status": int(response.status),
                "duration_ms": round(duration_seconds * 1000, 3),
                "response_bytes": len(response.body) if send_body else 0,
                "client_ip": self.client_address[0],
                "user_agent": self.headers.get("User-Agent", "")[:256],
            }
            if exception_type is not None:
                log_fields["exception_type"] = exception_type
            _log_json(self.server.access_logger, level, "http_request", **log_fields)

    def _has_request_body_frame(self) -> bool:
        """Return true for any body framing this bodyless API cannot consume."""

        transfer_encodings = self.headers.get_all("Transfer-Encoding", [])
        content_lengths = self.headers.get_all("Content-Length", [])
        if transfer_encodings:
            return True
        return bool(
            content_lengths
            and (len(content_lengths) != 1 or content_lengths[0].strip() != "0")
        )

    @staticmethod
    def _bounded_log_text(value: object, maximum: int) -> str:
        text = str(value)
        if len(text) <= maximum:
            return text
        return text[: maximum - 3] + "..."

    def _dispatch(self, path: str, query: str, request_id: str) -> Response:
        config = self.server.config

        if path == "/":
            return _json_response(
                HTTPStatus.OK,
                {
                    "service": config.service_name,
                    "version": config.version,
                    "message": "OpsReady is running.",
                    "request_id": request_id,
                    "endpoints": {
                        "status": "/api/v1/status",
                        "work": "/api/v1/work",
                        "liveness": "/health/live",
                        "readiness": "/health/ready",
                        "metrics": "/metrics",
                    },
                },
            )

        if path == "/api/v1/status":
            return _json_response(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "service": config.service_name,
                    "version": config.version,
                    "environment": config.environment,
                    # Bounded because hostnames are deployment-controlled input.
                    "hostname": socket.gethostname()[:255],
                    "uptime_seconds": round(
                        max(0.0, time.monotonic() - self.server.started_at), 3
                    ),
                    "request_id": request_id,
                },
            )

        if path == "/health/live":
            return _json_response(
                HTTPStatus.OK,
                {
                    "status": "alive",
                    "service": config.service_name,
                    "request_id": request_id,
                },
            )

        if path == "/health/ready":
            ready = self.server.metrics.is_ready
            return _json_response(
                HTTPStatus.OK if ready else HTTPStatus.SERVICE_UNAVAILABLE,
                {
                    "status": "ready" if ready else "not_ready",
                    "service": config.service_name,
                    "request_id": request_id,
                },
            )

        if path == "/metrics":
            return Response(
                HTTPStatus.OK,
                self.server.metrics.render().encode("utf-8"),
                PROMETHEUS_CONTENT_TYPE,
            )

        if path == "/api/v1/work":
            return self._work(query, request_id)

        return _json_response(
            HTTPStatus.NOT_FOUND,
            self._error_payload(
                "not_found", "The requested resource does not exist.", request_id
            ),
        )

    def _work(self, query: str, request_id: str) -> Response:
        try:
            parameters = parse_qs(
                query,
                keep_blank_values=True,
                strict_parsing=False,
                max_num_fields=10,
            )
        except ValueError:
            return _json_response(
                HTTPStatus.BAD_REQUEST,
                self._error_payload(
                    "invalid_query", "The query string is invalid.", request_id
                ),
            )

        unknown = sorted(set(parameters) - {"delay_ms", "fail"})
        if unknown:
            return _json_response(
                HTTPStatus.BAD_REQUEST,
                self._error_payload(
                    "unknown_query_parameter",
                    f"Unsupported query parameter: {unknown[0]}.",
                    request_id,
                ),
            )
        if any(len(values) != 1 for values in parameters.values()):
            return _json_response(
                HTTPStatus.BAD_REQUEST,
                self._error_payload(
                    "duplicate_query_parameter",
                    "Each query parameter may be supplied only once.",
                    request_id,
                ),
            )

        raw_delay = parameters.get("delay_ms", ["0"])[0]
        try:
            delay_ms = int(raw_delay, 10)
        except ValueError:
            delay_ms = -1
        if not 0 <= delay_ms <= self.server.config.max_delay_ms:
            return _json_response(
                HTTPStatus.BAD_REQUEST,
                self._error_payload(
                    "invalid_delay",
                    "delay_ms must be an integer between 0 and "
                    f"{self.server.config.max_delay_ms}.",
                    request_id,
                ),
            )

        raw_fail = parameters.get("fail", ["false"])[0].strip().lower()
        if raw_fail in _TRUE_QUERY_VALUES:
            fail = True
        elif raw_fail in _FALSE_QUERY_VALUES:
            fail = False
        else:
            return _json_response(
                HTTPStatus.BAD_REQUEST,
                self._error_payload(
                    "invalid_fail",
                    "fail must be a boolean value.",
                    request_id,
                ),
            )

        if fail and not self.server.config.failure_injection_enabled:
            return _json_response(
                HTTPStatus.FORBIDDEN,
                self._error_payload(
                    "failure_injection_disabled",
                    "Intentional failure injection is disabled.",
                    request_id,
                ),
            )

        if delay_ms:
            time.sleep(delay_ms / 1000.0)

        if fail:
            return _json_response(
                HTTPStatus.SERVICE_UNAVAILABLE,
                self._error_payload(
                    "injected_failure",
                    "An intentional service unavailability was requested.",
                    request_id,
                ),
            )

        return _json_response(
            HTTPStatus.OK,
            {
                "status": "completed",
                "delay_ms": delay_ms,
                "request_id": request_id,
            },
        )

    @staticmethod
    def _error_payload(code: str, message: str, request_id: str) -> dict[str, object]:
        return {
            "error": {"code": code, "message": message},
            "request_id": request_id,
        }

    def _request_id(self) -> str:
        supplied = self.headers.get("X-Request-ID", "")
        if _REQUEST_ID.fullmatch(supplied):
            return supplied
        return str(uuid.uuid4())

    def _write_response(
        self, response: Response, *, request_id: str, send_body: bool
    ) -> None:
        if self.server.is_shutting_down:
            self.close_connection = True
        self.send_response(int(response.status))
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(response.body)))
        self.send_header("X-Request-ID", request_id)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        self.send_header("Permissions-Policy", "camera=(), geolocation=(), microphone=()")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if self.close_connection:
            self.send_header("Connection", "close")
        for name, value in response.headers.items():
            self.send_header(name, value)
        self.end_headers()
        if send_body:
            self.wfile.write(response.body)


@contextmanager
def running_server(
    config: Config | None = None,
    *,
    logger: logging.Logger | None = None,
    metrics: MetricRegistry | None = None,
) -> Iterator[OpsReadyHTTPServer]:
    """Run an ephemeral-friendly server in a thread for tests or examples."""

    runtime_config = config or Config(host="127.0.0.1", port=0)
    server = OpsReadyHTTPServer(
        (runtime_config.host, runtime_config.port),
        runtime_config,
        logger=logger,
        metrics=metrics,
    )
    thread = threading.Thread(
        target=server.serve_forever,
        kwargs={"poll_interval": 0.05},
        name="opsready-test-server",
        daemon=True,
    )
    thread.start()
    try:
        yield server
    finally:
        server.initiate_shutdown()
        thread.join(timeout=2.0)
        server.close_gracefully()


def run(config: Config | None = None) -> int:
    """Run the CLI server on the main thread until SIGINT/SIGTERM."""

    try:
        runtime_config = config or Config.from_env()
    except ConfigurationError as exc:
        logger = configure_logging(logging.ERROR, sys.stderr)
        _log_json(logger, logging.ERROR, "configuration_error", error=str(exc))
        return 2

    logger = configure_logging(runtime_config.logging_level)
    if threading.current_thread() is not threading.main_thread():
        _log_json(
            logger,
            logging.ERROR,
            "main_thread_required",
            error="run() installs process signal handlers; use running_server() to embed",
        )
        return 2

    try:
        server = OpsReadyHTTPServer(
            (runtime_config.host, runtime_config.port), runtime_config, logger=logger
        )
    except OSError as exc:
        _log_json(
            logger,
            logging.ERROR,
            "server_bind_failed",
            host=runtime_config.host,
            port=runtime_config.port,
            error=str(exc),
        )
        return 1

    stopping = threading.Event()

    def stop(signum: int, _frame: object) -> None:
        if stopping.is_set():
            return
        stopping.set()
        _log_json(logger, logging.INFO, "shutdown_requested", signal=signum)
        server.initiate_shutdown()

    previous_handlers: dict[signal.Signals, object] = {}
    for signum in (signal.SIGINT, signal.SIGTERM):
        previous_handlers[signum] = signal.getsignal(signum)
        signal.signal(signum, stop)

    _log_json(
        logger,
        logging.INFO,
        "server_started",
        host=server.bound_host,
        port=server.bound_port,
        service=runtime_config.service_name,
        version=runtime_config.version,
        environment=runtime_config.environment,
    )
    exit_code = 0
    try:
        server.serve_forever(poll_interval=0.1)
    except KeyboardInterrupt:
        # The normal CLI path handles SIGINT through stop(); retain a defensive
        # boundary for a programmatically raised KeyboardInterrupt.
        server.mark_not_ready()
    except Exception as exc:  # process-level defensive boundary
        exit_code = 1
        _log_json(
            logger,
            logging.ERROR,
            "server_failed",
            exception_type=type(exc).__name__,
            error=str(exc),
        )
    finally:
        drained = server.close_gracefully()
        for signum, previous in previous_handlers.items():
            signal.signal(signum, previous)
        _log_json(
            logger,
            logging.INFO if drained else logging.WARNING,
            "server_stopped",
            graceful=drained,
        )
    return exit_code
