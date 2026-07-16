#!/usr/bin/env python3
"""Dependency-free repository hygiene and documentation link checks."""

from __future__ import annotations

import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKIP_PARTS = {
    ".git",
    ".runtime",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    "artifacts",
    "build",
    "dist",
}
TEXT_SUFFIXES = {
    ".cfg",
    ".conf",
    ".dockerignore",
    ".editorconfig",
    ".example",
    ".json",
    ".md",
    ".py",
    ".sh",
    ".txt",
    ".yaml",
    ".yml",
}
MARKDOWN_LINK = re.compile(r"!?\[[^]]*]\(([^)]+)\)")


def tracked_text_files() -> list[Path]:
    files: list[Path] = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(
            part in SKIP_PARTS or part.endswith(".egg-info") for part in path.parts
        ):
            continue
        if path.name in {"Dockerfile", "Makefile", "LICENSE", ".gitignore"}:
            files.append(path)
        elif path.suffix.lower() in TEXT_SUFFIXES:
            files.append(path)
    return sorted(files)


def check_text_hygiene(path: Path, errors: list[str]) -> None:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        errors.append(f"{path.relative_to(ROOT)}: is not valid UTF-8")
        return

    relative = path.relative_to(ROOT)
    if text and not text.endswith("\n"):
        errors.append(f"{relative}: missing final newline")
    for number, line in enumerate(text.splitlines(), start=1):
        if line.rstrip(" \t") != line:
            errors.append(f"{relative}:{number}: trailing whitespace")
        if path.suffix in {".py", ".sh", ".yaml", ".yml"} and "\t" in line:
            errors.append(f"{relative}:{number}: tab character is not allowed")
        if path.suffix in {".py", ".sh"} and len(line) > 120:
            errors.append(f"{relative}:{number}: line exceeds 120 characters")
    if text.startswith("#!") and not (path.stat().st_mode & 0o111):
        errors.append(f"{relative}: script has a shebang but is not executable")


def check_markdown_links(path: Path, errors: list[str]) -> None:
    text = path.read_text(encoding="utf-8")
    for raw_target in MARKDOWN_LINK.findall(text):
        target = raw_target.strip().split(maxsplit=1)[0].strip("<>")
        if not target or target.startswith(("#", "http://", "https://", "mailto:")):
            continue
        target_path = target.split("#", maxsplit=1)[0]
        if not target_path:
            continue
        resolved = (path.parent / target_path).resolve()
        if not resolved.exists():
            errors.append(
                f"{path.relative_to(ROOT)}: broken relative link {raw_target!r} "
                f"(expected {resolved.relative_to(ROOT)})"
            )


def check_obvious_secrets(files: list[Path], errors: list[str]) -> None:
    signatures = {
        "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
        "AWS access key": re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
        "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{36,}\b"),
    }
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        for label, pattern in signatures.items():
            if pattern.search(text):
                errors.append(f"{path.relative_to(ROOT)}: possible committed {label}")


def main() -> int:
    errors: list[str] = []
    files = tracked_text_files()
    for path in files:
        check_text_hygiene(path, errors)
        if path.suffix == ".md":
            check_markdown_links(path, errors)
    check_obvious_secrets(files, errors)

    if errors:
        print("Repository lint failed:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    print(f"Repository lint passed ({len(files)} text files checked).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
