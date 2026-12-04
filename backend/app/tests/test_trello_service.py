import httpx

from app.services.trello_service import TrelloDiscoveryService, TrelloTaskSyncService


class MockHttpxClient:
    def __init__(self, response: httpx.Response) -> None:
        self.response = response
        self.request_payload = None

    def post(self, url, data):
        self.request_payload = {"url": url, "data": data}
        return self.response


def test_trello_card_contains_meeting_source_and_mapped_owner() -> None:
    response = httpx.Response(
        200,
        json={"id": "card-123", "shortUrl": "https://trello.com/c/short-123/card"},
        request=httpx.Request("POST", "https://api.trello.com/1/cards"),
    )
    client = MockHttpxClient(response)
    service = TrelloTaskSyncService(
        api_key="key",
        token="token",
        list_id="list-123",
        owner_member_ids={"mina": "member-456"},
        client=client,
    )
    task = {
        "description": "Send the revised brief",
        "owner": "Mina",
        "due_date": "2026-12-04",
        "due_date_text": None,
        "evidence_text": "Mina: I will send the revised brief.",
        "meeting_id": "meeting-123",
        "meeting_title": "Launch sync",
    }

    card_id, card_url = service.create_card(task)

    assert card_id == "card-123"
    assert card_url == "https://trello.com/c/short-123/card"
    payload = client.request_payload["data"]
    assert payload["idList"] == "list-123"
    assert payload["idMembers"] == "member-456"
    assert payload["due"] == "2026-12-04T23:59:59Z"
    assert "Source meeting: Launch sync (meeting-123)" in payload["desc"]


class MockDiscoveryHttpxClient:
    def __init__(self) -> None:
        self.calls = []

    def get(self, url, params):
        self.calls.append({"url": url, "params": params})
        if url.endswith("/members/me"):
            return httpx.Response(
                200,
                json={"id": "member-1", "fullName": "MeetFlow User", "username": "meetflow"},
                request=httpx.Request("GET", url),
            )
        if url.endswith("/members/me/organizations"):
            return httpx.Response(
                200,
                json=[{"id": "workspace-1", "displayName": "Engineering"}],
                request=httpx.Request("GET", url),
            )
        if url.endswith("/members/me/boards"):
            return httpx.Response(
                200,
                json=[
                    {"id": "board-1", "name": "Delivery", "idOrganization": "workspace-1", "closed": False},
                    {"id": "board-2", "name": "Personal board", "idOrganization": None, "closed": False},
                ],
                request=httpx.Request("GET", url),
            )
        if url.endswith("/boards/board-1/lists"):
            return httpx.Response(
                200,
                json=[{"id": "list-1", "name": "To do", "closed": False}],
                request=httpx.Request("GET", url),
            )
        if url.endswith("/boards/board-2/lists"):
            return httpx.Response(
                200,
                json=[{"id": "list-2", "name": "Ideas", "closed": False}],
                request=httpx.Request("GET", url),
            )
        raise AssertionError("Unexpected Trello discovery URL")


def test_trello_discovery_maps_workspaces_boards_and_lists() -> None:
    client = MockDiscoveryHttpxClient()
    service = TrelloDiscoveryService(
        api_key="test-key",
        token="test-token",
        client=client,
    )

    discovery = service.discover()

    assert discovery["authenticated"] is True
    assert discovery["member"]["name"] == "MeetFlow User"
    assert discovery["workspaces"][0]["name"] == "Engineering"
    assert discovery["workspaces"][0]["boards"][0]["name"] == "Delivery"
    assert discovery["workspaces"][0]["boards"][0]["lists"][0]["name"] == "To do"
    assert discovery["personal_boards"][0]["name"] == "Personal board"
