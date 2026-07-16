from __future__ import annotations

import logging
import unittest

from opsready import __version__
from opsready.config import Config, ConfigurationError


class ConfigTests(unittest.TestCase):
    def test_defaults_are_safe_and_documented(self) -> None:
        config = Config.from_env({})

        self.assertEqual(config.host, "127.0.0.1")
        self.assertEqual(config.port, 8080)
        self.assertEqual(config.service_name, "opsready")
        self.assertEqual(config.environment, "development")
        self.assertEqual(config.version, __version__)
        self.assertEqual(config.log_level, "INFO")
        self.assertEqual(config.max_delay_ms, 5_000)
        self.assertFalse(config.failure_injection_enabled)
        self.assertEqual(config.shutdown_timeout_seconds, 10.0)
        self.assertEqual(config.logging_level, logging.INFO)

    def test_all_canonical_environment_values_are_parsed(self) -> None:
        config = Config.from_env(
            {
                "OPSREADY_HOST": "127.0.0.1",
                "OPSREADY_PORT": "9090",
                "OPSREADY_SERVICE_NAME": "orders-api",
                "OPSREADY_ENVIRONMENT": "staging",
                "OPSREADY_VERSION": "abc123",
                "OPSREADY_LOG_LEVEL": "debug",
                "OPSREADY_MAX_DELAY_MS": "250",
                "OPSREADY_ENABLE_FAILURE_INJECTION": "yes",
                "OPSREADY_SHUTDOWN_TIMEOUT_SECONDS": "2.5",
            }
        )

        self.assertEqual(config.host, "127.0.0.1")
        self.assertEqual(config.port, 9090)
        self.assertEqual(config.service_name, "orders-api")
        self.assertEqual(config.environment, "staging")
        self.assertEqual(config.version, "abc123")
        self.assertEqual(config.log_level, "DEBUG")
        self.assertEqual(config.logging_level, logging.DEBUG)
        self.assertEqual(config.max_delay_ms, 250)
        self.assertTrue(config.failure_injection_enabled)
        self.assertEqual(config.shutdown_timeout_seconds, 2.5)

    def test_whitespace_is_trimmed(self) -> None:
        config = Config.from_env(
            {"OPSREADY_HOST": " localhost ", "OPSREADY_PORT": " 9090 "}
        )
        self.assertEqual(config.host, "localhost")
        self.assertEqual(config.port, 9090)

    def test_boolean_spellings(self) -> None:
        for value in ("1", "true", "TRUE", "yes", "on"):
            with self.subTest(value=value):
                self.assertTrue(
                    Config.from_env(
                        {"OPSREADY_ENABLE_FAILURE_INJECTION": value}
                    ).failure_injection_enabled
                )
        for value in ("0", "false", "FALSE", "no", "off"):
            with self.subTest(value=value):
                self.assertFalse(
                    Config.from_env(
                        {"OPSREADY_ENABLE_FAILURE_INJECTION": value}
                    ).failure_injection_enabled
                )

    def test_failure_injection_compatibility_aliases(self) -> None:
        for alias in (
            "OPSREADY_FAILURE_INJECTION_ENABLED",
            "FAILURE_INJECTION_ENABLED",
        ):
            with self.subTest(alias=alias):
                config = Config.from_env({alias: "true"})
                self.assertTrue(config.failure_injection_enabled)

    def test_canonical_failure_setting_wins_over_alias(self) -> None:
        config = Config.from_env(
            {
                "OPSREADY_ENABLE_FAILURE_INJECTION": "false",
                "FAILURE_INJECTION_ENABLED": "true",
            }
        )
        self.assertFalse(config.failure_injection_enabled)

    def test_invalid_integer_values_fail_fast(self) -> None:
        cases = (
            ({"OPSREADY_PORT": "eight"}, "OPSREADY_PORT must be an integer"),
            ({"OPSREADY_PORT": "0"}, "OPSREADY_PORT must be between"),
            ({"OPSREADY_PORT": "-1"}, "OPSREADY_PORT must be between"),
            ({"OPSREADY_PORT": "65536"}, "OPSREADY_PORT must be between"),
            (
                {"OPSREADY_MAX_DELAY_MS": "60001"},
                "OPSREADY_MAX_DELAY_MS must be between",
            ),
        )
        for environment, message in cases:
            with self.subTest(environment=environment):
                with self.assertRaisesRegex(ConfigurationError, message):
                    Config.from_env(environment)

    def test_invalid_shutdown_timeout_fails_fast(self) -> None:
        for value in ("soon", "-0.1", "301", "nan", "inf"):
            with self.subTest(value=value):
                with self.assertRaises(ConfigurationError):
                    Config.from_env(
                        {"OPSREADY_SHUTDOWN_TIMEOUT_SECONDS": value}
                    )

    def test_invalid_boolean_and_log_level_fail_fast(self) -> None:
        with self.assertRaisesRegex(ConfigurationError, "must be one of"):
            Config.from_env({"OPSREADY_ENABLE_FAILURE_INJECTION": "maybe"})
        with self.assertRaisesRegex(ConfigurationError, "OPSREADY_LOG_LEVEL"):
            Config.from_env({"OPSREADY_LOG_LEVEL": "verbose"})

    def test_empty_and_oversized_text_values_fail_fast(self) -> None:
        with self.assertRaisesRegex(ConfigurationError, "must not be empty"):
            Config.from_env({"OPSREADY_SERVICE_NAME": "  "})
        with self.assertRaisesRegex(ConfigurationError, "at most 128"):
            Config.from_env({"OPSREADY_VERSION": "v" * 129})


if __name__ == "__main__":
    unittest.main()
