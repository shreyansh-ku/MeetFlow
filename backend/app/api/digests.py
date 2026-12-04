from datetime import date, datetime, timezone
from sqlite3 import Connection
from typing import Iterator
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from app.security import rate_limit
from app.services.audit_service import record_request_audit
from app.services.auth_service import require_user
from app.services.digest_service import build_weekly_digest, monday_for
from app.services.slack_service import (
    SlackDeliveryError,
    SlackDeliveryService,
    sanitize_slack_error,
)
from app.services.workspace_service import (
    ActiveWorkspace,
    require_workspace,
    require_workspace_admin,
)

router = APIRouter(tags=["digests"], dependencies=[Depends(require_user)])


def get_connection(request: Request) -> Iterator[Connection]:
    connection = request.app.state.database.connect()
    try:
        yield connection
    finally:
        connection.close()


def _get_slack_service(request: Request) -> SlackDeliveryService:
    return getattr(request.app.state, "slack_service", None) or SlackDeliveryService.from_environment()


class DigestSlackPreviewRequest(BaseModel):
    week_start: date | None = None
    person_id: str | None = None
    owner: str


class DigestSlackSendRequest(BaseModel):
    week_start: date | None = None
    person_id: str | None = None
    owner: str
    confirm: bool = False
    retry: bool = False


def _find_owner_section(digest: dict, person_id: str | None, owner: str) -> dict:
    for section in digest["owners"]:
        if person_id and section.get("person_id") == person_id:
            return section
        if not person_id and not section.get("person_id") and section.get("owner") == owner:
            return section
    raise HTTPException(status_code=404, detail="Digest section not found for owner.")


def _owner_dedupe_key(
    week_start_iso: str, section: dict, workspace_id: str | None = None
) -> str:
    pid = section.get("person_id")
    prefix = f"digest:{workspace_id}:{week_start_iso}" if workspace_id else f"digest:{week_start_iso}"
    if pid:
        return f"{prefix}:{pid}"
    label = section.get("owner")
    if label == "Not in roster":
        return f"{prefix}:__not_in_roster__"
    if label == "Unassigned":
        return f"{prefix}:__unassigned__"
    return f"{prefix}:{label}"


@router.get("/digests/weekly")
def weekly_digest(
    request: Request,
    week_start: date | None = Query(default=None),
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> dict:
    target = week_start or date.today()
    if week_start is not None and week_start.weekday() != 0:
        raise HTTPException(status_code=422, detail="week_start must be a Monday.")
    digest = build_weekly_digest(
        connection,
        monday_for(target),
        workspace_id=workspace.id,
    )
    slack_service = _get_slack_service(request)
    digest["slack_configured"] = slack_service.is_configured
    return digest


@router.post("/digests/weekly/preview")
def preview_weekly_digest_slack(
    payload: DigestSlackPreviewRequest,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> dict:
    target = payload.week_start or date.today()
    if payload.week_start is not None and payload.week_start.weekday() != 0:
        raise HTTPException(status_code=422, detail="week_start must be a Monday.")
    digest = build_weekly_digest(
        connection, monday_for(target), workspace_id=workspace.id
    )
    section = _find_owner_section(digest, payload.person_id, payload.owner)
    slack_service = _get_slack_service(request)
    channel, message = slack_service.format_digest_message(
        owner_section=section,
        week_start=digest["week_start"],
        week_end=digest["week_end"],
        timezone_name=digest["timezone"],
        slack_user_id=section.get("slack_user_id"),
    )
    return {
        "week_start": digest["week_start"],
        "owner": section["owner"],
        "person_id": section.get("person_id"),
        "channel": channel or "none",
        "slack_configured": slack_service.is_configured,
        "message": message,
    }


@router.post("/digests/weekly/send", dependencies=[Depends(rate_limit("slack_send"))])
def send_weekly_digest_slack(
    payload: DigestSlackSendRequest,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace_admin),
    connection: Connection = Depends(get_connection),
) -> dict:
    if not payload.confirm:
        raise HTTPException(
            status_code=422,
            detail="Explicit confirmation is required before sending a digest to Slack.",
        )
    slack_service = _get_slack_service(request)
    if not slack_service.is_configured:
        raise HTTPException(status_code=409, detail="Slack is not configured.")

    target = payload.week_start or date.today()
    if payload.week_start is not None and payload.week_start.weekday() != 0:
        raise HTTPException(status_code=422, detail="week_start must be a Monday.")
    digest = build_weekly_digest(
        connection, monday_for(target), workspace_id=workspace.id
    )
    section = _find_owner_section(digest, payload.person_id, payload.owner)
    channel, message = slack_service.format_digest_message(
        owner_section=section,
        week_start=digest["week_start"],
        week_end=digest["week_end"],
        timezone_name=digest["timezone"],
        slack_user_id=section.get("slack_user_id"),
    )
    if not channel:
        raise HTTPException(
            status_code=409,
            detail="No Slack webhook configured and owner has no slack_user_id for DM.",
        )

    dedupe_key = _owner_dedupe_key(digest["week_start"], section, workspace.id)
    now_iso = datetime.now(timezone.utc).isoformat()
    existing = connection.execute(
        "SELECT id, status, attempts, channel, sent_at, last_error FROM notification_deliveries WHERE dedupe_key = ?",
        (dedupe_key,),
    ).fetchone()

    if existing and existing["status"] == "sent":
        return {
            "status": "sent",
            "channel": existing["channel"],
            "attempts": existing["attempts"],
            "sent_at": existing["sent_at"],
            "last_error": None,
            "deduplicated": True,
        }

    if existing is None:
        delivery_id = str(uuid4())
        with connection:
            connection.execute(
                """
                INSERT INTO notification_deliveries (
                    id, workspace_id, kind, dedupe_key, target_id, person_id, channel,
                    status, attempts, created_at, updated_at
                ) VALUES (?, ?, 'digest', ?, ?, ?, ?, 'pending', 0, ?, ?)
                ON CONFLICT(dedupe_key) DO NOTHING
                """,
                (
                    delivery_id,
                    workspace.id,
                    dedupe_key,
                    digest["week_start"],
                    section.get("person_id"),
                    channel,
                    now_iso,
                    now_iso,
                ),
            )
        existing = connection.execute(
            "SELECT id, status, attempts FROM notification_deliveries WHERE dedupe_key = ?",
            (dedupe_key,),
        ).fetchone()
    elif existing["status"] == "failed" and not payload.retry:
        # Explicit confirm/retry can re-attempt a failed digest delivery
        pass

    with connection:
        claim = connection.execute(
            """
            UPDATE notification_deliveries
            SET status = 'sending',
                channel = ?,
                attempts = attempts + 1,
                updated_at = ?
            WHERE id = ? AND status IN ('pending', 'failed')
            """,
            (channel, now_iso, existing["id"]),
        )
    if claim.rowcount != 1:
        refreshed = connection.execute(
            "SELECT status, channel, attempts, sent_at, last_error FROM notification_deliveries WHERE id = ?",
            (existing["id"],),
        ).fetchone()
        return dict(refreshed)

    try:
        slack_service.send_message(
            channel=channel,
            text=message,
            slack_user_id=section.get("slack_user_id"),
        )
    except SlackDeliveryError as error:
        safe_error = sanitize_slack_error(
            str(error), slack_service.webhook_url, slack_service.bot_token
        )
        with connection:
            connection.execute(
                """
                UPDATE notification_deliveries
                SET status = 'failed',
                    last_error = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (safe_error, now_iso, existing["id"]),
            )
            record_request_audit(
                connection,
                request,
                action="digest.slack_failed",
                target_type="digest",
                target_id=dedupe_key,
                details={"owner": section["owner"], "channel": channel},
            )
        refreshed = connection.execute(
            "SELECT status, channel, attempts, sent_at, last_error FROM notification_deliveries WHERE id = ?",
            (existing["id"],),
        ).fetchone()
        return dict(refreshed)

    with connection:
        connection.execute(
            """
            UPDATE notification_deliveries
            SET status = 'sent',
                sent_at = ?,
                last_error = NULL,
                updated_at = ?
            WHERE id = ?
            """,
            (now_iso, now_iso, existing["id"]),
        )
        record_request_audit(
            connection,
            request,
            action="digest.slack_sent",
            target_type="digest",
            target_id=dedupe_key,
            details={"owner": section["owner"], "channel": channel},
        )
    refreshed = connection.execute(
        "SELECT status, channel, attempts, sent_at, last_error FROM notification_deliveries WHERE id = ?",
        (existing["id"],),
    ).fetchone()
    return dict(refreshed)
