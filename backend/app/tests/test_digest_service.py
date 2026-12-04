import json
from datetime import date

from app.db.database import SQLiteDatabase
from app.schemas.analysis import DecisionExtraction, MeetingAnalysis
from app.services.digest_service import build_weekly_digest, monday_for


def test_weekly_digest_is_monday_based_and_deterministic(tmp_path) -> None:
    database = SQLiteDatabase(tmp_path / "digest.db")
    database.initialize()
    analysis = MeetingAnalysis(
        summary="Mina will send notes.",
        decisions=[
            DecisionExtraction(
                decision="Launch checklist approved.",
                evidence_text="Mina: We approved the launch checklist.",
                confidence="high",
                speaker_name="Mina",
                speaker_attribution_status="identified",
            )
        ],
        action_items=[],
    )
    with database.connect() as connection:
        with connection:
            connection.execute(
                """
                INSERT INTO people (
                    id, display_name, aliases, active, created_at, updated_at
                ) VALUES (
                    'person-mina', 'Mina', '[]', 1,
                    '2026-11-18T10:00:00+00:00', '2026-11-18T10:00:00+00:00'
                )
                """
            )
            connection.execute(
                """
                INSERT INTO meetings (
                    id, title, meeting_date, transcript, analysis_status,
                    analysis_json, created_at
                ) VALUES (?, ?, ?, ?, 'completed', ?, ?)
                """,
                (
                    "meeting-1",
                    "Launch planning",
                    "2026-11-18",
                    "Mina: We approved the launch checklist.",
                    analysis.model_dump_json(),
                    "2026-11-18T10:00:00+00:00",
                ),
            )
            connection.execute(
                """
                INSERT INTO tasks (
                    id, meeting_id, source_item_key, description, owner,
                    owner_person_id, due_date, evidence_text, confidence,
                    approval_status, task_status, created_at, updated_at
                ) VALUES (
                    'task-1', 'meeting-1', 'action_item:0', 'Send launch notes',
                    'Mina', 'person-mina', '2026-11-20', 'Mina: I will send launch notes.',
                    'high', 'approved', 'completed',
                    '2026-11-18T10:00:00+00:00',
                    '2026-11-18T10:00:00+00:00'
                )
                """,
            )
            connection.execute(
                """
                INSERT INTO comparisons (
                    id, current_meeting_id, earlier_meeting_id,
                    current_item_id, earlier_item_id, comparison_type,
                    explanation, uncertainty, current_evidence_json,
                    earlier_evidence_json, created_at
                ) VALUES (
                    'comparison-1', 'meeting-1', 'meeting-1',
                    'action_item:0', 'action_item:0', 'possible_conflict',
                    'The new commitment conflicts with the earlier one.',
                    'The comparison needs review.',
                    ?, ?, '2026-11-18T10:00:00+00:00'
                )
                """,
                (
                    json.dumps({
                        "meeting_id": "meeting-1",
                        "meeting_title": "Launch planning",
                        "meeting_date": "2026-11-18",
                        "item_type": "action_item",
                        "description": "Send launch notes",
                        "owner": "Mina",
                        "due_date": "2026-11-20",
                        "due_date_text": None,
                        "evidence_text": "Mina: I will send launch notes.",
                    }),
                    json.dumps({
                        "meeting_id": "meeting-1",
                        "meeting_title": "Launch planning",
                        "meeting_date": "2026-11-18",
                        "item_type": "action_item",
                        "description": "Send launch notes",
                        "owner": "Mina",
                        "due_date": "2026-11-19",
                        "due_date_text": None,
                        "evidence_text": "Mina: I previously committed to send notes.",
                    }),
                ),
            )

    week_start = monday_for(date(2026, 11, 20))
    with database.connect() as connection:
        digest = build_weekly_digest(
            connection,
            week_start,
            today=date(2026, 11, 20),
        )

    assert week_start == date(2026, 11, 16)
    assert digest["week_end"] == "2026-11-22"
    mina = next(owner for owner in digest["owners"] if owner["owner"] == "Mina")
    assert mina["completed"][0]["description"] == "Send launch notes"
    assert mina["decisions"][0]["decision"] == "Launch checklist approved."
    assert mina["unresolved_conflicts"][0]["comparison_type"] == "possible_conflict"


def test_digest_excludes_identical_and_non_change_comparisons_and_includes_unresolved_conflict_findings(
    tmp_path,
) -> None:
    database = SQLiteDatabase(tmp_path / "digest-conflicts.db")
    database.initialize()
    long_reason = "This explanation is intentionally very long " * 8
    with database.connect() as conn:
        with conn:
            conn.execute(
                """
                INSERT INTO people (id, display_name, aliases, active, created_at, updated_at)
                VALUES ('p-asha', 'Asha', '[]', 1, '2026-11-18T10:00:00+00:00', '2026-11-18T10:00:00+00:00')
                """
            )
            conn.execute(
                """
                INSERT INTO meetings (id, title, meeting_date, transcript, analysis_status, created_at)
                VALUES
                    ('m1', 'Sync 1', '2026-11-16', 'Asha: Use Notion.', 'completed', '2026-11-16T10:00:00+00:00'),
                    ('m2', 'Sync 2', '2026-11-18', 'Asha: Use Confluence.', 'completed', '2026-11-18T10:00:00+00:00')
                """
            )
            # 1. Legacy duplicate / reaffirmation / identical-unclear -> MUST be excluded
            conn.execute(
                """
                INSERT INTO comparisons (
                    id, current_meeting_id, earlier_meeting_id, current_item_id, earlier_item_id,
                    comparison_type, explanation, uncertainty, current_evidence_json, earlier_evidence_json,
                    review_decision, created_at
                ) VALUES
                    ('cmp-dup', 'm2', 'm1', 'a:0', 'a:0', 'possible_duplicate',
                     'Identical descriptions, owner, and due date.', 'Check', ?, ?, 'pending', '2026-11-18T10:00:00+00:00'),
                    ('cmp-reaffirm', 'm2', 'm1', 'a:1', 'a:1', 'reaffirmation',
                     'Reaffirmed same item.', 'Check', ?, ?, 'pending', '2026-11-18T10:00:00+00:00'),
                    ('cmp-unclear-same', 'm2', 'm1', 'a:2', 'a:2', 'possible_conflict',
                     'Identical descriptions, owner, and due date.', 'Check', ?, ?, 'pending', '2026-11-18T10:00:00+00:00'),
                    ('cmp-real-change', 'm2', 'm1', 'a:3', 'a:3', 'possible_deadline_change',
                     ?, 'Check', ?, ?, 'pending', '2026-11-18T10:00:00+00:00')
                """,
                (
                    json.dumps({"description": "Same task", "owner": "Asha", "due_date": "2026-11-20"}),
                    json.dumps({"description": "Same task", "owner": "Asha", "due_date": "2026-11-20"}),
                    json.dumps({"description": "Same task", "owner": "Asha", "due_date": "2026-11-20"}),
                    json.dumps({"description": "Same task", "owner": "Asha", "due_date": "2026-11-20"}),
                    json.dumps({"description": "Same task", "owner": "Asha", "due_date": "2026-11-20"}),
                    json.dumps({"description": "Same task", "owner": "Asha", "due_date": "2026-11-20"}),
                    long_reason,
                    json.dumps({"description": "Ship docs", "owner": "Asha", "due_date": "2026-11-25"}),
                    json.dumps({"description": "Ship docs", "owner": "Asha", "due_date": "2026-11-20"}),
                ),
            )
            # 2. Unresolved new conflict_finding (contradicts) -> MUST be included
            conn.execute(
                """
                INSERT INTO decisions (
                    id, meeting_id, text, source_quote, speaker_name, speaker_person_id,
                    meeting_date, status, normalized_text, created_at
                ) VALUES
                    ('d1', 'm1', 'Use Notion for docs.', 'Asha: Use Notion.', 'Asha', 'p-asha',
                     '2026-11-16', 'active', 'use notion for docs', '2026-11-16T10:00:00+00:00'),
                    ('d2', 'm2', 'Use Confluence for docs.', 'Asha: Use Confluence.', 'Asha', 'p-asha',
                     '2026-11-18', 'active', 'use confluence for docs', '2026-11-18T10:00:00+00:00')
                """
            )
            conn.execute(
                """
                INSERT INTO conflict_findings (
                    id, new_decision_id, earlier_decision_id, classification, reason,
                    similarity, retrieval_method, new_source_quote, earlier_source_quote,
                    new_speaker_name, resolution_status, hidden, created_at
                ) VALUES (
                    'cf-1', 'd2', 'd1', 'contradicts', ?, 0.9, 'embedding',
                    'Asha: Use Confluence.', 'Asha: Use Notion.',
                    'Asha', 'unresolved', 0, '2026-11-18T10:01:00+00:00'
                )
                """,
                (long_reason,),
            )

    digest = build_weekly_digest(conn, date(2026, 11, 16), today=date(2026, 11, 18))
    asha = next(o for o in digest["owners"] if o["owner"] == "Asha")
    ids = {item["id"] for item in asha["unresolved_conflicts"]}
    assert ids == {"cmp-real-change", "cf-1"}

    for item in asha["unresolved_conflicts"]:
        assert " vs " in item["summary"]
        assert len(item["explanation"]) <= 140
        assert item["explanation"].endswith("…")

    # Verify stored rows were NOT deleted
    with database.connect() as check_conn:
        assert check_conn.execute("SELECT COUNT(*) FROM comparisons").fetchone()[0] == 4


def test_digest_suppresses_legacy_comparisons_covered_by_resolved_findings_and_filters_decisions_and_dedupes(
    tmp_path,
) -> None:
    database = SQLiteDatabase(tmp_path / "digest-rules.db")
    database.initialize()
    with database.connect() as conn:
        with conn:
            conn.execute(
                """
                INSERT INTO people (id, display_name, aliases, active, created_at, updated_at)
                VALUES ('p-kabir', 'Kabir', '[]', 1, '2026-11-18T10:00:00+00:00', '2026-11-18T10:00:00+00:00')
                """
            )
            conn.execute(
                """
                INSERT INTO meetings (id, title, meeting_date, transcript, analysis_status, created_at)
                VALUES
                    ('m1', 'Week 1', '2026-11-16', 'Kabir: Use Notion.', 'completed', '2026-11-16T10:00:00+00:00'),
                    ('m2', 'Week 2', '2026-11-18', 'Kabir: Use Confluence.', 'completed', '2026-11-18T10:00:00+00:00')
                """
            )
            conn.execute(
                """
                INSERT INTO decisions (
                    id, meeting_id, text, source_quote, speaker_name, speaker_person_id,
                    meeting_date, status, normalized_text, created_at
                ) VALUES
                    ('d-active-1', 'm1', 'Keep API v2.', 'Kabir: Keep API v2.', 'Kabir', 'p-kabir',
                     '2026-11-16', 'active', 'keep api v2.', '2026-11-16T10:00:00+00:00'),
                    ('d-active-dup', 'm2', '  keep api v2. ', 'Kabir: Keep API v2.', 'Kabir', 'p-kabir',
                     '2026-11-18', 'active', 'keep api v2.', '2026-11-18T10:00:00+00:00'),
                    ('d-excepted', 'm2', 'Allow legacy export.', 'Kabir: Allow legacy export.', 'Kabir', 'p-kabir',
                     '2026-11-18', 'excepted', 'allow legacy export.', '2026-11-18T10:00:00+00:00'),
                    ('d-superseded', 'm1', 'Use Notion.', 'Kabir: Use Notion.', 'Kabir', 'p-kabir',
                     '2026-11-16', 'superseded', 'use notion.', '2026-11-16T10:00:00+00:00'),
                    ('d-rejected', 'm2', 'Use Confluence.', 'Kabir: Use Confluence.', 'Kabir', 'p-kabir',
                     '2026-11-18', 'rejected', 'use confluence.', '2026-11-18T10:00:00+00:00')
                """
            )
            # Resolved conflict_finding for Use Notion vs Use Confluence
            conn.execute(
                """
                INSERT INTO conflict_findings (
                    id, new_decision_id, earlier_decision_id, classification, reason,
                    similarity, retrieval_method, new_source_quote, earlier_source_quote,
                    new_speaker_name, resolution_status, hidden, created_at
                ) VALUES (
                    'cf-resolved', 'd-rejected', 'd-superseded', 'contradicts', 'Resolved.',
                    0.9, 'embedding', 'Kabir: Use Confluence.', 'Kabir: Use Notion.',
                    'Kabir', 'resolved', 0, '2026-11-18T10:01:00+00:00'
                )
                """
            )
            # Legacy comparison for the SAME pair (pending & accept_new) -> MUST be suppressed
            conn.execute(
                """
                INSERT INTO comparisons (
                    id, current_meeting_id, earlier_meeting_id, current_item_id, earlier_item_id,
                    comparison_type, explanation, uncertainty, current_evidence_json, earlier_evidence_json,
                    review_decision, created_at
                ) VALUES (
                    'cmp-covered', 'm2', 'm1', 'decision:0', 'decision:0', 'possible_conflict',
                    'Covered by conflict_findings.', 'Check', ?, ?, 'pending', '2026-11-18T10:00:00+00:00'
                )
                """,
                (
                    json.dumps({"description": "Use Confluence.", "owner": "Kabir", "item_type": "decision"}),
                    json.dumps({"description": "Use Notion.", "owner": "Kabir", "item_type": "decision"}),
                ),
            )

    digest = build_weekly_digest(conn, date(2026, 11, 16), today=date(2026, 11, 18))
    kabir = next(o for o in digest["owners"] if o["owner"] == "Kabir")

    # 1. Legacy comparison covered by resolved conflict_finding is suppressed
    assert kabir["unresolved_conflicts"] == []
    assert kabir["changed_commitments"] == []

    # 2. Only active/excepted decisions included, and identical decision text is not repeated
    decision_texts = [d["decision"].strip() for d in kabir["decisions"]]
    assert len(decision_texts) == 2
    assert "Keep API v2." in decision_texts
    assert "Allow legacy export." in decision_texts
    assert "Use Notion." not in decision_texts
    assert "Use Confluence." not in decision_texts
