from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Sequence
from zoneinfo import ZoneInfo


_LOCAL_TIMEZONE = ZoneInfo("Asia/Ho_Chi_Minh")


@dataclass(frozen=True)
class Customer:
    customer_id: str
    name: str
    phone: str | None
    notes: str
    loyalty_tier: str
    active: bool
    created_at: str


@dataclass(frozen=True)
class SaleLineRequest:
    sku: str
    quantity: int
    unit_price_vnd: int
    item_name: str = ""


@dataclass(frozen=True)
class SaleRecord:
    sale_id: str
    customer_name: str
    payment_method: str
    payment_status: str
    sold_at: str
    total_vnd: int
    profit_vnd: int
    line_count: int
    customer_id: str | None = None


@dataclass(frozen=True)
class SaleLineRecord:
    sku: str
    name: str
    quantity: int
    unit_price_vnd: int
    unit_cost_snapshot_vnd: int
    line_total_vnd: int

    @property
    def profit_vnd(self) -> int:
        return self.line_total_vnd - self.quantity * self.unit_cost_snapshot_vnd


class SQLiteSalesRepository:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS customers (
                    customer_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    phone TEXT,
                    notes TEXT NOT NULL DEFAULT '',
                    loyalty_tier TEXT,
                    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
                    created_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS sales (
                    sale_id TEXT PRIMARY KEY,
                    customer_id TEXT,
                    status TEXT NOT NULL,
                    subtotal_vnd INTEGER NOT NULL CHECK (subtotal_vnd >= 0),
                    discount_vnd INTEGER NOT NULL DEFAULT 0 CHECK (discount_vnd >= 0),
                    total_vnd INTEGER NOT NULL CHECK (total_vnd >= 0),
                    created_by TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    sold_at TEXT,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
                )
                """
            )
            sale_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(sales)").fetchall()
            }
            if "payment_method" not in sale_columns:
                connection.execute(
                    """
                    ALTER TABLE sales
                    ADD COLUMN payment_method TEXT NOT NULL DEFAULT 'cash'
                    """
                )
            if "payment_status" not in sale_columns:
                connection.execute(
                    """
                    ALTER TABLE sales
                    ADD COLUMN payment_status TEXT NOT NULL DEFAULT 'paid'
                    """
                )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS sale_lines (
                    sale_id TEXT NOT NULL,
                    sku TEXT NOT NULL,
                    item_name TEXT NOT NULL DEFAULT '',
                    quantity INTEGER NOT NULL CHECK (quantity > 0),
                    unit_price_vnd INTEGER NOT NULL CHECK (unit_price_vnd >= 0),
                    unit_cost_snapshot_vnd INTEGER NOT NULL CHECK (unit_cost_snapshot_vnd >= 0),
                    line_total_vnd INTEGER NOT NULL CHECK (line_total_vnd >= 0),
                    PRIMARY KEY (sale_id, sku),
                    FOREIGN KEY (sale_id) REFERENCES sales(sale_id),
                    FOREIGN KEY (sku) REFERENCES inventory(sku)
                )
                """
            )
            sale_line_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(sale_lines)").fetchall()
            }
            if "item_name" not in sale_line_columns:
                connection.execute(
                    """
                    ALTER TABLE sale_lines
                    ADD COLUMN item_name TEXT NOT NULL DEFAULT ''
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
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_customers_name ON customers(name COLLATE NOCASE)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_customers_phone ON customers(phone)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_sales_sold_at ON sales(status, sold_at)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_sales_customer_sold_at "
                "ON sales(customer_id, sold_at)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_sale_lines_sku ON sale_lines(sku)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_stock_movements_sku_created "
                "ON stock_movements(sku, created_at)"
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 10000")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def list_customers(self, active_only: bool = True) -> list[Customer]:
        query = "SELECT * FROM customers"
        if active_only:
            query += " WHERE active = 1"
        query += " ORDER BY name COLLATE NOCASE, customer_id"
        with self._connect() as connection:
            rows = connection.execute(query).fetchall()
        return [
            Customer(
                customer_id=row["customer_id"],
                name=row["name"],
                phone=row["phone"],
                notes=row["notes"],
                loyalty_tier=row["loyalty_tier"] or "",
                active=bool(row["active"]),
                created_at=row["created_at"],
            )
            for row in rows
        ]

    def create_customer(
        self,
        name: str,
        phone: str = "",
        loyalty_tier: str = "",
        notes: str = "",
    ) -> Customer:
        name = name.strip()
        if not name:
            raise ValueError("Tên khách hàng không được để trống.")
        customer = Customer(
            customer_id=str(uuid.uuid4()),
            name=name,
            phone=phone.strip() or None,
            notes=notes.strip(),
            loyalty_tier=loyalty_tier.strip(),
            active=True,
            created_at=self._now(),
        )
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO customers (
                    customer_id, name, phone, notes, loyalty_tier, active, created_at
                ) VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    customer.customer_id,
                    customer.name,
                    customer.phone,
                    customer.notes,
                    customer.loyalty_tier,
                    customer.created_at,
                ),
            )
        return customer

    def create_sale(
        self,
        lines: Sequence[SaleLineRequest],
        customer_id: str | None,
        idempotency_key: str,
        created_by: str = "local-operator",
        customer_name: str | None = None,
        payment_method: str = "cash",
        payment_status: str = "paid",
    ) -> str:
        if not lines:
            raise ValueError("Đơn hàng phải có ít nhất một mặt hàng.")
        if not idempotency_key.strip():
            raise ValueError("Thiếu khóa chống tạo đơn trùng.")
        customer_name = customer_name.strip() if customer_name else None
        if payment_method not in {"cash", "bank_transfer"}:
            raise ValueError("Hình thức thanh toán không hợp lệ.")
        if payment_status not in {"paid", "unpaid"}:
            raise ValueError("Trạng thái thanh toán không hợp lệ.")
        if customer_id and customer_name:
            raise ValueError("Chỉ chọn khách hàng có sẵn hoặc nhập tên khách mới.")
        if len({line.sku for line in lines}) != len(lines):
            raise ValueError("Mỗi mã hàng chỉ được xuất hiện một lần trong đơn.")
        for line in lines:
            if not line.sku.strip():
                raise ValueError("Đơn hàng có mã hàng không hợp lệ.")
            if not isinstance(line.quantity, int) or isinstance(line.quantity, bool):
                raise ValueError(f"Số lượng bán của {line.sku} phải là số nguyên.")
            if line.quantity <= 0:
                raise ValueError(f"Số lượng bán của {line.sku} phải lớn hơn 0.")
            if not isinstance(line.unit_price_vnd, int) or isinstance(line.unit_price_vnd, bool):
                raise ValueError(f"Giá bán của {line.sku} phải là số nguyên VND.")
            if line.unit_price_vnd < 0:
                raise ValueError(f"Giá bán của {line.sku} không được âm.")

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            previous = connection.execute(
                "SELECT sale_id FROM sales WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if previous:
                connection.commit()
                return str(previous["sale_id"])

            if customer_id and not customer_name:
                customer = connection.execute(
                    "SELECT active FROM customers WHERE customer_id = ?",
                    (customer_id,),
                ).fetchone()
                if customer is None or not customer["active"]:
                    raise ValueError("Khách hàng không tồn tại hoặc đã ngừng hoạt động.")

            prepared_lines: list[tuple[SaleLineRequest, int, int]] = []
            subtotal = 0
            for line in lines:
                item = connection.execute(
                    "SELECT quantity, purchase_price FROM inventory "
                    "WHERE sku = ? AND archived = 0",
                    (line.sku,),
                ).fetchone()
                if item is None:
                    raise ValueError(f"Không tìm thấy mã hàng {line.sku}.")
                if line.quantity > item["quantity"]:
                    raise ValueError(
                        f"Mã {line.sku} chỉ còn {item['quantity']} sản phẩm trong kho."
                    )
                unit_cost = int(round(item["purchase_price"]))
                line_total = line.quantity * line.unit_price_vnd
                subtotal += line_total
                prepared_lines.append((line, unit_cost, line_total))

            if customer_name:
                customer_id = str(uuid.uuid4())
                connection.execute(
                    """
                    INSERT INTO customers (
                        customer_id, name, phone, notes, loyalty_tier, active, created_at
                    ) VALUES (?, ?, NULL, '', '', 1, ?)
                    """,
                    (customer_id, customer_name, self._now()),
                )

            sale_id = str(uuid.uuid4())
            sold_at = self._now()
            connection.execute(
                """
                INSERT INTO sales (
                    sale_id, customer_id, status, subtotal_vnd, discount_vnd, total_vnd,
                    created_by, created_at, sold_at, idempotency_key, payment_method,
                    payment_status
                ) VALUES (?, ?, 'completed', ?, 0, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sale_id,
                    customer_id,
                    subtotal,
                    subtotal,
                    created_by,
                    sold_at,
                    sold_at,
                    idempotency_key,
                    payment_method,
                    payment_status,
                ),
            )

            for line, unit_cost, line_total in prepared_lines:
                cursor = connection.execute(
                    """
                    UPDATE inventory
                    SET quantity = quantity - ?, updated_at = ?
                    WHERE sku = ? AND quantity >= ?
                    """,
                    (line.quantity, sold_at, line.sku, line.quantity),
                )
                if cursor.rowcount != 1:
                    raise ValueError(
                        f"Tồn kho của {line.sku} đã thay đổi; hãy kiểm tra lại đơn hàng."
                    )
                connection.execute(
                    """
                    INSERT INTO sale_lines (
                        sale_id, sku, item_name, quantity, unit_price_vnd,
                        unit_cost_snapshot_vnd, line_total_vnd
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sale_id,
                        line.sku,
                        line.item_name.strip(),
                        line.quantity,
                        line.unit_price_vnd,
                        unit_cost,
                        line_total,
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO stock_movements (
                        movement_id, sku, type, quantity_delta, reference_id,
                        created_by, created_at
                    ) VALUES (?, ?, 'sale', ?, ?, ?, ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        line.sku,
                        -line.quantity,
                        sale_id,
                        created_by,
                        sold_at,
                    ),
                )
            connection.commit()
            return sale_id
        finally:
            if connection.in_transaction:
                connection.rollback()
            connection.close()

    def update_sale(
        self,
        sale_id: str,
        lines: Sequence[SaleLineRequest],
        customer_id: str | None,
        payment_method: str,
        payment_status: str = "paid",
        customer_name: str | None = None,
        created_by: str = "local-operator",
        sale_date: date | None = None,
    ) -> None:
        if not lines:
            raise ValueError("Đơn hàng phải có ít nhất một mặt hàng.")
        if sale_date is not None and (
            not isinstance(sale_date, date) or isinstance(sale_date, datetime)
        ):
            raise ValueError("Ngày đơn hàng không hợp lệ.")
        if payment_method not in {"cash", "bank_transfer"}:
            raise ValueError("Hình thức thanh toán không hợp lệ.")
        if payment_status not in {"paid", "unpaid"}:
            raise ValueError("Trạng thái thanh toán không hợp lệ.")
        customer_name = customer_name.strip() if customer_name else None
        if customer_id and customer_name:
            raise ValueError("Chỉ chọn khách hàng có sẵn hoặc nhập tên khách mới.")
        if len({line.sku for line in lines}) != len(lines):
            raise ValueError("Mỗi mã hàng chỉ được xuất hiện một lần trong đơn.")
        for line in lines:
            if not line.sku.strip():
                raise ValueError("Đơn hàng có mã hàng không hợp lệ.")
            if not isinstance(line.quantity, int) or isinstance(line.quantity, bool):
                raise ValueError(f"Số lượng bán của {line.sku} phải là số nguyên.")
            if line.quantity <= 0:
                raise ValueError(f"Số lượng bán của {line.sku} phải lớn hơn 0.")
            if not isinstance(line.unit_price_vnd, int) or isinstance(
                line.unit_price_vnd, bool
            ):
                raise ValueError(f"Giá bán của {line.sku} phải là số nguyên VND.")
            if line.unit_price_vnd < 0:
                raise ValueError(f"Giá bán của {line.sku} không được âm.")

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            sale = connection.execute(
                """
                SELECT customer_id, discount_vnd, sold_at
                FROM sales
                WHERE sale_id = ? AND status = 'completed'
                """,
                (sale_id,),
            ).fetchone()
            if sale is None:
                raise ValueError("Không tìm thấy đơn hàng đã hoàn tất để chỉnh sửa.")

            sold_at = sale["sold_at"]
            if sale_date is not None:
                if sold_at:
                    original_sold_at = datetime.fromisoformat(sold_at)
                    if original_sold_at.tzinfo is None:
                        original_sold_at = original_sold_at.replace(tzinfo=timezone.utc)
                    local_sold_at = original_sold_at.astimezone(_LOCAL_TIMEZONE)
                    local_sold_at = local_sold_at.replace(
                        year=sale_date.year,
                        month=sale_date.month,
                        day=sale_date.day,
                    )
                else:
                    local_sold_at = datetime(
                        sale_date.year,
                        sale_date.month,
                        sale_date.day,
                        tzinfo=_LOCAL_TIMEZONE,
                    )
                sold_at = local_sold_at.astimezone(timezone.utc).isoformat(
                    timespec="seconds"
                )

            old_lines = {
                row["sku"]: row
                for row in connection.execute(
                    """
                    SELECT sku, item_name, quantity, unit_cost_snapshot_vnd
                    FROM sale_lines
                    WHERE sale_id = ?
                    """,
                    (sale_id,),
                ).fetchall()
            }

            if customer_id:
                customer = connection.execute(
                    "SELECT active FROM customers WHERE customer_id = ?",
                    (customer_id,),
                ).fetchone()
                if customer is None or (
                    not customer["active"] and customer_id != sale["customer_id"]
                ):
                    raise ValueError("Khách hàng không tồn tại hoặc đã ngừng hoạt động.")

            prepared_lines: list[tuple[SaleLineRequest, str, int, int]] = []
            subtotal = 0
            for line in lines:
                item = connection.execute(
                    "SELECT quantity, purchase_price FROM inventory WHERE sku = ?",
                    (line.sku,),
                ).fetchone()
                if item is None:
                    raise ValueError(f"Không tìm thấy mã hàng {line.sku}.")
                old_line = old_lines.get(line.sku)
                available_quantity = int(item["quantity"]) + (
                    int(old_line["quantity"]) if old_line else 0
                )
                if line.quantity > available_quantity:
                    raise ValueError(
                        f"Mã {line.sku} chỉ còn {available_quantity} sản phẩm "
                        "tính cả số lượng của đơn hiện tại."
                    )
                unit_cost = (
                    int(old_line["unit_cost_snapshot_vnd"])
                    if old_line
                    else int(round(item["purchase_price"]))
                )
                requested_name = line.item_name.strip()
                preserved_name = (
                    str(old_line["item_name"] or "")
                    if old_line is not None
                    else ""
                )
                item_name = requested_name if requested_name else preserved_name
                line_total = line.quantity * line.unit_price_vnd
                subtotal += line_total
                prepared_lines.append((line, item_name, unit_cost, line_total))

            discount = int(sale["discount_vnd"])
            if subtotal < discount:
                raise ValueError("Tổng tiền mới không đủ để áp dụng mức giảm giá của đơn.")

            if customer_name:
                customer_id = str(uuid.uuid4())
                connection.execute(
                    """
                    INSERT INTO customers (
                        customer_id, name, phone, notes, loyalty_tier, active, created_at
                    ) VALUES (?, ?, NULL, '', '', 1, ?)
                    """,
                    (customer_id, customer_name, self._now()),
                )

            new_quantities = {line.sku: line.quantity for line, _, _, _ in prepared_lines}
            edited_at = self._now()
            for sku in old_lines.keys() | new_quantities.keys():
                old_quantity = (
                    int(old_lines[sku]["quantity"]) if sku in old_lines else 0
                )
                new_quantity = new_quantities.get(sku, 0)
                quantity_delta = old_quantity - new_quantity
                if not quantity_delta:
                    continue
                cursor = connection.execute(
                    """
                    UPDATE inventory
                    SET quantity = quantity + ?, updated_at = ?
                    WHERE sku = ? AND quantity + ? >= 0
                    """,
                    (quantity_delta, edited_at, sku, quantity_delta),
                )
                if cursor.rowcount != 1:
                    raise ValueError(
                        f"Tồn kho của {sku} đã thay đổi; hãy kiểm tra lại đơn hàng."
                    )
                connection.execute(
                    """
                    INSERT INTO stock_movements (
                        movement_id, sku, type, quantity_delta, reference_id,
                        created_by, created_at
                    ) VALUES (?, ?, 'sale_edit', ?, ?, ?, ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        sku,
                        quantity_delta,
                        sale_id,
                        created_by,
                        edited_at,
                    ),
                )

            connection.execute("DELETE FROM sale_lines WHERE sale_id = ?", (sale_id,))
            connection.executemany(
                """
                INSERT INTO sale_lines (
                    sale_id, sku, item_name, quantity, unit_price_vnd,
                    unit_cost_snapshot_vnd, line_total_vnd
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        sale_id,
                        line.sku,
                        item_name,
                        line.quantity,
                        line.unit_price_vnd,
                        unit_cost,
                        line_total,
                    )
                    for line, item_name, unit_cost, line_total in prepared_lines
                ],
            )
            connection.execute(
                """
                UPDATE sales
                SET customer_id = ?, payment_method = ?, payment_status = ?,
                    subtotal_vnd = ?, total_vnd = ?, sold_at = ?
                WHERE sale_id = ?
                """,
                (
                    customer_id,
                    payment_method,
                    payment_status,
                    subtotal,
                    subtotal - discount,
                    sold_at,
                    sale_id,
                ),
            )
            connection.commit()
        finally:
            if connection.in_transaction:
                connection.rollback()
            connection.close()

    def mark_sale_paid(self, sale_id: str) -> None:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE sales
                SET payment_status = 'paid'
                WHERE sale_id = ? AND status = 'completed'
                """,
                (sale_id,),
            )
            if cursor.rowcount != 1:
                raise ValueError("Không tìm thấy đơn hàng đã hoàn tất.")

    def delete_sale(
        self,
        sale_id: str,
        created_by: str = "local-operator",
    ) -> None:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            sale = connection.execute(
                """
                SELECT sale_id
                FROM sales
                WHERE sale_id = ? AND status = 'completed'
                """,
                (sale_id,),
            ).fetchone()
            if sale is None:
                raise ValueError("Không tìm thấy đơn hàng đã hoàn tất để xóa.")

            lines = connection.execute(
                """
                SELECT sku, quantity
                FROM sale_lines
                WHERE sale_id = ?
                """,
                (sale_id,),
            ).fetchall()

            cancelled_at = self._now()
            for line in lines:
                sku = str(line["sku"])
                quantity = int(line["quantity"])
                cursor = connection.execute(
                    """
                    UPDATE inventory
                    SET quantity = quantity + ?, updated_at = ?
                    WHERE sku = ?
                    """,
                    (quantity, cancelled_at, sku),
                )
                if cursor.rowcount != 1:
                    raise ValueError(
                        f"Không tìm thấy mã hàng {sku} để hoàn lại tồn kho."
                    )
                connection.execute(
                    """
                    INSERT INTO stock_movements (
                        movement_id, sku, type, quantity_delta, reference_id,
                        created_by, created_at
                    ) VALUES (?, ?, 'return', ?, ?, ?, ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        sku,
                        quantity,
                        sale_id,
                        created_by,
                        cancelled_at,
                    ),
                )

            connection.execute(
                """
                UPDATE sales
                SET status = 'cancelled'
                WHERE sale_id = ? AND status = 'completed'
                """,
                (sale_id,),
            )
            connection.commit()
        finally:
            if connection.in_transaction:
                connection.rollback()
            connection.close()

    def monthly_totals(
        self,
        start: str,
        end: str,
        payment_method: str | None = None,
    ) -> tuple[int, int]:
        if payment_method not in {None, "", "all", "cash", "bank_transfer"}:
            raise ValueError("Hình thức thanh toán không hợp lệ.")
        payment_filter = "" if payment_method in {None, "", "all"} else " AND s.payment_method = ?"
        params = (start, end) if not payment_filter else (start, end, payment_method)
        with self._connect() as connection:
            revenue = connection.execute(
                f"""
                SELECT COALESCE(SUM(total_vnd), 0)
                FROM sales AS s
                WHERE s.status = 'completed' AND s.payment_status = 'paid'
                    AND s.sold_at >= ? AND s.sold_at < ?{payment_filter}
                """,
                params,
            ).fetchone()[0]
            profit = connection.execute(
                f"""
                SELECT COALESCE(
                    SUM(sl.line_total_vnd - sl.quantity * sl.unit_cost_snapshot_vnd), 0
                )
                FROM sale_lines AS sl
                JOIN sales AS s ON s.sale_id = sl.sale_id
                WHERE s.status = 'completed' AND s.payment_status = 'paid'
                    AND s.sold_at >= ? AND s.sold_at < ?{payment_filter}
                """,
                params,
            ).fetchone()[0]
        return int(revenue), int(profit)

    def daily_revenue(
        self,
        start: str,
        end: str,
        payment_method: str | None = None,
    ) -> dict[str, int]:
        if payment_method not in {None, "", "all", "cash", "bank_transfer"}:
            raise ValueError("Hình thức thanh toán không hợp lệ.")
        payment_filter = "" if payment_method in {None, "", "all"} else " AND payment_method = ?"
        params = (start, end) if not payment_filter else (start, end, payment_method)
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT sold_at, total_vnd
                FROM sales
                WHERE status = 'completed' AND payment_status = 'paid'
                    AND sold_at >= ? AND sold_at < ?{payment_filter}
                ORDER BY sold_at
                """,
                params,
            ).fetchall()
        revenue_by_day: dict[str, int] = {}
        for row in rows:
            sold_day = datetime.fromisoformat(row["sold_at"]).astimezone(_LOCAL_TIMEZONE).date()
            day_key = sold_day.isoformat()
            revenue_by_day[day_key] = revenue_by_day.get(day_key, 0) + int(row["total_vnd"])
        return revenue_by_day

    def list_sales(
        self,
        limit: int | None = 100,
        payment_method: str | None = None,
        payment_status: str | None = None,
        start: str | None = None,
        end: str | None = None,
    ) -> list[SaleRecord]:
        if limit is not None and limit <= 0:
            raise ValueError("Giới hạn lịch sử phải lớn hơn 0.")
        if payment_method not in {None, "", "all", "cash", "bank_transfer"}:
            raise ValueError("Hình thức thanh toán không hợp lệ.")
        if payment_status not in {None, "", "all", "paid", "unpaid"}:
            raise ValueError("Trạng thái thanh toán không hợp lệ.")
        if (start is None) != (end is None):
            raise ValueError("Cần cung cấp cả thời điểm bắt đầu và kết thúc.")
        payment_filter = (
            ""
            if payment_method in {None, "", "all"}
            else " AND s.payment_method = ?"
        )
        status_filter = (
            ""
            if payment_status in {None, "", "all"}
            else " AND s.payment_status = ?"
        )
        date_filter = (
            ""
            if start is None
            else " AND julianday(s.sold_at) >= julianday(?)"
            " AND julianday(s.sold_at) < julianday(?)"
        )
        where_filter = payment_filter + status_filter + date_filter
        params: list[object] = []
        if payment_filter and status_filter:
            params.extend((payment_method, payment_status))
        elif payment_filter:
            params.append(payment_method)
        elif status_filter:
            params.append(payment_status)
        if date_filter:
            params.extend((start, end))
        if limit is not None:
            params.append(limit)
        limit_clause = "" if limit is None else " LIMIT ?"
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT s.sale_id, s.customer_id,
                    COALESCE(c.name, 'Khách lẻ') AS customer_name,
                    s.payment_method,
                    s.payment_status,
                    s.sold_at, s.total_vnd, COUNT(sl.sku) AS line_count,
                    COALESCE(
                        SUM(sl.line_total_vnd - sl.quantity * sl.unit_cost_snapshot_vnd), 0
                    ) AS profit_vnd
                FROM sales AS s
                LEFT JOIN customers AS c ON c.customer_id = s.customer_id
                LEFT JOIN sale_lines AS sl ON sl.sale_id = s.sale_id
                WHERE s.status = 'completed'{where_filter}
                GROUP BY s.sale_id
                ORDER BY julianday(s.sold_at) DESC, s.sale_id DESC
                {limit_clause}
                """,
                tuple(params),
            ).fetchall()
        return [
            SaleRecord(
                sale_id=row["sale_id"],
                customer_name=row["customer_name"],
                payment_method=row["payment_method"] or "cash",
                payment_status=row["payment_status"] or "paid",
                sold_at=row["sold_at"] or "",
                total_vnd=int(row["total_vnd"]),
                profit_vnd=int(row["profit_vnd"]),
                line_count=int(row["line_count"]),
                customer_id=row["customer_id"],
            )
            for row in rows
        ]

    def sale_lines(self, sale_id: str) -> list[SaleLineRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT sl.sku,
                    COALESCE(NULLIF(TRIM(sl.item_name), ''), i.name, sl.sku) AS name,
                    sl.quantity,
                    sl.unit_price_vnd, sl.unit_cost_snapshot_vnd, sl.line_total_vnd
                FROM sale_lines AS sl
                LEFT JOIN inventory AS i ON i.sku = sl.sku
                WHERE sl.sale_id = ?
                ORDER BY sl.sku
                """,
                (sale_id,),
            ).fetchall()
        return [
            SaleLineRecord(
                sku=row["sku"],
                name=row["name"],
                quantity=int(row["quantity"]),
                unit_price_vnd=int(row["unit_price_vnd"]),
                unit_cost_snapshot_vnd=int(row["unit_cost_snapshot_vnd"]),
                line_total_vnd=int(row["line_total_vnd"]),
            )
            for row in rows
        ]
