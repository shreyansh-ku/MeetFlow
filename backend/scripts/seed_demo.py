import argparse
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from app.db.database import SQLiteDatabase, backfill_default_workspace, database_path_from_env
from app.schemas.analysis import DecisionExtraction, MeetingAnalysis
from app.schemas.conflicts import (
    ConflictClassificationOutput,
    DecisionPairClassification,
)
from app.services.decision_conflict_service import run_conflict_detection
from app.services.decision_memory_service import index_analysis_decisions

BACKEND_DIR = Path(__file__).resolve().parents[1]
DEMO_PROJECT_ID = "MeetFlow Demo — Scope Decision Journey"
DEMO_MEETINGS = (
    ("demo-scope-m1", "2026-11-02", "M1 — Scope freeze"),
    ("demo-scope-m2", "2026-11-09", "M2 — Support rotation"),
    ("demo-scope-m3", "2026-11-16", "M3 — New launch feature"),
)
DEMO_MARKER_TABLE = "demo_seed_metadata"


class DemoEmbedder:
    def encode(self, texts: list[str]) -> list[bytes]:
        import numpy as np

        return [
            np.asarray(
                [1.0, 0.0] if _is_scope_decision(text) else [0.0, 1.0],
                dtype=np.float32,
            ).tobytes()
            for text in texts
        ]


class DemoConflictClassifier:
    def classify(
        self,
        new_decision: dict[str, Any],
        earlier_decisions: list[dict[str, Any]],
    ) -> ConflictClassificationOutput:
        return ConflictClassificationOutput(
            classifications=[
                DecisionPairClassification(
                    earlier_decision_id=earlier["id"],
                    classification=(
                        "contradicts"
                        if _is_scope_decision(new_decision["text"])
                        and _is_scope_decision(earlier["text"])
                        else "unrelated"
                    ),
                    reason=(
                        "Adding a feature before launch conflicts with the earlier scope freeze."
                        if _is_scope_decision(new_decision["text"])
                        and _is_scope_decision(earlier["text"])
                        else "These decisions concern different topics."
                    ),
                )
                for earlier in earlier_decisions
            ]
        )


def _is_scope_decision(text: str) -> bool:
    normalized = text.casefold()
    return any(token in normalized for token in ("scope", "feature", "launch"))


def _analysis_for(index: int) -> tuple[str, MeetingAnalysis]:
    if index == 0:
        quote = (
            "Mina: We are freezing the product scope until launch. "
            "No new features will be added before launch."
        )
        decision = "Freeze the product scope until launch; add no features before launch."
        speaker = "Mina"
    elif index == 1:
        quote = "Jon: Move the customer support rotation to Thursdays."
        decision = "Move the customer support rotation to Thursdays."
        speaker = "Jon"
    else:
        quote = "Mina: Add an offline export feature before launch."
        decision = "Add an offline export feature before launch."
        speaker = "Mina"
    return quote, MeetingAnalysis(
        summary=f"Demo meeting {index + 1} decision.",
        decisions=[
            DecisionExtraction(
                decision=decision,
                evidence_text=quote,
                confidence="high",
                speaker_name=speaker,
                speaker_attribution_status="identified",
            )
        ],
        action_items=[],
    )


def _is_existing_demo_database(path: Path) -> bool:
    if not path.exists() or path.stat().st_size == 0:
        return True
    try:
        database_uri = f"{path.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(database_uri, uri=True)) as connection:
            tables = {
                row[0]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            if DEMO_MARKER_TABLE not in tables or "meetings" not in tables:
                return False
            marker = connection.execute(
                f"SELECT value FROM {DEMO_MARKER_TABLE} WHERE key = 'project_id'"
            ).fetchone()
            if marker is None or marker[0] != DEMO_PROJECT_ID:
                return False
            meetings = connection.execute(
                "SELECT id, project_id FROM meetings"
            ).fetchall()
    except sqlite3.Error:
        return False
    expected_ids = {meeting_id for meeting_id, _, _ in DEMO_MEETINGS}
    return (
        len(meetings) == len(expected_ids)
        and {row[0] for row in meetings} == expected_ids
        and all(row[1] == DEMO_PROJECT_ID for row in meetings)
    )


def _ensure_reserved_ids_are_safe(connection: sqlite3.Connection) -> None:
    for meeting_id, meeting_date, title in DEMO_MEETINGS:
        existing = connection.execute(
            "SELECT title, meeting_date, project_id FROM meetings WHERE id = ?",
            (meeting_id,),
        ).fetchone()
        if existing and (
            existing["title"] != title
            or existing["meeting_date"] != meeting_date
            or existing["project_id"] != DEMO_PROJECT_ID
        ):
            raise RuntimeError(
                f"Reserved demo meeting id {meeting_id!r} belongs to other data."
            )


def seed_demo_database(
    database_path: Path,
    *,
    allow_existing: bool = False,
) -> int:
    database_path = database_path.resolve()
    if (
        database_path.exists()
        and database_path.stat().st_size > 0
        and not allow_existing
        and not _is_existing_demo_database(database_path)
    ):
        raise RuntimeError(
            "Refusing to seed an existing non-demo database. "
            "Pass --allow-existing to add demo records without replacing existing data."
        )

    database = SQLiteDatabase(database_path)
    database.initialize()
    embedder = DemoEmbedder()
    classifier = DemoConflictClassifier()
    with closing(database.connect()) as connection:
        _ensure_reserved_ids_are_safe(connection)
        with connection:
            default_workspace_id = backfill_default_workspace(connection)
            connection.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {DEMO_MARKER_TABLE} (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            connection.execute(
                f"INSERT OR REPLACE INTO {DEMO_MARKER_TABLE} (key, value) "
                "VALUES ('project_id', ?)",
                (DEMO_PROJECT_ID,),
            )
            for index, (meeting_id, meeting_date, title) in enumerate(DEMO_MEETINGS):
                quote, analysis = _analysis_for(index)
                created_at = datetime.fromisoformat(
                    f"{meeting_date}T10:00:00+00:00"
                ).astimezone(timezone.utc).isoformat()
                connection.execute(
                    """
                    INSERT INTO meetings (
                        id, workspace_id, title, meeting_date, project_id, transcript,
                        analysis_status, analysis_json, conflict_detection_status,
                        created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'completed', ?, 'pending', ?)
                    ON CONFLICT(id) DO NOTHING
                    """,
                    (
                        meeting_id,
                        default_workspace_id,
                        title,
                        meeting_date,
                        DEMO_PROJECT_ID,
                        quote,
                        analysis.model_dump_json(),
                        created_at,
                    ),
                )
                connection.execute(
                    "UPDATE meetings SET comparison_status = 'completed' "
                    "WHERE id = ? AND project_id = ?",
                    (meeting_id, DEMO_PROJECT_ID),
                )
                index_analysis_decisions(
                    connection,
                    meeting_id,
                    analysis,
                    embedder,
                )
                connection.execute(
                    "UPDATE meetings SET conflict_detection_status = 'processing' "
                    "WHERE id = ?",
                    (meeting_id,),
                )
                run_conflict_detection(
                    connection,
                    meeting_id,
                    lambda: classifier,
                    embedder,
                )
                connection.execute(
                    "UPDATE meetings SET conflict_detection_status = 'completed' "
                    "WHERE id = ?",
                    (meeting_id,),
                )
    with database.connect() as connection:
        return connection.execute(
            """
            SELECT COUNT(*) AS count
            FROM conflict_findings f
            JOIN decisions d ON d.id = f.new_decision_id
            WHERE d.meeting_id = 'demo-scope-m3'
              AND f.earlier_decision_id = (
                  SELECT id FROM decisions WHERE meeting_id = 'demo-scope-m1'
              )
              AND f.classification = 'contradicts'
              AND f.hidden = 0
            """
        ).fetchone()["count"]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Seed three offline MeetFlow demo meetings and one unresolved conflict."
    )
    parser.add_argument(
        "--database",
        type=Path,
        help="SQLite database path (defaults to DATABASE_URL or backend/meetflow.db).",
    )
    parser.add_argument(
        "--allow-existing",
        action="store_true",
        help="Allow adding demo data to an existing non-demo database without replacing its records.",
    )
    return parser.parse_args()


def main() -> int:
    load_dotenv(BACKEND_DIR / ".env")
    args = parse_args()
    database_path = args.database or database_path_from_env(BACKEND_DIR)
    try:
        conflict_count = seed_demo_database(
            database_path,
            allow_existing=args.allow_existing,
        )
    except (OSError, sqlite3.Error, RuntimeError, ValueError) as error:
        print(f"Demo seed failed: {error}", file=sys.stderr)
        return 1
    if conflict_count == 0:
        print(
            "Demo meetings are present, but the expected M3-vs-M1 conflict was not found.",
            file=sys.stderr,
        )
        return 1
    print(f"Demo seed ready in {database_path.resolve()}")
    print(f"Project: {DEMO_PROJECT_ID}")
    print("Unresolved M3-versus-M1 conflict findings:", conflict_count)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
