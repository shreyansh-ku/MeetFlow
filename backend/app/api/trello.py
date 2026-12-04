from datetime import datetime, timezone
from sqlite3 import Connection
from typing import Iterator

from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.services.audit_service import record_request_audit
from app.services.workspace_service import ActiveWorkspace, require_workspace_admin
from app.services.trello_service import (
    TrelloConfigurationError,
    TrelloDiscoveryError,
    TrelloDiscoveryService,
)

router = APIRouter(tags=["trello"], dependencies=[Depends(require_workspace_admin)])


def get_connection(request: Request) -> Iterator[Connection]:
    connection = request.app.state.database.connect()
    try:
        yield connection
    finally:
        connection.close()


class TrelloDestination(BaseModel):
    workspace_id: str | None = None
    board_id: str
    list_id: str


@router.get("/trello/discovery")
def discover_trello(
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace_admin),
    connection: Connection = Depends(get_connection),
) -> dict:
    service = getattr(request.app.state, "trello_discovery_service", None)
    if service is None:
        try:
            service = TrelloDiscoveryService.from_environment()
        except TrelloConfigurationError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error

    try:
        data = service.discover()
    except TrelloDiscoveryError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    row = connection.execute(
        """
        SELECT trello_workspace_id, workspace_name, board_id, board_name, list_id, list_name,
               updated_at
        FROM trello_config
        WHERE workspace_id = ?
        """,
        (workspace.id,),
    ).fetchone()
    data["configured"] = (
        {
            "workspace_id": row["trello_workspace_id"],
            "workspace_name": row["workspace_name"],
            "board_id": row["board_id"],
            "board_name": row["board_name"],
            "list_id": row["list_id"],
            "list_name": row["list_name"],
            "updated_at": row["updated_at"],
        }
        if row
        else None
    )
    return data


@router.put("/trello/config")
def save_trello_config(
    destination: TrelloDestination,
    request: Request,
    active_workspace: ActiveWorkspace = Depends(require_workspace_admin),
    connection: Connection = Depends(get_connection),
) -> dict:
    service = getattr(request.app.state, "trello_discovery_service", None)
    if service is None:
        try:
            service = TrelloDiscoveryService.from_environment()
        except TrelloConfigurationError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
    try:
        data = service.discover()
    except TrelloDiscoveryError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    workspace_name = None
    matching_board = None
    if destination.workspace_id:
        workspace = next(
            (
                item
                for item in data["workspaces"]
                if item["id"] == destination.workspace_id
            ),
            None,
        )
        if workspace is None:
            raise HTTPException(status_code=422, detail="Selected workspace was not found.")
        workspace_name = workspace["name"]
        matching_board = next(
            (
                item
                for item in workspace["boards"]
                if item["id"] == destination.board_id
            ),
            None,
        )
    else:
        matching_board = next(
            (
                item
                for item in data["personal_boards"]
                if item["id"] == destination.board_id
            ),
            None,
        )

    if matching_board is None:
        raise HTTPException(
            status_code=422,
            detail="Selected board is not available under the selected workspace.",
        )
    matching_list = next(
        (item for item in matching_board["lists"] if item["id"] == destination.list_id),
        None,
    )
    if matching_list is None:
        raise HTTPException(
            status_code=422,
            detail="Selected list is not available under the selected board.",
        )

    updated_at = datetime.now(timezone.utc).isoformat()
    connection.execute(
        """
        INSERT INTO trello_config (
            id, workspace_id, trello_workspace_id, workspace_name, board_id, board_name,
            list_id, list_name, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(workspace_id) DO UPDATE SET
            trello_workspace_id = excluded.trello_workspace_id,
            workspace_name = excluded.workspace_name,
            board_id = excluded.board_id,
            board_name = excluded.board_name,
            list_id = excluded.list_id,
            list_name = excluded.list_name,
            updated_at = excluded.updated_at
        """,
        (
            str(uuid4()),
            active_workspace.id,
            destination.workspace_id,
            workspace_name,
            matching_board["id"],
            matching_board["name"],
            matching_list["id"],
            matching_list["name"],
            updated_at,
        ),
    )
    record_request_audit(
        connection,
        request,
        action="settings.trello_updated",
        target_type="trello_config",
        target_id=matching_list["id"],
        workspace_id=active_workspace.id,
        details={
            "workspace_id": destination.workspace_id,
            "board_id": matching_board["id"],
            "list_id": matching_list["id"],
        },
    )
    connection.commit()
    return {
        "workspace_id": destination.workspace_id,
        "workspace_name": workspace_name,
        "board_id": matching_board["id"],
        "board_name": matching_board["name"],
        "list_id": matching_list["id"],
        "list_name": matching_list["name"],
        "updated_at": updated_at,
    }
