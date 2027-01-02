import gc
import sqlite3
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from inventory import InventoryItem, SQLiteInventoryCache
from sales import SaleLineRequest, SQLiteSalesRepository


class SalesRepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temporary_directory.name) / "inventory.sqlite3"
        self.inventory = SQLiteInventoryCache(self.database_path)
        self.sales = SQLiteSalesRepository(self.database_path)
        self.inventory.replace_all(
            [
                InventoryItem(
                    sku="SKU-A",
                    name="Mặt hàng A",
                    quantity=5,
                    purchase_price=40,
                    sale_price=100,
                ),
                InventoryItem(
                    sku="SKU-B",
                    name="Mặt hàng B",
                    quantity=1,
                    purchase_price=25,
                    sale_price=60,
                ),
            ]
        )

    def tearDown(self) -> None:
        gc.collect()
        self.temporary_directory.cleanup()

    def test_completed_sale_deducts_stock_and_records_customer_revenue_and_profit(self) -> None:
        customer = self.sales.create_customer(
            "Khách thân thiết",
            phone="0900000000",
            loyalty_tier="VIP",
        )

        sale_id = self.sales.create_sale(
            [
                SaleLineRequest("SKU-A", quantity=2, unit_price_vnd=100),
                SaleLineRequest("SKU-B", quantity=1, unit_price_vnd=60),
            ],
            customer_id=customer.customer_id,
            idempotency_key="sale-request-1",
        )

        self.assertEqual(self.inventory.get("SKU-A").quantity, 3)
        self.assertEqual(self.inventory.get("SKU-B").quantity, 0)
        self.assertEqual(self.sales.list_customers()[0], customer)
        self.assertEqual(self.sales.monthly_totals(
            "2000-01-01T00:00:00+00:00", "2100-01-01T00:00:00+00:00"
        ), (260, 155))
        sale = self.sales.list_sales()[0]
        self.assertEqual(sale.sale_id, sale_id)
        self.assertEqual(sale.customer_name, "Khách thân thiết")
        self.assertEqual(sale.total_vnd, 260)
        self.assertEqual(sale.profit_vnd, 155)
        self.assertEqual(
            [(line.sku, line.profit_vnd) for line in self.sales.sale_lines(sale_id)],
            [("SKU-A", 120), ("SKU-B", 35)],
        )

        with sqlite3.connect(self.database_path) as connection:
            movements = connection.execute(
                "SELECT sku, quantity_delta, reference_id FROM stock_movements ORDER BY sku"
            ).fetchall()
        self.assertEqual(
            movements,
            [("SKU-A", -2, sale_id), ("SKU-B", -1, sale_id)],
        )

    def test_list_sales_orders_by_chronological_time_across_timezones(self) -> None:
        older_sale_id = self.sales.create_sale(
            [SaleLineRequest("SKU-A", quantity=1, unit_price_vnd=100)],
            customer_id=None,
            idempotency_key="sale-older",
        )
        newer_sale_id = self.sales.create_sale(
            [SaleLineRequest("SKU-A", quantity=1, unit_price_vnd=100)],
            customer_id=None,
            idempotency_key="sale-newer",
        )
        connection = sqlite3.connect(self.database_path)
        try:
            connection.executemany(
                "UPDATE sales SET sold_at = ? WHERE sale_id = ?",
                [
                    ("2024-01-01T00:00:00+05:00", older_sale_id),
                    ("2023-12-31T20:00:00+00:00", newer_sale_id),
                ],
            )
            connection.commit()
        finally:
            connection.close()

        self.assertEqual(
            [sale.sale_id for sale in self.sales.list_sales()],
            [newer_sale_id, older_sale_id],
        )

    def test_list_sales_can_filter_a_complete_date_range_without_a_limit(self) -> None:
        may_sale_id = self.sales.create_sale(
            [SaleLineRequest("SKU-A", quantity=1, unit_price_vnd=100)],
            customer_id=None,
            idempotency_key="sale-may-range",
        )
        self.sales.update_sale(
            may_sale_id,
            [SaleLineRequest("SKU-A", quantity=1, unit_price_vnd=100)],
            customer_id=None,
            payment_method="cash",
            sale_date=date(2024, 5, 15),
        )
        june_sale_id = self.sales.create_sale(
            [SaleLineRequest("SKU-A", quantity=1, unit_price_vnd=100)],
            customer_id=None,
            idempotency_key="sale-june-range",
        )
        self.sales.update_sale(
            june_sale_id,
            [SaleLineRequest("SKU-A", quantity=1, unit_price_vnd=100)],
            customer_id=None,
            payment_method="cash",
            sale_date=date(2024, 6, 1),
        )

        records = self.sales.list_sales(
            limit=None,
            start="2024-05-01T00:00:00+07:00",
            end="2024-06-01T00:00:00+07:00",
        )

        self.assertEqual([sale.sale_id for sale in records], [may_sale_id])

    def test_insufficient_stock_rolls_back_order_and_all_stock_changes(self) -> None:
        with self.assertRaisesRegex(ValueError, "chỉ còn 1"):
            self.sales.create_sale(
                [
                    SaleLineRequest("SKU-A", quantity=2, unit_price_vnd=100),
                    SaleLineRequest("SKU-B", quantity=2, unit_price_vnd=60),
                ],
                customer_id=None,
                idempotency_key="sale-request-insufficient",
            )

        self.assertEqual(self.inventory.get("SKU-A").quantity, 5)
        self.assertEqual(self.inventory.get("SKU-B").quantity, 1)
        self.assertEqual(self.sales.list_sales(), [])
        with sqlite3.connect(self.database_path) as connection:
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM stock_movements").fetchone()[0],
                0,
            )

    def test_edit_sale_updates_lines_payment_customer_and_stock(self) -> None:
        customer = self.sales.create_customer("Khách chỉnh sửa")
        sale_id = self.sales.create_sale(
            [
                SaleLineRequest("SKU-A", quantity=2, unit_price_vnd=100),
                SaleLineRequest("SKU-B", quantity=1, unit_price_vnd=60),
            ],
            customer_id=None,
            idempotency_key="sale-edit",
        )
        original_sale = self.sales.list_sales()[0]
        self.inventory.create(
            InventoryItem(
                sku="SKU-C",
                name="Mặt hàng C",
                quantity=2,
                purchase_price=30,
            )
        )

        self.sales.update_sale(
            sale_id,
            [
                SaleLineRequest("SKU-A", quantity=1, unit_price_vnd=110),
                SaleLineRequest("SKU-C", quantity=2, unit_price_vnd=90),
            ],
            customer_id=customer.customer_id,
            payment_method="bank_transfer",
            sale_date=date(2020, 1, 2),
        )

        sale = next(
            record for record in self.sales.list_sales() if record.sale_id == sale_id
        )
        original_local_sold_at = datetime.fromisoformat(
            original_sale.sold_at
        ).astimezone(ZoneInfo("Asia/Ho_Chi_Minh"))
        updated_local_sold_at = datetime.fromisoformat(sale.sold_at).astimezone(
            ZoneInfo("Asia/Ho_Chi_Minh")
        )
        self.assertEqual(self.inventory.get("SKU-A").quantity, 4)
        self.assertEqual(self.inventory.get("SKU-B").quantity, 1)
        self.assertEqual(self.inventory.get("SKU-C").quantity, 0)
        self.assertEqual(sale.customer_name, "Khách chỉnh sửa")
        self.assertEqual(sale.customer_id, customer.customer_id)
        self.assertEqual(sale.payment_method, "bank_transfer")
        self.assertEqual(sale.total_vnd, 290)
        self.assertEqual(updated_local_sold_at.date(), date(2020, 1, 2))
        self.assertEqual(updated_local_sold_at.time(), original_local_sold_at.time())
        self.assertEqual(
            [
                (line.sku, line.quantity, line.unit_cost_snapshot_vnd)
                for line in self.sales.sale_lines(sale_id)
            ],
            [("SKU-A", 1, 40), ("SKU-C", 2, 30)],
        )
        self.assertEqual(
            self.sales.monthly_totals(
                "2000-01-01T00:00:00+00:00",
                "2100-01-01T00:00:00+00:00",
            ),
            (290, 190),
        )
        with sqlite3.connect(self.database_path) as connection:
            movements = connection.execute(
                """
                SELECT sku, quantity_delta, type FROM stock_movements
                WHERE type = 'sale_edit' ORDER BY sku
                """
            ).fetchall()
        self.assertEqual(
            movements,
                [
                    ("SKU-A", 1, "sale_edit"),
                    ("SKU-B", 1, "sale_edit"),
                    ("SKU-C", -2, "sale_edit"),
                ],
        )

    def test_sale_edit_insufficient_stock_rolls_back_everything(self) -> None:
        sale_id = self.sales.create_sale(
            [SaleLineRequest("SKU-A", quantity=2, unit_price_vnd=100)],
            customer_id=None,
            idempotency_key="sale-edit-insufficient",
        )
        original_sale = self.sales.list_sales()[0]
        original_lines = self.sales.sale_lines(sale_id)

        with self.assertRaisesRegex(ValueError, "chỉ còn 5"):
            self.sales.update_sale(
                sale_id,
                [SaleLineRequest("SKU-A", quantity=6, unit_price_vnd=120)],
                customer_id=None,
                payment_method="cash",
            )

        self.assertEqual(self.inventory.get("SKU-A").quantity, 3)
        self.assertEqual(self.sales.sale_lines(sale_id), original_lines)
        updated_sale = self.sales.list_sales()[0]
        self.assertEqual(updated_sale, original_sale)
        with sqlite3.connect(self.database_path) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM stock_movements WHERE type = 'sale_edit'"
                ).fetchone()[0],
                0,
            )

    def test_new_customer_name_is_saved_with_sale_atomically(self) -> None:
        sale_id = self.sales.create_sale(
            [SaleLineRequest("SKU-A", quantity=1, unit_price_vnd=100)],
            customer_id=None,
            idempotency_key="sale-new-customer",
            customer_name="  Khách mới  ",
        )

        self.assertEqual(self.sales.list_sales()[0].customer_name, "Khách mới")
        self.assertEqual(
            [customer.name for customer in self.sales.list_customers()],
            ["Khách mới"],
        )
        self.assertEqual(self.inventory.get("SKU-A").quantity, 4)
        self.assertTrue(sale_id)

    def test_new_customer_is_not_saved_when_sale_fails(self) -> None:
        with self.assertRaisesRegex(ValueError, "chỉ còn 1"):
            self.sales.create_sale(
                [SaleLineRequest("SKU-B", quantity=2, unit_price_vnd=60)],
                customer_id=None,
                idempotency_key="sale-failed-new-customer",
                customer_name="Khách chưa mua",
            )

        self.assertEqual(self.sales.list_customers(), [])
        self.assertEqual(self.sales.list_sales(), [])
        self.assertEqual(self.inventory.get("SKU-B").quantity, 1)

    def test_sale_rejects_fractional_quantity_and_price(self) -> None:
        invalid_lines = [
            SaleLineRequest("SKU-A", quantity=1.5, unit_price_vnd=100),
            SaleLineRequest("SKU-A", quantity=1, unit_price_vnd=100.5),
        ]

        for index, line in enumerate(invalid_lines):
            with self.subTest(line=line), self.assertRaises(ValueError):
                self.sales.create_sale(
                    [line],
                    customer_id=None,
                    idempotency_key=f"sale-invalid-{index}",
                )

        self.assertEqual(self.inventory.get("SKU-A").quantity, 5)
        self.assertEqual(self.sales.list_sales(), [])

    def test_idempotency_key_does_not_deduct_stock_twice(self) -> None:
        lines = [SaleLineRequest("SKU-A", quantity=1, unit_price_vnd=100)]
        first_id = self.sales.create_sale(lines, None, "sale-request-retry")
        retry_id = self.sales.create_sale(lines, None, "sale-request-retry")

        self.assertEqual(retry_id, first_id)
        self.assertEqual(self.inventory.get("SKU-A").quantity, 4)
        self.assertEqual(len(self.sales.list_sales()), 1)

    def test_daily_revenue_uses_vietnam_local_date(self) -> None:
        self.sales.create_sale(
            [SaleLineRequest("SKU-A", quantity=1, unit_price_vnd=100)],
            customer_id=None,
            idempotency_key="sale-local-day",
        )
        local_now = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh"))
        start = datetime(local_now.year, local_now.month, 1, tzinfo=local_now.tzinfo)
        next_month = (
            datetime(local_now.year + 1, 1, 1, tzinfo=local_now.tzinfo)
            if local_now.month == 12
            else datetime(local_now.year, local_now.month + 1, 1, tzinfo=local_now.tzinfo)
        )
        revenue_by_day = self.sales.daily_revenue(
            start.astimezone(timezone.utc).isoformat(timespec="seconds"),
            next_month.astimezone(timezone.utc).isoformat(timespec="seconds"),
        )

        self.assertEqual(revenue_by_day[local_now.date().isoformat()], 100)

    def test_payment_methods_are_saved_and_reported_separately(self) -> None:
        self.sales.create_sale(
            [SaleLineRequest("SKU-A", quantity=1, unit_price_vnd=100)],
            customer_id=None,
            idempotency_key="sale-cash",
            payment_method="cash",
        )
        self.sales.create_sale(
            [SaleLineRequest("SKU-B", quantity=1, unit_price_vnd=60)],
            customer_id=None,
            idempotency_key="sale-transfer",
            payment_method="bank_transfer",
        )

        records = self.sales.list_sales()
        methods = {record.sale_id: record.payment_method for record in records}
        self.assertEqual(set(methods.values()), {"cash", "bank_transfer"})
        self.assertEqual(
            len(self.sales.list_sales(payment_method="cash")),
            1,
        )
        self.assertEqual(
            len(self.sales.list_sales(payment_method="bank_transfer")),
            1,
        )
        self.assertEqual(
            self.sales.monthly_totals(
                "2000-01-01T00:00:00+00:00",
                "2100-01-01T00:00:00+00:00",
                "cash",
            ),
            (100, 60),
        )
        self.assertEqual(
            self.sales.monthly_totals(
                "2000-01-01T00:00:00+00:00",
                "2100-01-01T00:00:00+00:00",
                "bank_transfer",
            ),
            (60, 35),
        )

    def test_unpaid_sales_are_filtered_and_marked_paid(self) -> None:
        unpaid_id = self.sales.create_sale(
            [SaleLineRequest("SKU-A", quantity=1, unit_price_vnd=100)],
            customer_id=None,
            idempotency_key="sale-unpaid",
            payment_status="unpaid",
        )
        paid_id = self.sales.create_sale(
            [SaleLineRequest("SKU-B", quantity=1, unit_price_vnd=60)],
            customer_id=None,
            idempotency_key="sale-paid",
            payment_status="paid",
        )

        unpaid = next(
            sale for sale in self.sales.list_sales(payment_status="unpaid")
        )
        self.assertEqual(unpaid.sale_id, unpaid_id)
        self.assertEqual(unpaid.payment_status, "unpaid")
        self.assertEqual(
            [sale.sale_id for sale in self.sales.list_sales(payment_status="paid")],
            [paid_id],
        )
        self.assertEqual(
            self.sales.monthly_totals(
                "2000-01-01T00:00:00+00:00",
                "2100-01-01T00:00:00+00:00",
            ),
            (60, 35),
        )

        self.sales.mark_sale_paid(unpaid_id)
        paid_records = self.sales.list_sales(payment_status="paid")
        self.assertEqual(
            {sale.sale_id for sale in paid_records},
            {paid_id, unpaid_id},
        )

    def test_custom_sale_line_name_is_per_order_and_preserved_on_update(self) -> None:
        custom_sale_id = self.sales.create_sale(
            [
                SaleLineRequest(
                    "SKU-A",
                    quantity=1,
                    unit_price_vnd=120,
                    item_name="  Mặt hàng A (bản riêng)  ",
                )
            ],
            customer_id=None,
            idempotency_key="sale-custom-name",
        )
        default_sale_id = self.sales.create_sale(
            [SaleLineRequest("SKU-A", quantity=1, unit_price_vnd=100)],
            customer_id=None,
            idempotency_key="sale-default-name",
        )

        self.assertEqual(self.inventory.get("SKU-A").name, "Mặt hàng A")
        self.assertEqual(
            self.sales.sale_lines(custom_sale_id)[0].name,
            "Mặt hàng A (bản riêng)",
        )
        self.assertEqual(
            self.sales.sale_lines(default_sale_id)[0].name,
            "Mặt hàng A",
        )

        # Updating quantity/payment without specifying item_name preserves custom name.
        self.sales.update_sale(
            custom_sale_id,
            [SaleLineRequest("SKU-A", quantity=2, unit_price_vnd=125)],
            customer_id=None,
            payment_method="bank_transfer",
        )
        self.assertEqual(
            self.sales.sale_lines(custom_sale_id)[0].name,
            "Mặt hàng A (bản riêng)",
        )
        self.assertEqual(self.inventory.get("SKU-A").name, "Mặt hàng A")

    def test_legacy_sale_lines_table_migrates_item_name_column(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            legacy_db = Path(directory) / "legacy.sqlite3"
            SQLiteInventoryCache(legacy_db).create(
                InventoryItem(sku="SKU-LEG", name="Tên trong kho", quantity=3, purchase_price=10)
            )
            connection = sqlite3.connect(legacy_db)
            try:
                connection.execute(
                    """
                    CREATE TABLE customers (
                        customer_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        phone TEXT,
                        notes TEXT NOT NULL DEFAULT '',
                        loyalty_tier TEXT,
                        active INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE sales (
                        sale_id TEXT PRIMARY KEY,
                        customer_id TEXT,
                        status TEXT NOT NULL,
                        subtotal_vnd INTEGER NOT NULL,
                        discount_vnd INTEGER NOT NULL DEFAULT 0,
                        total_vnd INTEGER NOT NULL,
                        created_by TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        sold_at TEXT,
                        idempotency_key TEXT NOT NULL UNIQUE
                    )
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE sale_lines (
                        sale_id TEXT NOT NULL,
                        sku TEXT NOT NULL,
                        quantity INTEGER NOT NULL,
                        unit_price_vnd INTEGER NOT NULL,
                        unit_cost_snapshot_vnd INTEGER NOT NULL,
                        line_total_vnd INTEGER NOT NULL,
                        PRIMARY KEY (sale_id, sku)
                    )
                    """
                )
                connection.execute(
                    "INSERT INTO sales VALUES ('S1', NULL, 'completed', 50, 0, 50, 'op', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00', 'k1')"
                )
                connection.execute(
                    "INSERT INTO sale_lines VALUES ('S1', 'SKU-LEG', 1, 50, 10, 50)"
                )
                connection.commit()
            finally:
                connection.close()

            migrated = SQLiteSalesRepository(legacy_db)
            lines = migrated.sale_lines("S1")
            self.assertEqual(len(lines), 1)
            self.assertEqual(lines[0].name, "Tên trong kho")
            gc.collect()

    def test_delete_sale_restores_stock_records_return_movement_and_hides_order(self) -> None:
        sale_id = self.sales.create_sale(
            [
                SaleLineRequest("SKU-A", quantity=2, unit_price_vnd=100),
                SaleLineRequest("SKU-B", quantity=1, unit_price_vnd=60),
            ],
            customer_id=None,
            idempotency_key="sale-to-delete",
        )
        self.assertEqual(self.inventory.get("SKU-A").quantity, 3)
        self.assertEqual(self.inventory.get("SKU-B").quantity, 0)

        self.sales.delete_sale(sale_id)

        self.assertEqual(self.inventory.get("SKU-A").quantity, 5)
        self.assertEqual(self.inventory.get("SKU-B").quantity, 1)
        self.assertEqual(self.sales.list_sales(), [])
        self.assertEqual(
            self.sales.monthly_totals(
                "2000-01-01T00:00:00+00:00",
                "2100-01-01T00:00:00+00:00",
            ),
            (0, 0),
        )
        with sqlite3.connect(self.database_path) as connection:
            status = connection.execute(
                "SELECT status FROM sales WHERE sale_id = ?",
                (sale_id,),
            ).fetchone()[0]
            returns = connection.execute(
                """
                SELECT sku, quantity_delta, type, reference_id
                FROM stock_movements
                WHERE type = 'return'
                ORDER BY sku
                """
            ).fetchall()
        self.assertEqual(status, "cancelled")
        self.assertEqual(
            returns,
            [
                ("SKU-A", 2, "return", sale_id),
                ("SKU-B", 1, "return", sale_id),
            ],
        )
        with self.assertRaisesRegex(ValueError, "Không tìm thấy đơn hàng"):
            self.sales.delete_sale(sale_id)


if __name__ == "__main__":
    unittest.main()
