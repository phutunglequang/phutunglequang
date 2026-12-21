import os
import tempfile
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

from inventory import InventoryItem, SQLiteInventoryCache
from sales import SQLiteSalesRepository


class SearchUITests(unittest.TestCase):
    def test_provisional_invoice_can_save_and_restore_drafts(self) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            SQLiteInventoryCache(database_path).create(
                InventoryItem(
                    sku="SKU-DRAFT",
                    name="Mặt hàng tạm lưu",
                    quantity=5,
                    sale_price=12_000,
                )
            )
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                next(
                    element
                    for element in app.text_input
                    if element.label == "Tìm mặt hàng"
                ).set_value("SKU-DRAFT")
                app.run()
                next(
                    element
                    for element in app.button
                    if element.key == "add_search_result_SKU-DRAFT"
                ).click()
                app.run()
                next(
                    element
                    for element in app.button
                    if element.key == "save_provisional_sale_draft"
                ).click()
                app.run()

                drafts = app.session_state["sale_saved_drafts"]
                self.assertEqual(len(drafts), 1)
                draft_id = next(iter(drafts))
                self.assertEqual(app.session_state["sale_cart_skus"], [])

                next(
                    element
                    for element in app.button
                    if element.key == f"continue_sale_draft_{draft_id}"
                ).click()
                app.run()
                self.assertEqual(app.session_state["sale_cart_skus"], ["SKU-DRAFT"])
                self.assertEqual(app.session_state["sale_quantity_SKU-DRAFT"], 1)
                self.assertFalse(app.exception)
            finally:
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path

    def test_search_result_editor_allows_sku_change(self) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            SQLiteInventoryCache(database_path).create(
                InventoryItem(sku="SKU-OLD", name="Phụ tùng đổi mã")
            )
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                next(
                    element
                    for element in app.text_input
                    if element.label == "Tìm mặt hàng"
                ).set_value("SKU-OLD")
                app.run()
                next(
                    element
                    for element in app.button
                    if element.label == "Chỉnh sửa"
                ).click()
                app.run()

                sku_input = next(
                    element
                    for element in app.text_input
                    if element.label == "Mã hàng (SKU) *"
                )
                self.assertFalse(sku_input.disabled)
                sku_input.set_value("SKU-NEW")
                app.run()
                self.assertFalse(app.exception)
            finally:
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path

    def test_search_page_selector_is_available_at_top_and_bottom(self) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            SQLiteInventoryCache(database_path).replace_all(
                [
                    InventoryItem(
                        sku=f"PAGINATION-{index:03}",
                        name=f"Phụ tùng thử {index}",
                    )
                    for index in range(276)
                ]
            )
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                next(
                    element
                    for element in app.text_input
                    if element.label == "Tìm mặt hàng"
                ).set_value("PAGINATION")
                app.run()

                page_selectors = [
                    element
                    for element in app.number_input
                    if element.key in {"results_page", "results_page_bottom"}
                ]
                self.assertEqual(len(page_selectors), 2)
                self.assertEqual(
                    {element.label for element in page_selectors},
                    {"Trang kết quả (1/12)"},
                )

                next(
                    element
                    for element in page_selectors
                    if element.key == "results_page_bottom"
                ).set_value(2)
                app.run()
                self.assertEqual(app.session_state["results_page"], 2)
                self.assertEqual(app.session_state["results_page_bottom"], 2)
                self.assertEqual(
                    {
                        element.label
                        for element in app.number_input
                        if element.key in {"results_page", "results_page_bottom"}
                    },
                    {"Trang kết quả (2/12)"},
                )

                next(
                    element
                    for element in app.number_input
                    if element.key == "results_page"
                ).set_value(1)
                app.run()
                self.assertEqual(app.session_state["results_page"], 1)
                self.assertEqual(app.session_state["results_page_bottom"], 1)
                self.assertEqual(
                    {
                        element.label
                        for element in app.number_input
                        if element.key in {"results_page", "results_page_bottom"}
                    },
                    {"Trang kết quả (1/12)"},
                )
                self.assertFalse(app.exception)
            finally:
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path

    def test_result_editor_close_button_shares_row_with_save_button(self) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            SQLiteInventoryCache(database_path).create(
                InventoryItem(sku="SKU-EDIT", name="Phụ tùng thử")
            )
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                self.assertEqual(app.session_state["main_tabs"], "Tìm hàng")
                self.assertIn("**Tìm mặt hàng**", [element.value for element in app.markdown])
                self.assertNotIn(
                    "HÓA ĐƠN TẠM TÍNH",
                    [element.value for element in app.subheader],
                )
                next(
                    element
                    for element in app.text_input
                    if element.label == "Tìm mặt hàng"
                ).set_value("SKU-EDIT")
                app.run()
                next(
                    element
                    for element in app.button
                    if element.label == "Chỉnh sửa"
                ).click()
                app.run()

                button_labels = [element.label for element in app.button]
                self.assertIn("Lưu thay đổi", button_labels)
                self.assertIn("Đóng biểu mẫu", button_labels)

                next(
                    element
                    for element in app.button
                    if element.label == "Đóng biểu mẫu"
                ).click()
                app.run()

                self.assertFalse(app.exception)
                self.assertNotIn("active_result_panel", app.session_state)
                self.assertEqual(
                    SQLiteInventoryCache(database_path).get("SKU-EDIT").name,
                    "Phụ tùng thử",
                )

                next(
                    element
                    for element in app.button
                    if element.label == "Xem chi tiết"
                ).click()
                app.run()
                self.assertFalse(app.exception)
                self.assertIn(
                    "Chi tiết: Phụ tùng thử · SKU-EDIT",
                    [element.value for element in app.subheader],
                )
            finally:
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path

    def test_search_result_adds_items_to_sale_order_and_repeated_add_increments_quantity(
        self,
    ) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            SQLiteInventoryCache(database_path).replace_all(
                [
                    InventoryItem(
                        sku="SKU-A",
                        name="Mặt hàng A",
                        quantity=4,
                        sale_price=12_000,
                    ),
                    InventoryItem(
                        sku="SKU-B",
                        name="Mặt hàng B",
                        quantity=2,
                        sale_price=25_000,
                    ),
                ]
            )
            selected_customer = SQLiteSalesRepository(database_path).create_customer(
                "Khách hàng có sẵn"
            )
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                next(
                    element
                    for element in app.text_input
                    if element.label == "Tìm mặt hàng"
                ).set_value("SKU-A")
                app.run()
                next(
                    element
                    for element in app.button
                    if element.key == "add_search_result_SKU-A"
                ).click()
                app.run()
                next(
                    element
                    for element in app.button
                    if element.key == "add_search_result_SKU-A"
                ).click()
                app.run()

                next(
                    element
                    for element in app.text_input
                    if element.label == "Tìm mặt hàng"
                ).set_value("SKU-B")
                app.run()
                next(
                    element
                    for element in app.button
                    if element.key == "add_search_result_SKU-B"
                ).click()
                app.run()

                self.assertFalse(app.exception)
                self.assertEqual(app.session_state["sale_cart_skus"], ["SKU-A", "SKU-B"])
                self.assertEqual(app.session_state["sale_quantity_SKU-A"], 2)
                self.assertEqual(app.session_state["sale_quantity_SKU-B"], 1)
                self.assertIn(
                    "HÓA ĐƠN TẠM TÍNH",
                    [element.value for element in app.subheader],
                )
                visible_captions = [element.value for element in app.caption]
                visible_markdown = [element.value for element in app.markdown]
                for label in ("**Tên hàng**", "**SL**", "**Thành tiền**"):
                    self.assertIn(label, visible_markdown)
                for label in ("SKU-A", "SKU-B"):
                    self.assertIn(label, visible_captions)
                self.assertNotIn("Mã: SKU-A", visible_captions)
                self.assertNotIn("Mã: SKU-B", visible_captions)

                app.session_state[
                    "sale_customer_selection"
                ] = selected_customer.customer_id
                app.run()
                app.session_state["main_tabs"] = "Bán hàng"
                app.run()
                self.assertFalse(app.exception)
                next(
                    element
                    for element in app.button
                    if element.label == "Tạo đơn và trừ kho"
                ).click()
                app.run()
                self.assertFalse(app.exception)
                inventory = SQLiteInventoryCache(database_path)
                self.assertEqual(inventory.get("SKU-A").quantity, 2)
                self.assertEqual(inventory.get("SKU-B").quantity, 1)
                sales = SQLiteSalesRepository(database_path)
                self.assertEqual(
                    sales.list_sales()[0].customer_name,
                    "Khách hàng có sẵn",
                )
                self.assertEqual(
                    [customer.name for customer in sales.list_customers()],
                    ["Khách hàng có sẵn"],
                )
            finally:
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path

    def test_provisional_invoice_submit_button_completes_sale_and_hides_invoice(
        self,
    ) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            SQLiteInventoryCache(database_path).replace_all(
                [
                    InventoryItem(
                        sku="SKU-C",
                        name="Mặt hàng C",
                        quantity=5,
                        purchase_price=10_000,
                        sale_price=15_000,
                    ),
                ]
            )
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                next(
                    element
                    for element in app.text_input
                    if element.label == "Tìm mặt hàng"
                ).set_value("SKU-C")
                app.run()
                next(
                    element
                    for element in app.button
                    if element.key == "add_search_result_SKU-C"
                ).click()
                app.run()

                self.assertIn(
                    "HÓA ĐƠN TẠM TÍNH",
                    [element.value for element in app.subheader],
                )
                next(
                    element
                    for element in app.text_input
                    if element.label == "Giá bán"
                ).set_value("20 000")
                app.run()
                next(
                    element
                    for element in app.button
                    if element.label == "Chốt Đơn và Trừ Kho"
                ).click()
                app.run()

                self.assertFalse(app.exception)
                self.assertEqual(app.session_state["sale_cart_skus"], [])
                self.assertNotIn(
                    "HÓA ĐƠN TẠM TÍNH",
                    [element.value for element in app.subheader],
                )
                self.assertTrue(
                    any("Đã chốt đơn" in element.value for element in app.success)
                )
                self.assertEqual(
                    SQLiteInventoryCache(database_path).get("SKU-C").quantity,
                    4,
                )
                sales = SQLiteSalesRepository(database_path)
                records = sales.list_sales()
                self.assertEqual(len(records), 1)
                self.assertEqual(records[0].total_vnd, 20_000)
                self.assertEqual(records[0].profit_vnd, 10_000)
                self.assertEqual(
                    SQLiteInventoryCache(database_path).get("SKU-C").sale_price,
                    15_000,
                )
            finally:
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path


if __name__ == "__main__":
    unittest.main()
