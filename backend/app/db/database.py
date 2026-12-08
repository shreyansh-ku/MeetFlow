import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


class SQLiteDatabase:
    def __init__(self, path: Path) -> None:
        self.path = path

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.path,
            timeout=10,
            check_same_thread=False,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as connection:
            with connection:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS people (
                        id TEXT PRIMARY KEY,
                        display_name TEXT NOT NULL,
                        aliases TEXT NOT NULL DEFAULT '[]',
                        email TEXT,
                        timezone TEXT,
                        trello_member_id TEXT,
                        slack_user_id TEXT,
                        active INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_people_active ON people (active)"
                )
                people_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(people)")
                }
                people_migrations = (
                    ("aliases", "TEXT NOT NULL DEFAULT '[]'"),
                    ("email", "TEXT"),
                    ("timezone", "TEXT"),
                    ("trello_member_id", "TEXT"),
                    ("slack_user_id", "TEXT"),
                    ("active", "INTEGER NOT NULL DEFAULT 1"),
                    ("updated_at", "TEXT NOT NULL DEFAULT ''"),
                )
                for name, definition in people_migrations:
                    if name not in people_columns:
                        connection.execute(
                            f"ALTER TABLE people ADD COLUMN {name} {definition}"
                        )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS meetings (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        meeting_date TEXT,
                        transcript TEXT NOT NULL,
                        analysis_status TEXT NOT NULL DEFAULT 'not_started',
                        created_at TEXT NOT NULL
                    )
                    """
                )
                columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(meetings)")
                }
                if "analysis_json" not in columns:
                    connection.execute(
                        "ALTER TABLE meetings ADD COLUMN analysis_json TEXT"
                    )
                if "comparison_status" not in columns:
                    connection.execute(
                        "ALTER TABLE meetings ADD COLUMN comparison_status "
                        "TEXT NOT NULL DEFAULT 'not_started'"
                    )
                if "project_id" not in columns:
                    connection.execute(
                        "ALTER TABLE meetings ADD COLUMN project_id TEXT"
                    )
                if "conflict_detection_status" not in columns:
                    connection.execute(
                        "ALTER TABLE meetings ADD COLUMN conflict_detection_status TEXT"
                    )
                if "conflict_detection_error_code" not in columns:
                    connection.execute(
                        "ALTER TABLE meetings ADD COLUMN conflict_detection_error_code TEXT"
                    )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS comparisons (
                        id TEXT PRIMARY KEY,
                        current_meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
                        earlier_meeting_id TEXT NOT NULL REFERENCES meetings(id),
                        current_item_id TEXT NOT NULL,
                        earlier_item_id TEXT NOT NULL,
                        comparison_type TEXT NOT NULL,
                        explanation TEXT NOT NULL,
                        uncertainty TEXT NOT NULL,
                        current_evidence_json TEXT NOT NULL,
                        earlier_evidence_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        UNIQUE (current_meeting_id, current_item_id, earlier_item_id)
                    )
                    """
                )
                comparison_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(comparisons)")
                }
                if "review_decision" not in comparison_columns:
                    connection.execute(
                        "ALTER TABLE comparisons ADD COLUMN review_decision "
                        "TEXT NOT NULL DEFAULT 'pending'"
                    )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS decisions (
                        id TEXT PRIMARY KEY,
                        meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
                        text TEXT NOT NULL,
                        topic TEXT,
                        project_id TEXT,
                        source_quote TEXT NOT NULL,
                        speaker_name TEXT,
                        meeting_date TEXT,
                        status TEXT NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active', 'superseded', 'excepted', 'rejected')),
                        superseded_by_decision_id TEXT REFERENCES decisions(id),
                        embedding BLOB,
                        embedding_model TEXT,
                        normalized_text TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        UNIQUE (meeting_id, normalized_text)
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_decisions_scope_status "
                    "ON decisions (project_id, status, meeting_date)"
                )
                decision_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(decisions)")
                }
                if "related_decision_id" not in decision_columns:
                    connection.execute(
                        "ALTER TABLE decisions ADD COLUMN related_decision_id "
                        "TEXT REFERENCES decisions(id)"
                    )
                if "speaker_person_id" not in decision_columns:
                    connection.execute(
                        "ALTER TABLE decisions ADD COLUMN speaker_person_id "
                        "TEXT REFERENCES people(id)"
                    )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS conflict_findings (
                        id TEXT PRIMARY KEY,
                        new_decision_id TEXT NOT NULL REFERENCES decisions(id),
                        earlier_decision_id TEXT NOT NULL REFERENCES decisions(id),
                        classification TEXT NOT NULL
                            CHECK (classification IN ('consistent', 'contradicts', 'supersedes', 'unrelated')),
                        reason TEXT NOT NULL,
                        similarity REAL NOT NULL,
                        retrieval_method TEXT NOT NULL
                            CHECK (retrieval_method IN ('embedding', 'token_overlap')),
                        new_source_quote TEXT NOT NULL,
                        earlier_source_quote TEXT NOT NULL,
                        new_meeting_date TEXT,
                        earlier_meeting_date TEXT,
                        new_speaker_name TEXT,
                        earlier_speaker_name TEXT,
                        resolution_status TEXT NOT NULL
                            CHECK (resolution_status IN ('unresolved', 'resolved')),
                        hidden INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        UNIQUE (new_decision_id, earlier_decision_id)
                    )
                    """
                )
                conflict_finding_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(conflict_findings)")
                }
                conflict_finding_migrations = (
                    ("new_meeting_date", "TEXT"),
                    ("earlier_meeting_date", "TEXT"),
                    ("new_speaker_name", "TEXT"),
                    ("earlier_speaker_name", "TEXT"),
                    ("hidden", "INTEGER NOT NULL DEFAULT 0"),
                )
                for name, definition in conflict_finding_migrations:
                    if name not in conflict_finding_columns:
                        connection.execute(
                            f"ALTER TABLE conflict_findings ADD COLUMN {name} {definition}"
                        )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_conflict_findings_new_decision "
                    "ON conflict_findings (new_decision_id, resolution_status, hidden)"
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS conflict_resolution_audit (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        finding_id TEXT NOT NULL REFERENCES conflict_findings(id),
                        choice TEXT NOT NULL
                            CHECK (choice IN ('keep_old', 'replace', 'mark_exception')),
                        previous_new_status TEXT NOT NULL,
                        previous_earlier_status TEXT NOT NULL,
                        new_new_status TEXT NOT NULL,
                        new_earlier_status TEXT NOT NULL,
                        previous_new_related_decision_id TEXT,
                        previous_earlier_superseded_by_decision_id TEXT,
                        baseline_new_status TEXT NOT NULL,
                        baseline_earlier_status TEXT NOT NULL,
                        baseline_new_related_decision_id TEXT,
                        baseline_earlier_superseded_by_decision_id TEXT,
                        resolved_at TEXT NOT NULL,
                        note TEXT
                    )
                    """
                )
                audit_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(conflict_resolution_audit)")
                }
                audit_migrations = (
                    ("previous_new_related_decision_id", "TEXT"),
                    ("previous_earlier_superseded_by_decision_id", "TEXT"),
                    ("baseline_new_status", "TEXT"),
                    ("baseline_earlier_status", "TEXT"),
                    ("baseline_new_related_decision_id", "TEXT"),
                    ("baseline_earlier_superseded_by_decision_id", "TEXT"),
                    ("note", "TEXT"),
                )
                for name, definition in audit_migrations:
                    if name not in audit_columns:
                        connection.execute(
                            f"ALTER TABLE conflict_resolution_audit ADD COLUMN {name} {definition}"
                        )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS tasks (
                        id TEXT PRIMARY KEY,
                        meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
                        source_item_key TEXT NOT NULL,
                        description TEXT NOT NULL,
                        speaker_name TEXT,
                        speaker_attribution_status TEXT NOT NULL DEFAULT 'unknown'
                            CHECK (speaker_attribution_status IN ('identified', 'unknown', 'ambiguous')),
                        owner TEXT,
                        due_date TEXT,
                        due_date_text TEXT,
                        deadline_text TEXT,
                        deadline_certainty TEXT NOT NULL DEFAULT 'none'
                            CHECK (deadline_certainty IN ('explicit', 'resolved', 'ambiguous', 'none')),
                        source_decision_id TEXT REFERENCES decisions(id),
                        evidence_text TEXT NOT NULL,
                        confidence TEXT NOT NULL,
                        approval_status TEXT NOT NULL DEFAULT 'proposed'
                            CHECK (approval_status IN ('proposed', 'approved', 'rejected', 'removed')),
                        task_status TEXT NOT NULL DEFAULT 'pending'
                            CHECK (task_status IN ('pending', 'in_progress', 'completed')),
                        approved_at TEXT,
                        removed_at TEXT,
                        external_provider TEXT,
                        external_task_id TEXT,
                        external_task_url TEXT,
                        external_sync_status TEXT NOT NULL DEFAULT 'never_synced'
                            CHECK (external_sync_status IN ('never_synced', 'syncing', 'synced', 'failed')),
                        external_sync_error TEXT,
                        external_synced_at TEXT,
                        external_sync_attempt_at TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        UNIQUE (meeting_id, source_item_key)
                    )
                    """
                )
                task_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(tasks)")
                }
                if "deadline_text" not in task_columns:
                    connection.execute(
                        "ALTER TABLE tasks ADD COLUMN deadline_text TEXT"
                    )
                    connection.execute(
                        "UPDATE tasks SET deadline_text = due_date_text "
                        "WHERE deadline_text IS NULL"
                    )
                if "deadline_certainty" not in task_columns:
                    connection.execute(
                        "ALTER TABLE tasks ADD COLUMN deadline_certainty "
                        "TEXT NOT NULL DEFAULT 'none'"
                    )
                    connection.execute(
                        "UPDATE tasks SET deadline_certainty = "
                        "CASE "
                        "WHEN due_date IS NOT NULL THEN 'explicit' "
                        "WHEN COALESCE(deadline_text, due_date_text) IS NOT NULL THEN 'ambiguous' "
                        "ELSE 'none' "
                        "END"
                    )
                if "speaker_name" not in task_columns:
                    connection.execute(
                        "ALTER TABLE tasks ADD COLUMN speaker_name TEXT"
                    )
                if "speaker_attribution_status" not in task_columns:
                    connection.execute(
                        "ALTER TABLE tasks ADD COLUMN speaker_attribution_status "
                        "TEXT NOT NULL DEFAULT 'unknown'"
                    )
                if "source_decision_id" not in task_columns:
                    connection.execute(
                        "ALTER TABLE tasks ADD COLUMN source_decision_id "
                        "TEXT REFERENCES decisions(id)"
                    )
                if "owner_person_id" not in task_columns:
                    connection.execute(
                        "ALTER TABLE tasks ADD COLUMN owner_person_id "
                        "TEXT REFERENCES people(id)"
                    )
                if "speaker_person_id" not in task_columns:
                    connection.execute(
                        "ALTER TABLE tasks ADD COLUMN speaker_person_id "
                        "TEXT REFERENCES people(id)"
                    )
                external_columns = (
                    ("external_provider", "TEXT"),
                    ("external_task_id", "TEXT"),
                    ("external_task_url", "TEXT"),
                    (
                        "external_sync_status",
                        "TEXT NOT NULL DEFAULT 'never_synced'",
                    ),
                    ("external_sync_error", "TEXT"),
                    ("external_synced_at", "TEXT"),
                    ("external_sync_attempt_at", "TEXT"),
                )
                for name, definition in external_columns:
                    if name not in task_columns:
                        connection.execute(
                            f"ALTER TABLE tasks ADD COLUMN {name} {definition}"
                        )
                trello_exists = connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='trello_config'"
                ).fetchone()
                if trello_exists is not None:
                    trello_columns = {
                        row["name"]
                        for row in connection.execute("PRAGMA table_info(trello_config)")
                    }
                    if "trello_workspace_id" not in trello_columns:
                        existing_trello_rows = connection.execute(
                            """
                            SELECT workspace_id, workspace_name, board_id, board_name,
                                   list_id, list_name, updated_at
                            FROM trello_config
                            """
                        ).fetchall()
                        connection.execute("DROP TABLE trello_config")
                        connection.execute(
                            """
                            CREATE TABLE trello_config (
                                id TEXT PRIMARY KEY,
                                workspace_id TEXT UNIQUE,
                                trello_workspace_id TEXT,
                                workspace_name TEXT,
                                board_id TEXT NOT NULL,
                                board_name TEXT NOT NULL,
                                list_id TEXT NOT NULL,
                                list_name TEXT NOT NULL,
                                updated_at TEXT NOT NULL
                            )
                            """
                        )
                        for row in existing_trello_rows:
                            connection.execute(
                                """
                                INSERT INTO trello_config (
                                    id, workspace_id, trello_workspace_id, workspace_name,
                                    board_id, board_name, list_id, list_name, updated_at
                                ) VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    str(uuid4()),
                                    row["workspace_id"],
                                    row["workspace_name"],
                                    row["board_id"],
                                    row["board_name"],
                                    row["list_id"],
                                    row["list_name"],
                                    row["updated_at"],
                                ),
                            )
                else:
                    connection.execute(
                        """
                        CREATE TABLE IF NOT EXISTS trello_config (
                            id TEXT PRIMARY KEY,
                            workspace_id TEXT UNIQUE,
                            trello_workspace_id TEXT,
                            workspace_name TEXT,
                            board_id TEXT NOT NULL,
                            board_name TEXT NOT NULL,
                            list_id TEXT NOT NULL,
                            list_name TEXT NOT NULL,
                            updated_at TEXT NOT NULL
                        )
                        """
                    )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_meetings_created_at "
                    "ON meetings (created_at DESC)"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_comparisons_current_meeting "
                    "ON comparisons (current_meeting_id, created_at)"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_tasks_approval_status "
                    "ON tasks (approval_status, task_status)"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_tasks_meeting "
                    "ON tasks (meeting_id, approval_status)"
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS reminders (
                        id TEXT PRIMARY KEY,
                        task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                        reminder_key TEXT NOT NULL,
                        reminder_type TEXT NOT NULL
                            CHECK (reminder_type IN ('before_due', 'due_today')),
                        scheduled_at TEXT NOT NULL,
                        timezone TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'pending'
                            CHECK (status IN ('pending', 'delivered', 'dismissed')),
                        delivered_at TEXT,
                        dismissed_at TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        UNIQUE (task_id, reminder_key)
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_reminders_due "
                    "ON reminders (status, scheduled_at)"
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS notification_deliveries (
                        id TEXT PRIMARY KEY,
                        kind TEXT NOT NULL
                            CHECK (kind IN ('reminder', 'digest')),
                        dedupe_key TEXT NOT NULL UNIQUE,
                        target_id TEXT,
                        person_id TEXT REFERENCES people(id),
                        channel TEXT,
                        status TEXT NOT NULL DEFAULT 'pending'
                            CHECK (status IN ('pending', 'sending', 'sent', 'failed', 'skipped')),
                        attempts INTEGER NOT NULL DEFAULT 0,
                        last_error TEXT,
                        next_retry_at TEXT,
                        sent_at TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_notification_deliveries_status "
                    "ON notification_deliveries (kind, status, next_retry_at)"
                )
                delivery_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(notification_deliveries)")
                }
                delivery_migrations = (
                    ("target_id", "TEXT"),
                    ("person_id", "TEXT REFERENCES people(id)"),
                    ("channel", "TEXT"),
                    ("attempts", "INTEGER NOT NULL DEFAULT 0"),
                    ("last_error", "TEXT"),
                    ("next_retry_at", "TEXT"),
                    ("sent_at", "TEXT"),
                )
                for name, definition in delivery_migrations:
                    if name not in delivery_columns:
                        connection.execute(
                            f"ALTER TABLE notification_deliveries ADD COLUMN {name} {definition}"
                        )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        id TEXT PRIMARY KEY,
                        email TEXT NOT NULL UNIQUE,
                        display_name TEXT NOT NULL,
                        role TEXT NOT NULL DEFAULT 'member'
                            CHECK (role IN ('admin', 'member')),
                        password_hash TEXT NOT NULL,
                        active INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_users_email ON users (email)"
                )
                user_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(users)")
                }
                user_migrations = (
                    ("display_name", "TEXT NOT NULL DEFAULT ''"),
                    ("role", "TEXT NOT NULL DEFAULT 'member'"),
                    ("active", "INTEGER NOT NULL DEFAULT 1"),
                    ("updated_at", "TEXT NOT NULL DEFAULT ''"),
                    ("auth_provider", "TEXT NOT NULL DEFAULT 'password'"),
                    ("google_sub", "TEXT"),
                    ("name", "TEXT"),
                    ("picture_url", "TEXT"),
                )
                for name, definition in user_migrations:
                    if name not in user_columns:
                        connection.execute(
                            f"ALTER TABLE users ADD COLUMN {name} {definition}"
                        )
                # Partial unique index: SQLite UNIQUE columns cannot be added via ALTER,
                # and NULL google_sub values (password-only users) must not collide.
                connection.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_google_sub "
                    "ON users (google_sub) WHERE google_sub IS NOT NULL"
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS sessions (
                        id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        token_hash TEXT NOT NULL UNIQUE,
                        created_at TEXT NOT NULL,
                        last_seen_at TEXT NOT NULL,
                        expires_at TEXT NOT NULL,
                        revoked_at TEXT
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_sessions_token_hash "
                    "ON sessions (token_hash)"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_sessions_user "
                    "ON sessions (user_id, revoked_at)"
                )
                session_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(sessions)")
                }
                session_migrations = (
                    ("last_seen_at", "TEXT NOT NULL DEFAULT ''"),
                    ("expires_at", "TEXT NOT NULL DEFAULT ''"),
                    ("revoked_at", "TEXT"),
                )
                for name, definition in session_migrations:
                    if name not in session_columns:
                        connection.execute(
                            f"ALTER TABLE sessions ADD COLUMN {name} {definition}"
                        )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS login_attempts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        email TEXT NOT NULL,
                        ip_address TEXT NOT NULL,
                        succeeded INTEGER NOT NULL DEFAULT 0,
                        attempted_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_login_attempts_lookup "
                    "ON login_attempts (email, ip_address, attempted_at)"
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS audit_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id TEXT REFERENCES users(id),
                        user_email TEXT,
                        action TEXT NOT NULL,
                        target_type TEXT,
                        target_id TEXT,
                        details_json TEXT,
                        ip_address TEXT,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_audit_log_created "
                    "ON audit_log (created_at DESC)"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_audit_log_action "
                    "ON audit_log (action, created_at DESC)"
                )
                audit_log_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(audit_log)")
                }
                audit_log_migrations = (
                    ("user_email", "TEXT"),
                    ("target_type", "TEXT"),
                    ("target_id", "TEXT"),
                    ("details_json", "TEXT"),
                    ("ip_address", "TEXT"),
                )
                for name, definition in audit_log_migrations:
                    if name not in audit_log_columns:
                        connection.execute(
                            f"ALTER TABLE audit_log ADD COLUMN {name} {definition}"
                        )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workspaces (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        created_by TEXT REFERENCES users(id),
                        is_default INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workspace_members (
                        workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
                        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                        role TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'member')),
                        status TEXT NOT NULL DEFAULT 'active'
                            CHECK (status IN ('active', 'deactivated')),
                        joined_at TEXT NOT NULL,
                        UNIQUE (workspace_id, user_id)
                    )
                    """
                )
                workspace_member_columns = {
                    row["name"]
                    for row in connection.execute("PRAGMA table_info(workspace_members)")
                }
                if "status" not in workspace_member_columns:
                    connection.execute(
                        "ALTER TABLE workspace_members ADD COLUMN status TEXT NOT NULL DEFAULT 'active'"
                    )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_workspace_members_user "
                    "ON workspace_members (user_id, workspace_id)"
                )
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS workspace_invites (
                        id TEXT PRIMARY KEY,
                        workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
                        email TEXT NOT NULL,
                        role TEXT NOT NULL CHECK (role IN ('owner', 'admin', 'member')),
                        invited_by TEXT REFERENCES users(id),
                        status TEXT NOT NULL DEFAULT 'pending'
                            CHECK (status IN ('pending', 'accepted', 'revoked')),
                        created_at TEXT NOT NULL,
                        accepted_at TEXT
                    )
                    """
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_workspace_invites_email "
                    "ON workspace_invites (email, status)"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_workspace_invites_ws "
                    "ON workspace_invites (workspace_id, status)"
                )
                for table_name in (
                    "meetings",
                    "people",
                    "notification_deliveries",
                    "audit_log",
                ):
                    table_cols = {
                        row["name"]
                        for row in connection.execute(f"PRAGMA table_info({table_name})")
                    }
                    if "workspace_id" not in table_cols:
                        connection.execute(
                            f"ALTER TABLE {table_name} ADD COLUMN workspace_id TEXT REFERENCES workspaces(id)"
                        )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_meetings_workspace_created "
                    "ON meetings (workspace_id, created_at DESC)"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_people_workspace_active "
                    "ON people (workspace_id, active)"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_notification_deliveries_workspace "
                    "ON notification_deliveries (workspace_id, kind, status, next_retry_at)"
                )
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_audit_log_workspace_created "
                    "ON audit_log (workspace_id, created_at DESC)"
                )
                backfill_default_workspace(connection)


def backfill_default_workspace(connection: sqlite3.Connection) -> str:
    """Idempotently ensure 'Default workspace' exists and owns all legacy rows."""
    now_iso = datetime.now(timezone.utc).isoformat()
    admin_row = connection.execute(
        "SELECT id FROM users WHERE role = 'admin' ORDER BY created_at ASC, id ASC LIMIT 1"
    ).fetchone()
    earliest_admin_id = admin_row["id"] if admin_row else None

    default_ws = connection.execute(
        "SELECT id, created_by FROM workspaces WHERE is_default = 1 ORDER BY created_at ASC LIMIT 1"
    ).fetchone()
    if default_ws is None:
        default_ws = connection.execute(
            "SELECT id, created_by FROM workspaces WHERE name = 'Default workspace' ORDER BY created_at ASC LIMIT 1"
        ).fetchone()

    if default_ws is None:
        default_ws_id = str(uuid4())
        connection.execute(
            """
            INSERT INTO workspaces (id, name, created_by, is_default, created_at)
            VALUES (?, 'Default workspace', ?, 1, ?)
            """,
            (default_ws_id, earliest_admin_id, now_iso),
        )
    else:
        default_ws_id = default_ws["id"]
        if default_ws["created_by"] is None and earliest_admin_id is not None:
            connection.execute(
                "UPDATE workspaces SET created_by = ? WHERE id = ?",
                (earliest_admin_id, default_ws_id),
            )

    if earliest_admin_id is not None:
        connection.execute(
            """
            INSERT INTO workspace_members (workspace_id, user_id, role, joined_at)
            VALUES (?, ?, 'owner', ?)
            ON CONFLICT(workspace_id, user_id) DO NOTHING
            """,
            (default_ws_id, earliest_admin_id, now_iso),
        )

    for table_name in (
        "meetings",
        "people",
        "trello_config",
        "notification_deliveries",
    ):
        connection.execute(
            f"UPDATE {table_name} SET workspace_id = ? WHERE workspace_id IS NULL",
            (default_ws_id,),
        )
    return default_ws_id


def database_path_from_env(backend_dir: Path) -> Path:
    database_path = (os.getenv("DATABASE_PATH") or "").strip()
    if database_path:
        path = Path(database_path)
    else:
        database_url = os.getenv("DATABASE_URL")
        if database_url:
            prefix = "sqlite:///"
            if not database_url.startswith(prefix):
                raise ValueError("DATABASE_URL must use the sqlite:/// URL format")
            path = Path(database_url[len(prefix) :])
        else:
            path = Path("meetflow.db")
    if not path.is_absolute():
        path = backend_dir / path
    return path.resolve()
