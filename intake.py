from __future__ import annotations

import csv
import math
import re
import sqlite3
import unicodedata
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any, Iterable
from uuid import uuid4
from zipfile import BadZipFile
from xml.etree.ElementTree import ParseError

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from inventory import InventoryItem, SQLiteInventoryCache, _as_bool


MAX_INTAKE_ROWS = 10_000
TEMPLATE_COLUMNS = (
    ("Mã hàng (SKU)", True, "Mã định danh duy nhất; phải lưu dạng text trong Excel."),
    ("Tên phụ tùng", True, "Tên hiển thị của mặt hàng."),
    ("Số lượng nhập", True, "Số lượng nhận thêm; với mã mới là tồn ban đầu."),
    ("Đơn vị", False, "Ví dụ: cái, bộ, chiếc."),
    ("Giá nhập (VND)", False, "Giá nhập mỗi đơn vị; chấp nhận số nguyên."),
    ("Giá bán (VND)", False, "Giá bán hiện tại."),
    ("Danh mục", False, "Nhóm phụ tùng."),
    ("Nơi nhập", False, "Nhà cung cấp hoặc nơi nhập hàng."),
    ("Nhà sản xuất", False, "Hãng sản xuất mặt hàng."),
    ("Hóa Đơn", False, "Có hóa đơn hay không; chấp nhận yes/no hoặc true/false."),
    ("Vị trí lưu kho", False, "Vị trí trong kho."),
    ("Ghi chú", False, "Thông tin bổ sung."),
)
_HEADER_ALIASES = {
    "sku": {"sku", "mahang", "mahangsku", "maso"},
    "name": {"name", "ten", "tenhang", "tenphutung"},
    "quantity": {"quantity", "soluong", "soluongnhap", "soluongnhapthem"},
    "unit": {"unit", "donvi"},
    "purchase_price": {"purchaseprice", "gianhap", "gianhapvnd", "unitcostvnd"},
    "sale_price": {"saleprice", "giaban", "giabanvnd"},
    "category": {"category", "danhmuc"},
    "brand": {"brand", "noinhap"},
    "manufacturer": {
        "manufacturer",
        "maker",
        "nhasanxuat",
        "compatiblevehicle",
        "dongxetuongthich",
        "dongxe",
    },
    "has_invoice": {"hasinvoice", "invoice", "hoadon"},
    "location": {"location", "vitri", "vitriluukho"},
    "notes": {"notes", "ghichu"},
}
_FIELD_DEFAULTS: dict[str, Any] = {
    "category": "",
    "brand": "",
    "manufacturer": "",
    "has_invoice": False,
    "unit": "cái",
    "location": "",
    "purchase_price": 0.0,
    "sale_price": 0.0,
    "notes": "",
}


@dataclass(frozen=True)
class IntakeDraft:
    item: InventoryItem
    quantity_to_receive: int
    is_new: bool
    image_bytes: bytes | None = None


def _normalize_header(value: Any) -> str:
    normalized = unicodedata.normalize("NFKD", str(value or "").casefold().replace("đ", "d"))
    plain = "".join(character for character in normalized if not unicodedata.combining(character))
    return re.sub(r"[^a-z0-9]", "", plain)


_NORMALIZED_ALIASES = {
    alias: field
    for field, aliases in _HEADER_ALIASES.items()
    for alias in aliases
}


def _read_rows(filename: str, content: bytes) -> list[list[Any]]:
    suffix = Path(filename).suffix.casefold()
    if suffix == ".csv":
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ValueError("CSV phải được lưu với mã hóa UTF-8.") from exc
        sample = text[:8192]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        try:
            return list(csv.reader(StringIO(text), dialect))
        except csv.Error as exc:
            raise ValueError("CSV có định dạng không hợp lệ.") from exc
    if suffix == ".xlsx":
        try:
            workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
        except (
            OSError,
            BadZipFile,
            InvalidFileException,
            KeyError,
            ValueError,
            ParseError,
        ) as exc:
            raise ValueError("Không đọc được file Excel .xlsx.") from exc
        try:
            return [list(row) for row in workbook.active.iter_rows(values_only=True)]
        finally:
            workbook.close()
    raise ValueError("Chỉ hỗ trợ file CSV hoặc Excel .xlsx.")


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _whole_non_negative(value: Any, label: str, row_number: int) -> int:
    if isinstance(value, bool):
        raise ValueError(f"Dòng {row_number}: {label} phải là số nguyên không âm.")
    if isinstance(value, int):
        result = value
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise ValueError(f"Dòng {row_number}: {label} phải là số nguyên không âm.")
        result = int(value)
    else:
        text = _cell_text(value)
        if not (
            re.fullmatch(r"\d+", text)
            or re.fullmatch(r"\d{1,3}(?:[ ,.]\d{3})+", text)
        ):
            raise ValueError(f"Dòng {row_number}: {label} phải là số nguyên không âm.")
        result = int(re.sub(r"[ .,]", "", text))
    if result < 0:
        raise ValueError(f"Dòng {row_number}: {label} phải là số nguyên không âm.")
    return result


def parse_intake_upload(
    filename: str,
    content: bytes,
    database: SQLiteInventoryCache,
) -> list[IntakeDraft]:
    if not content:
        raise ValueError("File nhập hàng đang trống.")
    rows = _read_rows(filename, content)
    if not rows or not any(_cell_text(value) for value in rows[0]):
        raise ValueError("File không có hàng tiêu đề.")

    field_indexes: dict[str, int] = {}
    for index, header in enumerate(rows[0]):
        field = _NORMALIZED_ALIASES.get(_normalize_header(header))
        if field is None:
            continue
        if field in field_indexes:
            raise ValueError(f"Tiêu đề file bị lặp cho trường {field}.")
        field_indexes[field] = index

    missing = {"sku", "name", "quantity"} - field_indexes.keys()
    if missing:
        labels = {"sku": "Mã hàng (SKU)", "name": "Tên phụ tùng", "quantity": "Số lượng nhập"}
        raise ValueError("Thiếu cột bắt buộc: " + ", ".join(labels[field] for field in sorted(missing)))

    data_rows = [
        row
        for row in rows[1:]
        if any(_cell_text(value) for value in row)
    ]
    if not data_rows:
        raise ValueError("File không có dòng mặt hàng.")
    if len(data_rows) > MAX_INTAKE_ROWS:
        raise ValueError(f"Mỗi lần chỉ hỗ trợ tối đa {MAX_INTAKE_ROWS:,} dòng.")

    parsed: list[IntakeDraft] = []
    seen_skus: set[str] = set()
    for row_number, row in enumerate(data_rows, start=2):
        if len(row) > len(rows[0]) and any(_cell_text(value) for value in row[len(rows[0]):]):
            raise ValueError(f"Dòng {row_number}: có dữ liệu vượt quá số cột tiêu đề.")
        values = {
            field: _cell_text(row[index]) if index < len(row) else ""
            for field, index in field_indexes.items()
        }
        sku = values.get("sku", "").strip()
        name = values.get("name", "").strip()
        if not sku or not name:
            raise ValueError(f"Dòng {row_number}: Mã hàng và Tên phụ tùng không được để trống.")
        if sku in seen_skus:
            raise ValueError(f"Dòng {row_number}: mã hàng {sku!r} bị lặp trong file.")
        seen_skus.add(sku)

        quantity_index = field_indexes["quantity"]
        raw_quantity = row[quantity_index] if quantity_index < len(row) else ""
        quantity = _whole_non_negative(raw_quantity, "Số lượng nhập", row_number)
        if quantity <= 0:
            raise ValueError(f"Dòng {row_number}: Số lượng nhập phải lớn hơn 0.")

        current = database.get(sku)
        metadata: dict[str, Any] = {}
        for field, default in _FIELD_DEFAULTS.items():
            raw_value = values.get(field, "")
            old_value = getattr(current, field) if current else default
            if not raw_value:
                metadata[field] = old_value
            elif field in {"purchase_price", "sale_price"}:
                raw_cell = row[field_indexes[field]] if field in field_indexes else raw_value
                metadata[field] = float(
                    _whole_non_negative(raw_cell, TEMPLATE_LABELS[field], row_number)
                )
            elif field == "has_invoice":
                metadata[field] = _as_bool(raw_value)
            else:
                metadata[field] = raw_value

        item = InventoryItem(
            sku=sku,
            name=name,
            **metadata,
            quantity=current.quantity if current else 0,
            updated_at=current.updated_at if current else "",
            image_path=current.image_path if current else "",
        )
        parsed.append(
            IntakeDraft(
                item=item,
                quantity_to_receive=quantity,
                is_new=current is None,
            )
        )
    return parsed


TEMPLATE_LABELS = {
    "purchase_price": "Giá nhập",
    "sale_price": "Giá bán",
}


def build_csv_template() -> str:
    output = StringIO(newline="")
    csv.writer(output).writerow(header for header, _, _ in TEMPLATE_COLUMNS)
    return "\ufeff" + output.getvalue()


def apply_intake(
    database_path: str | Path,
    lines: Iterable[IntakeDraft],
    *,
    receipt_id: str | None = None,
    source_document: str = "",
    source_document_type: str = "Streamlit intake",
    created_by: str = "local-operator",
) -> str:
    staged = tuple(lines)
    if not staged:
        raise ValueError("Không có mặt hàng nào để xác nhận nhập kho.")
    if len({line.item.sku for line in staged}) != len(staged):
        raise ValueError("Danh sách nhập có mã hàng bị lặp.")
    for line in staged:
        if not line.item.sku.strip() or not line.item.name.strip():
            raise ValueError("Mã hàng và tên phụ tùng không được để trống.")
        if (
            not isinstance(line.quantity_to_receive, int)
            or isinstance(line.quantity_to_receive, bool)
            or line.quantity_to_receive <= 0
        ):
            raise ValueError(f"Số lượng nhập của {line.item.sku} phải là số nguyên dương.")
        if not math.isfinite(float(line.item.purchase_price)) or line.item.purchase_price < 0:
            raise ValueError(f"Giá nhập của {line.item.sku} không hợp lệ.")

    receipt_id = receipt_id or uuid4().hex
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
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
                "SELECT 1 FROM purchase_receipts WHERE receipt_id = ?", (receipt_id,)
            ).fetchone():
                raise ValueError(f"Phiếu nhập {receipt_id!r} đã tồn tại.")

            connection.execute(
                """
                INSERT INTO purchase_receipts (
                    receipt_id, supplier, status, created_by, created_at, received_at,
                    source_document, source_document_type
                ) VALUES (?, '', 'received', ?, ?, ?, ?, ?)
                """,
                (receipt_id, created_by, now, now, source_document, source_document_type),
            )

            for line in staged:
                row = connection.execute(
                    "SELECT * FROM inventory WHERE sku = ?", (line.item.sku,)
                ).fetchone()
                if line.is_new and row:
                    raise ValueError(
                        f"Mã hàng {line.item.sku} đã được tạo sau khi đưa vào danh sách."
                    )
                if not line.is_new and not row:
                    raise ValueError(
                        f"Mã hàng {line.item.sku} không còn tồn tại; hãy tạo lại dòng nhập."
                    )

                current = InventoryItem.from_mapping(dict(row)) if row else None
                item = replace(
                    line.item,
                    quantity=(current.quantity if current else 0) + line.quantity_to_receive,
                    updated_at=now,
                    image_path=line.item.image_path,
                )
                values = asdict(item)
                columns = ", ".join(values)
                placeholders = ", ".join("?" for _ in values)
                updates = ", ".join(
                    f"{column} = excluded.{column}"
                    for column in values
                    if column != "sku"
                )
                connection.execute(
                    f"INSERT INTO inventory ({columns}) VALUES ({placeholders}) "
                    f"ON CONFLICT(sku) DO UPDATE SET {updates}",
                    tuple(values.values()),
                )
                unit_cost = int(round(item.purchase_price))
                connection.execute(
                    """
                    INSERT INTO purchase_lines (receipt_id, sku, quantity, unit_cost_vnd)
                    VALUES (?, ?, ?, ?)
                    """,
                    (receipt_id, item.sku, line.quantity_to_receive, unit_cost),
                )
                connection.execute(
                    """
                    INSERT INTO stock_movements (
                        movement_id, sku, type, quantity_delta, reference_id, created_by, created_at
                    ) VALUES (?, ?, 'receipt', ?, ?, ?, ?)
                    """,
                    (
                        f"{receipt_id}:{item.sku}",
                        item.sku,
                        line.quantity_to_receive,
                        receipt_id,
                        created_by,
                        now,
                    ),
                )
    return receipt_id
