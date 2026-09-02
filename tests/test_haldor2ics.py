import os
import hashlib
import tempfile
import unittest
import logging
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import haldor2ics


class CalendarTests(unittest.TestCase):
    def config(self):
        return haldor2ics.Config(
            initial_refresh_token="test-token",
            student_ids=("student-1",),
            calendar_secret="a" * 32,
            calendar_name="Barnets schema",
            haldor_tz=ZoneInfo("UTC"),
            sync_minutes=30,
            days_back=14,
            days_forward=90,
            chunk_days=7,
        )

    def test_calendar_maps_common_fields_and_is_stable(self):
        payload = [{
            "id": "lesson-42",
            "title": "Idrott, hälsa",
            "startTime": "2026-08-31T10:00:00+02:00",
            "endTime": "2026-08-31T11:00:00+02:00",
            "room": {"name": "Id-hall"},
        }]
        first, count = haldor2ics.make_calendar(
            [("student-1", payload)], self.config(), datetime(2026, 8, 31, tzinfo=timezone.utc)
        )
        changed = [dict(payload[0], startTime="2026-08-31T10:30:00+02:00")]
        second, _ = haldor2ics.make_calendar(
            [("student-1", changed)], self.config(), datetime(2026, 8, 31, tzinfo=timezone.utc)
        )
        self.assertEqual(count, 1)
        self.assertIn("SUMMARY:Idrott\\, hälsa", first)
        self.assertIn("LOCATION:Id-hall", first)
        self.assertIn("DTSTART:20260831T080000Z", first)
        uid_first = next(line for line in first.splitlines() if line.startswith("UID:"))
        uid_second = next(line for line in second.splitlines() if line.startswith("UID:"))
        self.assertEqual(uid_first, uid_second)

    def test_nested_response_and_case_insensitive_keys(self):
        response = {"data": {"items": [{
            "ID": "1", "Name": "Matematik", "Start": "2026-09-01T08:00:00", "End": "2026-09-01T09:00:00"
        }]}}
        events = list(haldor2ics.candidate_events(response))
        self.assertEqual(len(events), 1)

    def test_verified_haldor_start_and_length_format(self):
        payload = [{
            "title": "Idrott och hälsa",
            "startTime": "2026-09-02T09:45:00",
            "length": 50,
            "room": "Id-hall",
        }]
        calendar, count = haldor2ics.make_calendar(
            [("student-1", payload)], self.config(), datetime(2026, 8, 31, tzinfo=timezone.utc)
        )
        self.assertEqual(count, 1)
        self.assertIn("DTSTART:20260902T094500Z", calendar)
        self.assertIn("DTEND:20260902T103500Z", calendar)
        self.assertIn("LOCATION:Id-hall", calendar)

    def test_date_chunks_have_no_gaps(self):
        chunks = list(haldor2ics.date_chunks(date(2026, 8, 31), date(2026, 9, 10), 7))
        self.assertEqual(chunks, [
            (date(2026, 8, 31), date(2026, 9, 6)),
            (date(2026, 9, 7), date(2026, 9, 10)),
        ])

    def test_saved_rotated_token_wins_over_environment_token(self):
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "state.json"
            fingerprint = hashlib.sha256(b"old-compose-token").hexdigest()
            state_file.write_text(
                '{"refresh_token":"rotated","bootstrap_token_fingerprint":"' + fingerprint + '"}',
                encoding="utf-8",
            )
            with patch.object(haldor2ics, "STATE_FILE", state_file):
                state = haldor2ics.State("old-compose-token")
            self.assertEqual(state.token(), "rotated")

    def test_changed_environment_token_replaces_stale_saved_chain(self):
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "state.json"
            old_fingerprint = hashlib.sha256(b"old-bootstrap").hexdigest()
            state_file.write_text(
                '{"refresh_token":"old-rotated","bootstrap_token_fingerprint":"' + old_fingerprint + '"}',
                encoding="utf-8",
            )
            with patch.object(haldor2ics, "STATE_FILE", state_file):
                state = haldor2ics.State("new-bootstrap")
            self.assertEqual(state.token(), "new-bootstrap")

    def test_http_log_does_not_include_secret_path(self):
        class App:
            config = self.config()

        handler = object.__new__(haldor2ics.handler_for(App()))
        handler.command = "GET"
        with self.assertLogs(level=logging.INFO) as captured:
            handler.log_message('%s %s %s', "GET /calendar/very-secret.ics HTTP/1.1", "200", "-")
        self.assertNotIn("very-secret", " ".join(captured.output))

    def test_email_alert_threshold_and_recovery(self):
        email = haldor2ics.EmailConfig(
            host="smtp.example.com",
            port=587,
            username="sender@example.com",
            password="secret",
            sender="sender@example.com",
            recipient="recipient@example.com",
            starttls=True,
            ssl=False,
            failure_threshold=2,
            cooldown_minutes=360,
            notify_recovery=True,
        )
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "state.json"
            with patch.object(haldor2ics, "STATE_FILE", state_file):
                app = haldor2ics.Application(replace(self.config(), email=email))
                app.state.update(consecutive_failures=1)
                with patch.object(app, "notify", return_value=True) as notify:
                    app.handle_failure_alert()
                    notify.assert_not_called()
                    app.state.update(consecutive_failures=2)
                    app.handle_failure_alert()
                    self.assertEqual(notify.call_count, 1)
                    self.assertTrue(app.state.get("alert_active"))
                    app.handle_failure_alert()
                    self.assertEqual(notify.call_count, 1)
                    app.handle_recovery_alert(2)
                    self.assertEqual(notify.call_count, 2)
                    self.assertFalse(app.state.get("alert_active"))

    def test_email_is_disabled_when_smtp_variables_are_empty(self):
        environment = {
            "HALDOR_REFRESH_TOKEN": "token",
            "HALDOR_STUDENT_IDS": "student",
            "CALENDAR_SECRET": "a" * 32,
            "SMTP_HOST": "",
            "SMTP_TO": "",
        }
        with patch.dict(os.environ, environment, clear=True):
            self.assertIsNone(haldor2ics.Config.from_environment().email)


if __name__ == "__main__":
    unittest.main()
