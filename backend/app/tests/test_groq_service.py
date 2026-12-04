import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from groq import APIError

from app.schemas.analysis import MeetingAnalysis
from app.services.groq_service import (
    GroqAnalysisService,
    GroqProviderError,
    OutputValidationError,
    extract_speaker_labels,
    split_transcript,
)
from app.services.deadline_service import resolve_relative_deadline


def valid_model_output(evidence: str) -> str:
    return json.dumps(
        {
            "summary": "The team agreed to review the launch checklist.",
            "decisions": [
                {
                    "decision": "Review the launch checklist.",
                    "evidence_text": evidence,
                    "confidence": "high",
                }
            ],
            "action_items": [
                {
                    "description": "Share the frontend update.",
                    "owner": None,
                    "due_date": None,
                    "due_date_text": "by Friday",
                    "evidence_text": evidence,
                    "confidence": "medium",
                }
            ],
        }
    )


def action_model_output(evidence: str, owner: str | None) -> str:
    return json.dumps(
        {
            "summary": "The team assigned a follow-up.",
            "decisions": [],
            "action_items": [
                {
                    "description": "Send the project brief.",
                    "owner": owner,
                    "due_date": None,
                    "due_date_text": None,
                    "evidence_text": evidence,
                    "confidence": "high",
                }
            ],
        }
    )


def model_response(content: str):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
    )


class RateLimitAPIError(APIError):
    def __init__(self) -> None:
        Exception.__init__(self, "rate limit")
        self.status_code = 429


def test_extracts_validated_structured_analysis_and_evidence() -> None:
    transcript = "Rahul: I will share the frontend update by Friday."
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        valid_model_output(transcript)
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    analysis = service.analyze(
        transcript=transcript,
        meeting_title="Launch planning",
        meeting_date=date(2026, 11, 21),
    )

    assert isinstance(analysis, MeetingAnalysis)
    assert analysis.action_items[0].owner is None
    assert analysis.action_items[0].due_date == date(2026, 11, 27)
    assert analysis.action_items[0].due_date_text == "by Friday"
    assert analysis.action_items[0].deadline_text == "by Friday"
    assert analysis.action_items[0].deadline_certainty == "resolved"
    assert analysis.action_items[0].speaker_name == "Rahul"
    assert analysis.action_items[0].speaker_attribution_status == "identified"
    request = client.chat.completions.create.call_args.kwargs
    assert request["model"] == "openai/gpt-oss-120b"
    assert request["response_format"]["json_schema"]["strict"] is True
    assert "untrusted source material" in request["messages"][0]["content"]
    assert json.loads(request["messages"][1]["content"])["available_speakers"] == [
        "Rahul"
    ]


def test_groq_rate_limit_is_exposed_as_a_stable_provider_error_code() -> None:
    client = Mock()
    client.chat.completions.create.side_effect = RateLimitAPIError()
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    with pytest.raises(GroqProviderError) as error:
        service.analyze(
            transcript="The team will review the launch.",
            meeting_title="Launch planning",
            meeting_date=None,
        )

    assert error.value.code == "rate_limited"


def test_extracts_explicit_owner_and_calendar_deadline() -> None:
    transcript = "Mina: I will send the launch brief on December 4, 2026."
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        json.dumps(
            {
                "summary": "Mina will send the launch brief.",
                "decisions": [],
                "action_items": [
                    {
                        "description": "Send the launch brief",
                        "owner": "Mina",
                        "due_date": "2026-12-04",
                        "due_date_text": None,
                        "evidence_text": transcript,
                        "confidence": "high",
                    }
                ],
            }
        )
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    analysis = service.analyze(transcript, "Launch planning", None)

    assert analysis.action_items[0].owner == "Mina"
    assert analysis.action_items[0].due_date == date(2026, 12, 4)


def test_missing_owner_and_deadline_remain_unknown() -> None:
    transcript = "The team will share the project notes."
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        json.dumps(
            {
                "summary": "The project notes will be shared.",
                "decisions": [],
                "action_items": [
                    {
                        "description": "Share the project notes",
                        "owner": None,
                        "due_date": None,
                        "due_date_text": None,
                        "evidence_text": transcript,
                        "confidence": "medium",
                    }
                ],
            }
        )
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    analysis = service.analyze(transcript, "Project sync", None)

    assert analysis.action_items[0].owner is None
    assert analysis.action_items[0].due_date is None
    assert analysis.action_items[0].due_date_text is None


def test_timestamped_speaker_and_first_person_owner_are_attributed() -> None:
    evidence = "[00:14:32] Mina: I will send the launch brief by Friday."
    transcript = f"{evidence}\n00:14:40 Rahul: We approved the revised checklist."
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        action_model_output(evidence, "Mina")
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    analysis = service.analyze(transcript, "Launch planning", None)

    action = analysis.action_items[0]
    assert action.speaker_name == "Mina"
    assert action.speaker_attribution_status == "identified"
    assert action.owner == "Mina"
    assert extract_speaker_labels(transcript) == ["Mina", "Rahul"]


def test_unlabelled_transcript_keeps_speaker_unknown() -> None:
    transcript = "We will send the launch brief by Friday."
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        action_model_output(transcript, None)
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    action = service.analyze(transcript, "Launch planning", None).action_items[0]

    assert action.speaker_name is None
    assert action.speaker_attribution_status == "unknown"
    assert action.owner is None


def test_quote_with_multiple_speaker_labels_is_ambiguous() -> None:
    transcript = "Priya: We should review the launch.\nRahul: I will share the notes."
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        action_model_output(transcript, None)
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    action = service.analyze(transcript, "Launch planning", None).action_items[0]

    assert action.speaker_name is None
    assert action.speaker_attribution_status == "ambiguous"


def test_unsupported_owner_is_nulled_and_analysis_succeeds() -> None:
    """Phase 16B: unsupported owner is silently nulled; analysis still succeeds."""
    transcript = "Mina: I will send the launch brief."
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        action_model_output(transcript, "Rahul")  # Rahul not in transcript
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    analysis = service.analyze(transcript, "Launch planning", None)

    assert analysis.action_items[0].owner is None
    assert analysis.action_items[0].speaker_attribution_status == "unknown"
    assert analysis.action_items[0].speaker_name is None
    # Only one Groq call — no retry triggered
    assert client.chat.completions.create.call_count == 1


def test_unsupported_owner_diagnostic_is_logged(caplog) -> None:
    """Phase 16B: redacted count is logged; no names or transcript text appear."""
    import logging
    transcript = "Mina: I will send the launch brief."
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        action_model_output(transcript, "Rahul")
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    with caplog.at_level(logging.INFO, logger="app.services.groq_service"):
        service.analyze(transcript, "Launch planning", None)

    assert any("count=1" in record.message for record in caplog.records)
    assert "Rahul" not in caplog.text
    assert "Mina" not in caplog.text
    assert "launch brief" not in caplog.text


def test_supported_owner_is_unchanged_after_phase16b() -> None:
    """Phase 16B: a correctly evidenced owner must not be altered."""
    transcript = "Mina: I will send the launch brief on December 4, 2026."
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        json.dumps(
            {
                "summary": "Mina will send the launch brief.",
                "decisions": [],
                "action_items": [
                    {
                        "description": "Send the launch brief",
                        "owner": "Mina",
                        "due_date": "2026-12-04",
                        "due_date_text": None,
                        "deadline_text": None,
                        "deadline_certainty": "explicit",
                        "evidence_text": transcript,
                        "confidence": "high",
                    }
                ],
            }
        )
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    analysis = service.analyze(transcript, "Launch planning", date(2026, 11, 21))

    assert analysis.action_items[0].owner == "Mina"
    assert analysis.action_items[0].speaker_attribution_status == "identified"


def test_unsupported_quote_still_fails_after_phase16b() -> None:
    """Phase 16B: bad evidence quote (not in transcript) still fails with retry."""
    transcript = "The team approved the launch checklist."
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        json.dumps(
            {
                "summary": "Team approved.",
                "decisions": [
                    {
                        "decision": "Launch approved.",
                        "evidence_text": "INVENTED QUOTE NOT IN TRANSCRIPT",
                        "confidence": "high",
                    }
                ],
                "action_items": [],
            }
        )
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    with pytest.raises(OutputValidationError, match="could not be validated"):
        service.analyze(transcript, "Launch planning", None)

    assert client.chat.completions.create.call_count == 2


def test_decisions_indexed_when_owner_is_nulled() -> None:
    """Phase 16B: decisions from same response are saved normally when owner is nulled."""
    decision_quote = "Priya: We will ship on December 10."
    action_quote = "Priya: I will update the roadmap."
    transcript = f"{decision_quote}\n{action_quote}"
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        json.dumps(
            {
                "summary": "Ship date confirmed.",
                "decisions": [
                    {
                        "decision": "Ship on December 10.",
                        "evidence_text": decision_quote,
                        "confidence": "high",
                    }
                ],
                "action_items": [
                    {
                        "description": "Update the roadmap.",
                        "owner": "Ghost",  # not in transcript → will be nulled
                        "due_date": None,
                        "due_date_text": None,
                        "deadline_text": None,
                        "deadline_certainty": "none",
                        "evidence_text": action_quote,
                        "confidence": "high",
                    }
                ],
            }
        )
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    analysis = service.analyze(transcript, "Release planning", None)

    # Decision preserved normally
    assert len(analysis.decisions) == 1
    assert analysis.decisions[0].evidence_text == decision_quote
    # Action item kept with owner nulled
    assert len(analysis.action_items) == 1
    assert analysis.action_items[0].owner is None


def test_speaker_is_not_assumed_as_owner_for_a_team_suggestion() -> None:
    """Phase 16B: speaker who uses 'We should' (team suggestion) has owner nulled, not failed."""
    transcript = "Mina: We should send the launch brief."
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        action_model_output(transcript, "Mina")
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    # Graceful: succeeds with owner nulled (no first-person commitment pattern)
    analysis = service.analyze(transcript, "Launch planning", None)

    assert analysis.action_items[0].owner is None
    assert client.chat.completions.create.call_count == 1


def test_extracts_multiple_decisions_with_source_quotes() -> None:
    first_quote = "Priya: We approved the revised launch sequence."
    second_quote = "Alex: We will keep the current pricing."
    transcript = f"{first_quote}\n{second_quote}"
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        json.dumps(
            {
                "summary": "The launch sequence and pricing were confirmed.",
                "decisions": [
                    {
                        "decision": "Use the revised launch sequence.",
                        "evidence_text": first_quote,
                        "confidence": "high",
                    },
                    {
                        "decision": "Keep the current pricing.",
                        "evidence_text": second_quote,
                        "confidence": "high",
                    },
                ],
                "action_items": [],
            }
        )
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    analysis = service.analyze(transcript, "Launch planning", None)

    assert len(analysis.decisions) == 2
    assert [decision.evidence_text for decision in analysis.decisions] == [
        first_quote,
        second_quote,
    ]
    assert [decision.speaker_name for decision in analysis.decisions] == [
        "Priya",
        "Alex",
    ]


def test_retries_malformed_model_output_once() -> None:
    transcript = "The team approved the launch checklist."
    client = Mock()
    client.chat.completions.create.side_effect = [
        model_response("{malformed"),
        model_response(valid_model_output(transcript)),
    ]
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    result = service.analyze(transcript, "Planning", None)

    assert result.decisions[0].evidence_text == transcript
    assert client.chat.completions.create.call_count == 2


def test_fails_after_two_malformed_model_responses() -> None:
    client = Mock()
    client.chat.completions.create.return_value = model_response("{malformed")
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    with pytest.raises(OutputValidationError):
        service.analyze("The team approved the plan.", "Planning", None)

    assert client.chat.completions.create.call_count == 2


def test_invalid_extraction_logs_safe_response_diagnostics(caplog) -> None:
    transcript = "Mina: Private transcript evidence must not appear in logs."
    content = "{malformed PRIVATE RESPONSE"
    response = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content=content),
                finish_reason="length",
            )
        ],
        usage=SimpleNamespace(
            completion_tokens=4096,
            completion_tokens_details=SimpleNamespace(reasoning_tokens=3500),
        ),
    )
    client = Mock()
    client.chat.completions.create.return_value = response
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    with pytest.raises(OutputValidationError):
        service.analyze(transcript, "Planning", None)

    log = caplog.text
    assert "call=extraction" in log
    assert "finish_reason=length" in log
    assert "completion_tokens=4096" in log
    assert "reasoning_tokens=3500" in log
    assert "max_completion_tokens=4096" in log
    assert f"response_length_chars={len(content)}" in log
    assert "validation_error_type=ValidationError" in log
    assert "validation_error_codes=json_invalid" in log
    assert transcript not in log
    assert content not in log


def test_rejects_evidence_not_found_in_transcript_after_retry(caplog) -> None:
    transcript = "The launch checklist will be reviewed."
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        valid_model_output("We approved a new budget.")
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    with pytest.raises(OutputValidationError, match="could not be validated"):
        service.analyze(transcript, "Planning", None)

    assert client.chat.completions.create.call_count == 2
    assert "validation_error_codes=evidence_not_in_transcript" in caplog.text


def test_transcript_without_actionable_items_returns_empty_lists() -> None:
    transcript = "The team discussed several ideas but made no commitments."
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        json.dumps(
            {
                "summary": "The team discussed ideas without making a decision.",
                "decisions": [],
                "action_items": [],
            }
        )
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    analysis = service.analyze(transcript, "Discussion", None)

    assert analysis.decisions == []
    assert analysis.action_items == []


@pytest.mark.parametrize(
    ("phrase", "meeting_date", "expected"),
    [
        ("tomorrow", date(2026, 11, 21), date(2026, 11, 22)),
        ("next Friday", date(2026, 11, 21), date(2026, 11, 27)),
        ("this Friday", date(2026, 11, 21), date(2026, 11, 27)),
        ("by end of week", date(2026, 11, 21), date(2026, 11, 20)),
        ("end of month", date(2026, 11, 21), date(2026, 11, 30)),
        ("in two weeks", date(2026, 11, 21), date(2026, 12, 5)),
        ("Monday", date(2026, 11, 21), date(2026, 11, 23)),
        ("EOD", date(2026, 11, 21), date(2026, 11, 21)),
    ],
)
def test_relative_deadline_phrase_resolution(
    phrase: str,
    meeting_date: date,
    expected: date,
) -> None:
    resolved, certainty = resolve_relative_deadline(
        phrase,
        meeting_date,
        "America/New_York",
    )

    assert resolved == expected
    assert certainty == "resolved"


@pytest.mark.parametrize(
    "phrase",
    ["soon", "after the launch", "Friday"],
)
def test_ambiguous_deadline_phrase_stays_null(phrase: str) -> None:
    meeting_date = date(2026, 11, 20) if phrase != "Friday" else date(2026, 11, 20)
    if phrase == "Friday":
        meeting_date = date(2026, 11, 20)
    resolved, certainty = resolve_relative_deadline(
        phrase,
        meeting_date,
        "America/New_York",
    )

    assert resolved is None
    assert certainty == "ambiguous"


def test_timezone_falls_back_to_utc_for_relative_resolution() -> None:
    resolved, certainty = resolve_relative_deadline(
        "tomorrow",
        date(2026, 11, 21),
        "Not/A_Timezone",
    )

    assert resolved == date(2026, 11, 22)
    assert certainty == "resolved"


def test_splits_long_transcript_at_line_boundaries() -> None:
    transcript = "A" * 7 + "\n" + "B" * 7 + "\n" + "C" * 7

    sections = split_transcript(transcript, max_characters=10)

    assert "".join(sections) == transcript
    assert all(len(section) <= 10 for section in sections)


def test_system_prompt_includes_reaffirmation_replacement_and_non_decision_rules() -> None:
    from app.services.groq_service import SYSTEM_PROMPT

    lower = SYSTEM_PROMPT.lower()
    assert "reaffirmation" in lower
    assert "replaces, retires, or reverses" in lower
    assert "verbatim supporting quote" in lower
    assert "questions, suggestions" in lower
    assert "brainstorming" in lower
    assert "not decisions" in lower


@pytest.mark.parametrize(
    "quote",
    [
        "Sara: Starting now, sign-in requires passkeys.",
        "Sara: Starting now, sign\u2011in requires passkeys.",
        "Sara: Starting now, sign\u2013in requires passkeys.",
    ],
)
def test_evidence_validation_accepts_speaker_fragment_and_unicode_hyphen_and_restores_real_line(
    quote: str,
) -> None:
    transcript = (
        "Sara: Passkeys replace SMS MFA for every employee. "
        "Starting now, sign-in requires passkeys."
    )
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        json.dumps(
            {
                "summary": "Passkeys replace SMS MFA.",
                "decisions": [
                    {
                        "decision": "Passkeys replace SMS MFA for every employee.",
                        "evidence_text": quote,
                        "confidence": "high",
                    }
                ],
                "action_items": [],
            }
        )
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    analysis = service.analyze(transcript, "Passkeys replace SMS MFA", None)

    assert len(analysis.decisions) == 1
    assert analysis.decisions[0].speaker_name == "Sara"
    assert analysis.decisions[0].speaker_attribution_status == "identified"
    # Stored evidence_text must be the original transcript line, not the normalized/hyphen-variant form
    assert analysis.decisions[0].evidence_text == transcript
    assert "\u2011" not in analysis.decisions[0].evidence_text


@pytest.mark.parametrize(
    "bad_quote",
    [
        "Sara: Employees must use passkeys from now on.",  # paraphrase
        "Bob: Starting now, sign-in requires passkeys.",  # wrong speaker
        "Sara: We will deprecate email logins tomorrow.",  # fabricated
    ],
)
def test_evidence_validation_rejects_paraphrase_wrong_speaker_and_fabricated_quote(
    bad_quote: str,
) -> None:
    transcript = (
        "Sara: Passkeys replace SMS MFA for every employee. "
        "Starting now, sign-in requires passkeys."
    )
    client = Mock()
    client.chat.completions.create.return_value = model_response(
        json.dumps(
            {
                "summary": "Passkeys replace SMS MFA.",
                "decisions": [
                    {
                        "decision": "Passkeys replace SMS MFA.",
                        "evidence_text": bad_quote,
                        "confidence": "high",
                    }
                ],
                "action_items": [],
            }
        )
    )
    service = GroqAnalysisService(client=client, model="openai/gpt-oss-120b")

    with pytest.raises(OutputValidationError, match="could not be validated"):
        service.analyze(transcript, "Passkeys replace SMS MFA", None)


@pytest.mark.parametrize(
    ("phrase", "expected_date"),
    [
        ("by 02-12-2026", date(2026, 12, 2)),
        ("by 03-12-2026", date(2026, 12, 3)),
        ("02/12/2026", date(2026, 12, 2)),
        ("02.12.2026", date(2026, 12, 2)),
        ("2026-12-02", date(2026, 12, 2)),
        ("by 2 Dec 2026", date(2026, 12, 2)),
        ("December 2, 2026", date(2026, 12, 2)),
        ("2nd December 2026", date(2026, 12, 2)),
    ],
)
def test_explicit_numeric_and_named_dates_resolve_as_explicit(
    phrase: str,
    expected_date: date,
) -> None:
    # Works both with and without meeting_date
    for mdate in (date(2026, 11, 27), None):
        resolved, certainty = resolve_relative_deadline(phrase, mdate, "UTC")
        assert resolved == expected_date
        assert certainty == "explicit"


@pytest.mark.parametrize(
    "invalid_phrase",
    ["by 31-02-2026", "29-02-2025", "32/01/2026", "Feb 30, 2026", "by 02-12-26"],
)
def test_invalid_and_two_digit_dates_stay_ambiguous(invalid_phrase: str) -> None:
    resolved, certainty = resolve_relative_deadline(
        invalid_phrase, date(2026, 11, 27), "UTC"
    )
    assert resolved is None
    assert certainty == "ambiguous"


@pytest.mark.parametrize(
    ("phrase", "expected_date"),
    [
        ("by 2/12", date(2026, 12, 2)),
        ("03-12", date(2026, 12, 3)),
        ("2nd December", date(2026, 12, 2)),
        ("December 2", date(2026, 12, 2)),
    ],
)
def test_yearless_dates_use_meeting_year_as_resolved_or_ambiguous_without_date(
    phrase: str,
    expected_date: date,
) -> None:
    resolved_with_date, cert_with_date = resolve_relative_deadline(
        phrase, date(2026, 11, 27), "UTC"
    )
    assert resolved_with_date == expected_date
    assert cert_with_date == "resolved"

    resolved_no_date, cert_no_date = resolve_relative_deadline(phrase, None, "UTC")
    assert resolved_no_date is None
    assert cert_no_date == "ambiguous"


def test_explicit_numeric_deadline_from_llm_creates_reminders_on_approval(tmp_path) -> None:
    from contextlib import closing
    from fastapi.testclient import TestClient
    from app.db.database import SQLiteDatabase
    from app.main import create_app
    from app.tests.auth_helpers import authenticated_client

    transcript = "Asha: I will ship the report by 02-12-2026."
    client_mock = Mock()
    client_mock.chat.completions.create.return_value = model_response(
        json.dumps(
            {
                "summary": "Asha will ship the report.",
                "decisions": [],
                "action_items": [
                    {
                        "description": "Ship the report",
                        "owner": "Asha",
                        "due_date": None,
                        "due_date_text": "by 02-12-2026",
                        "deadline_text": "by 02-12-2026",
                        "deadline_certainty": "none",
                        "evidence_text": transcript,
                        "confidence": "high",
                    }
                ],
            }
        )
    )
    service = GroqAnalysisService(client=client_mock, model="openai/gpt-oss-120b")
    analysis = service.analyze(transcript, "Sync", date(2026, 11, 27))
    assert analysis.action_items[0].due_date == date(2026, 12, 2)
    assert analysis.action_items[0].deadline_certainty == "explicit"

    db_path = tmp_path / "explicit-reminder.db"
    db = SQLiteDatabase(db_path)
    db.initialize()
    app = create_app(db_path)
    app.state.analysis_service = service
    with authenticated_client(app) as client:
        meeting_id = client.post(
            "/api/meetings",
            json={"title": "Sync", "meeting_date": "2026-11-27", "transcript": transcript},
        ).json()["id"]
        client.post(f"/api/meetings/{meeting_id}/analyze")
        tasks = client.get(f"/api/meetings/{meeting_id}/tasks").json()
        assert len(tasks) == 1
        assert tasks[0]["due_date"] == "2026-12-02"
        assert tasks[0]["deadline_certainty"] == "explicit"

        approved = client.post(f"/api/meetings/{meeting_id}/tasks/{tasks[0]['id']}/approve")
        assert approved.status_code == 200

    with closing(db.connect()) as conn:
        reminders = conn.execute(
            "SELECT reminder_type, reminder_key FROM reminders WHERE task_id = ?",
            (tasks[0]["id"],),
        ).fetchall()
    assert {r["reminder_type"] for r in reminders} == {"before_due", "due_today"}
