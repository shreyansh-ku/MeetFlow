import argparse
import os
import sqlite3
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"


def configured_database_path() -> Path:
    raw_path = (os.getenv("DATABASE_PATH") or "").strip()
    if raw_path:
        path = Path(raw_path)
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
        path = BACKEND_DIR / path
    return path.resolve()


def main() -> None:
    load_dotenv(BACKEND_DIR / ".env")
    parser = argparse.ArgumentParser(description="Create a consistent MeetFlow SQLite backup.")
    parser.add_argument(
        "--database",
        type=Path,
        default=configured_database_path(),
        help="Path to the SQLite database (default: backend/meetflow.db)",
    )
    parser.add_argument(
        "--output-directory",
        type=Path,
        default=Path(os.getenv("BACKUP_PATH") or ROOT / "backups"),
        help="Directory for the backup copy (default: backups)",
    )
    args = parser.parse_args()
    database_path = args.database.resolve()
    if not database_path.is_file():
        parser.error(f"Database file does not exist: {database_path}")

    output_directory = args.output_directory
    if not output_directory.is_absolute():
        output_directory = ROOT / output_directory
    output_directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    destination = output_directory.resolve() / f"meetflow-{timestamp}.db"
    with sqlite3.connect(database_path) as source:
        with sqlite3.connect(destination) as backup:
            source.backup(backup)
    print(f"SQLite backup created: {destination}")


if __name__ == "__main__":
    main()
