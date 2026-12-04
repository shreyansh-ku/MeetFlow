import argparse
import sqlite3
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a consistent MeetFlow SQLite backup.")
    parser.add_argument(
        "--database",
        type=Path,
        default=ROOT / "backend" / "meetflow.db",
        help="Path to the SQLite database (default: backend/meetflow.db)",
    )
    parser.add_argument(
        "--output-directory",
        type=Path,
        default=ROOT / "backups",
        help="Directory for the backup copy (default: backups)",
    )
    args = parser.parse_args()
    database_path = args.database.resolve()
    if not database_path.is_file():
        parser.error(f"Database file does not exist: {database_path}")

    args.output_directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    destination = args.output_directory.resolve() / f"meetflow-{timestamp}.db"
    with sqlite3.connect(database_path) as source:
        with sqlite3.connect(destination) as backup:
            source.backup(backup)
    print(f"SQLite backup created: {destination}")


if __name__ == "__main__":
    main()
