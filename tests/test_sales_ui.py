import os
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from streamlit.testing.v1 import AppTest

from inventory import InventoryItem, SQLiteInventoryCache
from sales import SaleLineRequest, SQLiteSalesRepository


class SalesUITests(unittest.TestCase):
    def test_history_can_filter_unpaid_and_mark_paid(self) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            inventory = SQLiteInventoryCache(database_path)
            inventory.create(
                InventoryItem(
                    sku="SKU-DEBT",
                    name="Hàng giao chưa trả",
                    quantity=5,
                    purchase_price=10_000,
                    sale_price=12_000,
                )
            )
            sales = SQLiteSalesRepository(database_path)
            sale_id = sales.create_sale(
                [SaleLineRequest("SKU-DEBT", quantity=1, unit_price_vnd=12_000)],
                customer_id=None,
                idempotency_key="sale-ui-unpaid",
                payment_status="unpaid",
            )
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                app.session_state["main_tabs"] = "Lịch sử bán"
                app.run()
                next(
                    element
                    for element in app.selectbox
                    if element.label == "Lọc trạng thái thanh toán"
                ).set_value("unpaid")
                app.run()

                next(
                    element
                    for element in app.button
                    if element.key == f"mark_sale_paid_{sale_id}"
                ).click()
                app.run()

                record = sales.list_sales()[0]
                self.assertEqual(record.payment_status, "paid")
                self.assertFalse(app.exception)
            finally:
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path

    def test_history_can_edit_sale_and_adjust_inventory(self) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            inventory = SQLiteInventoryCache(database_path)
            inventory.create(
                InventoryItem(
                    sku="SKU-EDIT",
                    name="Mặt hàng chỉnh sửa",
                    quantity=5,
                    purchase_price=10_000,
                    sale_price=12_000,
                )
            )
            sales = SQLiteSalesRepository(database_path)
            sale_id = sales.create_sale(
                [SaleLineRequest("SKU-EDIT", quantity=1, unit_price_vnd=12_000)],
                customer_id=None,
                idempotency_key="sale-ui-edit",
            )
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                app.session_state["main_tabs"] = "Lịch sử bán"
                app.run()

                next(
                    element
                    for element in app.button
                    if element.key == f"edit_sale_{sale_id}"
                ).click()
                app.run()
                self.assertFalse(app.exception)

                next(
                    element
                    for element in app.number_input
                    if element.key == f"sale_edit_quantity_{sale_id}_SKU-EDIT"
                ).set_value(2)
                next(
                    element
                    for element in app.text_input
                    if element.key == f"sale_edit_price_{sale_id}_SKU-EDIT"
                ).set_value("15 000")
                next(
                    element
                    for element in app.date_input
                    if element.label == "Ngày đơn hàng"
                ).set_value(date(2024, 5, 6))
                app.run()
                next(
                    element
                    for element in app.button
                    if element.key == f"save_sale_edit_{sale_id}"
                ).click()
                app.run()

                self.assertFalse(app.exception)
                updated_sale = sales.list_sales()[0]
                self.assertEqual(updated_sale.total_vnd, 30_000)
                self.assertEqual(
                    datetime.fromisoformat(updated_sale.sold_at)
                    .astimezone(ZoneInfo("Asia/Ho_Chi_Minh"))
                    .date(),
                    date(2024, 5, 6),
                )
                self.assertEqual(inventory.get("SKU-EDIT").quantity, 3)
                self.assertEqual(sales.sale_lines(sale_id)[0].quantity, 2)
            finally:
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path


if __name__ == "__main__":
    unittest.main()
