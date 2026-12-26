from __future__ import annotations

import email
from email.header import decode_header
from email.utils import parseaddr
import imaplib
from pathlib import Path
import re
from typing import Any

from backend.config import PROJECT_ROOT, Settings, get_settings

GMAIL_READONLY_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]


def _decode_mime_header(raw_value: str | None) -> str:
    if not raw_value:
        return ""
    parts: list[str] = []
    for chunk, charset in decode_header(raw_value):
        if isinstance(chunk, bytes):
            try:
                parts.append(chunk.decode(charset or "utf-8", errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _extract_email_snippet(msg: email.message.Message, max_len: int = 240) -> str:
    text = ""
    if msg.is_multipart():
        for part in msg.walk():
            ctype = (part.get_content_type() or "").lower()
            disp = str(part.get("Content-Disposition") or "").lower()
            if ctype == "text/plain" and "attachment" not in disp:
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    text = payload.decode(charset, errors="replace")
                    break
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            text = payload.decode(charset, errors="replace")
    return re.sub(r"\s+", " ", text).strip()[:max_len]


def _resolve_project_path(raw: str) -> Path:
    p = Path(raw)
    return p if p.is_absolute() else PROJECT_ROOT / p


class GmailWatcher:
    """Monitors Gmail arrivals via persistent IMAP SSL (App Password) or Google Gmail OAuth."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._seen_ids: set[str] = set()
        self._baseline_key: str = ""
        self._last_imap_uid: int = 0
        self._imap_conn: imaplib.IMAP4_SSL | None = None
        self._imap_identity: tuple[str, str] | None = None
        self.last_error: str = ""
        self.mode: str = "unconfigured"

    def oauth_paths(self) -> tuple[Path, Path]:
        cred_path = _resolve_project_path(self.settings.gmail_oauth_credentials_path)
        token_path = _resolve_project_path(self.settings.gmail_oauth_token_path)
        return cred_path, token_path

    def detect_mode(self, gmail_email: str, gmail_app_password: str) -> str:
        _cred_path, token_path = self.oauth_paths()
        if token_path.is_file():
            return "oauth"
        if gmail_email and gmail_app_password:
            return "imap"
        return "unconfigured"

    def status(self, gmail_email: str, gmail_app_password: str) -> dict[str, Any]:
        cred_path, token_path = self.oauth_paths()
        mode = self.detect_mode(gmail_email, gmail_app_password)
        return {
            "mode": mode,
            "configured": mode != "unconfigured",
            "gmail_email": gmail_email,
            "gmail_password_set": bool(gmail_app_password),
            "oauth_credentials_present": cred_path.is_file(),
            "oauth_token_present": token_path.is_file(),
            "oauth_credentials_path": str(cred_path),
            "last_error": self.last_error,
        }

    def start_oauth_flow(self) -> dict[str, Any]:
        """Run interactive local browser OAuth consent if data/gmail_credentials.json exists."""
        cred_path, token_path = self.oauth_paths()
        if not cred_path.is_file():
            raise ValueError(
                f"OAuth credentials file not found at {cred_path}. Download Desktop OAuth JSON from Google Cloud Console or use Gmail App Password."
            )
        from google_auth_oauthlib.flow import InstalledAppFlow

        flow = InstalledAppFlow.from_client_secrets_file(str(cred_path), GMAIL_READONLY_SCOPES)
        creds = flow.run_local_server(port=0, timeout_seconds=120)
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(creds.to_json(), encoding="utf-8")
        self.last_error = ""
        return {"connected": True, "token_path": str(token_path)}

    def _close_imap(self) -> None:
        conn = self._imap_conn
        self._imap_conn = None
        self._imap_identity = None
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass

    def _ensure_imap(self, gmail_email: str, gmail_app_password: str) -> imaplib.IMAP4_SSL:
        ident = (gmail_email, gmail_app_password)
        if self._imap_conn is not None and self._imap_identity == ident:
            try:
                typ, _ = self._imap_conn.noop()
                if typ == "OK":
                    return self._imap_conn
            except Exception:
                pass
            self._close_imap()

        mail = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=12)
        mail.login(gmail_email, gmail_app_password)
        mail.select("INBOX", readonly=True)
        self._imap_conn = mail
        self._imap_identity = ident
        return mail

    def _poll_oauth(self) -> list[dict[str, Any]]:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        _cred_path, token_path = self.oauth_paths()
        creds = Credentials.from_authorized_user_file(str(token_path), GMAIL_READONLY_SCOPES)
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            token_path.write_text(creds.to_json(), encoding="utf-8")

        service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        res = (
            service.users()
            .messages()
            .list(userId="me", q="in:inbox", maxResults=15)
            .execute()
        )
        msgs = res.get("messages") or []
        baseline_key = f"oauth:{token_path}"
        is_baseline = self._baseline_key != baseline_key

        events: list[dict[str, Any]] = []
        for item in msgs:
            mid = str(item.get("id") or "")
            if not mid or mid in self._seen_ids:
                continue
            self._seen_ids.add(mid)
            if is_baseline:
                continue

            detail = (
                service.users()
                .messages()
                .get(
                    userId="me",
                    id=mid,
                    format="metadata",
                    metadataHeaders=["From", "Subject"],
                )
                .execute()
            )
            headers = {
                str(h.get("name") or "").lower(): str(h.get("value") or "")
                for h in detail.get("payload", {}).get("headers", [])
            }
            display_name, addr = parseaddr(_decode_mime_header(headers.get("from", "")))
            sender = display_name or addr or "Gmail"
            subject = _decode_mime_header(headers.get("subject", "")) or "(No subject)"
            snippet = re.sub(r"\s+", " ", str(detail.get("snippet") or "")).strip()[:240]
            events.append(
                {
                    "source": "gmail",
                    "external_id": f"gmail_oauth:{mid}",
                    "sender": sender[:120],
                    "title": subject[:200],
                    "body": snippet,
                }
            )

        self._baseline_key = baseline_key
        return events

    def _poll_imap(self, gmail_email: str, gmail_app_password: str) -> list[dict[str, Any]]:
        baseline_key = f"imap:{gmail_email}"
        events: list[dict[str, Any]] = []

        try:
            mail = self._ensure_imap(gmail_email, gmail_app_password)
            # Refresh mailbox state in readonly mode and query by UID rather than UNSEEN
            # so emails opened quickly on another device are still captured.
            mail.select("INBOX", readonly=True)

            if self._baseline_key != baseline_key or self._last_imap_uid <= 0:
                typ, data = mail.uid("search", None, "ALL")
                if typ == "OK" and data and data[0]:
                    uids = [int(u) for u in data[0].split() if u.isdigit()]
                    self._last_imap_uid = max(uids) if uids else 0
                else:
                    self._last_imap_uid = 0
                self._baseline_key = baseline_key
                return []

            search_expr = f"UID {self._last_imap_uid + 1}:*"
            typ, data = mail.uid("search", None, search_expr)
            if typ != "OK" or not data or not data[0]:
                return []

            new_uids = [
                int(u)
                for u in data[0].split()
                if u.isdigit() and int(u) > self._last_imap_uid
            ]
            if not new_uids:
                return []

            new_uids.sort()
            for uid_int in new_uids[-15:]:
                uid_str = str(uid_int)
                if uid_int > self._last_imap_uid:
                    self._last_imap_uid = uid_int

                key = f"imap:{gmail_email}:{uid_str}"
                if key in self._seen_ids:
                    continue
                self._seen_ids.add(key)

                # Check message size first so large attachments never time out the body fetch
                sz_typ, sz_data = mail.uid("fetch", uid_str, "(RFC822.SIZE)")
                msg_size = 0
                if sz_typ == "OK" and sz_data and isinstance(sz_data[0], tuple):
                    m = re.search(rb"RFC822\.SIZE\s+(\d+)", sz_data[0][0])
                    if m:
                        msg_size = int(m.group(1))
                elif sz_typ == "OK" and sz_data and isinstance(sz_data[0], bytes):
                    m = re.search(rb"RFC822\.SIZE\s+(\d+)", sz_data[0])
                    if m:
                        msg_size = int(m.group(1))

                fetch_query = (
                    "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)])"
                    if msg_size > 400_000
                    else "(BODY.PEEK[])"
                )
                f_typ, msg_data = mail.uid("fetch", uid_str, fetch_query)
                if f_typ != "OK" or not msg_data:
                    continue
                raw_bytes = b""
                for part in msg_data:
                    if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], (bytes, bytearray)):
                        raw_bytes = bytes(part[1])
                        break
                if not raw_bytes:
                    continue

                msg = email.message_from_bytes(raw_bytes)
                display_name, addr = parseaddr(_decode_mime_header(msg.get("From")))
                sender = display_name or addr or "Gmail"
                subject = _decode_mime_header(msg.get("Subject")) or "(No subject)"
                snippet = _extract_email_snippet(msg) if msg_size <= 400_000 else ""
                msg_id = (_decode_mime_header(msg.get("Message-ID")) or f"uid-{uid_str}").strip("<>")
                events.append(
                    {
                        "source": "gmail",
                        "external_id": f"gmail_imap:{msg_id}:u{uid_str}",
                        "sender": sender[:120],
                        "title": subject[:200],
                        "body": snippet,
                    }
                )
        except Exception:
            self._close_imap()
            raise

        if len(self._seen_ids) > 600:
            self._seen_ids = set(list(self._seen_ids)[-300:])
        return events

    def poll(self, gmail_email: str, gmail_app_password: str) -> list[dict[str, Any]]:
        self.mode = self.detect_mode(gmail_email, gmail_app_password)
        if self.mode == "unconfigured":
            self.last_error = ""
            self._close_imap()
            return []
        try:
            if self.mode == "oauth":
                res = self._poll_oauth()
            else:
                res = self._poll_imap(gmail_email, gmail_app_password)
            self.last_error = ""
            return res
        except Exception as exc:
            self.last_error = str(exc)[:220]
            return []
