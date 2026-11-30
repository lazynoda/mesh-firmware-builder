import io
import json
import re
import tempfile
import unittest
from dataclasses import replace
from http import HTTPStatus
from pathlib import Path

from meshtastic_builder.app import MeshtasticBuilderHandler
from meshtastic_builder.build_list import build_list, builds_json_for_html
from meshtastic_builder.config import load_config
from meshtastic_builder.db import connection, create_build_request, initialize_database

# Values a user puts in their prefs. None of them may ever reach /builds.
SECRETS = {
    "USERPREFS_CONFIG_OWNER_LONG_NAME": "Casa de Pepe Secreta",
    "USERPREFS_CONFIG_OWNER_SHORT_NAME": "PEPE",
    "USERPREFS_NETWORK_WIFI_PSK": "wifi-psk-SECRET-1",
    "USERPREFS_MQTT_PASSWORD": "mqtt-pass-SECRET-2",
    "USERPREFS_CHANNEL_0_PSK": "{ 0x1a, 0x2b, 0x3c, 0x4d }",
}


def temp_config(tmp: Path, **changes):
    return replace(
        load_config(),
        data_dir=tmp,
        db_path=tmp / "test.sqlite",
        artifact_dir=tmp / "artifacts",
        job_dir=tmp / "jobs",
        cache_dir=tmp / "cache",
        **changes,
    )


def add_build(config, *, created_at, status="succeeded", firmware_id="meshtastic", tag="v2.8.3.65961e2",
              version="2.8.3", label="Heltec V4", env="heltec-v4", error_code=None, error_message=None):
    row = create_build_request(
        config,
        device_id="heltec-v4",
        platformio_env=env,
        firmware_tag=tag,
        firmware_sha="65961e2cd524f1746e855357c1991a9d3f639892",
        prefs_jsonc=json.dumps(SECRETS),
        firmware_id=firmware_id,
        firmware_version=version,
        device_label=label,
    )
    with connection(config) as conn:
        conn.execute(
            "UPDATE build_requests SET created_at = ?, status = ?, error_code = ?, error_message = ?,"
            " build_log = ? WHERE id = ?",
            (created_at, status, error_code, error_message, "build log " + SECRETS["USERPREFS_MQTT_PASSWORD"], row["id"]),
        )
    return row


class BuildListTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = temp_config(Path(self.tmp.name))
        initialize_database(self.config)
        self.rows = [
            add_build(self.config, created_at="2026-11-01T10:00:00+00:00"),
            add_build(self.config, created_at="2026-11-03T10:00:00+00:00", status="expired",
                      firmware_id="jentastic", tag="v2.8.105", version="2.8.105",
                      label="Heltec V4 (JenCore + RNode)", env="heltec-v4-hybrid"),
            add_build(self.config, created_at="2026-11-02T10:00:00+00:00", status="failed",
                      error_code="firmware_too_big",
                      error_message="sh: 1: " + SECRETS["USERPREFS_NETWORK_WIFI_PSK"] + ": not found"),
            add_build(self.config, created_at="2026-11-04T10:00:00+00:00", firmware_id="nodastic",
                      tag="nodastic", version="2.8.2", label="Heltec V4 (Meshtastic® UI)", env="heltec-v4-tft"),
            add_build(self.config, created_at="2026-11-05T10:00:00+00:00", status="failed", error_code="made_up_code"),
            add_build(self.config, created_at="2026-11-06T10:00:00+00:00", status="queued"),
        ]

    def tearDown(self):
        self.tmp.cleanup()

    def test_newest_first(self):
        dates = [b["createdAt"] for b in build_list(self.config)]
        self.assertEqual(dates, sorted(dates, reverse=True))
        self.assertEqual(len(dates), len(self.rows))

    def test_rows_carry_only_the_whitelisted_fields(self):
        for build in build_list(self.config):
            self.assertEqual(set(build), {"createdAt", "firmware", "version", "board", "options", "status", "reason"})

    def test_no_personal_data_or_private_link_reaches_the_list(self):
        text = json.dumps(build_list(self.config), ensure_ascii=False)
        for value in SECRETS.values():
            self.assertNotIn(value, text)
        for row in self.rows:
            self.assertNotIn(row["public_token"], text)
        self.assertNotIn("build log", text)
        self.assertNotIn("not found", text)

    def test_options_come_from_the_label_the_user_ticked(self):
        by_firmware = {b["firmware"]: b for b in build_list(self.config)}
        self.assertEqual(by_firmware["Jentastic"]["options"], ["hybrid"])
        self.assertEqual(by_firmware["Jentastic"]["board"], "Heltec V4")
        nodastic = [b for b in build_list(self.config) if b["firmware"] not in ("Jentastic",) and b["options"]]
        self.assertEqual([b["options"] for b in nodastic], [["mui"]])
        self.assertEqual(nodastic[0]["board"], "Heltec V4")

    def test_a_fork_board_named_hybrid_is_not_an_option(self):
        # Jentastic 2.8.201+ ships "<Board> Hybrid" as a board of its own: nobody ticked anything.
        add_build(self.config, created_at="2026-11-07T10:00:00+00:00", firmware_id="jentastic", tag="v2.8.201",
                  version="2.8.201", label="Heltec V4 Hybrid", env="heltec-v4-hybrid")
        newest = build_list(self.config)[0]
        self.assertEqual((newest["board"], newest["options"]), ("Heltec V4 Hybrid", []))

    def test_expired_counts_as_succeeded_and_failures_carry_only_a_known_code(self):
        builds = build_list(self.config)
        self.assertNotIn("expired", {b["status"] for b in builds})
        failed = [b for b in builds if b["status"] == "failed"]
        self.assertEqual(sorted(b["reason"] for b in failed), ["firmware_too_big", "unknown"])
        self.assertTrue(all(b["reason"] is None for b in builds if b["status"] != "failed"))

    def test_branch_builds_show_version_and_commit(self):
        nodastic = [b for b in build_list(self.config) if b["firmware"] == "Nodastic"]
        self.assertEqual(nodastic[0]["version"], "2.8.2 (65961e2)")

    def test_embedded_json_cannot_close_the_script_tag(self):
        add_build(self.config, created_at="2026-11-08T10:00:00+00:00", label="</script><b>x</b> & co")
        raw = builds_json_for_html(build_list(self.config))
        self.assertNotIn(b"<", raw)
        self.assertNotIn(b">", raw)
        self.assertEqual(json.loads(raw)[0]["board"], "</script><b>x</b> & co")


class PageHandler(MeshtasticBuilderHandler):
    def __init__(self, config):  # noqa: D107
        self.config = config
        self.wfile = io.BytesIO()
        self.status = None
        self.headers_sent = {}
        self.payload = None

    def send_response(self, code, message=None):
        self.status = code

    def send_header(self, keyword, value):
        self.headers_sent[keyword] = value

    def end_headers(self):
        return None

    def json_response(self, payload, status=HTTPStatus.OK):
        self.status = status
        self.payload = payload

    def get(self, path):
        self.path = path
        self.handle_get_like(send_body=True)
        return self


class BuildListPageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_off_by_default(self):
        self.assertFalse(load_config().build_list_enabled)
        handler = PageHandler(temp_config(self.tmp_path)).get("/builds")
        self.assertEqual(handler.status, HTTPStatus.NOT_FOUND)

    def test_the_template_is_never_served_raw(self):
        config = temp_config(self.tmp_path, build_list_enabled=True)
        handler = PageHandler(config).get("/static/builds.html")
        self.assertEqual(handler.status, HTTPStatus.NOT_FOUND)

    def test_enabled_page_embeds_the_list_and_is_never_cached(self):
        config = temp_config(self.tmp_path, build_list_enabled=True)
        initialize_database(config)
        add_build(config, created_at="2026-11-01T10:00:00+00:00")
        handler = PageHandler(config).get("/builds")
        body = handler.wfile.getvalue()
        self.assertEqual(handler.status, HTTPStatus.OK)
        self.assertEqual(handler.headers_sent["Cache-Control"], "no-store")
        self.assertEqual(int(handler.headers_sent["Content-Length"]), len(body))
        self.assertNotIn(b"__MB_BUILDS_JSON__", body)
        self.assertNotIn(b"__MB_VERSION__", body)
        data = re.search(rb'<script id="buildsData" type="application/json">(.*?)</script>', body, re.S).group(1)
        self.assertEqual(json.loads(data)[0]["board"], "Heltec V4")
        for value in SECRETS.values():
            self.assertNotIn(value.encode(), body)


if __name__ == "__main__":
    unittest.main()
