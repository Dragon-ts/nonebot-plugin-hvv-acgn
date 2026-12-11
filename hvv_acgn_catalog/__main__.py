from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from .sqlite_catalog import import_catalog


def main() -> None:
    parser = argparse.ArgumentParser(description="Import an HVV ACGN cards.json into a new SQLite catalog.")
    parser.add_argument("source", type=Path, help="original cards.json")
    parser.add_argument("destination", type=Path, help="new cards.sqlite3 (must not exist)")
    parser.add_argument("--records", type=Path, help="optional sr.json for detailed card faces")
    args = parser.parse_args()
    try:
        count = import_catalog(args.source, args.destination, records_path=args.records)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"Import failed: {exc}\n")
    print(f"Imported {count:,} cards to {args.destination}")


if __name__ == "__main__":
    main()
