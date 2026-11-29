"""
Phase 1: Email ingestion over plain IMAP.

Flow per poll:
    connect -> select folder -> SEARCH (default UNSEEN) -> for each UID:
    FETCH (BODY.PEEK[]) -> parse -> store EmailRecord -> dispatch the
    Celery pipeline with the primary key only -> optionally flag \\Seen.

Messages are fetched with BODY.PEEK so that merely reading them never
changes their flags; they are only marked \\Seen after being safely stored
(or recognised as duplicates), so a crash mid-poll never loses an email.
"""
import email
import hashlib
import imaplib
import logging
import re
from datetime import datetime, timezone as dt_timezone
from email import policy
from email.utils import parseaddr, parsedate_to_datetime
from html import unescape

from django.conf import settings
from django.db import IntegrityError, transaction

from core.models import EmailRecord

logger = logging.getLogger(__name__)


class IMAPConfigError(Exception):
    """Raised when required IMAP settings are missing."""


# --------------------------------------------------------------------------
# Connection
# --------------------------------------------------------------------------
def _connect() -> imaplib.IMAP4:
    missing = [
        name
        for name in ("IMAP_HOST", "IMAP_USER", "IMAP_PASSWORD")
        if not getattr(settings, name)
    ]
    if missing:
        raise IMAPConfigError(f"Missing IMAP settings: {', '.join(missing)}")

    if settings.IMAP_USE_SSL:
        conn = imaplib.IMAP4_SSL(settings.IMAP_HOST, settings.IMAP_PORT, timeout=30)
    else:
        conn = imaplib.IMAP4(settings.IMAP_HOST, settings.IMAP_PORT, timeout=30)

    conn.login(settings.IMAP_USER, settings.IMAP_PASSWORD)
    return conn


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------
_SCRIPT_STYLE_RE = re.compile(r"(?is)<(script|style).*?>.*?</\1>")
_BREAK_RE = re.compile(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>")
_TAG_RE = re.compile(r"<[^>]+>")


def _html_to_text(html: str) -> str:
    text = _SCRIPT_STYLE_RE.sub("", html)
    text = _BREAK_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    text = unescape(text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _extract_body(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        content = part.get_content()
    except (LookupError, UnicodeDecodeError):
        payload = part.get_payload(decode=True) or b""
        content = payload.decode("utf-8", errors="replace")

    if part.get_content_type() == "text/html":
        content = _html_to_text(content)
    return content.strip()


def _parse_received_at(msg) -> datetime:
    raw_date = msg.get("Date")
    if raw_date:
        try:
            parsed = parsedate_to_datetime(str(raw_date))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt_timezone.utc)
            return parsed
        except (TypeError, ValueError):
            pass
    return datetime.now(dt_timezone.utc)


def parse_message(raw: bytes) -> dict:
    """Turn raw RFC 822 bytes into the flat fields EmailRecord needs."""
    msg = email.message_from_bytes(raw, policy=policy.default)

    message_id = str(msg.get("Message-ID") or "").strip()
    if not message_id:
        # Some messages (drafts, odd senders) lack a Message-ID; derive a
        # stable one from the content so re-fetching dedupes correctly.
        message_id = f"<generated-{hashlib.sha256(raw).hexdigest()[:32]}@smart-mail.local>"

    _, sender = parseaddr(str(msg.get("From") or ""))

    return {
        "message_id": message_id[:998],
        "sender_email": sender or "unknown@invalid",
        "subject": str(msg.get("Subject") or "")[:998],
        "received_at": _parse_received_at(msg),
        "body": _extract_body(msg),
    }


# --------------------------------------------------------------------------
# Storage + dispatch
# --------------------------------------------------------------------------
def _dispatch(email_id: int) -> None:
    # Imported lazily so merely fetching mail never loads the ML stack.
    from processing.tasks import process_email_pipeline

    try:
        process_email_pipeline.delay(email_id)
    except Exception:
        # Email is safely stored; only the dispatch failed (e.g. broker
        # down). Surface it loudly rather than losing track silently.
        logger.exception("Stored email %s but could not dispatch pipeline", email_id)


def _store(raw: bytes, folder: str, uid: str):
    """Persist one message. Returns the new EmailRecord, or None if it already existed."""
    fields = parse_message(raw)

    try:
        with transaction.atomic():
            record, created = EmailRecord.objects.get_or_create(
                message_id=fields["message_id"],
                defaults={
                    "sender_email": fields["sender_email"],
                    "subject": fields["subject"],
                    "received_at": fields["received_at"],
                    "raw_body": fields["body"],
                    # Provenance only — the body itself lives in the encrypted field.
                    "raw_payload": {"source": "imap", "folder": folder, "uid": uid},
                },
            )
    except IntegrityError:
        return None  # lost a race with another fetcher; treat as duplicate

    if not created:
        return None

    # Pass only the primary key to Celery, after the row is committed.
    transaction.on_commit(lambda pk=record.pk: _dispatch(pk))
    return record


def fetch_new_emails(max_messages: int = None) -> int:
    """Poll the configured mailbox, grabbing the most recent emails first."""
    max_messages = max_messages or getattr(settings, 'IMAP_MAX_PER_POLL', 50)
    folder = getattr(settings, 'IMAP_FOLDER', 'INBOX')
    conn = _connect()
    stored = 0

    try:
        # 1. CRITICAL: You MUST select the folder before searching
        status, _ = conn.select(folder, readonly=not getattr(settings, 'IMAP_MARK_SEEN', True))
        if status != "OK":
            raise imaplib.IMAP4.error(f"Could not open folder {folder!r}")

        # 2. Execute the Search (Supports newer_than flags)
        search_query = getattr(settings, 'IMAP_SEARCH_CRITERIA', 'UNSEEN')
        status, data = conn.uid("SEARCH", None, search_query)
        if status != "OK":
            raise imaplib.IMAP4.error("IMAP SEARCH failed")

        # 3. Slice the last N messages, then reverse ([::-1]) to process the absolute newest first
        uids = data[0].split()[-max_messages:][::-1]
        
        for uid_bytes in uids:
            uid = uid_bytes.decode()
            try:
                status, msg_data = conn.uid("FETCH", uid, "(BODY.PEEK[])")
                raw = next((part[1] for part in msg_data if isinstance(part, tuple)), None)
                if status != "OK" or raw is None:
                    continue

                if _store(raw, folder, uid) is not None:
                    stored += 1

                if getattr(settings, 'IMAP_MARK_SEEN', True):
                    conn.uid("STORE", uid, "+FLAGS", "(\\Seen)")
            except Exception:
                logger.exception("Failed to process UID %s; leaving it unread", uid)
    finally:
        try:
            conn.close()
        except imaplib.IMAP4.error:
            pass
        try:
            conn.logout()
        except (imaplib.IMAP4.error, OSError):
            pass

    return stored