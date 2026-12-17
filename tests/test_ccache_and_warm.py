from __future__ import annotations

import contextlib
import io
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from http import HTTPStatus
from unittest import mock

from meshtastic_builder import worker
from meshtastic_builder.app import MeshtasticBuilderHandler
from meshtastic_builder.build_failures import CODE_COMPILE_ERROR, BuildFailure
from meshtastic_builder.build_list import build_list
from meshtastic_builder.builder import BuildArtifact, parse_ccache_stats
from meshtastic_builder.config import load_config
from meshtastic_builder.db import (
    build_stats,
    connection,
    create_build_request,
    get_build_by_token,
    initialize_database,
    upsert_warm_mark,
)

ROOT = Path(__file__).resolve().parents[1]
CCACHE_FIXTURES = ROOT / "tests" / "fixtures" / "ccache"
SHA_A = "65961e2cd524f1746e855357c1991a9d3f639892"


def temp_config(tmp_path: Path):
    return replace(
        load_config(),
        root_dir=ROOT,
        data_dir=tmp_path,
        db_path=tmp_path / "test.sqlite",
        artifact_dir=tmp_path / "artifacts",
        job_dir=tmp_path / "jobs",
        cache_dir=tmp_path / "cache",
    )


class RecordingHandler(MeshtasticBuilderHandler):
    def __init__(self, config):  # noqa: D107
        self.config = config
        self.status = None
        self.payload = None
        self.headers_sent = {}

    def json_response(self, payload, status=HTTPStatus.OK):
        self.status = status
        self.payload = payload

    def send_response(self, code, message=None):
        self.status = code

    def send_header(self, keyword, value):
        self.headers_sent[keyword] = value

    def end_headers(self):
        return None


class CcacheMigrationTests(unittest.TestCase):
    BASE_SCHEMA = """
    CREATE TABLE firmware_versions (
      firmware_id TEXT NOT NULL DEFAULT 'meshtastic',
      tag TEXT NOT NULL,
      sha TEXT NOT NULL,
      release_name TEXT,
      published_at TEXT,
      supported INTEGER NOT NULL DEFAULT 1,
      smoke_test_status TEXT NOT NULL DEFAULT 'untested',
      last_checked_at TEXT NOT NULL,
      revoked INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY (firmware_id, tag)
    );
    CREATE TABLE build_requests (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      public_token TEXT NOT NULL UNIQUE,
      device_id TEXT NOT NULL,
      platformio_env TEXT NOT NULL,
      firmware_tag TEXT NOT NULL,
      firmware_sha TEXT NOT NULL,
      prefs_jsonc TEXT NOT NULL,
      prefs_hash TEXT NOT NULL,
      code_options TEXT,
      firmware_id TEXT NOT NULL DEFAULT 'meshtastic',
      firmware_version TEXT,
      device_label TEXT,
      status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'expired')),
      attempts INTEGER NOT NULL DEFAULT 0,
      artifact_path TEXT,
      artifact_sha256 TEXT,
      artifact_size_bytes INTEGER,
      error_message TEXT,
      error_code TEXT,
      build_log TEXT,
      worker_id TEXT,
      created_at TEXT NOT NULL,
      started_at TEXT,
      finished_at TEXT,
      expires_at TEXT
    );
    CREATE TABLE board_catalogs (
      firmware_id TEXT NOT NULL,
      sha TEXT NOT NULL,
      devices_json TEXT NOT NULL,
      created_at TEXT NOT NULL,
      PRIMARY KEY (firmware_id, sha)
    );
    """

    def test_migration_adds_ccache_columns_and_warm_marks_preserving_rows_and_runs_twice(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = temp_config(Path(tmp))
            config.db_path.parent.mkdir(parents=True, exist_ok=True)
            token = "legacy_token_" + ("x" * 31)
            conn = sqlite3.connect(config.db_path)
            conn.executescript(self.BASE_SCHEMA)
            conn.execute(
                """
                INSERT INTO build_requests
                  (public_token, device_id, platformio_env, firmware_tag, firmware_sha,
                   prefs_jsonc, prefs_hash, status, created_at)
                VALUES (?, 'tbeam', 'tbeam', 'v2.8.3.65961e2', ?, '{}', 'h', 'succeeded', '2026-12-01T00:00:00+00:00')
                """,
                (token, SHA_A),
            )
            conn.commit()
            conn.close()

            initialize_database(config)
            initialize_database(config)

            with connection(config) as db:
                cols = {row["name"] for row in db.execute("PRAGMA table_info(build_requests)").fetchall()}
                tables = {
                    row["name"]
                    for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
                }
            self.assertIn("ccache_hits", cols)
            self.assertIn("ccache_total", cols)
            self.assertIn("warm_marks", tables)

            migrated = get_build_by_token(config, token)
            self.assertIsNotNone(migrated)
            self.assertEqual(migrated["device_id"], "tbeam")
            self.assertEqual(migrated["status"], "succeeded")
            self.assertIsNone(migrated["ccache_hits"])
            self.assertIsNone(migrated["ccache_total"])


class CcacheParsingAndWorkerTests(unittest.TestCase):
    def test_parses_real_warm_cold_and_missing_ccache_blocks(self):
        warm_log = (CCACHE_FIXTURES / "warm-tbeam-high-hits.txt").read_text(encoding="utf-8")
        cold_log = (CCACHE_FIXTURES / "cold-tbeam-low-hits.txt").read_text(encoding="utf-8")
        no_block_log = (CCACHE_FIXTURES / "no-ccache-block.txt").read_text(encoding="utf-8")

        self.assertEqual(parse_ccache_stats(warm_log), (2768, 2784))
        self.assertEqual(parse_ccache_stats(cold_log), (1, 2784))
        self.assertEqual(parse_ccache_stats(no_block_log), (None, None))
        self.assertEqual(
            parse_ccache_stats("Compiler cache for this build:\n  Hits: garbled / nope\n"),
            (None, None),
        )
        self.assertEqual(
            parse_ccache_stats("Compiler cache for this build:\n  Hits: 0 / 753 (0.00%)\n"),
            (0, 753),
        )

    def test_worker_stores_ccache_on_succeeded_builds_only_and_api_serves_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = temp_config(Path(tmp))
            initialize_database(config)
            config.artifact_dir.mkdir(parents=True, exist_ok=True)
            warm_log = (CCACHE_FIXTURES / "warm-tbeam-high-hits.txt").read_text(encoding="utf-8")
            no_block_log = (CCACHE_FIXTURES / "no-ccache-block.txt").read_text(encoding="utf-8")

            b_warm = create_build_request(
                config,
                device_id="tbeam",
                platformio_env="tbeam",
                firmware_tag="v2.8.3.65961e2",
                firmware_sha=SHA_A,
                prefs_jsonc="{}\n",
            )
            b_none = create_build_request(
                config,
                device_id="tbeam",
                platformio_env="tbeam",
                firmware_tag="v2.8.3.65961e2",
                firmware_sha=SHA_A,
                prefs_jsonc="{}\n",
            )
            b_fail = create_build_request(
                config,
                device_id="tbeam",
                platformio_env="tbeam",
                firmware_tag="v2.8.3.65961e2",
                firmware_sha=SHA_A,
                prefs_jsonc="{}\n",
            )

            zip_path = config.artifact_dir / "dummy.zip"
            zip_path.write_bytes(b"zip")

            with mock.patch.object(
                worker,
                "run_build",
                side_effect=[
                    BuildArtifact(path=zip_path, sha256="aa", size_bytes=3, log=warm_log),
                    BuildArtifact(path=zip_path, sha256="bb", size_bytes=3, log=no_block_log),
                    BuildFailure(CODE_COMPILE_ERROR, phase="compile", detail="boom", log=warm_log),
                ],
            ):
                self.assertTrue(worker.process_one(config, "w1"))
                self.assertTrue(worker.process_one(config, "w1"))
                self.assertTrue(worker.process_one(config, "w1"))

            stored_warm = get_build_by_token(config, b_warm["public_token"])
            stored_none = get_build_by_token(config, b_none["public_token"])
            stored_fail = get_build_by_token(config, b_fail["public_token"])
            self.assertEqual((stored_warm["ccache_hits"], stored_warm["ccache_total"]), (2768, 2784))
            self.assertEqual((stored_none["ccache_hits"], stored_none["ccache_total"]), (None, None))
            self.assertEqual((stored_fail["ccache_hits"], stored_fail["ccache_total"]), (None, None))

            # GET /api/builds/<token> exposes cacheHits and cacheTotal.
            for token, expected in (
                (b_warm["public_token"], (2768, 2784)),
                (b_none["public_token"], (None, None)),
                (b_fail["public_token"], (None, None)),
            ):
                handler = RecordingHandler(config)
                handler.path = f"/api/builds/{token}"
                handler.do_GET()
                self.assertEqual(handler.status, HTTPStatus.OK)
                self.assertEqual(
                    (handler.payload["build"]["cacheHits"], handler.payload["build"]["cacheTotal"]),
                    expected,
                )

            # /builds privacy whitelist is untouched.
            for item in build_list(config):
                self.assertEqual(
                    set(item),
                    {"createdAt", "firmware", "version", "board", "options", "status", "reason"},
                )

    def test_ccache_parsing_error_never_fails_a_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = temp_config(Path(tmp))
            initialize_database(config)
            config.artifact_dir.mkdir(parents=True, exist_ok=True)
            warm_log = (CCACHE_FIXTURES / "warm-tbeam-high-hits.txt").read_text(encoding="utf-8")
            secret_log = warm_log + "\n-DUSERPREFS_NETWORK_WIFI_PSK=\\\"hunter2\\\"\n"
            row = create_build_request(
                config,
                device_id="tbeam",
                platformio_env="tbeam",
                firmware_tag="v2.8.3.65961e2",
                firmware_sha=SHA_A,
                prefs_jsonc='{"USERPREFS_NETWORK_WIFI_PSK": "hunter2"}\n',
            )
            zip_path = config.artifact_dir / "dummy.zip"
            zip_path.write_bytes(b"zip")

            stdout = io.StringIO()
            with (
                mock.patch.object(
                    worker,
                    "run_build",
                    return_value=BuildArtifact(path=zip_path, sha256="cc", size_bytes=3, log=secret_log),
                ),
                mock.patch.object(
                    worker,
                    "parse_ccache_stats",
                    side_effect=ValueError("cannot parse: -DUSERPREFS_NETWORK_WIFI_PSK=hunter2"),
                ),
                contextlib.redirect_stdout(stdout),
            ):
                self.assertTrue(worker.process_one(config, "w1"))

            stored = get_build_by_token(config, row["public_token"])
            self.assertEqual(stored["status"], "succeeded")
            self.assertEqual(stored["artifact_path"], str(zip_path))
            self.assertEqual(stored["artifact_sha256"], "cc")
            self.assertIsNone(stored["error_code"])
            self.assertIsNone(stored["ccache_hits"])
            self.assertIsNone(stored["ccache_total"])

            # One line about it, naming neither the log nor the prefs.
            output = stdout.getvalue()
            ccache_lines = [line for line in output.splitlines() if "ccache" in line]
            self.assertEqual(len(ccache_lines), 1, output)
            self.assertIn("ValueError", ccache_lines[0])
            self.assertNotIn("hunter2", output)
            self.assertNotIn("USERPREFS", output)


class MarkWarmCliTests(unittest.TestCase):
    def _run_cli(self, config, *args: str) -> subprocess.CompletedProcess[str]:
        env = {
            **os.environ,
            "MB_DATA_DIR": str(config.data_dir),
            "MB_DB_PATH": str(config.db_path),
            "MB_ARTIFACT_DIR": str(config.artifact_dir),
            "MB_JOB_DIR": str(config.job_dir),
            "MB_CACHE_DIR": str(config.cache_dir),
        }
        return subprocess.run(
            [sys.executable, "-B", "-m", "meshtastic_builder", "mark-warm", *args],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_mark_warm_validates_upserts_creates_no_build_row_and_keeps_health_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = temp_config(Path(tmp))
            initialize_database(config)

            health_before = RecordingHandler(config)
            health_before.serve_health()
            stats_before = build_stats(config)

            # Invalid inputs exit non-zero with a message and store nothing.
            invalid_cases = [
                ("unknown-fw", SHA_A, "tbeam"),
                ("meshtastic", "abc123", "tbeam"),
                ("meshtastic", "g" * 40, "tbeam"),
                ("meshtastic", "a" * 39, "tbeam"),
                ("meshtastic", SHA_A, "bad/env"),
                ("meshtastic", SHA_A, "bad env"),
            ]
            for fw, sha, env_name in invalid_cases:
                with self.subTest(fw=fw, sha=sha, env=env_name):
                    proc = self._run_cli(config, fw, sha, env_name)
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertTrue((proc.stderr or proc.stdout).strip())

            with connection(config) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM warm_marks").fetchone()[0], 0)

            # Valid mark via CLI succeeds.
            ok = self._run_cli(config, "meshtastic", SHA_A, "nrf52_promicro_diy_tcxo")
            self.assertEqual(ok.returncode, 0, ok.stderr)

            # Upsert updates marked_at without duplicating the row.
            first = upsert_warm_mark(
                config, "jentastic", SHA_A, "heltec-v4", marked_at="2026-12-10T10:00:00+00:00"
            )
            second = upsert_warm_mark(
                config, "jentastic", SHA_A, "heltec-v4", marked_at="2026-12-17T12:00:00+00:00"
            )
            self.assertEqual(first["marked_at"], "2026-12-10T10:00:00+00:00")
            self.assertEqual(second["marked_at"], "2026-12-17T12:00:00+00:00")

            with connection(config) as conn:
                warm_count = conn.execute("SELECT COUNT(*) FROM warm_marks").fetchone()[0]
                build_count = conn.execute("SELECT COUNT(*) FROM build_requests").fetchone()[0]
            self.assertEqual(warm_count, 2)
            self.assertEqual(build_count, 0)

            # /api/health is completely unchanged.
            health_after = RecordingHandler(config)
            health_after.serve_health()
            self.assertEqual(health_after.status, HTTPStatus.OK)
            self.assertEqual(health_after.payload, health_before.payload)
            self.assertEqual(build_stats(config), stats_before)


if __name__ == "__main__":
    unittest.main()
