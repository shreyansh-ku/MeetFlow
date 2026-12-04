import json
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.db.database import SQLiteDatabase
from app.main import create_app
from app.tests.auth_helpers import authenticated_client
from app.schemas.analysis import ActionItemExtraction, DecisionExtraction, MeetingAnalysis
from app.schemas.comparison import (
    ComparisonAnalysis,
    ComparisonClassification,
)
from app.services.comparison_service import (
    GroqComparisonService,
    compare_and_store,
    retrieve_prior_items,
    retrieve_relevant_candidates,
)
from app.services.groq_service import OutputValidationError


def action(
    description: str,
    owner: str,
    due_date_text: str,
    evidence: str,
    speaker_name: str | None = None,
):
    return ActionItemExtraction(
        description=description,
        owner=owner,
        due_date=None,
        due_date_text=due_date_text,
        evidence_text=evidence,
        confidence="high",
        speaker_name=speaker_name,
        speaker_attribution_status="identified" if speaker_name else "unknown",
    )


def insert_meeting(connection, meeting_id, title, meeting_date, created_at, analysis):
    connection.execute(
        """
        INSERT INTO meetings (
            id, title, meeting_date, transcript, analysis_status, analysis_json,
            comparison_status, created_at
        ) VALUES (?, ?, ?, ?, 'completed', ?, 'not_started', ?)
        """,
        (
            meeting_id,
            title,
            meeting_date,
            "Source transcript",
            analysis.model_dump_json(),
            created_at,
        ),
    )


class FakeComparisonService:
    def __init__(self, error=None, comparison_type="possible_deadline_change") -> None:
        self.calls = 0
        self.error = error
        self.comparison_type = comparison_type

    def classify(self, current_items, prior_items, allowed_pairs):
        self.calls += 1
        if self.error:
            raise self.error
        current_id, prior_id = next(iter(allowed_pairs))
        return ComparisonAnalysis(
            comparisons=[
                ComparisonClassification(
                    current_item_id=current_id,
                    earlier_item_id=prior_id,
                    comparison_type=self.comparison_type,
                    explanation="The later meeting refers to the same commitment.",
                    uncertainty="Confirm that the earlier commitment remains active.",
                )
            ]
        )


def test_retrieves_only_earlier_analyzed_items(tmp_path) -> None:
    database = SQLiteDatabase(tmp_path / "retrieval.db")
    database.initialize()
    connection = database.connect()
    analysis = MeetingAnalysis(
        summary="Frontend commitment.",
        decisions=[
            DecisionExtraction(
                decision="Deliver the frontend",
                evidence_text="Rahul will deliver the frontend by Friday.",
                confidence="high",
            )
        ],
        action_items=[],
    )
    insert_meeting(connection, "older", "Sprint sync", "2026-11-12", "2026-11-12T10:00:00+00:00", analysis)
    insert_meeting(connection, "future", "Future sync", "2026-11-20", "2026-11-20T10:00:00+00:00", analysis)
    connection.execute(
        """
        INSERT INTO meetings (
            id, title, meeting_date, transcript, analysis_status, created_at
        ) VALUES ('current', 'Current sync', '2026-11-19', '', 'not_started',
                  '2026-11-19T10:00:00+00:00')
        """
    )
    connection.commit()

    result = retrieve_prior_items(connection, "current")

    assert [item["meeting_id"] for item in result] == ["older"]
    connection.close()


def test_comparison_stores_both_source_evidence_without_changing_prior(tmp_path) -> None:
    database = SQLiteDatabase(tmp_path / "comparison.db")
    database.initialize()
    connection = database.connect()
    earlier_quote = "Rahul will deliver the frontend by Friday."
    current_quote = "Rahul says the frontend will be ready by Tuesday."
    earlier_analysis = MeetingAnalysis(
        summary="Frontend due Friday.",
        decisions=[],
        action_items=[
            action(
                "Deliver the frontend",
                "Rahul",
                "by Friday",
                earlier_quote,
                speaker_name="Mina",
            )
        ],
    )
    current_analysis = MeetingAnalysis(
        summary="Frontend now due Tuesday.",
        decisions=[],
        action_items=[
            action(
                "Finish the frontend",
                "Rahul",
                "by Tuesday",
                current_quote,
                speaker_name="Mina",
            )
        ],
    )
    insert_meeting(
        connection,
        "earlier",
        "Sprint sync",
        "2026-11-12",
        "2026-11-12T10:00:00+00:00",
        earlier_analysis,
    )
    insert_meeting(
        connection,
        "current",
        "Standup",
        "2026-11-19",
        "2026-11-19T10:00:00+00:00",
        current_analysis,
    )
    connection.commit()
    service = FakeComparisonService()

    result = compare_and_store(connection, "current", current_analysis, service)
    restored = connection.execute(
        "SELECT analysis_json FROM meetings WHERE id = 'earlier'"
    ).fetchone()

    assert result.status == "completed"
    assert result.earlier_meetings_count == 1
    assert len(result.items) == 1
    assert result.items[0].earlier.evidence_text == earlier_quote
    assert result.items[0].current.evidence_text == current_quote
    assert result.items[0].earlier.speaker_name == "Mina"
    assert result.items[0].current.speaker_name == "Mina"
    assert result.items[0].comparison_type == "possible_deadline_change"
    assert MeetingAnalysis.model_validate_json(restored["analysis_json"]) == earlier_analysis
    assert service.calls == 1
    connection.close()


def test_reaffirmation_is_classified_and_preserves_both_quotes(tmp_path) -> None:
    database = SQLiteDatabase(tmp_path / "reaffirmation.db")
    database.initialize()
    connection = database.connect()
    earlier_quote = "Mina will send the launch brief by Friday."
    current_quote = "Mina confirmed the launch brief remains due Friday."
    earlier_analysis = MeetingAnalysis(
        summary="The brief is due Friday.",
        decisions=[],
        action_items=[action("Send launch brief", "Mina", "by Friday", earlier_quote)],
    )
    current_analysis = MeetingAnalysis(
        summary="The Friday deadline was reaffirmed.",
        decisions=[],
        action_items=[action("Send launch brief", "Mina", "by Friday", current_quote)],
    )
    insert_meeting(
        connection,
        "earlier",
        "Planning",
        "2026-11-12",
        "2026-11-12T10:00:00+00:00",
        earlier_analysis,
    )
    insert_meeting(
        connection,
        "current",
        "Follow-up",
        "2026-11-19",
        "2026-11-19T10:00:00+00:00",
        current_analysis,
    )
    connection.commit()

    result = compare_and_store(
        connection,
        "current",
        current_analysis,
        FakeComparisonService(comparison_type="reaffirmation"),
    )

    assert result.items[0].comparison_type == "reaffirmation"
    assert result.items[0].earlier.evidence_text == earlier_quote
    assert result.items[0].current.evidence_text == current_quote
    connection.close()


def test_retrieval_uses_shared_owner_or_meaningful_terms() -> None:
    current = {
        "id": "current:action_item:0",
        "description": "Deliver frontend update",
        "owner": "Rahul",
        "due_date_text": "by Tuesday",
        "evidence_text": "Rahul says the frontend will be ready by Tuesday.",
    }
    earlier = {
        "id": "earlier:action_item:0",
        "description": "Deliver frontend",
        "owner": "Rahul",
        "due_date_text": "by Friday",
        "evidence_text": "Rahul will deliver the frontend by Friday.",
    }
    unrelated = {
        "id": "other:action_item:0",
        "description": "Prepare design review",
        "owner": "Mina",
        "due_date_text": None,
        "evidence_text": "Mina will prepare the design review.",
    }

    current_result, prior_result, pairs = retrieve_relevant_candidates(
        [current],
        [earlier, unrelated],
    )

    assert [item["id"] for item in current_result] == [current["id"]]
    assert [item["id"] for item in prior_result] == [earlier["id"]]
    assert pairs == {(current["id"], earlier["id"])}


def test_groq_comparison_rejects_pair_outside_retrieval_candidates() -> None:
    response_body = {
        "comparisons": [
            {
                "current_item_id": "current:action_item:0",
                "earlier_item_id": "not-a-candidate",
                "comparison_type": "possible_conflict",
                "explanation": "The statements differ.",
                "uncertainty": "The items may be unrelated.",
            }
        ]
    }
    client = Mock()
    client.chat.completions.create.side_effect = [
        SimpleNamespace(
            choices=[
                SimpleNamespace(message=SimpleNamespace(content=json.dumps(response_body)))
            ]
        )
    ] * 2
    service = GroqComparisonService(client, "openai/gpt-oss-120b")
    current = [{"id": "current:action_item:0"}]
    prior = [{"id": "earlier:action_item:0"}]

    with pytest.raises(OutputValidationError):
        service.classify(
            current,
            prior,
            {("current:action_item:0", "earlier:action_item:0")},
        )

    assert client.chat.completions.create.call_count == 2


@pytest.mark.parametrize(
    "comparison_type",
    [
        "possible_deadline_change",
        "possible_owner_change",
        "possible_scope_change",
        "possible_conflict",
        "possible_duplicate",
        "possibly_related",
        "reaffirmation",
        "unclear",
    ],
)
def test_groq_comparison_accepts_supported_classifications(comparison_type) -> None:
    response_body = {
        "comparisons": [
            {
                "current_item_id": "current:action_item:0",
                "earlier_item_id": "earlier:action_item:0",
                "comparison_type": comparison_type,
                "explanation": "The statements may refer to the same commitment.",
                "uncertainty": "This may be an intentional update. Please review.",
            }
        ]
    }
    client = Mock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[
            SimpleNamespace(message=SimpleNamespace(content=json.dumps(response_body)))
        ]
    )
    service = GroqComparisonService(client, "openai/gpt-oss-120b")

    result = service.classify(
        [{"id": "current:action_item:0"}],
        [{"id": "earlier:action_item:0"}],
        {("current:action_item:0", "earlier:action_item:0")},
    )

    assert result.comparisons[0].comparison_type == comparison_type


def test_groq_can_return_no_comparisons_for_unrelated_candidates() -> None:
    client = Mock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content='{"comparisons": []}'))]
    )
    service = GroqComparisonService(client, "openai/gpt-oss-120b")

    result = service.classify(
        [{"id": "current:action_item:0"}],
        [{"id": "earlier:action_item:0"}],
        {("current:action_item:0", "earlier:action_item:0")},
    )

    assert result.comparisons == []


def test_comparison_endpoint_persists_results_and_returns_both_quotes(tmp_path) -> None:
    app = create_app(tmp_path / "comparison-api.db")
    earlier_quote = "Rahul will deliver the frontend by Friday."
    current_quote = "Rahul says the frontend will be ready by Tuesday."
    earlier_analysis = MeetingAnalysis(
        summary="Frontend due Friday.",
        decisions=[],
        action_items=[
            action("Deliver the frontend", "Rahul", "by Friday", earlier_quote)
        ],
    )
    current_analysis = MeetingAnalysis(
        summary="Frontend now due Tuesday.",
        decisions=[],
        action_items=[
            action("Finish the frontend", "Rahul", "by Tuesday", current_quote)
        ],
    )

    class FakeAnalysis:
        result = earlier_analysis

        def analyze(self, **_):
            return self.result

    app.state.analysis_service = FakeAnalysis()
    app.state.comparison_service = FakeComparisonService()

    with authenticated_client(app) as client:
        earlier = client.post(
            "/api/meetings",
            json={
                "title": "Sprint sync",
                "meeting_date": "2026-11-12",
                "transcript": earlier_quote,
            },
        ).json()
        client.post(f"/api/meetings/{earlier['id']}/analyze")
        app.state.analysis_service.result = current_analysis
        current = client.post(
            "/api/meetings",
            json={
                "title": "Standup",
                "meeting_date": "2026-11-19",
                "transcript": current_quote,
            },
        ).json()
        client.post(f"/api/meetings/{current['id']}/analyze")
        compared = client.post(f"/api/meetings/{current['id']}/compare")
        fetched = client.get(f"/api/meetings/{current['id']}/comparisons")
        comparison_id = fetched.json()["items"][0]["id"]
        decision = client.post(
            f"/api/meetings/{current['id']}/comparisons/{comparison_id}/decision",
            json={"decision": "accept_new"},
        )
        earlier_after_decision = client.get(f"/api/meetings/{earlier['id']}")
        current_after_decision = client.get(f"/api/meetings/{current['id']}")

    assert compared.status_code == 200
    assert compared.json()["status"] == "completed"
    assert compared.json()["items"][0]["earlier"]["evidence_text"] == earlier_quote
    assert compared.json()["items"][0]["current"]["evidence_text"] == current_quote
    assert fetched.json() == compared.json()
    assert decision.status_code == 200
    assert decision.json()["items"][0]["review_decision"] == "accept_new"
    assert earlier_after_decision.json()["analysis"]["action_items"][0]["evidence_text"] == earlier_quote
    assert current_after_decision.json()["analysis"]["action_items"][0]["evidence_text"] == current_quote


def test_first_meeting_skips_provider_comparison(tmp_path) -> None:
    database = SQLiteDatabase(tmp_path / "first-meeting.db")
    database.initialize()
    connection = database.connect()
    current_analysis = MeetingAnalysis(
        summary="One action.",
        decisions=[],
        action_items=[
            action("Share the frontend update", "Rahul", "by Friday", "Share frontend.")
        ],
    )
    insert_meeting(
        connection,
        "only",
        "First meeting",
        "2026-11-19",
        "2026-11-19T10:00:00+00:00",
        current_analysis,
    )
    connection.commit()
    service = FakeComparisonService()

    result = compare_and_store(connection, "only", current_analysis, service)

    assert result.items == []
    assert result.earlier_meetings_count == 0
    assert service.calls == 0
    connection.close()


def test_comparison_provider_failure_preserves_analysis(tmp_path) -> None:
    from app.services.groq_service import GroqProviderError

    app = create_app(tmp_path / "comparison-failure.db")
    app.state.comparison_service = FakeComparisonService(error=GroqProviderError())
    earlier_quote = "Rahul will deliver the frontend by Friday."
    current_quote = "Rahul will deliver the frontend by Tuesday."
    analysis = MeetingAnalysis(
        summary="The frontend deadline changed.",
        decisions=[],
        action_items=[
            action("Deliver the frontend", "Rahul", "by Tuesday", current_quote)
        ],
    )
    earlier_analysis = MeetingAnalysis(
        summary="The frontend is due Friday.",
        decisions=[],
        action_items=[
            action("Deliver the frontend", "Rahul", "by Friday", earlier_quote)
        ],
    )

    with authenticated_client(app) as client:
        earlier = client.post(
            "/api/meetings",
            json={
                "title": "Earlier sync",
                "meeting_date": "2026-11-12",
                "transcript": earlier_quote,
            },
        ).json()
        current = client.post(
            "/api/meetings",
            json={
                "title": "Current sync",
                "meeting_date": "2026-11-19",
                "transcript": current_quote,
            },
        ).json()
        with closing(app.state.database.connect()) as connection:
            with connection:
                connection.execute(
                    "UPDATE meetings SET analysis_status='completed', analysis_json=? WHERE id=?",
                    (earlier_analysis.model_dump_json(), earlier["id"]),
                )
                connection.execute(
                    "UPDATE meetings SET analysis_status='completed', analysis_json=? WHERE id=?",
                    (analysis.model_dump_json(), current["id"]),
                )
        failed = client.post(f"/api/meetings/{current['id']}/compare")
        meeting_after_failure = client.get(f"/api/meetings/{current['id']}")
        comparison_after_failure = client.get(
            f"/api/meetings/{current['id']}/comparisons"
        )

    assert failed.status_code == 502
    assert meeting_after_failure.json()["analysis"]["summary"] == analysis.summary
    assert comparison_after_failure.json()["status"] == "failed"


def _decision_analysis(text: str, quote: str) -> MeetingAnalysis:
    return MeetingAnalysis(
        summary=text,
        decisions=[
            DecisionExtraction(
                decision=text,
                evidence_text=quote,
                confidence="high",
            )
        ],
        action_items=[],
    )


def test_different_projects_are_not_compared(tmp_path) -> None:
    database = SQLiteDatabase(tmp_path / "cross-project.db")
    database.initialize()
    finance = _decision_analysis(
        "Freeze vendor budget for Q4.",
        "CFO: Freeze vendor budget for Q4.",
    )
    design = _decision_analysis(
        "Select new brand vendor for Q4.",
        "Lead: Select new brand vendor for Q4.",
    )
    with closing(database.connect()) as connection:
        with connection:
            insert_meeting(connection, "finance", "Budget Freeze", "2026-11-10", "2026-11-10T10:00:00+00:00", finance)
            connection.execute("UPDATE meetings SET project_id = 'Finance' WHERE id = 'finance'")
            insert_meeting(connection, "design", "Brand Vendor", "2026-11-20", "2026-11-20T10:00:00+00:00", design)
            connection.execute("UPDATE meetings SET project_id = 'Design' WHERE id = 'design'")

        prior = retrieve_prior_items(connection, "design")
        service = FakeComparisonService(comparison_type="possible_conflict")
        result = compare_and_store(connection, "design", design, service)

    assert prior == []
    assert result.items == []
    assert service.calls == 0


def test_same_project_and_unscoped_history_included_for_scoped_meeting(tmp_path) -> None:
    database = SQLiteDatabase(tmp_path / "same-and-unscoped.db")
    database.initialize()
    design_old = _decision_analysis("Use Figma tokens.", "A: Use Figma tokens.")
    unscoped_old = _decision_analysis("Review brand guidelines.", "B: Review brand guidelines.")
    finance_old = _decision_analysis("Freeze vendor budget.", "C: Freeze vendor budget.")
    design_new = _decision_analysis("Update Figma brand tokens.", "A: Update Figma brand tokens.")

    with closing(database.connect()) as connection:
        with connection:
            insert_meeting(connection, "m-design-old", "Design 1", "2026-11-01", "2026-11-01T10:00:00+00:00", design_old)
            connection.execute("UPDATE meetings SET project_id = 'Design' WHERE id = 'm-design-old'")
            insert_meeting(connection, "m-unscoped", "Legacy", "2026-11-02", "2026-11-02T10:00:00+00:00", unscoped_old)
            insert_meeting(connection, "m-finance", "Finance 1", "2026-11-03", "2026-11-03T10:00:00+00:00", finance_old)
            connection.execute("UPDATE meetings SET project_id = 'Finance' WHERE id = 'm-finance'")
            insert_meeting(connection, "m-design-new", "Design 2", "2026-11-10", "2026-11-10T10:00:00+00:00", design_new)
            connection.execute("UPDATE meetings SET project_id = 'Design' WHERE id = 'm-design-new'")

        prior = retrieve_prior_items(connection, "m-design-new")
        unscoped_view = retrieve_prior_items(connection, "m-unscoped")

    prior_ids = {item["meeting_id"] for item in prior}
    assert prior_ids == {"m-design-old", "m-unscoped"}
    assert "m-finance" not in prior_ids
    # Unscoped meeting sees all earlier meetings across projects
    assert {item["meeting_id"] for item in unscoped_view} == {"m-design-old"}


def test_legacy_db_without_project_values_still_compares(tmp_path) -> None:
    database = SQLiteDatabase(tmp_path / "legacy-no-project.db")
    database.initialize()
    older = _decision_analysis("Use Notion.", "A: Use Notion.")
    newer = _decision_analysis("Use Notion for docs.", "A: Use Notion for docs.")
    with closing(database.connect()) as connection:
        with connection:
            insert_meeting(connection, "old", "Old", "2026-11-01", "2026-11-01T10:00:00+00:00", older)
            insert_meeting(connection, "new", "New", "2026-11-05", "2026-11-05T10:00:00+00:00", newer)
        prior = retrieve_prior_items(connection, "new")
        service = FakeComparisonService()
        result = compare_and_store(connection, "new", newer, service)

    assert [item["meeting_id"] for item in prior] == ["old"]
    assert len(result.items) == 1


def test_saved_cross_project_comparison_hidden_at_read_time_not_deleted(tmp_path) -> None:
    database_path = tmp_path / "stored-cross-project.db"
    database = SQLiteDatabase(database_path)
    database.initialize()
    finance = _decision_analysis("Freeze vendor budget.", "CFO: Freeze vendor budget.")
    design = _decision_analysis("Select brand vendor.", "Lead: Select brand vendor.")
    with closing(database.connect()) as connection:
        with connection:
            insert_meeting(connection, "m-fin", "Budget Freeze", "2026-11-10", "2026-11-10T10:00:00+00:00", finance)
            connection.execute("UPDATE meetings SET project_id = 'Finance' WHERE id = 'm-fin'")
            insert_meeting(connection, "m-des", "Brand Vendor", "2026-11-20", "2026-11-20T10:00:00+00:00", design)
            connection.execute("UPDATE meetings SET project_id = 'Design', comparison_status = 'completed' WHERE id = 'm-des'")
            connection.execute(
                """
                INSERT INTO comparisons (
                    id, current_meeting_id, earlier_meeting_id, current_item_id, earlier_item_id,
                    comparison_type, explanation, uncertainty, current_evidence_json, earlier_evidence_json,
                    review_decision, created_at
                ) VALUES (
                    'cmp-1', 'm-des', 'm-fin', 'current:decision:0', 'm-fin:decision:0',
                    'possible_conflict', 'Vendor conflict', 'Needs review', ?, ?, 'pending',
                    '2026-11-20T10:01:00+00:00'
                )
                """,
                (
                    json.dumps({
                        "meeting_id": "m-des", "meeting_title": "Brand Vendor", "meeting_date": "2026-11-20",
                        "item_type": "decision", "description": "Select brand vendor.", "evidence_text": "Lead: Select brand vendor.",
                    }),
                    json.dumps({
                        "meeting_id": "m-fin", "meeting_title": "Budget Freeze", "meeting_date": "2026-11-10",
                        "item_type": "decision", "description": "Freeze vendor budget.", "evidence_text": "CFO: Freeze vendor budget.",
                    }),
                ),
            )

    app = create_app(database_path)
    with authenticated_client(app) as client:
        comp_res = client.get("/api/meetings/m-des/comparisons")
        list_res = client.get("/api/meetings")
        assert comp_res.status_code == 200
        assert comp_res.json()["items"] == []
        des_item = next(m for m in list_res.json() if m["id"] == "m-des")
        assert des_item["possible_change_count"] == 0

    with closing(database.connect()) as connection:
        count = connection.execute("SELECT COUNT(*) FROM comparisons WHERE id = 'cmp-1'").fetchone()[0]
    assert count == 1
