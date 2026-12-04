"""
Phase 15 — Slack delivery for reminders and weekly digest.
All Slack HTTP calls are mocked; no live Slack, Groq, or Trello calls.
"""
import logging
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from app.db.database import SQLiteDatabase
from app.main import create_app
from app.schemas.people import PersonCreate
from app.services.people_service import create_person
from app.services.reminder_service import reconcile_reminders, schedule_task_reminders
from app.services.slack_service import (
    MAX_DELIVERY_ATTEMPTS,
    SlackDeliveryService,
    escape_slack_text,
    process_pending_reminder_deliveries,
)
from app.tests.auth_helpers import authenticated_client


def _init_db(tmp_path: Path, name: str = "slack_test.db") -> SQLiteDatabase:
    db = SQLiteDatabase(tmp_path / name)
    db.initialize()
    return db


def _seed_task_and_due_reminder(
    db: SQLiteDatabase,
    *,
    owner_name: str = "Asha",
    slack_user_id: str | None = "U12345",
    task_title: str = "Prepare release notes",
    meeting_title: str = "Release Sync",
    due_date_str: str = "2026-11-20",
    task_status: str = "pending",
) -> tuple[str, str, str, str]:
    with db.connect() as conn:
        with conn:
            person = create_person(
                conn,
                PersonCreate(
                    display_name=owner_name,
                    timezone="America/New_York",
                    slack_user_id=slack_user_id,
                ),
            )
            mid = str(uuid4())
            tid = str(uuid4())
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """
                INSERT INTO meetings (id, title, meeting_date, transcript, analysis_status, created_at)
                VALUES (?, ?, ?, 'Asha: Prepare release notes.', 'completed', ?)
                """,
                (mid, meeting_title, due_date_str, now),
            )
            conn.execute(
                """
                INSERT INTO tasks (
                    id, meeting_id, source_item_key, description, evidence_text, confidence,
                    owner, owner_person_id, due_date, approval_status, task_status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'Asha: Prepare release notes.', 'high', ?, ?, ?, 'approved', ?, ?, ?)
                """,
                (tid, mid, tid, task_title, owner_name, person.id, due_date_str, task_status, now, now),
            )
            schedule_task_reminders(conn, tid, date.fromisoformat(due_date_str))
            rem = conn.execute("SELECT id FROM reminders WHERE task_id = ? LIMIT 1", (tid,)).fetchone()
            rid = rem["id"]
    return person.id, mid, tid, rid


def _make_ok_client(dm_ok: bool = True) -> MagicMock:
    client = MagicMock(spec=httpx.Client)
    resp = MagicMock()
    resp.status_code = 200
    resp.raise_for_status = MagicMock()
    resp.json.return_value = {"ok": dm_ok}
    client.post.return_value = resp
    return client


def test_webhook_and_dm_routing(tmp_path: Path) -> None:
    """Bot token + slack_user_id routes to DM; webhook-only mentions <@slack_user_id> or plain name."""
    client = _make_ok_client()
    dm_service = SlackDeliveryService(
        webhook_url="https://hooks.slack.com/services/T00/B00/SECRET",
        bot_token="xoxb-secret-token",
        client=client,
    )
    ch1, msg1 = dm_service.format_reminder_message(
        task_title="Ship docs",
        due_date="2026-11-20",
        timezone_name="America/New_York",
        meeting_id="m1",
        meeting_title="Sync",
        owner_name="Asha",
        slack_user_id="U999",
        reminder_type="due_today",
    )
    assert ch1 == "slack_dm"
    assert "America/New_York" in msg1
    dm_service.send_message(ch1, msg1, slack_user_id="U999")
    assert client.post.call_args[0][0] == "https://slack.com/api/chat.postMessage"
    assert client.post.call_args[1]["json"]["channel"] == "U999"

    # Webhook fallback when bot token absent
    webhook_service = SlackDeliveryService(
        webhook_url="https://hooks.slack.com/services/T00/B00/SECRET",
        bot_token=None,
        client=client,
    )
    ch2, msg2 = webhook_service.format_reminder_message(
        task_title="Ship docs",
        due_date="2026-11-20",
        timezone_name="UTC",
        meeting_id="m1",
        meeting_title="Sync",
        owner_name="Asha",
        slack_user_id="U999",
        reminder_type="before_due",
    )
    assert ch2 == "slack_webhook"
    assert "<@U999>" in msg2

    # Plain name when slack_user_id absent
    ch3, msg3 = webhook_service.format_reminder_message(
        task_title="Ship docs",
        due_date="2026-11-20",
        timezone_name="UTC",
        meeting_id="m1",
        meeting_title="Sync",
        owner_name="External Bob",
        slack_user_id=None,
        reminder_type="before_due",
    )
    assert ch3 == "slack_webhook"
    assert "External Bob" in msg3


def test_mention_escaping() -> None:
    """User-controlled text cannot trigger @channel/@here/@everyone or raw Slack links."""
    raw = "Check <!channel> and <!here> & @everyone <http://evil.example|click>"
    escaped = escape_slack_text(raw)
    assert "<!channel>" not in escaped
    assert "<!here>" not in escaped
    assert "&lt;!channel&gt;" in escaped
    assert "&lt;!here&gt;" in escaped
    assert "&amp;" in escaped
    assert "<http://evil.example|click>" not in escaped
    assert "@everyone" not in escaped


def test_dedupe_on_repeated_poller_runs_and_restart(tmp_path: Path) -> None:
    """Repeated reconcile_reminders calls and simulated restart never send the same reminder twice."""
    db = _init_db(tmp_path)
    _seed_task_and_due_reminder(db, due_date_str="2026-11-20")
    client = _make_ok_client()
    slack = SlackDeliveryService(
        webhook_url="https://hooks.slack.com/services/T00/B00/SECRET",
        client=client,
    )
    due_now = datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc)

    reconcile_reminders(db, now=due_now, slack_service=slack)
    assert client.post.call_count == 2  # before_due + due_today both due by Nov 20 15:00 UTC

    # Repeated poller run + simulated restart (new service instance against same DB)
    reconcile_reminders(db, now=due_now + timedelta(minutes=1), slack_service=slack)
    restarted_slack = SlackDeliveryService(
        webhook_url="https://hooks.slack.com/services/T00/B00/SECRET",
        client=client,
    )
    reconcile_reminders(db, now=due_now + timedelta(minutes=2), slack_service=restarted_slack)
    assert client.post.call_count == 2


def test_retry_backoff_and_final_failure_and_secret_redaction(tmp_path: Path, caplog) -> None:
    """Failed sends retry with backoff up to MAX_DELIVERY_ATTEMPTS, then mark failed; secrets never leak."""
    db = _init_db(tmp_path)
    _, _, _, rid = _seed_task_and_due_reminder(db, due_date_str="2026-11-20")

    secret_webhook = "https://hooks.slack.com/services/T99/B99/SUPERSECRET123"
    secret_token = "xoxb-999999-SUPERSECRETTOKEN"
    failing_client = MagicMock(spec=httpx.Client)
    failing_client.post.side_effect = httpx.ConnectError(
        f"Connection error posting to {secret_webhook} with {secret_token}"
    )

    slack = SlackDeliveryService(
        webhook_url=secret_webhook,
        bot_token=secret_token,
        client=failing_client,
    )
    t0 = datetime(2026, 11, 20, 15, 0, tzinfo=timezone.utc)

    with caplog.at_level(logging.WARNING):
        reconcile_reminders(db, now=t0, slack_service=slack)
        # Attempt 2 after backoff
        process_pending_reminder_deliveries(db, slack, now=t0 + timedelta(seconds=61))
        # Attempt 3 after backoff -> hits MAX_DELIVERY_ATTEMPTS (3)
        process_pending_reminder_deliveries(db, slack, now=t0 + timedelta(seconds=300))

    # No secret in logs
    assert secret_webhook not in caplog.text
    assert secret_token not in caplog.text

    with db.connect() as conn:
        row = conn.execute(
            "SELECT status, attempts, last_error FROM notification_deliveries WHERE dedupe_key = ?",
            (f"reminder:{rid}",),
        ).fetchone()
    assert row["status"] == "failed"
    assert row["attempts"] == MAX_DELIVERY_ATTEMPTS
    assert secret_webhook not in (row["last_error"] or "")
    assert secret_token not in (row["last_error"] or "")

    # Manual retry via API recovers when Slack works again
    app = create_app(tmp_path / "slack_test.db")
    ok_client = _make_ok_client()
    app.state.slack_service = SlackDeliveryService(
        webhook_url=secret_webhook,
        bot_token=secret_token,
        client=ok_client,
    )
    with authenticated_client(app, role="admin") as api_client:
        res = api_client.post(f"/api/reminders/{rid}/retry-slack")
        assert res.status_code == 200
        assert res.json()["status"] == "sent"


def test_skipped_when_task_completed(tmp_path: Path) -> None:
    """Pending delivery is marked skipped and never sent if task is completed before delivery."""
    db = _init_db(tmp_path)
    person_id, _, tid, rid = _seed_task_and_due_reminder(db, due_date_str="2026-11-20")
    now_iso = datetime.now(timezone.utc).isoformat()
    with db.connect() as conn:
        with conn:
            conn.execute(
                """
                INSERT INTO notification_deliveries (
                    id, kind, dedupe_key, target_id, person_id, channel,
                    status, attempts, created_at, updated_at
                ) VALUES (?, 'reminder', ?, ?, ?, 'slack_webhook', 'pending', 0, ?, ?)
                """,
                (str(uuid4()), f"reminder:{rid}", rid, person_id, now_iso, now_iso),
            )
            conn.execute("UPDATE tasks SET task_status = 'completed' WHERE id = ?", (tid,))

    client = _make_ok_client()
    slack = SlackDeliveryService(
        webhook_url="https://hooks.slack.com/services/T00/B00/SECRET",
        client=client,
    )
    sent = process_pending_reminder_deliveries(db, slack)
    assert sent == 0
    assert client.post.call_count == 0

    with db.connect() as conn:
        row = conn.execute(
            "SELECT status, last_error FROM notification_deliveries WHERE target_id = ?",
            (rid,),
        ).fetchone()
    assert row["status"] == "skipped"
    assert "completed" in (row["last_error"] or "").lower()


def test_digest_sends_only_after_confirm_and_settings_never_leak_secrets(tmp_path: Path) -> None:
    """Preview sends nothing; send requires confirm=true; settings never expose secrets."""
    db = _init_db(tmp_path, name="digest_slack.db")
    person_id, _, _, _ = _seed_task_and_due_reminder(
        db,
        owner_name="Priya",
        slack_user_id="U777",
        due_date_str="2026-11-18",
    )

    secret_webhook = "https://hooks.slack.com/services/T11/B11/VERYSECRET"
    secret_token = "xoxb-111111-VERYSECRET"
    client = _make_ok_client()
    app = create_app(tmp_path / "digest_slack.db")
    app.state.slack_service = SlackDeliveryService(
        webhook_url=secret_webhook,
        bot_token=secret_token,
        client=client,
    )

    with authenticated_client(app, role="admin") as api_client:
        # Clear any startup reminder deliveries triggered during app lifespan
        client.post.reset_mock()

        settings_res = api_client.get("/api/settings/slack")
        assert settings_res.status_code == 200
        assert settings_res.json() == {
            "configured": True,
            "webhook_configured": True,
            "bot_configured": True,
        }
        assert secret_webhook not in settings_res.text
        assert secret_token not in settings_res.text

        # Preview must not send anything
        prev_res = api_client.post(
            "/api/digests/weekly/preview",
            json={"week_start": "2026-11-16", "person_id": person_id, "owner": "Priya"},
        )
        assert prev_res.status_code == 200
        assert "Prepare release notes" in prev_res.json()["message"]
        assert client.post.call_count == 0

        # Send without confirm=true must fail 422
        unconfirmed = api_client.post(
            "/api/digests/weekly/send",
            json={"week_start": "2026-11-16", "person_id": person_id, "owner": "Priya", "confirm": False},
        )
        assert unconfirmed.status_code == 422
        assert client.post.call_count == 0

        # Send with confirm=true sends once
        confirmed = api_client.post(
            "/api/digests/weekly/send",
            json={"week_start": "2026-11-16", "person_id": person_id, "owner": "Priya", "confirm": True},
        )
        assert confirmed.status_code == 200
        assert confirmed.json()["status"] == "sent"
        assert client.post.call_count == 1

        # Second send deduplicates
        dup = api_client.post(
            "/api/digests/weekly/send",
            json={"week_start": "2026-11-16", "person_id": person_id, "owner": "Priya", "confirm": True},
        )
        assert dup.status_code == 200
        assert dup.json()["deduplicated"] is True
        assert client.post.call_count == 1


def test_app_unchanged_when_slack_unconfigured(tmp_path: Path, monkeypatch) -> None:
    """With no Slack env vars, reminders and digest work normally in-app with zero deliveries."""
    monkeypatch.delenv("SLACK_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("SLACK_BOT_TOKEN", raising=False)
    db = _init_db(tmp_path, name="unconfigured.db")
    _seed_task_and_due_reminder(db, due_date_str="2026-11-18")

    app = create_app(tmp_path / "unconfigured.db")
    with authenticated_client(app, role="admin") as api_client:
        rem_res = api_client.get("/api/reminders")
        assert rem_res.status_code == 200
        assert rem_res.json()["slack_configured"] is False

        dig_res = api_client.get("/api/digests/weekly?week_start=2026-11-16")
        assert dig_res.status_code == 200
        assert dig_res.json()["slack_configured"] is False

        cfg_res = api_client.get("/api/settings/slack")
        assert cfg_res.status_code == 200
        assert cfg_res.json()["configured"] is False

    with db.connect() as conn:
        count = conn.execute("SELECT COUNT(*) AS n FROM notification_deliveries").fetchone()["n"]
    assert count == 0


def test_legacy_db_migration_adds_notification_deliveries(tmp_path: Path) -> None:
    """Opening a legacy DB without notification_deliveries creates the table without error."""
    legacy_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_path)
    conn.execute(
        """
        CREATE TABLE meetings (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            meeting_date TEXT,
            transcript TEXT NOT NULL,
            analysis_status TEXT NOT NULL DEFAULT 'not_started',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()

    db = SQLiteDatabase(legacy_path)
    db.initialize()
    with db.connect() as check_conn:
        table = check_conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='notification_deliveries'"
        ).fetchone()
    assert table is not None
