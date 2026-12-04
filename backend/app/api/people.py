from sqlite3 import Connection
from typing import Iterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.schemas.people import PersonCreate, PersonResponse, PersonSuggestion, PersonUpdate
from app.services.audit_service import record_request_audit
from app.services.auth_service import require_user
from app.services.workspace_service import (
    ActiveWorkspace,
    require_workspace,
    require_workspace_admin,
)
from app.services.people_service import (
    PersonConflictError,
    create_person,
    deactivate_person,
    get_person,
    get_roster_suggestions,
    list_people,
    reactivate_person,
    update_person,
)

router = APIRouter(prefix="/api/people", tags=["people"], dependencies=[Depends(require_user)])


def get_connection(request: Request) -> Iterator[Connection]:
    connection = request.app.state.database.connect()
    try:
        yield connection
    finally:
        connection.close()


@router.get("", response_model=list[PersonResponse])
def get_people(
    active_only: bool = Query(default=False),
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> list[PersonResponse]:
    return list_people(connection, active_only=active_only, workspace_id=workspace.id)


@router.post(
    "",
    response_model=PersonResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_person(
    payload: PersonCreate,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace_admin),
    connection: Connection = Depends(get_connection),
) -> PersonResponse:
    try:
        with connection:
            person = create_person(connection, payload, workspace_id=workspace.id)
            record_request_audit(
                connection,
                request,
                action="people.created",
                target_type="person",
                target_id=person.id,
                workspace_id=workspace.id,
                details={"display_name": person.display_name},
            )
            return person
    except ValueError as err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(err))


@router.get("/suggestions", response_model=list[PersonSuggestion])
def get_suggestions(
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> list[PersonSuggestion]:
    return get_roster_suggestions(connection, workspace_id=workspace.id)


@router.get("/{person_id}", response_model=PersonResponse)
def get_single_person(
    person_id: str,
    workspace: ActiveWorkspace = Depends(require_workspace),
    connection: Connection = Depends(get_connection),
) -> PersonResponse:
    person = get_person(connection, person_id, workspace_id=workspace.id)
    if not person:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Person not found")
    return person


@router.patch(
    "/{person_id}",
    response_model=PersonResponse,
)
def edit_person(
    person_id: str,
    payload: PersonUpdate,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace_admin),
    connection: Connection = Depends(get_connection),
) -> PersonResponse:
    try:
        with connection:
            person = update_person(
                connection, person_id, payload, workspace_id=workspace.id
            )
            record_request_audit(
                connection,
                request,
                action="people.updated",
                target_type="person",
                target_id=person_id,
                workspace_id=workspace.id,
                details={"display_name": person.display_name},
            )
            return person
    except KeyError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Person not found")
    except ValueError as err:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(err))


@router.post(
    "/{person_id}/deactivate",
    response_model=PersonResponse,
)
def deactivate_single_person(
    person_id: str,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace_admin),
    connection: Connection = Depends(get_connection),
) -> PersonResponse:
    try:
        with connection:
            person = deactivate_person(connection, person_id, workspace_id=workspace.id)
            record_request_audit(
                connection,
                request,
                action="people.deactivated",
                target_type="person",
                target_id=person_id,
                workspace_id=workspace.id,
                details={"display_name": person.display_name},
            )
            return person
    except KeyError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Person not found")


@router.post(
    "/{person_id}/reactivate",
    response_model=PersonResponse,
)
def reactivate_single_person(
    person_id: str,
    request: Request,
    workspace: ActiveWorkspace = Depends(require_workspace_admin),
    connection: Connection = Depends(get_connection),
) -> PersonResponse:
    try:
        with connection:
            person = reactivate_person(connection, person_id, workspace_id=workspace.id)
            record_request_audit(
                connection,
                request,
                action="people.reactivated",
                target_type="person",
                target_id=person_id,
                workspace_id=workspace.id,
                details={"display_name": person.display_name},
            )
            return person
    except KeyError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Person not found")
    except PersonConflictError as err:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(err))
