from __future__ import annotations

from datetime import datetime
import hashlib
import sqlite3
import threading
from typing import Any, Callable

from backend.config import Settings, get_settings
from backend.database.db import Database
from backend.tools.notifications import send_windows_notification

HIGH_SIGNAL_KEYWORDS = (
    "otp",
    "verification code",
    "security alert",
    "two-factor",
    "urgent",
    "interview",
    "payment failed",
)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class AlertHub:
    """SQLite-backed app alert store, VIP/mute rule engine, and live notification stream."""

    def __init__(
        self,
        db: Database,
        settings: Settings | None = None,
        notifier: Callable[[str, str], dict[str, Any]] = send_windows_notification,
    ) -> None:
        self.db = db
        self.settings = settings or get_settings()
        self.notifier = notifier
        self._lock = threading.Lock()
        self._next_seq: int = 1
        self._recent_events: list[dict[str, Any]] = []

    def _get_kv(self) -> dict[str, str]:
        with self.db.session() as conn:
            rows = conn.execute("SELECT key, value FROM alert_watcher_config").fetchall()
        return {str(r["key"]): str(r["value"]) for r in rows}

    def set_config_values(self, values: dict[str, str]) -> None:
        now = _now_iso()
        with self.db.session() as conn:
            for k, v in values.items():
                conn.execute(
                    """
                    INSERT INTO alert_watcher_config (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                    """,
                    (str(k), str(v), now),
                )

    def get_effective_settings(self) -> dict[str, Any]:
        kv = self._get_kv()

        def _bool(key: str, default: bool) -> bool:
            raw = kv.get(key)
            if raw is None or raw == "":
                return default
            return raw.strip().lower() in ("1", "true", "yes", "on")

        gmail_email = (kv.get("gmail_email") or self.settings.gmail_email or "").strip()
        gmail_password = (kv.get("gmail_app_password") or self.settings.gmail_app_password or "").strip()
        return {
            "whatsapp_enabled": _bool("whatsapp_enabled", self.settings.whatsapp_alerts_enabled),
            "gmail_enabled": _bool("gmail_enabled", self.settings.gmail_alerts_enabled),
            "gmail_primary_only": _bool("gmail_primary_only", self.settings.gmail_primary_only),
            "win_toast_enabled": _bool("win_toast_enabled", self.settings.win_toast_alerts_enabled),
            "gmail_email": gmail_email,
            "gmail_app_password": gmail_password,
        }

    def list_rules(self, source: str | None = None) -> list[dict[str, Any]]:
        with self.db.session() as conn:
            if source:
                rows = conn.execute(
                    "SELECT id, source, rule_type, pattern, enabled, created_at FROM alert_rules WHERE source IN (?, 'all') ORDER BY id DESC",
                    (source.lower(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, source, rule_type, pattern, enabled, created_at FROM alert_rules ORDER BY id DESC"
                ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "source": r["source"],
                "rule_type": r["rule_type"],
                "pattern": r["pattern"],
                "enabled": bool(r["enabled"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def add_rule(self, source: str, rule_type: str, pattern: str) -> dict[str, Any]:
        clean_source = (source or "all").strip().lower()[:40] or "all"
        clean_type = (rule_type or "").strip().lower()
        clean_pattern = (pattern or "").strip()[:120]
        if clean_type not in ("vip", "mute", "keyword"):
            raise ValueError("rule_type must be one of: vip, mute, keyword")
        if not clean_pattern:
            raise ValueError("pattern cannot be empty")
        now = _now_iso()
        with self.db.session() as conn:
            conn.execute(
                """
                INSERT INTO alert_rules (source, rule_type, pattern, enabled, created_at)
                VALUES (?, ?, ?, 1, ?)
                ON CONFLICT(source, rule_type, pattern) DO UPDATE SET enabled = 1
                """,
                (clean_source, clean_type, clean_pattern, now),
            )
            row = conn.execute(
                "SELECT id, source, rule_type, pattern, enabled, created_at FROM alert_rules WHERE source = ? AND rule_type = ? AND pattern = ?",
                (clean_source, clean_type, clean_pattern),
            ).fetchone()
        return {
            "id": int(row["id"]),
            "source": row["source"],
            "rule_type": row["rule_type"],
            "pattern": row["pattern"],
            "enabled": bool(row["enabled"]),
            "created_at": row["created_at"],
        }

    def delete_rule(self, rule_id: int) -> bool:
        with self.db.session() as conn:
            cur = conn.execute("DELETE FROM alert_rules WHERE id = ?", (rule_id,))
            return cur.rowcount > 0

    def evaluate_priority(
        self,
        source: str,
        sender: str,
        title: str,
        body: str,
    ) -> tuple[str, bool]:
        """Evaluate user rules & high-signal keywords; returns (priority, suppressed)."""
        haystack = f"{sender}\n{title}\n{body}".lower()
        rules = self.list_rules(source=source)

        for rule in rules:
            if not rule["enabled"]:
                continue
            pat = rule["pattern"].lower()
            if pat and pat in haystack:
                if rule["rule_type"] == "vip":
                    return ("high", False)
                if rule["rule_type"] == "keyword":
                    return ("high", False)

        for rule in rules:
            if not rule["enabled"]:
                continue
            pat = rule["pattern"].lower()
            if pat and pat in haystack and rule["rule_type"] == "mute":
                return ("low", True)

        if any(kw in haystack for kw in HIGH_SIGNAL_KEYWORDS):
            return ("high", False)

        return ("normal", False)

    def ingest_alert(
        self,
        source: str,
        external_id: str,
        sender: str,
        title: str,
        body: str = "",
        notify: bool = True,
    ) -> dict[str, Any] | None:
        """Persist a deduplicated alert and dispatch desktop notification if not muted."""
        clean_source = (source or "system").strip().lower()[:40]
        clean_sender = (sender or "").strip()[:140]
        clean_title = (title or clean_source.title()).strip()[:200]
        clean_body = (body or "").strip()[:500]
        ext = (external_id or "").strip()[:200]
        if not ext:
            digest = hashlib.sha1(
                f"{clean_source}|{clean_sender}|{clean_title}|{clean_body}".encode("utf-8", errors="ignore")
            ).hexdigest()[:24]
            ext = f"hash:{digest}"

        priority, suppressed = self.evaluate_priority(
            clean_source, clean_sender, clean_title, clean_body
        )
        initial_status = "dismissed" if suppressed else "unread"
        now = _now_iso()

        try:
            with self.db.session() as conn:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO alerts
                        (source, external_id, sender, title, body, priority, status, triggered_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        clean_source,
                        ext,
                        clean_sender,
                        clean_title,
                        clean_body,
                        priority,
                        initial_status,
                        now,
                    ),
                )
                if cur.rowcount == 0:
                    return None
                alert_id = int(cur.lastrowid)
        except sqlite3.IntegrityError:
            return None

        record: dict[str, Any] = {
            "id": alert_id,
            "source": clean_source,
            "external_id": ext,
            "sender": clean_sender,
            "title": clean_title,
            "body": clean_body,
            "priority": priority,
            "status": initial_status,
            "triggered_at": now,
            "muted": suppressed,
        }

        if not suppressed and notify:
            label = "WhatsApp" if clean_source == "whatsapp" else clean_source.title()
            toast_title = f"Peter Pool • {label}"
            toast_msg = f"{clean_sender}: {clean_title}" if clean_sender else clean_title
            if clean_body and clean_body.lower() not in clean_title.lower():
                toast_msg = f"{toast_msg} — {clean_body[:140]}"
            notif_res = self.notifier(toast_title, toast_msg)
            with self._lock:
                seq = self._next_seq
                self._next_seq += 1
                event = {**record, "seq": seq, "notification": notif_res}
                self._recent_events.append(event)
                if len(self._recent_events) > 80:
                    self._recent_events = self._recent_events[-80:]
                record["seq"] = seq

        return record

    def get_notifications(self, since_seq: int = 0) -> dict[str, Any]:
        with self._lock:
            latest_seq = self._next_seq - 1
            items = [e for e in self._recent_events if int(e.get("seq", 0)) > since_seq]
        return {"latest_seq": latest_seq, "notifications": items}

    def list_alerts(
        self,
        source: str | None = None,
        status: str | None = "active",
        limit: int = 40,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if source and source.lower() != "all":
            clauses.append("source = ?")
            params.append(source.lower())
        if status is None or status.lower() == "active":
            clauses.append("status IN ('unread', 'read')")
        elif status.lower() != "all":
            clauses.append("status = ?")
            params.append(status.lower())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(limit, 100)))
        with self.db.session() as conn:
            rows = conn.execute(
                f"SELECT id, source, external_id, sender, title, body, priority, status, triggered_at FROM alerts {where} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def unread_count(self) -> int:
        with self.db.session() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM alerts WHERE status = 'unread'"
            ).fetchone()
        return int(row["cnt"]) if row else 0

    def set_status(self, alert_id: int, status: str) -> bool:
        if status not in ("unread", "read", "dismissed"):
            raise ValueError("Invalid alert status")
        with self.db.session() as conn:
            cur = conn.execute(
                "UPDATE alerts SET status = ? WHERE id = ?",
                (status, alert_id),
            )
            return cur.rowcount > 0

    def mark_all_read(self, source: str | None = None) -> int:
        with self.db.session() as conn:
            if source and source.lower() != "all":
                cur = conn.execute(
                    "UPDATE alerts SET status = 'read' WHERE status = 'unread' AND source = ?",
                    (source.lower(),),
                )
            else:
                cur = conn.execute(
                    "UPDATE alerts SET status = 'read' WHERE status = 'unread'"
                )
            return int(cur.rowcount)
