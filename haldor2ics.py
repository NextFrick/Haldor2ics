"""Small, dependency-free Haldor guardian schedule to iCalendar bridge."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import signal
import smtplib
import ssl
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo


TOKEN_URL = "https://auth.haldor.se/connect/token"
SCHEDULE_ROOT = "https://vhapi.haldor.se/api/Guardians/me/students"
POSTS_ROOT = SCHEDULE_ROOT
API_ROOT = "https://vhapi.haldor.se/api"
CLIENT_ID = "haldor.guardian.native"
DATA_DIR = Path("/data")
STATE_FILE = DATA_DIR / "state.json"
CALENDAR_FILE = DATA_DIR / "calendar.ics"
VERSION = "0.4.0"
USER_AGENT = f"haldor2ics/{VERSION}"


def required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ValueError(f"Missing required environment variable: {name}")
    return value


def integer(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def boolean(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, str(default)).strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{name} must be true or false")


@dataclass(frozen=True)
class EmailConfig:
    host: str
    port: int
    username: str
    password: str
    sender: str
    recipient: str
    starttls: bool
    ssl: bool
    failure_threshold: int
    cooldown_minutes: int
    notify_recovery: bool

    @classmethod
    def from_environment(cls) -> "EmailConfig | None":
        host = os.getenv("SMTP_HOST", "").strip()
        recipient = os.getenv("SMTP_TO", "").strip()
        if not host and not recipient:
            return None
        if not host or not recipient:
            raise ValueError("SMTP_HOST and SMTP_TO must both be set to enable email alerts")
        use_ssl = boolean("SMTP_SSL", False)
        use_starttls = boolean("SMTP_STARTTLS", not use_ssl)
        if use_ssl and use_starttls:
            raise ValueError("SMTP_SSL and SMTP_STARTTLS cannot both be true")
        username = os.getenv("SMTP_USERNAME", "").strip()
        password = os.getenv("SMTP_PASSWORD", "")
        sender = os.getenv("SMTP_FROM", "").strip() or username
        if not sender:
            raise ValueError("SMTP_FROM is required when SMTP_USERNAME is empty")
        return cls(
            host=host,
            port=integer("SMTP_PORT", 465 if use_ssl else 587, 1, 65535),
            username=username,
            password=password,
            sender=sender,
            recipient=recipient,
            starttls=use_starttls,
            ssl=use_ssl,
            failure_threshold=integer("ALERT_AFTER_FAILURES", 2, 1, 100),
            cooldown_minutes=integer("ALERT_COOLDOWN_MINUTES", 360, 1, 10080),
            notify_recovery=boolean("ALERT_ON_RECOVERY", True),
        )


@dataclass(frozen=True)
class Config:
    initial_refresh_token: str
    student_ids: tuple[str, ...]
    calendar_secret: str
    calendar_name: str
    haldor_tz: ZoneInfo
    sync_minutes: int
    days_back: int
    days_forward: int
    chunk_days: int
    email: EmailConfig | None = None
    content_email_enabled: bool = False
    content_minutes: int = 5
    posts_page_size: int = 25

    @classmethod
    def from_environment(cls) -> "Config":
        students = tuple(x.strip() for x in required("HALDOR_STUDENT_IDS").split(",") if x.strip())
        if not students:
            raise ValueError("HALDOR_STUDENT_IDS contains no student IDs")
        secret = required("CALENDAR_SECRET")
        if len(secret) < 24 or secret.startswith("replace-"):
            raise ValueError("CALENDAR_SECRET must be a random value of at least 24 characters")
        email = EmailConfig.from_environment()
        content_enabled = boolean("CONTENT_EMAIL_ENABLED", False)
        if content_enabled and email is None:
            raise ValueError("SMTP_HOST and SMTP_TO are required when CONTENT_EMAIL_ENABLED is true")
        return cls(
            initial_refresh_token=required("HALDOR_REFRESH_TOKEN"),
            student_ids=students,
            calendar_secret=secret,
            calendar_name=os.getenv("CALENDAR_NAME", "Haldor").strip() or "Haldor",
            haldor_tz=ZoneInfo(os.getenv("HALDOR_TIMEZONE", "UTC")),
            sync_minutes=integer("SYNC_INTERVAL_MINUTES", 30, 5, 1440),
            days_back=integer("DAYS_BACK", 14, 0, 365),
            days_forward=integer("DAYS_FORWARD", 90, 1, 730),
            chunk_days=integer("SCHEDULE_CHUNK_DAYS", 7, 1, 31),
            email=email,
            content_email_enabled=content_enabled,
            content_minutes=integer("CONTENT_INTERVAL_MINUTES", 5, 5, 1440),
            posts_page_size=integer("POSTS_PAGE_SIZE", 25, 1, 100),
        )


def atomic_write(path: Path, content: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent, text=True)
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_name, path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


class State:
    def __init__(self, initial_token: str):
        self._lock = threading.RLock()
        initial_fingerprint = hashlib.sha256(initial_token.encode("utf-8")).hexdigest()
        self.data: dict[str, Any] = {
            "refresh_token": initial_token,
            "bootstrap_token_fingerprint": initial_fingerprint,
            "last_attempt": None,
            "last_success": None,
            "last_error": None,
            "event_count": 0,
            "consecutive_failures": 0,
            "alert_active": False,
            "last_alert": None,
            "posts_initialized": False,
            "seen_post_ids": [],
            "last_posts_check": None,
            "last_posts_error": None,
            "notifications_initialized": False,
            "seen_notification_ids": [],
            "last_notifications_check": None,
            "last_notifications_error": None,
            "messages_initialized": False,
            "unread_messages": {},
            "last_messages_check": None,
            "last_messages_error": None,
        }
        if STATE_FILE.exists():
            stored = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if (
                stored.get("refresh_token")
                and stored.get("bootstrap_token_fingerprint") == initial_fingerprint
            ):
                self.data.update(stored)
            else:
                # An operator deliberately replaced the bootstrap token in .env,
                # or this is state from a version predating token fingerprints.
                # Start a new rotation chain instead of replaying stale state.
                logging.info("A new bootstrap refresh token was detected; replacing saved token state")

    def token(self) -> str:
        with self._lock:
            return str(self.data["refresh_token"])

    def update(self, **values: Any) -> None:
        with self._lock:
            self.data.update(values)
            atomic_write(STATE_FILE, json.dumps(self.data, ensure_ascii=False, indent=2))

    def public(self) -> dict[str, Any]:
        with self._lock:
            public = {
                key: self.data.get(key)
                for key in ("last_attempt", "last_success", "last_error", "event_count")
            }
            public["email_checks"] = {
                name: {
                    "last_check": self.data.get(f"last_{name}_check"),
                    "status": (
                        "error"
                        if self.data.get(f"last_{name}_error")
                        else "ok"
                        if self.data.get(f"last_{name}_check")
                        else "not_run"
                    ),
                }
                for name in ("posts", "notifications", "messages")
            }
            return public

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self.data.get(key, default)


def send_email(config: EmailConfig, subject: str, body: str) -> None:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = config.sender
    message["To"] = config.recipient
    message.set_content(body)
    context = ssl.create_default_context()
    smtp_class = smtplib.SMTP_SSL if config.ssl else smtplib.SMTP
    kwargs = {"context": context} if config.ssl else {}
    with smtp_class(config.host, config.port, timeout=30, **kwargs) as client:
        if config.starttls:
            client.starttls(context=context)
        if config.username:
            client.login(config.username, config.password)
        client.send_message(message)


def request_json(url: str, *, data: dict[str, str] | None = None, access_token: str | None = None) -> Any:
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    body = None
    method = "GET"
    if data is not None:
        body = urllib.parse.urlencode(data).encode("ascii")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        method = "POST"
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        # Do not include response bodies: an identity provider may echo sensitive data.
        raise RuntimeError(f"Haldor returned HTTP {exc.code} for {method} request") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach Haldor: {exc.reason}") from exc


def refresh_access_token(refresh_token: str) -> tuple[str, str, int]:
    response = request_json(
        TOKEN_URL,
        data={"grant_type": "refresh_token", "client_id": CLIENT_ID, "refresh_token": refresh_token},
    )
    access = response.get("access_token") if isinstance(response, dict) else None
    rotated = response.get("refresh_token") if isinstance(response, dict) else None
    try:
        lifetime = int(response.get("expires_in", 300)) if isinstance(response, dict) else 300
    except (TypeError, ValueError):
        lifetime = 300
    if not access:
        raise RuntimeError("Haldor token response did not contain an access token")
    return str(access), str(rotated or refresh_token), max(60, lifetime)


def date_chunks(start: date, end: date, chunk_days: int) -> Iterable[tuple[date, date]]:
    cursor = start
    while cursor <= end:
        chunk_end = min(cursor + timedelta(days=chunk_days - 1), end)
        yield cursor, chunk_end
        cursor = chunk_end + timedelta(days=1)


def fetch_schedule(access_token: str, student_id: str, start: date, end: date, chunk_days: int) -> list[Any]:
    responses: list[Any] = []
    encoded_student = urllib.parse.quote(student_id, safe="")
    for chunk_start, chunk_end in date_chunks(start, end, chunk_days):
        query = urllib.parse.urlencode({"studentId": student_id})
        url = f"{SCHEDULE_ROOT}/{encoded_student}/schedule/{chunk_start.isoformat()}/{chunk_end.isoformat()}?{query}"
        responses.append(request_json(url, access_token=access_token))
    return responses


def fetch_posts(access_token: str, student_id: str, page_size: int) -> list[dict[str, Any]]:
    encoded_student = urllib.parse.quote(student_id, safe="")
    query = urllib.parse.urlencode({"studentId": student_id})
    url = f"{POSTS_ROOT}/{encoded_student}/posts/page/1/size/{page_size}?{query}"
    response = request_json(url, access_token=access_token)
    if not isinstance(response, list):
        raise RuntimeError("Haldor returned an unexpected posts response")
    return [item for item in response if isinstance(item, dict) and item.get("id") is not None]


def fetch_notifications(access_token: str, student_id: str) -> list[dict[str, Any]]:
    query = urllib.parse.urlencode({"studentId": student_id})
    response = request_json(f"{API_ROOT}/notifications?{query}", access_token=access_token)
    if not isinstance(response, list):
        raise RuntimeError("Haldor returned an unexpected notifications response")
    return [item for item in response if isinstance(item, dict) and item.get("id") is not None]


def fetch_unread_summary(access_token: str, student_id: str) -> dict[str, Any]:
    query = urllib.parse.urlencode({"status": "unread", "studentId": student_id})
    response = request_json(f"{API_ROOT}/notifications?{query}", access_token=access_token)
    if not isinstance(response, dict):
        raise RuntimeError("Haldor returned an unexpected unread notifications response")
    return response


def email_subject(prefix: str, value: str) -> str:
    cleaned = " ".join(value.splitlines()).strip() or "Ny information"
    return f"{prefix}{cleaned}"[:200]


def post_email(post: dict[str, Any]) -> tuple[str, str]:
    title = text_value(post.get("title")) or "Nytt inlägg"
    lines = ["Nytt inlägg i Haldor", "", f"Rubrik: {title}"]
    for label, key in (("Avsändare", "author"), ("Publicerat", "published"), ("Händelsedatum", "eventDate")):
        value = text_value(post.get(key))
        if value:
            lines.append(f"{label}: {value}")
    if post.get("important"):
        lines.append("Viktigt: Ja")
    description = text_value(post.get("body")) or text_value(post.get("abbreviatedDescription"))
    if description:
        lines.extend(("", description))
    files = post.get("associatedFiles")
    if isinstance(files, list):
        names = [text_value(item.get("name")) for item in files if isinstance(item, dict)]
        names = [name for name in names if name]
        if names:
            lines.extend(("", "Bilagor:", *(f"- {name}" for name in names)))
    lines.extend(("", "Bilagelänkar inkluderas inte i mejlet av integritets- och säkerhetsskäl."))
    return email_subject("Haldor: ", title), "\n".join(lines) + "\n"


def notification_email(notification: dict[str, Any]) -> tuple[str, str]:
    text = text_value(notification.get("notificationText")) or "Ny händelse"
    lines = ["Ny händelse i Haldor", "", text]
    shown = text_value(notification.get("showAfter")) or text_value(notification.get("created"))
    if shown:
        lines.extend(("", f"Tidpunkt: {shown}"))
    reference_type = text_value(notification.get("referenceType"))
    if reference_type:
        lines.append(f"Typ: {reference_type}")
    reference_url = text_value(notification.get("referenceUrl"))
    if reference_url.startswith("/"):
        lines.extend(("", f"Öppna i Haldor: https://vh.haldor.se{reference_url}"))
    return email_subject("Haldor: ", text), "\n".join(lines) + "\n"


def unread_messages_for(summary: dict[str, Any], student_id: str) -> int:
    per_student = summary.get("notificationsPerStudent")
    if isinstance(per_student, list):
        for item in per_student:
            if isinstance(item, dict) and str(item.get("studentId")) == student_id:
                try:
                    return max(0, int(item.get("unreadMessages", 0)))
                except (TypeError, ValueError):
                    return 0
    try:
        return max(0, int(summary.get("conversations", 0)))
    except (TypeError, ValueError):
        return 0


START_KEYS = ("start", "startTime", "startDate", "startDateTime", "startsAt", "from", "begin")
END_KEYS = ("end", "endTime", "endDate", "endDateTime", "endsAt", "to", "finish")
DURATION_KEYS = ("length", "duration", "durationMinutes", "minutes")
ID_KEYS = ("id", "scheduleId", "lessonId", "eventId", "activityId", "uuid")
TITLE_KEYS = ("title", "name", "subject", "courseName", "activityName", "lessonName")
LOCATION_KEYS = ("location", "room", "roomName", "classroom")
DESCRIPTION_KEYS = ("description", "information", "notes", "content")


def value_for(item: dict[str, Any], keys: tuple[str, ...]) -> Any:
    folded = {str(key).casefold(): value for key, value in item.items()}
    for key in keys:
        if key.casefold() in folded and folded[key.casefold()] not in (None, ""):
            return folded[key.casefold()]
    return None


def candidate_events(value: Any) -> Iterable[dict[str, Any]]:
    if isinstance(value, list):
        for child in value:
            yield from candidate_events(child)
    elif isinstance(value, dict):
        if value_for(value, START_KEYS) is not None and (
            value_for(value, END_KEYS) is not None or value_for(value, DURATION_KEYS) is not None
        ):
            yield value
            return
        for child in value.values():
            if isinstance(child, (dict, list)):
                yield from candidate_events(child)


def parse_datetime(value: Any, local_tz: ZoneInfo) -> datetime:
    if not isinstance(value, str):
        raise ValueError("date/time value is not text")
    normalized = value.strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=local_tz)
    return parsed.astimezone(timezone.utc)


def text_value(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("name", "title", "displayName", "value"):
            if value.get(key):
                return str(value[key]).strip()
    if isinstance(value, list):
        return ", ".join(filter(None, (text_value(item) for item in value)))
    return "" if value is None else str(value).strip()


def escape_ics(value: str) -> str:
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", "\\n")


def fold_ics(line: str) -> str:
    # RFC 5545 limits content lines to 75 octets. Avoid splitting UTF-8 characters.
    parts: list[str] = []
    current = ""
    limit = 75
    for character in line:
        if len((current + character).encode("utf-8")) > limit:
            parts.append(current)
            current = " " + character
            limit = 75
        else:
            current += character
    parts.append(current)
    return "\r\n".join(parts)


def make_calendar(payloads: list[tuple[str, Any]], config: Config, generated: datetime) -> tuple[str, int]:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//haldor2ics//Haldor guardian calendar//SV",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape_ics(config.calendar_name)}",
        f"X-PUBLISHED-TTL:PT{config.sync_minutes}M",
        f"REFRESH-INTERVAL;VALUE=DURATION:PT{config.sync_minutes}M",
    ]
    seen: set[str] = set()
    event_count = 0
    stamp = generated.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for student_id, payload in payloads:
        for item in candidate_events(payload):
            try:
                start = parse_datetime(value_for(item, START_KEYS), config.haldor_tz)
                raw_end = value_for(item, END_KEYS)
                if raw_end is not None:
                    end = parse_datetime(raw_end, config.haldor_tz)
                else:
                    duration_minutes = float(value_for(item, DURATION_KEYS))
                    end = start + timedelta(minutes=duration_minutes)
            except (TypeError, ValueError, OverflowError):
                continue
            if end <= start:
                continue
            title = text_value(value_for(item, TITLE_KEYS)) or "Skolaktivitet"
            location = text_value(value_for(item, LOCATION_KEYS))
            description = text_value(value_for(item, DESCRIPTION_KEYS))
            source_id = text_value(value_for(item, ID_KEYS))
            if source_id:
                identity = f"{student_id}:{source_id}"
            else:
                # Best effort when the undocumented response has no event identifier.
                identity = f"{student_id}:{title}:{start.isoformat()}:{end.isoformat()}:{location}"
            uid_hash = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32]
            uid = f"{uid_hash}@haldor2ics"
            if uid in seen:
                continue
            seen.add(uid)
            lines.extend([
                "BEGIN:VEVENT",
                f"UID:{uid}",
                f"DTSTAMP:{stamp}",
                f"DTSTART:{start.strftime('%Y%m%dT%H%M%SZ')}",
                f"DTEND:{end.strftime('%Y%m%dT%H%M%SZ')}",
                f"SUMMARY:{escape_ics(title)}",
            ])
            if location:
                lines.append(f"LOCATION:{escape_ics(location)}")
            if description:
                lines.append(f"DESCRIPTION:{escape_ics(description)}")
            lines.append("END:VEVENT")
            event_count += 1
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold_ics(line) for line in lines) + "\r\n", event_count


class Application:
    def __init__(self, config: Config):
        self.config = config
        self.state = State(config.initial_refresh_token)
        self.stop = threading.Event()
        self.sync_lock = threading.Lock()
        self._access_token: str | None = None
        self._access_token_valid_until = 0.0

    def access_token(self, *, force_refresh: bool = False) -> str:
        now = time.monotonic()
        if not force_refresh and self._access_token and now < self._access_token_valid_until:
            return self._access_token
        access_token, refresh_token, lifetime = refresh_access_token(self.state.token())
        # Persist a rotated refresh token before any later operation can fail.
        self.state.update(refresh_token=refresh_token)
        self._access_token = access_token
        self._access_token_valid_until = now + max(30, lifetime - 60)
        return access_token

    def notify(self, subject: str, body: str) -> bool:
        if self.config.email is None:
            return False
        try:
            send_email(self.config.email, subject, body)
            logging.info("Email notification sent: %s", subject)
            return True
        except Exception as exc:
            logging.error("Could not send email notification: %s", str(exc)[:300])
            return False

    def handle_failure_alert(self) -> None:
        email = self.config.email
        if email is None:
            return
        failures = int(self.state.get("consecutive_failures", 0))
        if failures < email.failure_threshold:
            return
        now = datetime.now(timezone.utc)
        last_alert = self.state.get("last_alert")
        if last_alert:
            try:
                if now - datetime.fromisoformat(str(last_alert)) < timedelta(minutes=email.cooldown_minutes):
                    return
            except ValueError:
                pass
        body = (
            f"Haldor2ics har misslyckats med {failures} synkroniseringar i rad.\n\n"
            "Den senast fungerande kalendern behålls. Kontrollera /status och containerloggen.\n"
            "Detta mejl innehåller avsiktligt inga tokens, student-ID:n eller kalenderadresser.\n"
        )
        if self.notify("Haldor2ics: synkroniseringsfel", body):
            self.state.update(alert_active=True, last_alert=now.isoformat())

    def handle_recovery_alert(self, previous_failures: int) -> None:
        email = self.config.email
        if email is None or not self.state.get("alert_active", False):
            return
        if not email.notify_recovery:
            self.state.update(alert_active=False, last_alert=None)
            return
        body = (
            f"Haldor2ics synkroniserar normalt igen efter {previous_failures} fel i rad.\n\n"
            "Ingen åtgärd behövs.\n"
        )
        if self.notify("Haldor2ics: synkroniseringen fungerar igen", body):
            self.state.update(alert_active=False, last_alert=None)

    def sync_posts(self, access_token: str) -> None:
        if not self.config.content_email_enabled or self.config.email is None:
            return
        try:
            posts = [post for student_id in self.config.student_ids for post in fetch_posts(access_token, student_id, self.config.posts_page_size)]
            current = {str(post["id"]) for post in posts}
            seen = {str(value) for value in self.state.get("seen_post_ids", [])}
            if not self.state.get("posts_initialized", False):
                self.state.update(posts_initialized=True, seen_post_ids=sorted(current), last_posts_check=datetime.now(timezone.utc).isoformat(), last_posts_error=None)
                logging.info("Post baseline saved for %d existing posts; no email sent", len(current))
                return
            for post in sorted((item for item in posts if str(item["id"]) not in seen), key=lambda item: str(item.get("published", ""))):
                subject, body = post_email(post)
                send_email(self.config.email, subject, body)
                seen.add(str(post["id"]))
                # Persist each successful send so a later SMTP error does not
                # cause previously delivered posts to be mailed again.
                self.state.update(seen_post_ids=sorted(seen | current)[-1000:])
                logging.info("Post notification sent: %s", subject)
            self.state.update(seen_post_ids=sorted(seen | current)[-1000:], last_posts_check=datetime.now(timezone.utc).isoformat(), last_posts_error=None)
        except Exception as exc:
            error = str(exc)[:300]
            self.state.update(last_posts_error=error)
            logging.error("Post synchronization failed: %s", error)

    def sync_notifications(self, access_token: str) -> None:
        if not self.config.content_email_enabled or self.config.email is None:
            return
        try:
            notifications = [
                item
                for student_id in self.config.student_ids
                for item in fetch_notifications(access_token, student_id)
                if item.get("showToRecipient", True)
            ]
            current = {str(item["id"]) for item in notifications}
            seen = {str(value) for value in self.state.get("seen_notification_ids", [])}
            if not self.state.get("notifications_initialized", False):
                self.state.update(
                    notifications_initialized=True,
                    seen_notification_ids=sorted(current),
                    last_notifications_check=datetime.now(timezone.utc).isoformat(),
                    last_notifications_error=None,
                )
                logging.info("Notification baseline saved for %d existing events; no email sent", len(current))
                return
            new_items = (item for item in notifications if str(item["id"]) not in seen)
            for item in sorted(new_items, key=lambda value: str(value.get("created", ""))):
                subject, body = notification_email(item)
                send_email(self.config.email, subject, body)
                seen.add(str(item["id"]))
                self.state.update(seen_notification_ids=sorted(seen | current)[-1000:])
                logging.info("Event notification sent: %s", subject)
            self.state.update(
                seen_notification_ids=sorted(seen | current)[-1000:],
                last_notifications_check=datetime.now(timezone.utc).isoformat(),
                last_notifications_error=None,
            )
        except Exception as exc:
            error = str(exc)[:300]
            self.state.update(last_notifications_error=error)
            logging.error("Event synchronization failed: %s", error)

    def sync_messages(self, access_token: str) -> None:
        if not self.config.content_email_enabled or self.config.email is None:
            return
        try:
            counts: dict[str, int] = {}
            for student_id in self.config.student_ids:
                summary = fetch_unread_summary(access_token, student_id)
                counts[student_id] = unread_messages_for(summary, student_id)
            previous_raw = self.state.get("unread_messages", {})
            previous = previous_raw if isinstance(previous_raw, dict) else {}
            if not self.state.get("messages_initialized", False):
                self.state.update(
                    messages_initialized=True,
                    unread_messages=counts,
                    last_messages_check=datetime.now(timezone.utc).isoformat(),
                    last_messages_error=None,
                )
                logging.info("Message baseline saved; no email sent")
                return
            increases = 0
            for student_id, count in counts.items():
                try:
                    previous_count = max(0, int(previous.get(student_id, 0)))
                except (TypeError, ValueError):
                    previous_count = 0
                increases += max(0, count - previous_count)
            if increases:
                subject = "Haldor: nytt meddelande" if increases == 1 else f"Haldor: {increases} nya meddelanden"
                body = (
                    "Du har ett eller flera nya olästa meddelanden i Haldor.\n\n"
                    "Öppna meddelanden: https://vh.haldor.se/conversations\n\n"
                    "Haldors räknar-API visar inte avsändare eller meddelandetext.\n"
                )
                send_email(self.config.email, subject, body)
            self.state.update(
                unread_messages=counts,
                last_messages_check=datetime.now(timezone.utc).isoformat(),
                last_messages_error=None,
            )
            if increases:
                logging.info("Message notification sent for %d new unread messages", increases)
        except Exception as exc:
            error = str(exc)[:300]
            self.state.update(last_messages_error=error)
            logging.error("Message synchronization failed: %s", error)

    def sync_calendar(self, access_token: str) -> None:
        attempted = datetime.now(timezone.utc).isoformat()
        try:
            self.state.update(last_attempt=attempted)
            today = datetime.now(ZoneInfo(os.getenv("TZ", "Europe/Stockholm"))).date()
            start = today - timedelta(days=self.config.days_back)
            end = today + timedelta(days=self.config.days_forward)
            payloads: list[tuple[str, Any]] = []
            for student_id in self.config.student_ids:
                for payload in fetch_schedule(access_token, student_id, start, end, self.config.chunk_days):
                    payloads.append((student_id, payload))
            calendar, count = make_calendar(payloads, self.config, datetime.now(timezone.utc))
            if count == 0:
                raise RuntimeError("Haldor returned no recognizable calendar events; keeping previous cache")
            atomic_write(CALENDAR_FILE, calendar, mode=0o644)
            completed = datetime.now(timezone.utc).isoformat()
            previous_failures = int(self.state.get("consecutive_failures", 0))
            self.state.update(last_success=completed, last_error=None, event_count=count, consecutive_failures=0)
            logging.info("Calendar synchronized successfully (%d events)", count)
            self.handle_recovery_alert(previous_failures)
        except Exception as exc:
            message = str(exc)[:500]
            logging.error("Calendar synchronization failed: %s", message)
            failures = int(self.state.get("consecutive_failures", 0)) + 1
            self.state.update(last_error=message, consecutive_failures=failures)
            self.handle_failure_alert()

    def sync(self, *, calendar: bool = True, content: bool = True) -> None:
        if not self.sync_lock.acquire(blocking=False):
            return
        try:
            try:
                access_token = self.access_token(force_refresh=calendar)
            except Exception as exc:
                message = str(exc)[:500]
                if calendar:
                    failures = int(self.state.get("consecutive_failures", 0)) + 1
                    self.state.update(
                        last_attempt=datetime.now(timezone.utc).isoformat(),
                        last_error=message,
                        consecutive_failures=failures,
                    )
                    logging.error("Calendar synchronization failed: %s", message)
                    self.handle_failure_alert()
                if content and self.config.content_email_enabled:
                    self.state.update(
                        last_posts_error=message,
                        last_notifications_error=message,
                        last_messages_error=message,
                    )
                    logging.error("Content synchronization authentication failed: %s", message)
                return
            if calendar:
                self.sync_calendar(access_token)
            if content:
                self.sync_posts(access_token)
                self.sync_notifications(access_token)
                self.sync_messages(access_token)
        finally:
            self.sync_lock.release()

    def run_scheduler(self) -> None:
        next_calendar = time.monotonic()
        next_content = next_calendar
        while not self.stop.is_set():
            now = time.monotonic()
            calendar_due = now >= next_calendar
            content_due = self.config.content_email_enabled and now >= next_content
            if calendar_due or content_due:
                self.sync(calendar=calendar_due, content=content_due)
                completed = time.monotonic()
                if calendar_due:
                    next_calendar = completed + self.config.sync_minutes * 60
                if content_due:
                    next_content = completed + self.config.content_minutes * 60
                continue
            next_due = next_calendar
            if self.config.content_email_enabled:
                next_due = min(next_due, next_content)
            self.stop.wait(max(0.1, next_due - now))

    def healthy(self) -> bool:
        public = self.state.public()
        return CALENDAR_FILE.exists() and public["last_success"] is not None


def handler_for(app: Application) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "haldor2ics"

        def log_message(self, fmt: str, *args: Any) -> None:
            # The request path contains the calendar secret. Never copy it to logs.
            status = args[1] if len(args) > 1 else "-"
            logging.info("HTTP %s %s", self.command, status)

        def send_bytes(self, status: int, content_type: str, body: bytes, *, cache: str = "no-store") -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_HEAD(self) -> None:
            self.do_GET()

        def do_GET(self) -> None:
            path = urllib.parse.urlsplit(self.path).path
            if path == "/health":
                healthy = app.healthy()
                body = json.dumps({"status": "ok" if healthy else "starting", "version": VERSION}).encode()
                self.send_bytes(200 if healthy else 503, "application/json; charset=utf-8", body)
                return
            if path == "/status":
                body = json.dumps({"version": VERSION, **app.state.public()}, ensure_ascii=False).encode("utf-8")
                self.send_bytes(200, "application/json; charset=utf-8", body)
                return
            expected = f"/calendar/{app.config.calendar_secret}.ics"
            if path == expected:
                if not CALENDAR_FILE.exists():
                    self.send_bytes(503, "text/plain; charset=utf-8", b"Calendar has not synchronized yet.\n")
                    return
                self.send_bytes(200, "text/calendar; charset=utf-8", CALENDAR_FILE.read_bytes(), cache="private, max-age=300")
                return
            self.send_bytes(404, "text/plain; charset=utf-8", b"Not found\n")

    return Handler


def main() -> None:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    try:
        config = Config.from_environment()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        app = Application(config)
    except Exception as exc:
        logging.critical("Configuration error: %s", exc)
        raise SystemExit(2) from None

    scheduler = threading.Thread(target=app.run_scheduler, name="scheduler", daemon=True)
    scheduler.start()
    server = ThreadingHTTPServer(("0.0.0.0", 8080), handler_for(app))

    def shutdown(_signum: int, _frame: Any) -> None:
        app.stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    logging.info(
        "haldor2ics listening on port 8080 (calendar every %d min, content %s)",
        config.sync_minutes,
        f"every {config.content_minutes} min" if config.content_email_enabled else "disabled",
    )
    try:
        server.serve_forever()
    finally:
        app.stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
