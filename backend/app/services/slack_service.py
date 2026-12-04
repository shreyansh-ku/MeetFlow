from __future__ import annotations

import logging
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import httpx

logger = logging.getLogger(__name__)

MAX_DELIVERY_ATTEMPTS = 3
BASE_BACKOFF_SECONDS = 60
SLACK_POST_MESSAGE_URL = "https://slack.com/api/chat.postMessage"

_SECRET_PATTERNS = (
    re.compile(r"https://hooks\.slack\.com/services/[^\s\"']+"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]+"),
)


def escape_slack_text(value: str | None) -> str:
    """Escape user-controlled text for Slack mrkdwn so it cannot trigger mentions or links."""
    if not value:
        return ""
    escaped = (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    escaped = re.sub(r"@(channel|here|everyone)\b", "@\u200b\\1", escaped, flags=re.IGNORECASE)
    return escaped


def sanitize_slack_error(
    error_text: str,
    webhook_url: str | None = None,
    bot_token: str | None = None,
) -> str:
    """Remove any Slack credentials or webhook URLs from error strings."""
    cleaned = str(error_text or "Slack delivery failed")
    if webhook_url:
        cleaned = cleaned.replace(webhook_url, "[REDACTED_WEBHOOK]")
    if bot_token:
        cleaned = cleaned.replace(bot_token, "[REDACTED_TOKEN]")
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED_SECRET]", cleaned)
    return cleaned[:300]


class SlackDeliveryError(Exception):
    pass


class SlackDeliveryService:
    def __init__(
        self,
        webhook_url: str | None = None,
        bot_token: str | None = None,
        client: httpx.Client | None = None,
        public_app_url: str | None = None,
    ) -> None:
        self.webhook_url = (webhook_url or "").strip() or None
        self.bot_token = (bot_token or "").strip() or None
        self.client = client or httpx.Client(timeout=15)
        self.public_app_url = (public_app_url or "").strip().rstrip("/") or None

    @classmethod
    def from_environment(cls, client: httpx.Client | None = None) -> "SlackDeliveryService":
        return cls(
            webhook_url=os.getenv("SLACK_WEBHOOK_URL"),
            bot_token=os.getenv("SLACK_BOT_TOKEN"),
            client=client,
            public_app_url=os.getenv("MEETFLOW_PUBLIC_URL") or os.getenv("FRONTEND_URL"),
        )

    @property
    def is_configured(self) -> bool:
        return bool(self.webhook_url or self.bot_token)

    def status_summary(self) -> dict[str, bool]:
        return {
            "configured": self.is_configured,
            "webhook_configured": bool(self.webhook_url),
            "bot_configured": bool(self.bot_token),
        }

    def resolve_route(
        self,
        slack_user_id: str | None,
        owner_name: str | None,
    ) -> tuple[str | None, str]:
        """
        Determine delivery channel and owner label:
        - If bot_token and slack_user_id exist -> ('slack_dm', '<@slack_user_id>')
        - Else if webhook_url exists -> ('slack_webhook', '<@slack_user_id>' or escaped name)
        - Else -> (None, escaped name or 'Unassigned')
        """
        clean_uid = (slack_user_id or "").strip()
        if self.bot_token and clean_uid:
            return "slack_dm", f"<@{clean_uid}>"
        if self.webhook_url:
            if clean_uid:
                return "slack_webhook", f"<@{clean_uid}>"
            return "slack_webhook", escape_slack_text(owner_name) or "Unassigned"
        if clean_uid:
            return None, f"<@{clean_uid}>"
        return None, escape_slack_text(owner_name) or "Unassigned"

    def meeting_link(self, meeting_id: str, meeting_title: str) -> str:
        safe_title = escape_slack_text(meeting_title)
        path = f"/meetings/{meeting_id}"
        if self.public_app_url:
            return f"<{self.public_app_url}{path}|{safe_title}>"
        return f"{safe_title} ({path})"

    def format_reminder_message(
        self,
        *,
        task_title: str,
        due_date: str | None,
        timezone_name: str,
        meeting_id: str,
        meeting_title: str,
        owner_name: str | None,
        slack_user_id: str | None,
        reminder_type: str,
    ) -> tuple[str | None, str]:
        channel, owner_label = self.resolve_route(slack_user_id, owner_name)
        safe_task = escape_slack_text(task_title)
        due_label = f"{due_date} ({escape_slack_text(timezone_name)})" if due_date else "No due date"
        prefix = "Due today" if reminder_type == "due_today" else "Due tomorrow"
        meeting_ref = self.meeting_link(meeting_id, meeting_title)
        lines = [
            f"*Deadline reminder ({prefix})*",
            f"*Task:* {safe_task}",
            f"*Owner:* {owner_label}",
            f"*Due:* {due_label}",
            f"*Meeting:* {meeting_ref}",
        ]
        return channel, "\n".join(lines)

    def format_digest_message(
        self,
        *,
        owner_section: dict[str, Any],
        week_start: str,
        week_end: str,
        timezone_name: str,
        slack_user_id: str | None,
    ) -> tuple[str | None, str]:
        owner_name = owner_section.get("owner") or "Unassigned"
        channel, owner_label = self.resolve_route(slack_user_id, owner_name)
        lines = [
            f"*MeetFlow Weekly Digest ({week_start} to {week_end}, {escape_slack_text(timezone_name)})*",
            f"*Person:* {owner_label}",
        ]
        sections = (
            ("Assigned", owner_section.get("assigned", []), "description"),
            ("Completed", owner_section.get("completed", []), "description"),
            ("Pending", owner_section.get("pending", []), "description"),
            ("Upcoming deadlines", owner_section.get("upcoming", []), "description"),
            ("Overdue", owner_section.get("overdue", []), "description"),
            ("Decisions", owner_section.get("decisions", []), "decision"),
            ("Changed commitments", owner_section.get("changed_commitments", []), "explanation"),
            ("Unresolved conflicts", owner_section.get("unresolved_conflicts", []), "explanation"),
        )
        has_items = False
        for label, items, key in sections:
            if not items:
                continue
            has_items = True
            lines.append(f"\n*{label} ({len(items)}):*")
            for item in items[:10]:
                text = escape_slack_text(item.get(key) or item.get("description") or "")
                due = item.get("due_date")
                due_suffix = f" (due {due})" if due else ""
                lines.append(f"• {text}{due_suffix}")
            if len(items) > 10:
                lines.append(f"• …and {len(items) - 10} more")
        if not has_items:
            lines.append("No activity for this week.")
        return channel, "\n".join(lines)

    def send_message(self, channel: str, text: str, slack_user_id: str | None = None) -> None:
        if channel == "slack_dm":
            if not self.bot_token or not slack_user_id:
                raise SlackDeliveryError("Missing Slack bot token or slack_user_id for DM.")
            try:
                response = self.client.post(
                    SLACK_POST_MESSAGE_URL,
                    headers={"Authorization": f"Bearer {self.bot_token}"},
                    json={"channel": slack_user_id, "text": text},
                )
                response.raise_for_status()
                body = response.json()
                if not isinstance(body, dict) or not body.get("ok"):
                    err = body.get("error") if isinstance(body, dict) else "unknown_error"
                    raise SlackDeliveryError(f"Slack DM rejected: {err}")
            except httpx.HTTPError as error:
                raise SlackDeliveryError(
                    sanitize_slack_error(f"Slack DM request failed: {error}", self.webhook_url, self.bot_token)
                ) from error
            except ValueError as error:
                raise SlackDeliveryError("Slack returned invalid JSON.") from error
            return

        if channel == "slack_webhook":
            if not self.webhook_url:
                raise SlackDeliveryError("SLACK_WEBHOOK_URL is not configured.")
            try:
                response = self.client.post(
                    self.webhook_url,
                    json={"text": text},
                )
                response.raise_for_status()
            except httpx.HTTPError as error:
                raise SlackDeliveryError(
                    sanitize_slack_error(f"Slack webhook request failed: {error}", self.webhook_url, self.bot_token)
                ) from error
            return

        raise SlackDeliveryError(f"Unsupported Slack channel: {channel}")

    def send_test_message(self) -> str:
        if not self.is_configured:
            raise SlackDeliveryError("Slack is not configured.")
        if self.webhook_url:
            self.send_message("slack_webhook", "MeetFlow Slack integration test message.")
            return "slack_webhook"
        # Bot token only: verify auth.test without leaking token
        try:
            response = self.client.post(
                "https://slack.com/api/auth.test",
                headers={"Authorization": f"Bearer {self.bot_token}"},
            )
            response.raise_for_status()
            body = response.json()
            if not isinstance(body, dict) or not body.get("ok"):
                err = body.get("error") if isinstance(body, dict) else "unknown_error"
                raise SlackDeliveryError(f"Slack auth check failed: {err}")
            return "slack_dm"
        except httpx.HTTPError as error:
            raise SlackDeliveryError(
                sanitize_slack_error(f"Slack auth check failed: {error}", self.webhook_url, self.bot_token)
            ) from error
        except ValueError as error:
            raise SlackDeliveryError("Slack returned invalid JSON.") from error


def ensure_reminder_delivery_record(
    connection: sqlite3.Connection,
    *,
    reminder_id: str,
    person_id: str | None,
    channel: str | None,
    now_iso: str,
    workspace_id: str | None = None,
) -> None:
    """Idempotently create a pending delivery record for a delivered in-app reminder."""
    dedupe_key = f"reminder:{reminder_id}"
    connection.execute(
        """
        INSERT INTO notification_deliveries (
            id, workspace_id, kind, dedupe_key, target_id, person_id, channel,
            status, attempts, created_at, updated_at
        ) VALUES (?, ?, 'reminder', ?, ?, ?, ?, 'pending', 0, ?, ?)
        ON CONFLICT(dedupe_key) DO NOTHING
        """,
        (str(uuid4()), workspace_id, dedupe_key, reminder_id, person_id, channel, now_iso, now_iso),
    )


def _deliver_reminder_row(
    connection: sqlite3.Connection,
    slack_service: SlackDeliveryService,
    row,
    current: datetime,
    current_iso: str,
) -> int:
    # Skip if task completed, unapproved, reminder dismissed, or owner deactivated
    skip_reason = None
    if row["task_status"] == "completed":
        skip_reason = "Task completed"
    elif row["approval_status"] != "approved":
        skip_reason = "Task not approved"
    elif row["reminder_status"] == "dismissed":
        skip_reason = "Reminder dismissed"
    elif row["owner_person_id"] and not row["person_active"]:
        skip_reason = "Owner deactivated"

    if skip_reason:
        with connection:
            connection.execute(
                """
                UPDATE notification_deliveries
                SET status = 'skipped',
                    last_error = ?,
                    next_retry_at = NULL,
                    updated_at = ?
                WHERE id = ? AND status = 'pending'
                """,
                (skip_reason, current_iso, row["delivery_id"]),
            )
        return 0

    owner_name = row["person_display_name"] or row["owner"]
    channel, text = slack_service.format_reminder_message(
        task_title=row["description"],
        due_date=row["due_date"],
        timezone_name=row["timezone"],
        meeting_id=row["meeting_id"],
        meeting_title=row["meeting_title"],
        owner_name=owner_name,
        slack_user_id=row["slack_user_id"],
        reminder_type=row["reminder_type"],
    )

    if not channel:
        with connection:
            connection.execute(
                """
                UPDATE notification_deliveries
                SET status = 'skipped',
                    channel = 'none',
                    last_error = 'No webhook fallback for user without slack_user_id',
                    next_retry_at = NULL,
                    updated_at = ?
                WHERE id = ? AND status = 'pending'
                """,
                (current_iso, row["delivery_id"]),
            )
        return 0

    # Atomic claim before sending so concurrent/restarted pollers never double-send
    with connection:
        claim_cursor = connection.execute(
            """
            UPDATE notification_deliveries
            SET status = 'sending',
                channel = ?,
                attempts = attempts + 1,
                updated_at = ?
            WHERE id = ?
              AND status = 'pending'
              AND attempts < ?
            """,
            (channel, current_iso, row["delivery_id"], MAX_DELIVERY_ATTEMPTS),
        )
    if claim_cursor.rowcount != 1:
        return 0

    new_attempts = row["attempts"] + 1
    try:
        slack_service.send_message(
            channel=channel,
            text=text,
            slack_user_id=row["slack_user_id"],
        )
    except SlackDeliveryError as error:
        safe_error = sanitize_slack_error(
            str(error), slack_service.webhook_url, slack_service.bot_token
        )
        logger.warning(
            "Slack reminder delivery failed (delivery_id=%s, attempt=%d/%d)",
            row["delivery_id"],
            new_attempts,
            MAX_DELIVERY_ATTEMPTS,
        )
        if new_attempts >= MAX_DELIVERY_ATTEMPTS:
            with connection:
                connection.execute(
                    """
                    UPDATE notification_deliveries
                    SET status = 'failed',
                        last_error = ?,
                        next_retry_at = NULL,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (safe_error, current_iso, row["delivery_id"]),
                )
        else:
            delay = BASE_BACKOFF_SECONDS * (2 ** (new_attempts - 1))
            next_retry = (current + timedelta(seconds=delay)).isoformat()
            with connection:
                connection.execute(
                    """
                    UPDATE notification_deliveries
                    SET status = 'pending',
                        last_error = ?,
                        next_retry_at = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (safe_error, next_retry, current_iso, row["delivery_id"]),
                )
        return 0

    with connection:
        connection.execute(
            """
            UPDATE notification_deliveries
            SET status = 'sent',
                sent_at = ?,
                last_error = NULL,
                next_retry_at = NULL,
                updated_at = ?
            WHERE id = ?
            """,
            (current_iso, current_iso, row["delivery_id"]),
        )
    return 1


def process_pending_reminder_deliveries(
    database,
    slack_service: SlackDeliveryService,
    now: datetime | None = None,
    workspace_id: str | None = None,
) -> int:
    """
    Atomically claim and deliver pending/retryable Slack reminder notifications.
    Iterates per workspace so deliveries never cross workspaces.
    Returns count of successfully sent messages.
    """
    if not slack_service.is_configured:
        return 0

    current = now or datetime.now(timezone.utc)
    current_iso = current.isoformat()
    sent_count = 0

    with database.connect() as connection:
        if workspace_id is not None:
            workspace_ids: list[str | None] = [workspace_id]
        else:
            ws_rows = connection.execute(
                "SELECT id FROM workspaces ORDER BY created_at ASC"
            ).fetchall()
            workspace_ids = [*[r["id"] for r in ws_rows], None]

        for ws_id in workspace_ids:
            ws_filter = "AND m.workspace_id = ?" if ws_id is not None else "AND m.workspace_id IS NULL"
            params = (
                (MAX_DELIVERY_ATTEMPTS, current_iso, ws_id)
                if ws_id is not None
                else (MAX_DELIVERY_ATTEMPTS, current_iso)
            )
            rows = connection.execute(
                f"""
                SELECT nd.id AS delivery_id, nd.target_id AS reminder_id, nd.attempts,
                       r.status AS reminder_status, r.reminder_type, r.timezone,
                       t.id AS task_id, t.description, t.owner, t.due_date,
                       t.task_status, t.approval_status, t.meeting_id, t.owner_person_id,
                       m.title AS meeting_title,
                       p.display_name AS person_display_name, p.slack_user_id, p.active AS person_active
                FROM notification_deliveries nd
                JOIN reminders r ON r.id = nd.target_id
                JOIN tasks t ON t.id = r.task_id
                JOIN meetings m ON m.id = t.meeting_id
                LEFT JOIN people p ON p.id = t.owner_person_id
                WHERE nd.kind = 'reminder'
                  AND nd.status = 'pending'
                  AND nd.attempts < ?
                  AND (nd.next_retry_at IS NULL OR nd.next_retry_at <= ?)
                  {ws_filter}
                ORDER BY nd.created_at ASC
                """,
                params,
            ).fetchall()

            for row in rows:
                sent_count += _deliver_reminder_row(
                    connection, slack_service, row, current, current_iso
                )

    return sent_count
