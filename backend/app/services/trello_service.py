import json
import os
import re
from urllib.parse import urlsplit
from typing import Any

import httpx

from app.security import redact_secrets


class TrelloConfigurationError(Exception):
    pass


class TrelloSyncError(Exception):
    pass


class TrelloDiscoveryError(Exception):
    pass


class TrelloDiscoveryService:
    BASE_URL = "https://api.trello.com/1"

    def __init__(self, api_key: str, token: str, client: httpx.Client | None = None) -> None:
        self.api_key = api_key
        self.token = token
        self.client = client or httpx.Client(timeout=20)

    @classmethod
    def from_environment(cls) -> "TrelloDiscoveryService":
        api_key = os.getenv("TRELLO_API_KEY")
        token = os.getenv("TRELLO_TOKEN")
        if not api_key or not token:
            raise TrelloConfigurationError(
                "Set TRELLO_API_KEY and TRELLO_TOKEN in backend/.env."
            )
        return cls(api_key, token)

    def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        query = {"key": self.api_key, "token": self.token}
        if params:
            query.update(params)
        try:
            response = self.client.get(f"{self.BASE_URL}/{path}", params=query)
        except httpx.HTTPError as error:
            raise TrelloDiscoveryError("Trello could not be reached.") from error
        if response.status_code == 401:
            raise TrelloDiscoveryError("Trello rejected the API key or token.")
        if response.status_code == 403:
            raise TrelloDiscoveryError("Trello denied access to the requested resource.")
        if response.status_code >= 400:
            raise TrelloDiscoveryError(
                f"Trello returned HTTP {response.status_code} while fetching data."
            )
        try:
            return response.json()
        except ValueError as error:
            raise TrelloDiscoveryError("Trello returned invalid JSON.") from error

    def authenticate(self) -> dict[str, str]:
        member = self._get("members/me", {"fields": "id,fullName,username"})
        if not isinstance(member, dict) or not member.get("id"):
            raise TrelloDiscoveryError("Trello did not return an authenticated member.")
        return {
            "id": str(member["id"]),
            "name": str(member.get("fullName") or member.get("username") or "Trello member"),
            "username": str(member.get("username") or ""),
        }

    def discover(self) -> dict[str, Any]:
        member = self.authenticate()
        organizations = self._get(
            "members/me/organizations",
            {"fields": "id,displayName,name"},
        )
        if not isinstance(organizations, list):
            raise TrelloDiscoveryError("Trello did not return a workspace list.")

        workspaces = []
        workspace_by_id = {}
        for organization in organizations:
            if not isinstance(organization, dict) or not organization.get("id"):
                continue
            workspace = {
                "id": str(organization["id"]),
                "name": str(
                    organization.get("displayName")
                    or organization.get("name")
                    or "Unnamed workspace"
                ),
                "boards": [],
            }
            workspaces.append(workspace)
            workspace_by_id[workspace["id"]] = workspace

        boards = self._get(
            "members/me/boards",
            {"fields": "id,name,idOrganization,closed", "filter": "open"},
        )
        if not isinstance(boards, list):
            raise TrelloDiscoveryError("Trello did not return a board list.")

        personal_boards = []
        for board in boards:
            if not isinstance(board, dict) or not board.get("id"):
                continue
            board_id = str(board["id"])
            lists = self._get(
                f"boards/{board_id}/lists",
                {"fields": "id,name,closed", "filter": "open"},
            )
            if not isinstance(lists, list):
                raise TrelloDiscoveryError(
                    f"Trello did not return lists for board {board_id}."
                )
            board_result = {
                "id": board_id,
                "name": str(board.get("name") or "Unnamed board"),
                "lists": [
                    {"id": str(item["id"]), "name": str(item.get("name") or "Unnamed list")}
                    for item in lists
                    if isinstance(item, dict) and item.get("id")
                ],
            }
            organization_id = board.get("idOrganization")
            if organization_id and str(organization_id) in workspace_by_id:
                workspace_by_id[str(organization_id)]["boards"].append(board_result)
            else:
                personal_boards.append(board_result)

        return {
            "authenticated": True,
            "member": member,
            "workspaces": workspaces,
            "personal_boards": personal_boards,
        }


class TrelloTaskSyncService:
    BASE_URL = "https://api.trello.com/1/cards"

    def __init__(
        self,
        api_key: str,
        token: str,
        list_id: str,
        owner_member_ids: dict[str, str] | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.api_key = api_key
        self.token = token
        self.list_id = list_id
        self.owner_member_ids = owner_member_ids or {}
        self.client = client or httpx.Client(timeout=20)

    @classmethod
    def from_environment(
        cls,
        list_id: str | None = None,
    ) -> "TrelloTaskSyncService":
        api_key = os.getenv("TRELLO_API_KEY")
        token = os.getenv("TRELLO_TOKEN")
        destination_list_id = list_id or os.getenv("TRELLO_LIST_ID")
        if not api_key or not token:
            raise TrelloConfigurationError(
                "Set TRELLO_API_KEY and TRELLO_TOKEN in backend/.env."
            )
        if not destination_list_id:
            raise TrelloConfigurationError(
                "Select a Trello destination list in Settings."
            )
        owner_member_ids: dict[str, str] = {}
        configured_map = os.getenv("TRELLO_OWNER_MEMBER_IDS", "")
        if configured_map:
            try:
                parsed = json.loads(configured_map)
                if not isinstance(parsed, dict):
                    raise ValueError
                owner_member_ids = {
                    str(name).strip().casefold(): str(member_id).strip()
                    for name, member_id in parsed.items()
                    if str(name).strip() and str(member_id).strip()
                }
            except (json.JSONDecodeError, ValueError) as error:
                raise TrelloConfigurationError(
                    "TRELLO_OWNER_MEMBER_IDS must be a JSON object mapping owner names "
                    "to Trello member IDs."
                ) from error
        return cls(api_key, token, destination_list_id, owner_member_ids)

    def create_card(self, task: Any) -> tuple[str, str | None]:
        description_parts = [
            task["description"],
            f"Source meeting: {task['meeting_title']} ({task['meeting_id']})",
        ]
        if task["owner"]:
            description_parts.append(f"Owner: {task['owner']}")
        deadline_text = task.get("deadline_text") or task.get("due_date_text")
        if deadline_text:
            description_parts.append(f"Deadline: {deadline_text}")
        if task["evidence_text"]:
            description_parts.append(f"Evidence: {task['evidence_text']}")

        payload: dict[str, str] = {
            "key": self.api_key,
            "token": self.token,
            "idList": self.list_id,
            "name": task["description"],
            "desc": "\n".join(description_parts),
        }
        if task["due_date"]:
            payload["due"] = f"{task['due_date']}T23:59:59Z"

        # Prefer roster trello_member_id (passed by API layer) over env-based mapping.
        # Never assign by name-only match; env fallback is kept only if roster_trello_member_id
        # is explicitly absent (None vs "").
        roster_member_id = task.get("roster_trello_member_id")
        if roster_member_id:
            payload["idMembers"] = roster_member_id
        elif roster_member_id is None:
            # No roster mapping provided — fall back to legacy env map (deprecated path).
            owner = task.get("owner")
            if owner:
                legacy_member_id = self.owner_member_ids.get(str(owner).strip().casefold())
                if legacy_member_id:
                    payload["idMembers"] = legacy_member_id

        try:
            response = self.client.post(self.BASE_URL, data=payload)
            response.raise_for_status()
            card = response.json()
            card_id = card.get("id")
            if not isinstance(card_id, str) or not card_id:
                raise TrelloSyncError("Trello returned an invalid card response.")
            card_url = card.get("shortUrl") or card.get("url")
            if isinstance(card_url, str):
                parsed_url = urlsplit(card_url)
                if parsed_url.scheme != "https" or parsed_url.hostname not in {
                    "trello.com",
                    "www.trello.com",
                }:
                    card_url = None
            else:
                short_link = card.get("shortLink")
                card_url = (
                    f"https://trello.com/c/{short_link}"
                    if isinstance(short_link, str)
                    and re.fullmatch(r"[A-Za-z0-9]+", short_link)
                    else None
                )
            return card_id, card_url
        except httpx.HTTPError as error:
            safe_error = redact_secrets(str(error), (self.api_key, self.token))
            raise TrelloSyncError(f"Trello API request failed: {safe_error}") from error
        except ValueError as error:
            raise TrelloSyncError("Trello returned invalid JSON.") from error
