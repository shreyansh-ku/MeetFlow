import logging
import os
import re
import sqlite3
import threading
import unicodedata
from contextlib import closing
from datetime import date, datetime, timezone
from typing import Any, Protocol
from uuid import uuid4

from app.schemas.analysis import MeetingAnalysis
from app.schemas.decisions import RelatedDecision, RelatedDecisionsResponse
from app.services.comparison_service import item_tokens
from app.services.people_service import resolve_person_mapping

logger = logging.getLogger(__name__)
MODEL_NAME = "all-MiniLM-L6-v2"
TOP_K = 5


class DecisionEmbedder(Protocol):
    def encode(self, texts: list[str]) -> list[bytes]: ...


class LocalSentenceEmbedder:
    def __init__(self) -> None:
        self._model: Any | None = None
        self._model_load_attempted = False
        self._model_load_error: Exception | None = None
        self._model_lock = threading.Lock()

    def encode(self, texts: list[str]) -> list[bytes]:
        import numpy as np

        model = self._load_model()
        vectors = model.encode(
            texts,
            convert_to_numpy=True,
            normalize_embeddings=True,
        )
        return [
            np.asarray(vector, dtype=np.float32).tobytes()
            for vector in vectors
        ]

    def _load_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._model_lock:
            if self._model is not None:
                return self._model
            if self._model_load_attempted:
                raise RuntimeError("Decision embedding model could not be loaded") from self._model_load_error
            self._model_load_attempted = True
            try:
                from sentence_transformers import SentenceTransformer

                self._model = SentenceTransformer(MODEL_NAME)
            except Exception as error:
                self._model_load_error = error
                raise
        return self._model


_local_embedder: LocalSentenceEmbedder | None = None
_local_embedder_lock = threading.Lock()


def default_embedder() -> LocalSentenceEmbedder:
    global _local_embedder
    with _local_embedder_lock:
        if _local_embedder is None:
            _local_embedder = LocalSentenceEmbedder()
    return _local_embedder


def normalize_decision_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value)
    return re.sub(r"\s+", " ", normalized).strip().casefold()


def index_analysis_decisions(
    connection: sqlite3.Connection,
    meeting_id: str,
    analysis: MeetingAnalysis,
    embedder: DecisionEmbedder | None = None,
) -> int:
    meeting = connection.execute(
        "SELECT project_id, meeting_date FROM meetings WHERE id = ?",
        (meeting_id,),
    ).fetchone()
    if meeting is None:
        raise ValueError(f"Meeting {meeting_id} was not found")

    items = [
        item
        for item in analysis.decisions
        if normalize_decision_text(item.decision)
    ]
    vectors: list[bytes | None] = [None] * len(items)
    used_embedder = embedder or default_embedder()
    normalized_texts = [normalize_decision_text(item.decision) for item in items]
    existing_vectors = {
        row["normalized_text"]: row["embedding"]
        for row in connection.execute(
            "SELECT normalized_text, embedding FROM decisions WHERE meeting_id = ?",
            (meeting_id,),
        ).fetchall()
    }
    indexes_to_encode = [
        index
        for index, normalized in enumerate(normalized_texts)
        if existing_vectors.get(normalized) is None
    ]
    if indexes_to_encode:
        try:
            encoded = used_embedder.encode(
                [items[index].decision for index in indexes_to_encode]
            )
            if len(encoded) != len(indexes_to_encode):
                raise ValueError("Embedder returned an unexpected vector count")
            for index, vector in zip(indexes_to_encode, encoded):
                vectors[index] = vector
        except Exception:
            logger.warning(
                "Decision embedding failed for meeting_id=%s; storing decisions without vectors",
                meeting_id,
                exc_info=True,
            )

    meeting_row = connection.execute(
        "SELECT workspace_id FROM meetings WHERE id = ?",
        (meeting_id,),
    ).fetchone()
    meeting_workspace_id = meeting_row["workspace_id"] if meeting_row else None

    now = datetime.now(timezone.utc).isoformat()
    inserted = 0
    for index, (item, vector) in enumerate(zip(items, vectors)):
        speaker_person_id, _ = resolve_person_mapping(
            connection, item.speaker_name, workspace_id=meeting_workspace_id
        )
        cursor = connection.execute(
            """
            INSERT INTO decisions (
                id, meeting_id, text, topic, project_id, source_quote, speaker_name,
                speaker_person_id, meeting_date, status, superseded_by_decision_id, embedding,
                embedding_model, normalized_text, created_at
            ) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, 'active', NULL, ?, ?, ?, ?)
            ON CONFLICT(meeting_id, normalized_text) DO UPDATE SET
                embedding = excluded.embedding,
                embedding_model = excluded.embedding_model
            WHERE decisions.embedding IS NULL AND excluded.embedding IS NOT NULL
            """,
            (
                str(uuid4()),
                meeting_id,
                item.decision,
                meeting["project_id"],
                item.evidence_text,
                item.speaker_name,
                speaker_person_id,
                meeting["meeting_date"],
                vector,
                MODEL_NAME if vector else None,
                normalized_texts[index],
                now,
            ),
        )
        inserted += cursor.rowcount
    return inserted


def backfill_decisions(database, embedder: DecisionEmbedder | None = None) -> int:
    inserted = 0
    with closing(database.connect()) as connection:
        workspace_ids: list[str | None] = [
            row["id"]
            for row in connection.execute(
                "SELECT id FROM workspaces ORDER BY created_at ASC"
            ).fetchall()
        ]
        workspace_ids.append(None)
        for ws_id in workspace_ids:
            if ws_id is not None:
                rows = connection.execute(
                    """
                    SELECT id, analysis_json
                    FROM meetings
                    WHERE workspace_id = ?
                      AND analysis_status = 'completed'
                      AND analysis_json IS NOT NULL
                    ORDER BY created_at, id
                    """,
                    (ws_id,),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT id, analysis_json
                    FROM meetings
                    WHERE workspace_id IS NULL
                      AND analysis_status = 'completed'
                      AND analysis_json IS NOT NULL
                    ORDER BY created_at, id
                    """
                ).fetchall()
            with connection:
                for row in rows:
                    analysis = MeetingAnalysis.model_validate_json(row["analysis_json"])
                    inserted += index_analysis_decisions(
                        connection,
                        row["id"],
                        analysis,
                        embedder,
                    )
    return inserted


def configured_minimum_similarity() -> float:
    raw_value = os.getenv("DECISION_MIN_SIMILARITY", "0.25")
    try:
        value = float(raw_value)
    except ValueError as error:
        raise ValueError("DECISION_MIN_SIMILARITY must be a number from 0 to 1") from error
    if not 0 <= value <= 1:
        raise ValueError("DECISION_MIN_SIMILARITY must be between 0 and 1")
    return value


def retrieve_related_decisions(
    connection: sqlite3.Connection,
    decision_id: str,
    embedder: DecisionEmbedder | None = None,
    minimum_similarity: float | None = None,
    workspace_id: str | None = None,
) -> RelatedDecisionsResponse | None:
    if workspace_id is not None:
        source = connection.execute(
            """
            SELECT d.*, m.created_at AS meeting_created_at, m.workspace_id AS workspace_id
            FROM decisions d JOIN meetings m ON m.id = d.meeting_id
            WHERE d.id = ? AND m.workspace_id = ?
            """,
            (decision_id, workspace_id),
        ).fetchone()
    else:
        source = connection.execute(
            """
            SELECT d.*, m.created_at AS meeting_created_at, m.workspace_id AS workspace_id
            FROM decisions d JOIN meetings m ON m.id = d.meeting_id
            WHERE d.id = ?
            """,
            (decision_id,),
        ).fetchone()
    if source is None:
        return None

    source_workspace_id = source["workspace_id"]
    query_sort = _meeting_sort_key(source["meeting_date"], source["meeting_created_at"])
    if source_workspace_id is not None:
        candidates = connection.execute(
            """
            SELECT d.*, m.created_at AS meeting_created_at
            FROM decisions d JOIN meetings m ON m.id = d.meeting_id
            WHERE d.meeting_id != ?
              AND m.workspace_id = ?
              AND d.status IN ('active', 'excepted')
              AND (? IS NULL OR d.project_id = ? OR d.project_id IS NULL)
            ORDER BY COALESCE(d.meeting_date, substr(m.created_at, 1, 10)) DESC,
                     m.created_at DESC, d.id
            """,
            (
                source["meeting_id"],
                source_workspace_id,
                source["project_id"],
                source["project_id"],
            ),
        ).fetchall()
    else:
        candidates = connection.execute(
            """
            SELECT d.*, m.created_at AS meeting_created_at
            FROM decisions d JOIN meetings m ON m.id = d.meeting_id
            WHERE d.meeting_id != ?
              AND m.workspace_id IS NULL
              AND d.status IN ('active', 'excepted')
              AND (? IS NULL OR d.project_id = ? OR d.project_id IS NULL)
            ORDER BY COALESCE(d.meeting_date, substr(m.created_at, 1, 10)) DESC,
                     m.created_at DESC, d.id
            """,
            (
                source["meeting_id"],
                source["project_id"],
                source["project_id"],
            ),
        ).fetchall()
    candidates = [
        row
        for row in candidates
        if _meeting_sort_key(row["meeting_date"], row["meeting_created_at"]) < query_sort
    ]

    threshold = (
        configured_minimum_similarity()
        if minimum_similarity is None
        else minimum_similarity
    )
    if not 0 <= threshold <= 1:
        raise ValueError("minimum_similarity must be between 0 and 1")
    if not candidates:
        return RelatedDecisionsResponse(
            decision_id=source["id"],
            text=source["text"],
            project_id=source["project_id"],
            source_quote=source["source_quote"],
            meeting_date=date.fromisoformat(source["meeting_date"])
            if source["meeting_date"]
            else None,
            related=[],
        )

    used_embedder = embedder or default_embedder()
    try:
        source_vector = source["embedding"]
        missing_rows = [
            row for row in candidates
            if row["embedding"] is None
        ]
        texts_to_encode: list[str] = []
        if source_vector is None:
            texts_to_encode.append(source["text"])
        texts_to_encode.extend(row["text"] for row in missing_rows)
        encoded = used_embedder.encode(texts_to_encode) if texts_to_encode else []
        if len(encoded) != len(texts_to_encode):
            raise ValueError("Embedder returned an unexpected vector count")
        offset = 0
        if source_vector is None:
            source_vector = encoded[0]
            offset = 1
        candidate_vectors = {
            row["id"]: row["embedding"] for row in candidates
            if row["embedding"] is not None
        }
        for row, vector in zip(missing_rows, encoded[offset:]):
            candidate_vectors[row["id"]] = vector
        ranked = [
            (row, cosine_similarity(source_vector, candidate_vectors[row["id"]]))
            for row in candidates
        ]
        method = "embedding"
    except Exception:
        logger.warning(
            "Decision embedding retrieval failed for decision_id=%s; using token overlap",
            decision_id,
            exc_info=True,
        )
        ranked = [(row, token_overlap_score(source, row)) for row in candidates]
        method = "token_overlap"

    ranked = [
        (row, score)
        for row, score in ranked
        if score >= threshold
    ]
    ranked.sort(key=lambda result: (-result[1], result[0]["id"]))
    related = [
        RelatedDecision(
            id=row["id"],
            text=row["text"],
            topic=row["topic"],
            project_id=row["project_id"],
            status=row["status"],
            similarity_score=score,
            method=method,
            source_quote=row["source_quote"],
            meeting_date=date.fromisoformat(row["meeting_date"])
            if row["meeting_date"]
            else None,
        )
        for row, score in ranked[:TOP_K]
    ]
    return RelatedDecisionsResponse(
        decision_id=source["id"],
        text=source["text"],
        project_id=source["project_id"],
        source_quote=source["source_quote"],
        meeting_date=date.fromisoformat(source["meeting_date"])
        if source["meeting_date"]
        else None,
        related=related,
    )


def cosine_similarity(first: bytes, second: bytes) -> float:
    import numpy as np

    first_vector = np.frombuffer(first, dtype=np.float32)
    second_vector = np.frombuffer(second, dtype=np.float32)
    if first_vector.shape != second_vector.shape or first_vector.size == 0:
        raise ValueError("Stored decision embeddings have incompatible dimensions")
    denominator = np.linalg.norm(first_vector) * np.linalg.norm(second_vector)
    if denominator == 0:
        return 0.0
    return float(np.dot(first_vector, second_vector) / denominator)


def token_overlap_score(first: sqlite3.Row, second: sqlite3.Row) -> float:
    first_tokens = item_tokens(
        {"description": first["text"], "evidence_text": first["source_quote"]}
    )
    second_tokens = item_tokens(
        {"description": second["text"], "evidence_text": second["source_quote"]}
    )
    if not first_tokens or not second_tokens:
        return 0.0
    return len(first_tokens & second_tokens) / len(first_tokens | second_tokens)


def _meeting_sort_key(
    meeting_date: str | None,
    meeting_created_at: str,
) -> tuple[str, str]:
    effective_date = meeting_date or datetime.fromisoformat(meeting_created_at).date().isoformat()
    return effective_date, meeting_created_at
