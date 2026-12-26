from __future__ import annotations

import argparse
import csv
import os
import re
import sqlite3
import sys
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from inventory import InventoryItem, SQLiteInventoryCache


PROJECT_ROOT = Path(__file__).parent
REQUIRED_COLUMNS = {"receipt_id", "sku", "name", "quantity", "unit_cost_vnd"}


@dataclass(frozen=True)
class PurchaseLine:
    sku: str
    name: str
    quantity: int
    unit: str
    unit_cost_vnd: int
    line_total_vnd: int


@dataclass(frozen=True)
class PurchaseImport:
    receipt_id: str
    source_document: str
    source_document_type: str
    received_at: str | None
    lines: tuple[PurchaseLine, ...]

    @property
    def total_quantity(self) -> int:
        return sum(line.quantity for line in self.lines)

    @property
    def total_cost_vnd(self) -> int:
        return sum(line.line_total_vnd for line in self.lines)


def _required_text(row: dict[str, str], column: str, line_number: int) -> str:
    value = (row.get(column) or "").strip()
    if not value:
        raise ValueError(f"CSV line {line_number}: {column} must not be empty.")
    return value


def _non_negative_integer(value: str, column: str, line_number: int) -> int:
    value = value.strip()
    if not re.fullmatch(r"\d+", value):
        raise ValueError(f"CSV line {line_number}: {column} must be a whole non-negative number.")
    return int(value)


def read_purchase_csv(csv_path: Path) -> PurchaseImport:
    with csv_path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames is None:
            raise ValueError("CSV is empty or has no header.")
        if len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError("CSV contains duplicate column names.")
        missing_columns = REQUIRED_COLUMNS - set(reader.fieldnames)
        if missing_columns:
            raise ValueError("CSV is missing required columns: " + ", ".join(sorted(missing_columns)))

        rows: list[dict[str, str]] = []
        for line_number, row in enumerate(reader, start=2):
            if None in row:
                raise ValueError(f"CSV line {line_number}: more values than header columns.")
            if not any((value or "").strip() for value in row.values()):
                continue
            rows.append(row)

    if not rows:
        raise ValueError("CSV contains no purchase lines.")

    receipt_ids = {_required_text(row, "receipt_id", line_number) for line_number, row in enumerate(rows, start=2)}
    if len(receipt_ids) != 1:
        raise ValueError("All CSV rows must have the same receipt_id.")
    receipt_id = receipt_ids.pop()

    lines: list[PurchaseLine] = []
    seen_skus: set[str] = set()
    source_documents: set[str] = set()
    source_document_types: set[str] = set()
    source_datetimes: set[str] = set()

    for line_number, row in enumerate(rows, start=2):
        sku = _required_text(row, "sku", line_number)
        if sku in seen_skus:
            raise ValueError(f"CSV line {line_number}: duplicate sku {sku!r}.")
        seen_skus.add(sku)

        name = _required_text(row, "name", line_number)
        quantity = _non_negative_integer(row.get("quantity") or "", "quantity", line_number)
        if quantity == 0:
            raise ValueError(f"CSV line {line_number}: quantity must be greater than zero.")
        unit_cost = _non_negative_integer(row.get("unit_cost_vnd") or "", "unit_cost_vnd", line_number)
        line_total_value = (row.get("line_total_vnd") or "").strip()
        line_total = (
            _non_negative_integer(line_total_value, "line_total_vnd", line_number)
            if line_total_value
            else quantity * unit_cost
        )
        if line_total != quantity * unit_cost:
            raise ValueError(
                f"CSV line {line_number}: line_total_vnd does not equal quantity * unit_cost_vnd."
            )
        lines.append(
            PurchaseLine(
                sku=sku,
                name=name,
                quantity=quantity,
                unit=(row.get("unit") or "").strip() or "cái",
                unit_cost_vnd=unit_cost,
                line_total_vnd=line_total,
            )
        )

        source_document = (row.get("source_document") or "").strip()
        source_document_type = (row.get("source_document_type") or "").strip()
        source_datetime = (row.get("source_datetime") or "").strip()
        if source_document:
            source_documents.add(source_document)
        if source_document_type:
            source_document_types.add(source_document_type)
        if source_datetime:
            source_datetimes.add(source_datetime)

    for label, values in (
        ("source_document", source_documents),
        ("source_document_type", source_document_types),
        ("source_datetime", source_datetimes),
    ):
        if len(values) > 1:
            raise ValueError(f"All CSV rows must have the same {label}.")

    received_at = None
    if source_datetimes:
        source_datetime = next(iter(source_datetimes))
        try:
            parsed_datetime = datetime.fromisoformat(source_datetime)
        except ValueError as exc:
            raise ValueError(f"Invalid source_datetime: {source_datetime!r}.") from exc
        if parsed_datetime.tzinfo is None:
            raise ValueError("source_datetime must include a timezone offset.")
        received_at = parsed_datetime.astimezone(timezone.utc).isoformat(timespec="seconds")

    return PurchaseImport(
        receipt_id=receipt_id,
        source_document=next(iter(source_documents), ""),
        source_document_type=next(iter(source_document_types), ""),
        received_at=received_at,
        lines=tuple(lines),
    )


def resolve_database_path(configured_path: Path | None) -> Path:
    if configured_path is not None:
        path = configured_path
    else:
        path = Path(os.getenv("INVENTORY_SQLITE_PATH", "data/inventory_cache.sqlite3"))
    return path if path.is_absolute() else PROJECT_ROOT / path


def _connect_readonly(database_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"{database_path.resolve().as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def inspect_existing_database(
    database_path: Path,
    purchase: PurchaseImport,
) -> tuple[bool, dict[str, sqlite3.Row]]:
    if not database_path.is_file():
        return False, {}

    with closing(_connect_readonly(database_path)) as connection:
        tables = {
            row["name"]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        if "purchase_receipts" in tables:
            receipt = connection.execute(
                "SELECT 1 FROM purchase_receipts WHERE receipt_id = ?",
                (purchase.receipt_id,),
            ).fetchone()
            if receipt:
                raise ValueError(f"Receipt {purchase.receipt_id!r} has already been imported.")

        if "inventory" not in tables:
            return False, {}
        existing: dict[str, sqlite3.Row] = {}
        for line in purchase.lines:
            row = connection.execute(
                "SELECT * FROM inventory WHERE sku = ?",
                (line.sku,),
            ).fetchone()
            if row:
                existing[line.sku] = row
        return True, existing


def apply_purchase_import(database_path: Path, purchase: PurchaseImport) -> None:
    SQLiteInventoryCache(database_path)
    with closing(sqlite3.connect(database_path, timeout=10)) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        with connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS purchase_receipts (
                    receipt_id TEXT PRIMARY KEY,
                    supplier TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    received_at TEXT,
                    source_document TEXT NOT NULL DEFAULT '',
                    source_document_type TEXT NOT NULL DEFAULT ''
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS purchase_lines (
                    receipt_id TEXT NOT NULL,
                    sku TEXT NOT NULL,
                    quantity INTEGER NOT NULL CHECK (quantity > 0),
                    unit_cost_vnd INTEGER NOT NULL CHECK (unit_cost_vnd >= 0),
                    PRIMARY KEY (receipt_id, sku),
                    FOREIGN KEY (receipt_id) REFERENCES purchase_receipts(receipt_id),
                    FOREIGN KEY (sku) REFERENCES inventory(sku)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS stock_movements (
                    movement_id TEXT PRIMARY KEY,
                    sku TEXT NOT NULL,
                    type TEXT NOT NULL,
                    quantity_delta INTEGER NOT NULL,
                    reference_id TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (sku) REFERENCES inventory(sku)
                )
                """
            )

            if connection.execute(
                "SELECT 1 FROM purchase_receipts WHERE receipt_id = ?",
                (purchase.receipt_id,),
            ).fetchone():
                raise ValueError(f"Receipt {purchase.receipt_id!r} has already been imported.")

            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            connection.execute(
                """
                INSERT INTO purchase_receipts (
                    receipt_id, supplier, status, created_by, created_at, received_at,
                    source_document, source_document_type
                ) VALUES (?, '', 'received', 'csv-import-tool', ?, ?, ?, ?)
                """,
                (
                    purchase.receipt_id,
                    now,
                    purchase.received_at,
                    purchase.source_document,
                    purchase.source_document_type,
                ),
            )

            for line in purchase.lines:
                row = connection.execute(
                    "SELECT * FROM inventory WHERE sku = ?",
                    (line.sku,),
                ).fetchone()
                if row:
                    current = InventoryItem.from_mapping(dict(row))
                    item = InventoryItem(
                        sku=current.sku,
                        name=current.name or line.name,
                        category=current.category,
                        brand=current.brand,
                        manufacturer=current.manufacturer,
                        has_invoice=current.has_invoice,
                        quantity=current.quantity + line.quantity,
                        unit=current.unit or line.unit,
                        location=current.location,
                        purchase_price=float(line.unit_cost_vnd),
                        sale_price=current.sale_price,
                        notes=current.notes,
                        updated_at=now,
                        image_path=current.image_path,
                    )
                else:
                    item = InventoryItem(
                        sku=line.sku,
                        name=line.name,
                        quantity=line.quantity,
                        unit=line.unit,
                        purchase_price=float(line.unit_cost_vnd),
                        updated_at=now,
                    )

                values = asdict(item)
                columns = ", ".join(values)
                placeholders = ", ".join("?" for _ in values)
                updates = ", ".join(
                    f"{column} = excluded.{column}" for column in values if column != "sku"
                )
                connection.execute(
                    f"INSERT INTO inventory ({columns}) VALUES ({placeholders}) "
                    f"ON CONFLICT(sku) DO UPDATE SET {updates}",
                    tuple(values.values()),
                )
                connection.execute(
                    """
                    INSERT INTO purchase_lines (receipt_id, sku, quantity, unit_cost_vnd)
                    VALUES (?, ?, ?, ?)
                    """,
                    (purchase.receipt_id, line.sku, line.quantity, line.unit_cost_vnd),
                )
                connection.execute(
                    """
                    INSERT INTO stock_movements (
                        movement_id, sku, type, quantity_delta, reference_id, created_by, created_at
                    ) VALUES (?, ?, 'receipt', ?, ?, 'csv-import-tool', ?)
                    """,
                    (
                        f"{purchase.receipt_id}:{line.sku}",
                        line.sku,
                        line.quantity,
                        purchase.receipt_id,
                        now,
                    ),
                )


def _print_plan(
    purchase: PurchaseImport,
    database_path: Path,
    database_exists: bool,
    existing: dict[str, sqlite3.Row],
) -> None:
    new_count = len(purchase.lines) - len(existing)
    print(f"Receipt: {purchase.receipt_id}")
    if purchase.source_document:
        print(f"Source: {purchase.source_document}")
    if purchase.source_document_type:
        print(f"Source type: {purchase.source_document_type}")
    print(f"Database: {database_path}")
    print(
        f"Lines: {len(purchase.lines)}; new SKUs: {new_count}; "
        f"existing SKUs: {len(existing)}"
    )
    print(f"Incoming quantity: {purchase.total_quantity}")
    print(f"Receipt total: {purchase.total_cost_vnd:,} VND")
    if existing:
        print("Existing stock will be incremented; sale prices and non-empty item details are preserved.")
    if not database_exists:
        print("The database does not exist yet; all SKUs will be created.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Import a purchase-receipt CSV into the local SQLite inventory."
    )
    parser.add_argument("csv_file", type=Path, help="CSV file containing one purchase receipt")
    parser.add_argument(
        "--db",
        type=Path,
        help="SQLite path (default: INVENTORY_SQLITE_PATH or data/inventory_cache.sqlite3)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write changes to SQLite. Without this option, only validate and preview.",
    )
    args = parser.parse_args(argv)

    try:
        purchase = read_purchase_csv(args.csv_file)
        database_path = resolve_database_path(args.db)
        database_exists, existing = inspect_existing_database(database_path, purchase)
        _print_plan(purchase, database_path, database_exists, existing)
        if not args.apply:
            print("DRY RUN: no database changes were made. Add --apply to import this receipt.")
            return 0

        apply_purchase_import(database_path, purchase)
        print(f"Imported receipt {purchase.receipt_id!r} successfully.")
        return 0
    except (OSError, ValueError, csv.Error, sqlite3.Error) as exc:
        print(f"Import failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
