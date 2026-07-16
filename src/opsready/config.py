"""Environment-backed application configuration.

Configuration is deliberately parsed in one place and validated before the
server binds a socket.  A bad deployment therefore fails fast with an
actionable message instead of becoming an unhealthy, partially configured
process.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import os
from typing import Mapping

from . import __version__


class ConfigurationError(ValueError):
    """Raised when an environment value cannot produce a safe configuration."""


_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})
_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


def _text(
    environment: Mapping[str, str], name: str, default: str, *, maximum: int = 128
) -> str:
    value = environment.get(name, default).strip()
    if not value:
        raise ConfigurationError(f"{name} must not be empty")
    if len(value) > maximum:
        raise ConfigurationError(f"{name} must be at most {maximum} characters")
    return value


def _integer(
    environment: Mapping[str, str],
    name: str,
    default: int,
    *,
    minimum: int,
    maximum: int,
) -> int:
    raw = environment.get(name, str(default)).strip()
    try:
        value = int(raw, 10)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer, got {raw!r}") from exc
    if not minimum <= value <= maximum:
        raise ConfigurationError(
            f"{name} must be between {minimum} and {maximum}, got {value}"
        )
    return value


def _number(
    environment: Mapping[str, str],
    name: str,
    default: float,
    *,
    minimum: float,
    maximum: float,
) -> float:
    raw = environment.get(name, str(default)).strip()
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a number, got {raw!r}") from exc
    if not minimum <= value <= maximum:
        raise ConfigurationError(
            f"{name} must be between {minimum:g} and {maximum:g}, got {value:g}"
        )
    return value


def _boolean(environment: Mapping[str, str], name: str, default: bool) -> bool:
    raw = environment.get(name, "true" if default else "false").strip().lower()
    if raw in _TRUE_VALUES:
        return True
    if raw in _FALSE_VALUES:
        return False
    accepted = ", ".join(sorted(_TRUE_VALUES | _FALSE_VALUES))
    raise ConfigurationError(f"{name} must be one of: {accepted}; got {raw!r}")


@dataclass(frozen=True, slots=True)
class Config:
    """Validated runtime configuration for one OpsReady process."""

    host: str = "127.0.0.1"
    port: int = 8080
    service_name: str = "opsready"
    environment: str = "development"
    version: str = __version__
    log_level: str = "INFO"
    max_delay_ms: int = 5_000
    failure_injection_enabled: bool = False
    shutdown_timeout_seconds: float = 10.0

    @classmethod
    def from_env(cls, environment: Mapping[str, str] | None = None) -> "Config":
        """Build a configuration from ``environment`` or ``os.environ``.

        ``environment`` is injectable to make validation deterministic in unit
        tests and to avoid mutating global process state.
        """

        values: Mapping[str, str] = os.environ if environment is None else environment

        # Keep two compatibility aliases for common deployment spellings.  The
        # prefixed canonical name always wins if more than one is present.
        canonical_failure_key = "OPSREADY_ENABLE_FAILURE_INJECTION"
        if canonical_failure_key not in values:
            for alias in (
                "OPSREADY_FAILURE_INJECTION_ENABLED",
                "FAILURE_INJECTION_ENABLED",
            ):
                if alias in values:
                    values = dict(values)
                    values[canonical_failure_key] = values[alias]
                    break

        log_level = _text(values, "OPSREADY_LOG_LEVEL", "INFO", maximum=16).upper()
        if log_level not in _LOG_LEVELS:
            allowed = ", ".join(sorted(_LOG_LEVELS))
            raise ConfigurationError(
                f"OPSREADY_LOG_LEVEL must be one of: {allowed}; got {log_level!r}"
            )

        return cls(
            host=_text(values, "OPSREADY_HOST", "127.0.0.1", maximum=255),
            # Runtime configuration must be discoverable. Tests that need an
            # ephemeral listener construct Config(port=0) directly.
            port=_integer(
                values, "OPSREADY_PORT", 8080, minimum=1, maximum=65_535
            ),
            service_name=_text(values, "OPSREADY_SERVICE_NAME", "opsready"),
            environment=_text(values, "OPSREADY_ENVIRONMENT", "development"),
            version=_text(values, "OPSREADY_VERSION", __version__),
            log_level=log_level,
            max_delay_ms=_integer(
                values,
                "OPSREADY_MAX_DELAY_MS",
                5_000,
                minimum=0,
                maximum=60_000,
            ),
            failure_injection_enabled=_boolean(
                values, canonical_failure_key, False
            ),
            shutdown_timeout_seconds=_number(
                values,
                "OPSREADY_SHUTDOWN_TIMEOUT_SECONDS",
                10.0,
                minimum=0.0,
                maximum=300.0,
            ),
        )

    @property
    def logging_level(self) -> int:
        """Return the validated log level in the form expected by logging."""

        return getattr(logging, self.log_level)
