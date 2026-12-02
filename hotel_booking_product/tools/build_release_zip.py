#!/usr/bin/env python3
"""Build a source-only release archive from an explicit allowlist.

Usage:
    python tools/build_release_zip.py
    python tools/build_release_zip.py --output ../hotel_booking_product_release.zip --require-trufflehog

The allowlist is intentionally directory-and-extension based. Unlisted top-level
paths (including data/, SE/, passwords.txt, .env, backups/, and .git/) cannot
enter the package. When TruffleHog is installed, the staged allowlisted tree is
scanned before the ZIP is written. Use --require-trufflehog for CI/release jobs.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT.parent / "hotel_booking_product_release.zip"

# Explicit allowlist: do not add broad root-level globs here.
ROOT_FILES = {
    ".gitignore",
    ".env.example",
    "README.md",
    "AI_USAGE.md",
    "DEPLOYMENT.md",
    "ADMIN_SYSLOG.md",
    "GTA_VI_STYLE.md",
    "MARISOL.md",
    "MUSIC_SETUP.md",
    "PATCH_NOTES.md",
    "SECURITY_UPGRADE.md",
    "PHASE0_DISCOVERY.md",
    "SECURITY_REMEDIATION_REPORT.md",
    "requirements.txt",
    "run.py",
}
ALLOWED_DIRS = {"backend", "frontend", "tools", "tests", "docs", "seed", "src"}
ALLOWED_SUFFIXES = {
    ".py", ".sql", ".md", ".txt", ".js", ".css", ".html", ".json",
    ".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".csv", ".mp3",
    ".ogg", ".wav", ".m4a", ".woff", ".woff2", ".ttf", ".otf",
}
NEVER_INCLUDE_PARTS = {
    ".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "node_modules", ".venv", "venv", "backups", "data", "SE",
}
NEVER_INCLUDE_SUFFIXES = {".pyc", ".pyo", ".db", ".sqlite", ".sqlite3", ".wal", ".shm", ".bak"}


def selected_files():
    chosen = []
    for name in sorted(ROOT_FILES):
        path = ROOT / name
        if path.is_file():
            chosen.append(path)
    for dirname in sorted(ALLOWED_DIRS):
        base = ROOT / dirname
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            relative_parts = path.relative_to(ROOT).parts
            if any(part in NEVER_INCLUDE_PARTS for part in relative_parts):
                continue
            if path.suffix.lower() in NEVER_INCLUDE_SUFFIXES:
                continue
            if path.suffix.lower() not in ALLOWED_SUFFIXES:
                continue
            chosen.append(path)
    return sorted(set(chosen), key=lambda p: p.relative_to(ROOT).as_posix())


def stage_files(staging: Path, files):
    for source in files:
        relative = source.relative_to(ROOT)
        target = staging / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    manifest = [
        "Hotel Booking System — allowlisted release manifest",
        "",
        "Included files are selected only from ROOT_FILES and ALLOWED_DIRS in tools/build_release_zip.py.",
        "Excluded by design: passwords.txt, .env files except the safe .env.example template, data/, database files, backups/, SE/, .git/, caches, and virtual environments.",
        "",
        "Files:",
        *[f"- {p.relative_to(ROOT).as_posix()}" for p in files],
    ]
    (staging / "RELEASE_MANIFEST.txt").write_text("\n".join(manifest) + "\n", encoding="utf-8")


def scan_with_trufflehog(staging: Path, required: bool):
    executable = shutil.which("trufflehog")
    if not executable:
        message = "TruffleHog is not installed; the staged release was NOT secret-scanned."
        if required:
            raise RuntimeError(message + " Install TruffleHog and rerun with --require-trufflehog.")
        print("WARNING: " + message, file=sys.stderr)
        return False
    command = [executable, "filesystem", str(staging), "--only-verified"]
    result = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    print(result.stdout)
    if result.returncode != 0:
        raise RuntimeError(f"TruffleHog reported findings or failed (exit {result.returncode}); ZIP was not written.")
    return True


def build(output: Path, require_trufflehog: bool):
    files = selected_files()
    if not files:
        raise RuntimeError("Allowlist selected no files; refusing to create an empty release.")
    with tempfile.TemporaryDirectory(prefix="hotel-release-") as temporary:
        staging = Path(temporary) / "staged"
        staging.mkdir()
        stage_files(staging, files)
        scanned = scan_with_trufflehog(staging, require_trufflehog)
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary_zip = output.with_suffix(output.suffix + ".tmp")
        if temporary_zip.exists():
            temporary_zip.unlink()
        with zipfile.ZipFile(temporary_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in sorted(staging.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(staging).as_posix())
        temporary_zip.replace(output)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    print(f"Release ZIP: {output}")
    print(f"Included source files: {len(files)} (+ RELEASE_MANIFEST.txt)")
    print(f"TruffleHog scan: {'zero verified findings' if scanned else 'NOT RUN'}")
    print(f"SHA-256: {digest}")
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--require-trufflehog", action="store_true",
                        help="fail instead of packaging when TruffleHog is unavailable")
    args = parser.parse_args(argv)
    try:
        build(args.output.resolve(), args.require_trufflehog)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
