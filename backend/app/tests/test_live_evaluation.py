from pathlib import Path
from types import SimpleNamespace

import pytest

from eval.run import (
    RateLimiter,
    _evaluate_conflicts,
    _match_action_fields,
    _match_actions,
    _missed_decision_diagnostics,
    assert_isolated_database_path,
    load_dataset,
)


def test_live_eval_dataset_is_synthetic_and_covers_required_cases():
    meetings, pairs = load_dataset()

    assert len(meetings) >= 10
    assert all(meeting["meeting_date"] for meeting in meetings)
    assert all(":" in meeting["transcript"] for meeting in meetings)
    assert {
        pair["expected_label"]
        for pair in pairs
    } >= {"contradicts", "supersedes", "consistent", "unrelated", "no_candidate"}
    assert any("next Friday" in meeting["transcript"] for meeting in meetings)
    assert any(
        "I can probably look into it." in meeting["transcript"]
        for meeting in meetings
    )
    assert any(
        action["owner"] is None
        for meeting in meetings
        for action in meeting["ground_truth"]["action_items"]
    )
    assert any(
        action["due_date"] is None
        for meeting in meetings
        for action in meeting["ground_truth"]["action_items"]
    )
    assert any(
        len(meeting["ground_truth"]["decisions"]) > 1 for meeting in meetings
    )
    assert any(
        not meeting["ground_truth"]["action_items"]
        and not meeting["ground_truth"]["decisions"]
        for meeting in meetings
    )
    assert all(pair.get("earlier_quote") and pair.get("later_quote") for pair in pairs)


def test_action_matching_requires_normalized_owner_and_title_or_quote():
    expected = [
        {
            "title": "Prepare the signed report",
            "owner": "Mina",
            "source_quote": "Mina: The report is ready.",
        }
    ]
    predicted = [
        SimpleNamespace(
            description="A completely different title",
            owner="  MINA ",
            evidence_text="  MINA:   The report is ready. ",
        )
    ]

    matches, missing, extra = _match_actions(expected, predicted)

    assert matches == [(0, 0)]
    assert missing == []
    assert extra == []


def test_action_matching_does_not_match_different_owner_even_with_same_quote():
    expected = [
        {
            "title": "Prepare the signed report",
            "owner": "Mina",
            "source_quote": "Mina: The report is ready.",
        }
    ]
    predicted = [
        SimpleNamespace(
            description="Prepare the signed report",
            owner="Ravi",
            evidence_text="Mina: The report is ready.",
        )
    ]

    matches, missing, extra = _match_actions(expected, predicted)

    assert matches == []
    assert missing == [0]
    assert extra == [0]


def test_field_accuracy_can_score_owner_mismatch_on_content_match():
    expected = [
        {
            "title": "Prepare the signed report",
            "owner": "Mina",
            "due_date": "2026-11-28",
            "source_quote": "Mina: The report is ready.",
        }
    ]
    predicted = [
        SimpleNamespace(
            description="Prepare the signed report",
            owner="Ravi",
            evidence_text="Mina: The report is ready.",
        )
    ]

    matches, missing, extra = _match_action_fields(expected, predicted)

    assert matches == [(0, 0)]
    assert missing == []
    assert extra == []


def test_missed_decision_diagnostics_include_exact_source_line():
    meeting = {
        "id": "confirmation-meeting",
        "transcript": (
            "Sara: Confirm rollout timing.\n"
            "Raj: We will publish the release notes."
        ),
        "ground_truth": {
            "decisions": [
                {
                    "text": "Rollout is confirmed for Monday.",
                    "source_quote": "Sara: Confirm rollout timing.",
                }
            ]
        },
    }
    analyses = {
        meeting["id"]: SimpleNamespace(
            decisions=[
                SimpleNamespace(
                    decision="Publish the release notes.",
                    evidence_text="Raj: We will publish the release notes.",
                )
            ]
        )
    }

    missed = _missed_decision_diagnostics([meeting], analyses)

    assert missed == [
        {
            "meeting_id": "confirmation-meeting",
            "ground_truth_decision": "Rollout is confirmed for Monday.",
            "transcript_line": "Sara: Confirm rollout timing.",
            "extracted_decisions_in_meeting": ["Publish the release notes."],
        }
    ]


def test_rate_limiter_retries_429_and_counts_each_request():
    class RateLimitError(Exception):
        status_code = 429

    calls = 0
    sleeps = []

    def request():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RateLimitError()
        return "ok"

    limiter = RateLimiter(
        0,
        max_retries=1,
        sleep=sleeps.append,
        monotonic=lambda: 0.0,
    )

    assert limiter.call(request) == "ok"
    assert limiter.api_calls == 2
    assert calls == 2
    assert sleeps == [1.0]


def test_unrelated_and_scope_pairs_are_not_retrieval_hits_or_misses():
    pairs = [
        {
            "description": "Unrelated pair not retrieved",
            "earlier_meeting_id": "old-1",
            "earlier_decision": "old decision 1",
            "later_meeting_id": "new-1",
            "later_decision": "new decision 1",
            "expected_label": "unrelated",
        },
        {
            "description": "Unrelated pair classified",
            "earlier_meeting_id": "old-2",
            "earlier_decision": "old decision 2",
            "later_meeting_id": "new-2",
            "later_decision": "new decision 2",
            "expected_label": "unrelated",
        },
        {
            "description": "Scope pair not retrieved",
            "earlier_meeting_id": "old-3",
            "earlier_decision": "old decision 3",
            "later_meeting_id": "new-3",
            "later_decision": "new decision 3",
            "expected_label": "no_candidate",
        },
        {
            "description": "Scope pair classified unrelated",
            "earlier_meeting_id": "old-4",
            "earlier_decision": "old decision 4",
            "later_meeting_id": "new-4",
            "later_decision": "new decision 4",
            "expected_label": "no_candidate",
        },
        {
            "description": "Positive pair",
            "earlier_meeting_id": "old-5",
            "earlier_decision": "old decision 5",
            "later_meeting_id": "new-5",
            "later_decision": "new decision 5",
            "expected_label": "consistent",
        },
        {
            "description": "Unrelated pair misclassified",
            "earlier_meeting_id": "old-6",
            "earlier_decision": "old decision 6",
            "later_meeting_id": "new-6",
            "later_decision": "new decision 6",
            "expected_label": "unrelated",
        },
    ]
    decision_ids = {
        (pair["earlier_meeting_id"], pair["earlier_decision"]): f"earlier-{index}"
        for index, pair in enumerate(pairs, start=1)
    }
    decision_ids.update(
        {
            (pair["later_meeting_id"], pair["later_decision"]): f"later-{index}"
            for index, pair in enumerate(pairs, start=1)
        }
    )
    classifier_records = [
        {
            "new_decision_id": "later-2",
            "earlier_decision_id": "earlier-2",
            "classification": "unrelated",
            "reason": "The decisions concern separate topics.",
        },
        {
            "new_decision_id": "later-4",
            "earlier_decision_id": "earlier-4",
            "classification": "unrelated",
            "reason": "The projects are distinct.",
        },
        {
            "new_decision_id": "later-5",
            "earlier_decision_id": "earlier-5",
            "classification": "consistent",
            "reason": "The decisions are compatible.",
        },
        {
            "new_decision_id": "later-6",
            "earlier_decision_id": "earlier-6",
            "classification": "contradicts",
            "reason": "The decisions conflict.",
        },
    ]
    retrieval_probes = {
        pair["description"]: {
            "embedding_retrieved_earlier": index in {2, 4, 5, 6},
            "token_overlap_retrieved_earlier": index in {2, 4, 5, 6},
        }
        for index, pair in enumerate(pairs, start=1)
    }

    metrics, failures = _evaluate_conflicts(
        pairs,
        decision_ids,
        classifier_records,
        retrieval_probes,
    )
    retrieval = metrics["retrieval"]

    assert retrieval["embedding"]["eligible_pairs"] == 1
    assert retrieval["embedding"]["hits"] == 1
    assert retrieval["token_overlap_baseline"]["eligible_pairs"] == 1
    assert retrieval["negative_pair_outcome"]["eligible_pairs"] == 5
    assert retrieval["negative_pair_outcome"]["embedding_correct"] == 4
    assert retrieval["negative_pair_exclusion"]["eligible_pairs"] == 2
    assert retrieval["negative_pair_exclusion"]["embedding_correct"] == 1
    assert metrics["confusion_matrix"]["unrelated"]["not_retrieved"] == 0
    assert sum(not result["outcome_correct"] for result in metrics["pairs"]) == 1
    assert len(failures) == 1
    assert failures[0]["category"] == "conflict_classification_mismatch"


def test_evaluation_database_guard_rejects_project_databases(tmp_path):
    protected = Path(__file__).resolve().parents[2] / "meetflow.db"
    temporary = tmp_path / "eval.sqlite3"

    assert assert_isolated_database_path(temporary) == temporary.resolve()
    with pytest.raises(ValueError, match="project database"):
        assert_isolated_database_path(protected)
