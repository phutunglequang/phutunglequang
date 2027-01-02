from __future__ import annotations

import math
import re
import sqlite3
import threading
import unicodedata
import uuid
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Literal

from rapidfuzz import fuzz

from data_model import (
    INVENTORY_SEARCH_FIELDS,
    SHEET_COLUMNS as _SHEET_COLUMNS,
    validate_inventory_python_fields,
)


@dataclass(frozen=True)
class InventoryItem:
    sku: str
    name: str
    category: str = ""
    brand: str = ""
    manufacturer: str = ""
    quantity: int = 0
    unit: str = "cái"
    location: str = ""
    purchase_price: float = 0.0
    sale_price: float = 0.0
    notes: str = ""
    updated_at: str = ""
    image_path: str = ""
    archived: bool = False
    has_invoice: bool = False

    @classmethod
    def from_mapping(cls, values: dict[str, Any]) -> "InventoryItem":
        return cls(
            sku=str(values.get("sku", "")).strip(),
            name=str(values.get("name", "")).strip(),
            category=str(values.get("category", "") or "").strip(),
            brand=str(values.get("brand", "") or "").strip(),
            manufacturer=str(
                values.get("manufacturer", values.get("compatible_vehicle", "")) or ""
            ).strip(),
            has_invoice=_as_bool(values.get("has_invoice", False)),
            quantity=int(values.get("quantity", 0) or 0),
            unit=str(values.get("unit", "cái") or "cái").strip(),
            location=str(values.get("location", "") or "").strip(),
            purchase_price=float(values.get("purchase_price", 0) or 0),
            sale_price=float(values.get("sale_price", 0) or 0),
            notes=str(values.get("notes", "") or "").strip(),
            updated_at=str(values.get("updated_at", "") or ""),
            image_path=str(values.get("image_path", "") or "").strip(),
            archived=bool(values.get("archived", False)),
        )

    def search_text(self) -> str:
        return " ".join(str(getattr(self, field)) for field in INVENTORY_SEARCH_FIELDS)


def _as_bool(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"true", "yes", "1"}:
            return True
        if normalized in {"false", "no", "0", ""}:
            return False
    raise ValueError(f"Expected a boolean value, received {value!r}.")


validate_inventory_python_fields({field.name for field in fields(InventoryItem)})

_SEARCH_SCORE_CUTOFF = 80.0


def _normalize_search_text(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold().replace("đ", "d"))
    without_diacritics = "".join(
        character for character in value if not unicodedata.combining(character)
    )
    return " ".join(re.findall(r"\w+", without_diacritics))


def _search_score(query: str, candidates: Iterable[str]) -> float:
    normalized_query = _normalize_search_text(query)
    query_tokens = normalized_query.split()
    if not query_tokens:
        return 0.0

    candidate_texts = [_normalize_search_text(candidate) for candidate in candidates]
    if any(normalized_query in candidate for candidate in candidate_texts):
        return 100.0
    if not any(character.isspace() for character in query) and any(
        character.isdigit() for character in query
    ):
        return 0.0

    candidate_tokens = {
        token
        for candidate in candidate_texts
        for token in candidate.split()
    }
    if not candidate_tokens:
        return 0.0

    token_scores = [
        max(fuzz.ratio(query_token, candidate) for candidate in candidate_tokens)
        for query_token in query_tokens
    ]
    if min(token_scores) < _SEARCH_SCORE_CUTOFF:
        return 0.0
    return sum(token_scores) / len(token_scores)


class SQLiteInventoryCache:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS inventory (
                    sku TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    brand TEXT NOT NULL,
                    manufacturer TEXT NOT NULL,
                    has_invoice INTEGER NOT NULL DEFAULT 0 CHECK (has_invoice IN (0, 1)),
                    quantity INTEGER NOT NULL,
                    unit TEXT NOT NULL,
                    location TEXT NOT NULL,
                    purchase_price REAL NOT NULL,
                    sale_price REAL NOT NULL,
                    notes TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    image_path TEXT NOT NULL DEFAULT '',
                    archived INTEGER NOT NULL DEFAULT 0 CHECK (archived IN (0, 1))
                )
                """
            )
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(inventory)").fetchall()
            }
            if "compatible_vehicle" in columns and "manufacturer" in columns:
                raise sqlite3.DatabaseError(
                    "Inventory schema has both compatible_vehicle and manufacturer columns."
                )
            if "compatible_vehicle" in columns:
                connection.execute(
                    "ALTER TABLE inventory RENAME COLUMN compatible_vehicle TO manufacturer"
                )
                columns.remove("compatible_vehicle")
                columns.add("manufacturer")
            if "image_path" not in columns:
                connection.execute(
                    "ALTER TABLE inventory ADD COLUMN image_path TEXT NOT NULL DEFAULT ''"
                )
            if "archived" not in columns:
                connection.execute(
                    "ALTER TABLE inventory ADD COLUMN archived INTEGER NOT NULL DEFAULT 0 "
                    "CHECK (archived IN (0, 1))"
                )
            if "has_invoice" not in columns:
                connection.execute(
                    "ALTER TABLE inventory ADD COLUMN has_invoice INTEGER NOT NULL DEFAULT 0 "
                    "CHECK (has_invoice IN (0, 1))"
                )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def count(self) -> int:
        with self._connect() as connection:
            return int(
                connection.execute(
                    "SELECT COUNT(*) FROM inventory WHERE archived = 0"
                ).fetchone()[0]
            )

    def stock_summary(self) -> tuple[int, float]:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*), COALESCE(SUM(quantity * purchase_price), 0)
                FROM inventory
                WHERE archived = 0
                """
            ).fetchone()
        return int(row[0]), float(row[1])

    def get(self, sku: str) -> InventoryItem | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM inventory WHERE sku = ?", (sku,)).fetchone()
        return InventoryItem.from_mapping(dict(row)) if row else None

    def get_many(self, skus: Iterable[str]) -> dict[str, InventoryItem]:
        requested = list(dict.fromkeys(skus))
        if not requested:
            return {}
        found: dict[str, InventoryItem] = {}
        with self._connect() as connection:
            for start in range(0, len(requested), 900):
                batch = requested[start : start + 900]
                placeholders = ", ".join("?" for _ in batch)
                rows = connection.execute(
                    f"SELECT * FROM inventory WHERE sku IN ({placeholders})",
                    batch,
                ).fetchall()
                found.update(
                    {
                        row["sku"]: InventoryItem.from_mapping(dict(row))
                        for row in rows
                    }
                )
        return found

    def list_items(self, include_archived: bool = False) -> list[InventoryItem]:
        query = "SELECT * FROM inventory"
        if not include_archived:
            query += " WHERE archived = 0"
        query += " ORDER BY sku COLLATE NOCASE"
        with self._connect() as connection:
            rows = connection.execute(query).fetchall()
        return [InventoryItem.from_mapping(dict(row)) for row in rows]

    def list_categories(self) -> list[str]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT TRIM(COALESCE(category, '')) AS category
                FROM inventory
                WHERE archived = 0
                """
            ).fetchall()
        return [str(row["category"]) for row in rows]

    def create(self, item: InventoryItem) -> None:
        values = asdict(item)
        columns = ", ".join(values)
        placeholders = ", ".join("?" for _ in values)
        with self._connect() as connection:
            connection.execute(
                f"INSERT INTO inventory ({columns}) VALUES ({placeholders})",
                tuple(values.values()),
            )

    def upsert(self, item: InventoryItem) -> None:
        values = asdict(item)
        columns = ", ".join(values)
        placeholders = ", ".join("?" for _ in values)
        updates = ", ".join(f"{column}=excluded.{column}" for column in values if column != "sku")
        with self._connect() as connection:
            connection.execute(
                f"INSERT INTO inventory ({columns}) VALUES ({placeholders}) "
                f"ON CONFLICT(sku) DO UPDATE SET {updates}",
                tuple(values.values()),
            )

    def bulk_update(
        self,
        items: Iterable[InventoryItem],
        *,
        reference_id: str | None = None,
        created_by: str = "streamlit",
    ) -> list[InventoryItem]:
        incoming = list(items)
        if not incoming:
            return []

        batch_id = reference_id or f"bulk-edit-{uuid.uuid4().hex}"
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        seen_skus: set[str] = set()
        for item in incoming:
            sku = item.sku.strip()
            if not sku or sku in seen_skus:
                raise ValueError("Danh sách cập nhật có mã hàng trống hoặc bị lặp.")
            seen_skus.add(sku)
            if not item.name.strip():
                raise ValueError(f"Tên phụ tùng của {sku} không được để trống.")
            if isinstance(item.quantity, bool) or not isinstance(item.quantity, int) or item.quantity < 0:
                raise ValueError(f"Tồn kho của {sku} phải là số nguyên không âm.")
            if not math.isfinite(item.purchase_price) or item.purchase_price < 0:
                raise ValueError(f"Giá nhập của {sku} phải là số không âm.")
            if not math.isfinite(item.sale_price) or item.sale_price < 0:
                raise ValueError(f"Giá bán của {sku} phải là số không âm.")

        editable_fields = (
            "name",
            "category",
            "brand",
            "manufacturer",
            "has_invoice",
            "quantity",
            "unit",
            "location",
            "purchase_price",
            "sale_price",
            "notes",
        )
        updated_items: list[InventoryItem] = []
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                has_stock_movements = (
                    connection.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'stock_movements'"
                    ).fetchone()
                    is not None
                )
                for item in incoming:
                    sku = item.sku.strip()
                    row = connection.execute(
                        "SELECT * FROM inventory WHERE sku = ?",
                        (sku,),
                    ).fetchone()
                    if row is None:
                        raise ValueError(f"Mã hàng {sku} không còn tồn tại trong kho.")
                    current = InventoryItem.from_mapping(dict(row))
                    if current.archived:
                        raise ValueError(f"Mã hàng {sku} đã bị xóa khỏi kho nên không thể cập nhật.")

                    candidate = replace(
                        current,
                        name=item.name.strip(),
                        category=item.category.strip(),
                        brand=item.brand.strip(),
                        manufacturer=item.manufacturer.strip(),
                        has_invoice=bool(item.has_invoice),
                        quantity=item.quantity,
                        unit=item.unit.strip() or "cái",
                        location=item.location.strip(),
                        purchase_price=float(item.purchase_price),
                        sale_price=float(item.sale_price),
                        notes=item.notes.strip(),
                    )
                    if all(
                        getattr(candidate, field_name) == getattr(current, field_name)
                        for field_name in editable_fields
                    ):
                        continue

                    saved_item = replace(candidate, updated_at=now)
                    connection.execute(
                        """
                        UPDATE inventory
                        SET name = ?, category = ?, brand = ?, manufacturer = ?,
                            has_invoice = ?, quantity = ?, unit = ?, location = ?,
                            purchase_price = ?, sale_price = ?, notes = ?, updated_at = ?
                        WHERE sku = ?
                        """,
                        (
                            saved_item.name,
                            saved_item.category,
                            saved_item.brand,
                            saved_item.manufacturer,
                            int(saved_item.has_invoice),
                            saved_item.quantity,
                            saved_item.unit,
                            saved_item.location,
                            saved_item.purchase_price,
                            saved_item.sale_price,
                            saved_item.notes,
                            saved_item.updated_at,
                            sku,
                        ),
                    )
                    quantity_delta = saved_item.quantity - current.quantity
                    if quantity_delta != 0 and has_stock_movements:
                        connection.execute(
                            """
                            INSERT INTO stock_movements (
                                movement_id, sku, type, quantity_delta, reference_id, created_by, created_at
                            ) VALUES (?, ?, 'bulk_edit', ?, ?, ?, ?)
                            """,
                            (
                                f"{batch_id}:{sku}",
                                sku,
                                quantity_delta,
                                batch_id,
                                created_by,
                                now,
                            ),
                        )
                    updated_items.append(saved_item)
                connection.commit()
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise
        return updated_items

    def rename_sku(self, old_sku: str, item: InventoryItem) -> None:
        old_sku = old_sku.strip()
        new_sku = item.sku.strip()
        if not old_sku or not new_sku:
            raise ValueError("Mã hàng không được để trống.")
        if old_sku == new_sku:
            self.upsert(item)
            return
        if self.get(new_sku) is not None:
            raise ValueError(f"Mã hàng {new_sku} đã tồn tại.")

        values = asdict(item)
        with self._connect() as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("PRAGMA defer_foreign_keys = ON")
                if connection.execute(
                    "SELECT 1 FROM inventory WHERE sku = ?",
                    (old_sku,),
                ).fetchone() is None:
                    raise ValueError(f"Không tìm thấy mã hàng {old_sku}.")

                connection.execute(
                    """
                    UPDATE inventory
                    SET sku = ?, name = ?, category = ?, brand = ?,
                        manufacturer = ?, has_invoice = ?, quantity = ?, unit = ?,
                        location = ?, purchase_price = ?, sale_price = ?,
                        notes = ?, updated_at = ?, image_path = ?, archived = ?
                    WHERE sku = ?
                    """,
                    (
                        new_sku,
                        values["name"],
                        values["category"],
                        values["brand"],
                        values["manufacturer"],
                        int(values["has_invoice"]),
                        values["quantity"],
                        values["unit"],
                        values["location"],
                        values["purchase_price"],
                        values["sale_price"],
                        values["notes"],
                        values["updated_at"],
                        values["image_path"],
                        int(values["archived"]),
                        old_sku,
                    ),
                )

                table_names = {
                    row["name"]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    ).fetchall()
                }
                for table_name in ("sale_lines", "purchase_lines", "stock_movements"):
                    if table_name in table_names:
                        connection.execute(
                            f"UPDATE {table_name} SET sku = ? WHERE sku = ?",
                            (new_sku, old_sku),
                        )
                connection.commit()
            except sqlite3.IntegrityError:
                connection.rollback()
                raise
            finally:
                if connection.in_transaction:
                    connection.rollback()

    def delete(self, sku: str) -> None:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            table_names = {
                row["name"]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            has_references = False
            for table_name in table_names:
                escaped_table = table_name.replace('"', '""')
                foreign_keys = connection.execute(
                    f'PRAGMA foreign_key_list("{escaped_table}")'
                ).fetchall()
                for foreign_key in foreign_keys:
                    if foreign_key["table"] != "inventory" or foreign_key["to"] != "sku":
                        continue
                    escaped_column = foreign_key["from"].replace('"', '""')
                    if connection.execute(
                        f'SELECT 1 FROM "{escaped_table}" '
                        f'WHERE "{escaped_column}" = ? LIMIT 1',
                        (sku,),
                    ).fetchone():
                        has_references = True
                        break
                if has_references:
                    break

            if has_references:
                connection.execute(
                    "UPDATE inventory SET archived = 1, image_path = '' WHERE sku = ?",
                    (sku,),
                )
            else:
                connection.execute("DELETE FROM inventory WHERE sku = ?", (sku,))

    def replace_all(self, items: Iterable[InventoryItem]) -> None:
        values = [tuple(asdict(item).values()) for item in items]
        with self._connect() as connection:
            connection.execute("DELETE FROM inventory")
            connection.executemany(
                """
                INSERT INTO inventory (
                    sku, name, category, brand, manufacturer, quantity, unit,
                    location, purchase_price, sale_price, notes, updated_at, image_path,
                    archived, has_invoice
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                values,
            )

    def search(self, query: str, limit: int | None = None) -> list[tuple[InventoryItem, float]]:
        items = self.list_items()
        if not query.strip():
            matches = [(item, 0.0) for item in items]
        else:
            matches = [
                (item, score)
                for item in items
                if (score := _search_score(query, [item.search_text()]))
                >= _SEARCH_SCORE_CUTOFF
            ]
            matches.sort(key=lambda result: (-result[1], result[0].sku.casefold()))
        return matches[:limit] if limit is not None else matches

    def search_by_field(
        self,
        query: str,
        field: Literal["name", "sku"],
        limit: int = 50,
    ) -> list[tuple[InventoryItem, float]]:
        query = query.strip()
        if not query:
            return []
        items = self.list_items()
        matches = [
            (item, score)
            for item in items
            if (score := _search_score(query, [getattr(item, field)]))
            >= _SEARCH_SCORE_CUTOFF
        ]
        matches.sort(key=lambda result: (-result[1], result[0].sku.casefold()))
        return matches[:limit]


class FirestoreInventoryRepository:
    def __init__(self, client: Any, collection_name: str = "inventory") -> None:
        self.collection = client.collection(collection_name)

    def list_items(self) -> list[InventoryItem]:
        items = []
        for document in self.collection.stream():
            values = document.to_dict() or {}
            if not values.get("sku"):
                values["sku"] = document.id
            items.append(InventoryItem.from_mapping(values))
        return items

    def create(self, item: InventoryItem) -> None:
        self.collection.document(item.sku).create(asdict(item))

    def save(self, item: InventoryItem) -> None:
        self.collection.document(item.sku).set(asdict(item))

    def delete(self, sku: str) -> None:
        self.collection.document(sku).delete()


SHEET_COLUMNS = list(_SHEET_COLUMNS)


class GoogleSheetsMirror:
    def __init__(self, worksheet: Any) -> None:
        self.worksheet = worksheet
        self._row_by_sku: dict[str, int] | None = None
        self._lock = threading.RLock()

    @staticmethod
    def _values(item: InventoryItem) -> list[Any]:
        values = asdict(item)
        return [values[column] for column in SHEET_COLUMNS]

    def _ensure_index(self) -> None:
        if self._row_by_sku is not None:
            return
        values = self.worksheet.get_all_values()
        if not values:
            self.worksheet.update("A1", [SHEET_COLUMNS], value_input_option="RAW")
            values = [SHEET_COLUMNS]
        elif values[0] != SHEET_COLUMNS:
            raise ValueError(
                "Hàng đầu tiên của Google Sheet phải là header: " + ", ".join(SHEET_COLUMNS)
            )
        self._row_by_sku = {
            row[0]: row_number
            for row_number, row in enumerate(values[1:], start=2)
            if row and row[0].strip()
        }

    def upsert(self, item: InventoryItem) -> None:
        with self._lock:
            self._ensure_index()
            assert self._row_by_sku is not None
            row = self._row_by_sku.get(item.sku)
            if row is None:
                row = max(self._row_by_sku.values(), default=1) + 1
                self.worksheet.update(f"A{row}", [self._values(item)], value_input_option="RAW")
                self._row_by_sku[item.sku] = row
            else:
                self.worksheet.update(f"A{row}", [self._values(item)], value_input_option="RAW")

    def delete(self, sku: str) -> None:
        with self._lock:
            self._ensure_index()
            assert self._row_by_sku is not None
            row = self._row_by_sku.get(sku)
            if row is None:
                return
            self.worksheet.delete_rows(row)
            del self._row_by_sku[sku]
            self._row_by_sku = {
                code: current_row - 1 if current_row > row else current_row
                for code, current_row in self._row_by_sku.items()
            }

    def publish(self, items: Iterable[InventoryItem]) -> None:
        with self._lock:
            snapshot = list(items)
            self.worksheet.clear()
            self.worksheet.update("A1", [SHEET_COLUMNS], value_input_option="RAW")
            for start in range(0, len(snapshot), 500):
                chunk = snapshot[start : start + 500]
                first_row = start + 2
                self.worksheet.update(
                    f"A{first_row}",
                    [self._values(item) for item in chunk],
                    value_input_option="RAW",
                )
            self._row_by_sku = {item.sku: index + 2 for index, item in enumerate(snapshot)}
