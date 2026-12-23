"""Offline unit and integration test suite for Leitungsmonitor (`python3 -m unittest -v`)."""

from __future__ import annotations

import errno
import gzip
import io
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from contextlib import closing
from unittest.mock import MagicMock, Mock, patch

import monitor as m


class MonitorTests(unittest.TestCase):
    @patch("monitor.command")
    def test_dns_parsing_and_canonical_sorting(self, cmd: Mock) -> None:
        # Round-robin / unnormalized IPv6 records should be deduplicated, canonicalized, and sorted.
        cmd.return_value = (
            ";; status: NOERROR,\n"
            ";example.de. IN AAAA\n"
            "example.de. 60 IN AAAA 2001:DB8::2\n"
            "example.de. 60 IN AAAA 2001:0db8:0:0::1\n"
            "example.de. 60 IN AAAA 2001:db8::2\n"
            ";; Query time: 12 msec"
        )
        self.assertEqual(m.dns("::1"), ["OK", 12, None, "2001:db8::1 2001:db8::2"])

        for code in ("SERVFAIL", "NXDOMAIN", "REFUSED"):
            cmd.return_value = f";; status: {code},"
            self.assertEqual(m.dns("::1")[0], code)

        cmd.return_value = ";; status: NOERROR,"
        self.assertEqual(m.dns("::1")[0], "Kein AAAA")

    @patch("monitor.command")
    def test_ping_loss_duplicates_and_errors(self, cmd: Mock) -> None:
        cmd.return_value = "time=10.0 ms\ntime=11.0 ms\ntime=12.0 ms"
        self.assertEqual(m.ping("1.1.1.1"), ["OK", 11.0, 0, ""])

        cmd.return_value = "time=10.4 ms\ntime=12.6 ms"
        self.assertEqual(m.ping("::1"), ["Verlust", 11.5, 33, ""])

        # Duplicate ICMP replies ("(DUP!)") must not mask genuine packet loss.
        cmd.return_value = "time=10.0 ms\ntime=10.1 ms (DUP!)\ntime=12.0 ms"
        self.assertEqual(m.ping("1.1.1.1"), ["Verlust", 11.0, 33, ""])

        for err_output in (
            "Operation not permitted",
            "ping6: nodename nor servname provided, or not known",
            "ping6: invalid option -- X",
        ):
            cmd.return_value = err_output
            self.assertEqual(m.ping("::1")[0], "Messfehler")

        cmd.return_value = "connect: Network is unreachable"
        self.assertEqual(m.ping("::1"), ["Keine Route", None, None, ""])

        cmd.return_value = "timeout"
        self.assertEqual(m.ping("::1"), ["Timeout", None, 100, ""])

    def test_ping_args_platform_compatibility(self) -> None:
        # macOS BSD ping6 must NOT pass -W (which means ICMPv6 Node Info query on darwin).
        darwin_v6 = m._ping_args("2606:4700:4700::1111", platform="darwin")
        self.assertEqual(darwin_v6[0], "ping6")
        self.assertNotIn("-W", darwin_v6)

        darwin_v4 = m._ping_args("1.1.1.1", platform="darwin")
        self.assertEqual(darwin_v4[0], "ping")
        self.assertIn("-W", darwin_v4)
        self.assertIn("1500", darwin_v4)

        linux_v6 = m._ping_args("2606:4700:4700::1111", platform="linux")
        self.assertEqual(linux_v6[0], "ping")
        self.assertIn("-W", linux_v6)
        self.assertIn("2", linux_v6)

    def test_config_and_webhook_validators(self) -> None:
        self.assertEqual(m._validate_hostname(" b-vulk.bsr.telefonica.de. "), "b-vulk.bsr.telefonica.de")
        for invalid_host in ("", "-flag.de", "bad..host.de", "bad-.de", "a" * 254):
            with self.assertRaises(ValueError):
                m._validate_hostname(invalid_host)

        self.assertEqual(m._validate_ip(" 2a01:c30:0:0::531 ", "DNS1"), "2a01:c30::531")
        with self.assertRaises(ValueError):
            m._validate_ip("not-an-ip", "ROUTER")

        self.assertEqual(m._validate_webhook_url(""), "")
        self.assertEqual(
            m._validate_webhook_url(" https://ntfy.sh/leitungsmonitor "),
            "https://ntfy.sh/leitungsmonitor",
        )
        for bad_url in ("file:///etc/passwd", "ftp://example.com/hook", "https://", "javascript:alert(1)"):
            with self.assertRaises(ValueError):
                m._validate_webhook_url(bad_url)

    def test_sample_ipv6_socket_classification(self) -> None:
        with patch("socket.socket") as sock_cls:
            sock = sock_cls.return_value.__enter__.return_value
            sock.connect.side_effect = OSError(errno.ENETUNREACH, "Network is unreachable")
            self.assertEqual(m.sample(2), ["Keine Route", None, None, ""])

            sock.connect.side_effect = PermissionError("Operation not permitted")
            self.assertEqual(m.sample(2), ["Messfehler", None, None, ""])

            # File descriptor exhaustion must be reported as Messfehler, not Keine Route.
            sock.connect.side_effect = OSError(errno.EMFILE, "Too many open files")
            self.assertEqual(m.sample(2), ["Messfehler", None, None, ""])

    def test_command_timeout_flushes_stdout_and_missing_binary(self) -> None:
        script = "import sys, time; sys.stdout.write('time=9.5 ms\\n'); sys.stdout.flush(); time.sleep(5)"
        out = m.command([sys.executable, "-c", script], timeout=0.3)
        self.assertIn("time=9.5 ms", out)
        self.assertTrue(out.endswith(" timeout"))

        missing = m.command(["/nonexistent-leitungsmonitor-binary"])
        self.assertEqual(m.issue(missing), "Messfehler")

    def test_csv_formula_injection_protection(self) -> None:
        poisoned = [[1700000000, [
            ["=CMD|' /C calc'!A0", 1, 0, ""],
            ["+SUM(1,1)", 2, 0, ""],
            ["-2+3", 3, 0, ""],
            ["OK", 4, None, "@evil"],
            ["OK", 5, None, "2001:db8::1"],
        ]]]
        csv_text = m.export(poisoned).decode("utf-8-sig")
        self.assertIn("'=CMD|' /C calc'!A0", csv_text)
        self.assertIn("'+SUM(1,1)", csv_text)
        self.assertIn("'-2+3", csv_text)
        self.assertIn("'@evil", csv_text)
        self.assertIn(";2001:db8::1", csv_text)

    def test_http_endpoints_30d_delta_metrics_and_gzip(self) -> None:
        now = int(time.time())
        t_20d = now - 20 * 86400
        t1 = now - 30
        t2 = now - 15
        sample_row = [
            m.result("OK", 1.2, 0),
            m.result("Verlust", 24.5, 33),
            m.result("OK", 13.0, 0),
            m.result("OK", 11, None, "2a01:c30::1"),
            m.result("OK", 12, None, "2a01:c30::1"),
        ]

        with tempfile.TemporaryDirectory() as d, patch.object(m, "DB", f"{d}/test.db"), patch.object(
            m, "last", t2
        ), patch.object(m, "_last_values", sample_row), patch.object(m, "_config_changed_at", 0):
            m.init_db()
            with closing(m.open_db()) as db:
                for ts in (0, t_20d, t1, t2):
                    db.execute(
                        "INSERT INTO samples VALUES(?,?)",
                        (ts, json.dumps(sample_row, separators=(",", ":"))),
                    )
                db.commit()

            for path in (
                "/",
                "/health",
                "/metrics",
                "/data?h=6",
                "/data?h=720",
                f"/data?h=6&since={t1}",
                "/messungen.csv?h=1",
            ):
                handler = Mock(path=path, headers={}, wfile=io.BytesIO())
                m.Handler.do_GET(handler)
                handler.send_response.assert_called_once_with(200)
                body = handler.wfile.getvalue()

                if path == "/":
                    self.assertIn(b"Leitungsmonitor", body)
                    self.assertIn(b"30 Tage", body)
                elif path == "/health":
                    self.assertEqual(body, str(t2).encode("ascii"))
                elif path == "/metrics":
                    text = body.decode("utf-8")
                    self.assertIn("leitungsmonitor_healthy 1", text)
                    self.assertIn('leitungsmonitor_target_degraded{index="1"', text)
                    self.assertIn("leitungsmonitor_target_loss_percent", text)
                elif path == "/data?h=6":
                    parsed = json.loads(body)
                    self.assertEqual(len(parsed["rows"]), 2)
                    self.assertEqual(parsed["total"], 2)
                elif path == "/data?h=720":
                    parsed = json.loads(body)
                    # Includes the 20-day-old sample in addition to t1 and t2
                    self.assertEqual(len(parsed["rows"]), 3)
                    self.assertEqual(parsed["total"], 3)
                elif "since=" in path:
                    parsed = json.loads(body)
                    self.assertEqual(len(parsed["rows"]), 1)
                    self.assertEqual(parsed["rows"][0][0], t2)
                    self.assertEqual(parsed["total"], 2)
                else:
                    self.assertEqual(len(body.splitlines()), 11)

            # Gzip compression for responses >= 1 KB
            gzip_handler = Mock(path="/", headers={"Accept-Encoding": "gzip, deflate"}, wfile=io.BytesIO())
            m.Handler.do_GET(gzip_handler)
            self.assertIn(b"Leitungsmonitor", gzip.decompress(gzip_handler.wfile.getvalue()))

            # HEAD request returns headers and zero body bytes
            head_handler = Mock(path="/health", headers={}, wfile=io.BytesIO())
            m.Handler.do_HEAD(head_handler)
            head_handler.send_response.assert_called_once_with(200)
            self.assertEqual(head_handler.wfile.getvalue(), b"")

            # Stale `last` returns 503 on /health
            with patch.object(m, "last", 0):
                stale_handler = Mock(path="/health", headers={}, wfile=io.BytesIO())
                m.Handler.do_GET(stale_handler)
                stale_handler.send_response.assert_called_once_with(503)

    def test_target_change_tracking_in_meta_table(self) -> None:
        now = int(time.time())
        with tempfile.TemporaryDirectory() as d, patch.object(m, "DB", f"{d}/meta.db"), patch.object(
            m, "_config_changed_at", 0
        ):
            # 1. Empty DB target change should NOT flag mismatch.
            m.init_db()
            self.assertEqual(m._config_changed_at, 0)
            with patch.object(m, "TARGETS", ["192.168.178.1", *m.TARGETS[1:]]):
                m.init_db()
                self.assertEqual(m._config_changed_at, 0)

            # 2. Populated DB target change MUST record `config_changed_at` and surface it in /data.
            with closing(m.open_db()) as db:
                db.execute(
                    "INSERT INTO samples VALUES (?,?)",
                    (now - 60, json.dumps([m.result("OK", 2)] * 5)),
                )
                db.commit()

            with patch.object(m, "TARGETS", ["192.168.178.254", *m.TARGETS[1:]]):
                with patch("sys.stderr", new=io.StringIO()):
                    m.init_db()
                self.assertGreater(m._config_changed_at, now - 60)
                payload = json.loads(m.payload_json(1, now=now + 10))
                self.assertEqual(payload["config_changed_at"], m._config_changed_at)

    def test_webhook_alert_tracker_and_offline_recovery(self) -> None:
        ok_round = [m.result("OK", 10, 0)] * 3 + [m.result("OK", 12, None, "2a01:c30::1")] * 2
        unmeasurable_round = [m.result("Keine Route")] * 5
        fail_round = [
            m.result("OK", 1, 0),
            m.result("Timeout", None, 100),
            m.result("OK", 12, 0),
            m.result("OK", 11, None, "2a01:c30::1"),
            m.result("OK", 11, None, "2a01:c30::1"),
        ]

        mock_resp = MagicMock()
        mock_resp.__enter__.return_value.status = 204

        with patch("urllib.request.urlopen", return_value=mock_resp) as mocked_open:
            tracker = m.AlertTracker("https://discord.com/api/webhooks/123/abc", threshold=2, cooldown=120)
            # Unmeasurable local setup errors must never fire ISP outage webhooks.
            tracker.observe(1000, unmeasurable_round)
            tracker.observe(1015, unmeasurable_round)
            self.assertEqual(mocked_open.call_count, 0)

            # First failure below threshold=2 does not fire yet.
            tracker.observe(1030, fail_round)
            self.assertEqual(mocked_open.call_count, 0)

            # Second consecutive failure fires Discord-formatted incident webhook.
            tracker.observe(1045, fail_round)
            self.assertEqual(mocked_open.call_count, 1)
            sent_req = mocked_open.call_args[0][0]
            self.assertIn("content", json.loads(sent_req.data.decode("utf-8")))

            # Continued failure within cooldown does not spam duplicates.
            tracker.observe(1060, fail_round)
            self.assertEqual(mocked_open.call_count, 1)

            # Recovery sends resolved webhook.
            tracker.observe(1075, ok_round)
            self.assertEqual(mocked_open.call_count, 2)

        # Simulate total internet blackout where incident POST fails offline, then recovery succeeds.
        with patch(
            "urllib.request.urlopen",
            side_effect=[urllib.error.URLError("offline"), mock_resp],
        ) as mocked_open, patch("sys.stderr", new=io.StringIO()):
            offline_tracker = m.AlertTracker("https://ntfy.sh/test-topic", threshold=1, cooldown=0)
            offline_tracker.observe(2000, fail_round)
            self.assertFalse(offline_tracker.alert_delivered)
            offline_tracker.observe(2060, ok_round)
            self.assertEqual(mocked_open.call_count, 2)
            recovery_req = mocked_open.call_args[0][0]
            self.assertIn("offline blockiert", recovery_req.data.decode("utf-8"))

    def test_collect_persists_prunes_and_stops_cleanly(self) -> None:
        stop_event = threading.Event()

        def fake_sample(idx: int) -> list[object]:
            stop_event.set()
            return m.result("OK", idx + 1, 0 if idx < 3 else None)

        with tempfile.TemporaryDirectory() as d, patch.object(m, "DB", f"{d}/collect.db"), patch.object(
            m, "_config_changed_at", 0
        ), patch("monitor.sample", side_effect=fake_sample):
            m.init_db()
            with closing(m.open_db()) as db:
                db.execute("INSERT INTO samples VALUES(?,?)", (100, "[]"))
                db.commit()

            m.collect(stop_event)
            stored = m.rows(1)
            self.assertEqual(len(stored), 1)
            self.assertEqual(len(stored[0][1]), 5)
            with closing(m.open_db()) as db:
                count = db.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
            self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()
