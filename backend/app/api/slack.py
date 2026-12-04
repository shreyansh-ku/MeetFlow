from contextlib import closing

from fastapi import APIRouter, Depends, HTTPException, Request

from app.security import rate_limit
from app.services.audit_service import record_request_audit
from app.services.slack_service import SlackDeliveryError, SlackDeliveryService
from app.services.workspace_service import ActiveWorkspace, require_workspace_admin

router = APIRouter(tags=["digests"], dependencies=[Depends(require_workspace_admin)])


def _get_slack_service(request: Request) -> SlackDeliveryService:
    return getattr(request.app.state, "slack_service", None) or SlackDeliveryService.from_environment()


@router.get("/settings/slack")
def get_slack_settings(
    request: Request,
    _workspace: ActiveWorkspace = Depends(require_workspace_admin),
) -> dict:
    service = _get_slack_service(request)
    return service.status_summary()


@router.post("/settings/slack/test", dependencies=[Depends(rate_limit("slack_test"))])
def test_slack_settings(
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace_admin),
) -> dict:
    service = _get_slack_service(request)
    if not service.is_configured:
        raise HTTPException(
            status_code=409,
            detail="Slack is not configured. Set SLACK_WEBHOOK_URL or SLACK_BOT_TOKEN in backend/.env.",
        )
    try:
        channel = service.send_test_message()
    except SlackDeliveryError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    with closing(request.app.state.database.connect()) as connection:
        record_request_audit(
            connection,
            request,
            action="settings.slack_tested",
            target_type="slack_settings",
            workspace_id=workspace.id,
            details={"channel": channel},
            commit=True,
        )
    return {"ok": True, "channel": channel}
