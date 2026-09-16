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

    def email_config(self):
        return haldor2ics.EmailConfig(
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

    def test_public_status_hides_tokens_ids_and_message_counts(self):
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "state.json"
            with patch.object(haldor2ics, "STATE_FILE", state_file):
                state = haldor2ics.State("private-token")
                state.update(
                    seen_notification_ids=["private-notification-id"],
                    unread_messages={"private-student-id": 3},
                )
                public = state.public()
        rendered = str(public)
        self.assertNotIn("private-token", rendered)
        self.assertNotIn("private-notification-id", rendered)
        self.assertNotIn("private-student-id", rendered)
        self.assertEqual(public["email_checks"]["messages"]["status"], "not_run")

    def test_http_log_does_not_include_secret_path(self):
        class App:
            config = self.config()

        handler = object.__new__(haldor2ics.handler_for(App()))
        handler.command = "GET"
        with self.assertLogs(level=logging.INFO) as captured:
            handler.log_message('%s %s %s', "GET /calendar/very-secret.ics HTTP/1.1", "200", "-")
        self.assertNotIn("very-secret", " ".join(captured.output))

    def test_email_alert_threshold_and_recovery(self):
        email = self.email_config()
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

    def test_content_email_requires_smtp_configuration(self):
        environment = {
            "HALDOR_REFRESH_TOKEN": "token",
            "HALDOR_STUDENT_IDS": "student",
            "CALENDAR_SECRET": "a" * 32,
            "SMTP_HOST": "",
            "SMTP_TO": "",
            "CONTENT_EMAIL_ENABLED": "true",
        }
        with patch.dict(os.environ, environment, clear=True):
            with self.assertRaisesRegex(ValueError, "SMTP_HOST and SMTP_TO"):
                haldor2ics.Config.from_environment()

    def test_content_interval_has_five_minute_lower_bound(self):
        environment = {
            "HALDOR_REFRESH_TOKEN": "token",
            "HALDOR_STUDENT_IDS": "student",
            "CALENDAR_SECRET": "a" * 32,
            "CONTENT_INTERVAL_MINUTES": "1",
        }
        with patch.dict(os.environ, environment, clear=True):
            with self.assertRaisesRegex(ValueError, "CONTENT_INTERVAL_MINUTES must be between 5 and 1440"):
                haldor2ics.Config.from_environment()

    def test_post_email_uses_post_id_content_but_never_attachment_url(self):
        subject, body = haldor2ics.post_email({
            "id": 42,
            "title": "Veckobrev",
            "author": "Lärare",
            "published": "2026-09-16T08:44:08",
            "abbreviatedDescription": "Information till vårdnadshavare",
            "important": True,
            "associatedFiles": [{"name": "brev.pdf", "url": "https://example.invalid/private"}],
        })
        self.assertEqual(subject, "Haldor: Veckobrev")
        self.assertIn("Viktigt: Ja", body)
        self.assertIn("brev.pdf", body)
        self.assertNotIn("https://example.invalid/private", body)

    def test_verified_notification_endpoints_include_student_id(self):
        with patch.object(haldor2ics, "request_json", side_effect=[[], {"notificationsPerStudent": []}]) as request:
            self.assertEqual(haldor2ics.fetch_notifications("access", "student 1"), [])
            haldor2ics.fetch_unread_summary("access", "student 1")
        self.assertEqual(
            request.call_args_list[0].args[0],
            "https://vhapi.haldor.se/api/notifications?studentId=student+1",
        )
        self.assertEqual(
            request.call_args_list[1].args[0],
            "https://vhapi.haldor.se/api/notifications?status=unread&studentId=student+1",
        )

    def test_notification_email_uses_text_and_safe_relative_link(self):
        subject, body = haldor2ics.notification_email({
            "id": 43728696,
            "notificationText": "Du har ett nytt möte",
            "referenceType": "MEETING_INSTANCE",
            "referenceUrl": "/meetings/35227/instance/387111",
            "studentId": "private-student-id",
            "created": "2026-08-20T12:56:07.903",
        })
        self.assertEqual(subject, "Haldor: Du har ett nytt möte")
        self.assertIn("https://vh.haldor.se/meetings/35227/instance/387111", body)
        self.assertNotIn("private-student-id", body)

    def test_email_subject_removes_newlines(self):
        subject, _ = haldor2ics.notification_email({"notificationText": "Rad ett\r\nRad två"})
        self.assertEqual(subject, "Haldor: Rad ett Rad två")

    def test_unread_message_count_prefers_matching_student(self):
        summary = {
            "conversations": 9,
            "notificationsPerStudent": [
                {"studentId": "student-1", "unreadMessages": 2},
                {"studentId": "student-2", "unreadMessages": 4},
            ],
        }
        self.assertEqual(haldor2ics.unread_messages_for(summary, "student-1"), 2)

    def test_events_are_baselined_then_emailed_once(self):
        old = {"id": 1, "notificationText": "Gammal händelse", "showToRecipient": True}
        new = {"id": 2, "notificationText": "Ny händelse", "showToRecipient": True}
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "state.json"
            with patch.object(haldor2ics, "STATE_FILE", state_file):
                app = haldor2ics.Application(replace(
                    self.config(), email=self.email_config(), content_email_enabled=True
                ))
                with patch.object(haldor2ics, "fetch_notifications", return_value=[old]) as fetch, patch.object(
                    haldor2ics, "send_email"
                ) as send:
                    app.sync_notifications("access")
                    send.assert_not_called()
                    fetch.return_value = [new, old]
                    app.sync_notifications("access")
                    app.sync_notifications("access")
                    self.assertEqual(send.call_count, 1)

    def test_unread_message_increase_sends_one_generic_email(self):
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "state.json"
            with patch.object(haldor2ics, "STATE_FILE", state_file):
                app = haldor2ics.Application(replace(
                    self.config(), email=self.email_config(), content_email_enabled=True
                ))
                with patch.object(haldor2ics, "fetch_unread_summary") as fetch, patch.object(
                    haldor2ics, "send_email"
                ) as send:
                    fetch.return_value = {"notificationsPerStudent": [{"studentId": "student-1", "unreadMessages": 0}]}
                    app.sync_messages("access")
                    send.assert_not_called()
                    fetch.return_value = {"notificationsPerStudent": [{"studentId": "student-1", "unreadMessages": 1}]}
                    app.sync_messages("access")
                    app.sync_messages("access")
                    self.assertEqual(send.call_count, 1)
                    self.assertEqual(send.call_args.args[0], self.email_config())
                    self.assertEqual(send.call_args.args[1], "Haldor: nytt meddelande")

    def test_access_token_is_reused_between_content_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "state.json"
            with patch.object(haldor2ics, "STATE_FILE", state_file), patch.object(
                haldor2ics, "refresh_access_token", return_value=("access", "rotated", 3600)
            ) as refresh:
                app = haldor2ics.Application(self.config())
                self.assertEqual(app.access_token(), "access")
                self.assertEqual(app.access_token(), "access")
                self.assertEqual(refresh.call_count, 1)
                app.access_token(force_refresh=True)
                self.assertEqual(refresh.call_count, 2)

    def test_content_only_cycle_does_not_refresh_calendar(self):
        with tempfile.TemporaryDirectory() as directory:
            state_file = Path(directory) / "state.json"
            with patch.object(haldor2ics, "STATE_FILE", state_file):
                app = haldor2ics.Application(replace(
                    self.config(), email=self.email_config(), content_email_enabled=True
                ))
                with patch.object(app, "access_token", return_value="access"), patch.object(
                    app, "sync_calendar"
                ) as calendar, patch.object(app, "sync_posts") as posts, patch.object(
                    app, "sync_notifications"
                ) as notifications, patch.object(app, "sync_messages") as messages:
                    app.sync(calendar=False, content=True)
                calendar.assert_not_called()
                posts.assert_called_once_with("access")
                notifications.assert_called_once_with("access")
                messages.assert_called_once_with("access")


if __name__ == "__main__":
    unittest.main()
