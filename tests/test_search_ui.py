import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from streamlit.testing.v1 import AppTest

from inventory import InventoryItem, SQLiteInventoryCache
from sales import SQLiteSalesRepository
from ui.constants import TIMEZONE_NAME
from ui.inventory_tab import _category_filter_options, _filter_inventory_matches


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
                self.assertIn("Tìm hàng", [element.value for element in app.subheader])
                self.assertIn("Hàng hóa", [element.label for element in app.text_input])
                self.assertIn("Danh mục", [element.label for element in app.multiselect])
                self.assertIn(
                    "Số dòng / trang",
                    [element.label for element in app.selectbox],
                )
                next(
                    element
                    for element in app.text_input
                    if element.label == "Hàng hóa"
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
                    if element.label == "Hàng hóa"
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
                    if element.label == "Hàng hóa"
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
                page_size_selector = next(
                    element
                    for element in app.selectbox
                    if element.key == "results_page_size"
                )
                self.assertEqual(page_size_selector.value, "25")
                self.assertEqual(
                    page_size_selector.options,
                    ["25", "50", "100", "200", "Tất cả"],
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
                    for element in app.selectbox
                    if element.key == "results_page_size"
                ).set_value("50")
                app.run()
                self.assertEqual(app.session_state["results_page"], 1)
                self.assertEqual(app.session_state["results_page_bottom"], 1)
                self.assertEqual(
                    {
                        element.label
                        for element in app.number_input
                        if element.key in {"results_page", "results_page_bottom"}
                    },
                    {"Trang kết quả (1/6)"},
                )

                next(
                    element
                    for element in app.number_input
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
                    {"Trang kết quả (2/6)"},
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
                    {"Trang kết quả (1/6)"},
                )
                next(
                    element
                    for element in app.selectbox
                    if element.key == "results_page_size"
                ).set_value("Tất cả")
                app.run()
                self.assertEqual(app.session_state["results_page"], 1)
                self.assertFalse(
                    any(
                        element.key in {"results_page", "results_page_bottom"}
                        for element in app.number_input
                    )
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
                self.assertIn("Tìm hàng", [element.value for element in app.subheader])
                self.assertNotIn(
                    "HÓA ĐƠN TẠM TÍNH",
                    [element.value for element in app.subheader],
                )
                next(
                    element
                    for element in app.text_input
                    if element.label == "Hàng hóa"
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
                    if element.label == "Hàng hóa"
                ).set_value("SKU-A")
                app.run()
                next(
                    element
                    for element in app.button
                    if element.key == "add_search_result_SKU-A"
                ).click()
                app.run()
                self.assertNotIn("sale_cart_notice", app.session_state)
                next(
                    element
                    for element in app.button
                    if element.key == "add_search_result_SKU-A"
                ).click()
                app.run()

                next(
                    element
                    for element in app.text_input
                    if element.label == "Hàng hóa"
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
                expected_date = datetime.now(ZoneInfo(TIMEZONE_NAME)).strftime("%d/%m/%Y")
                self.assertIn(
                    f"Ngày: {expected_date}",
                    [element.value for element in app.caption],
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
                    if element.label == "Hàng hóa"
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
                expected_date = datetime.now(ZoneInfo(TIMEZONE_NAME)).strftime("%d/%m/%Y")
                self.assertIn(
                    f"Ngày: {expected_date}",
                    [element.value for element in app.caption],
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

    def test_category_filter_helpers_sort_and_handle_uncategorized(self) -> None:
        matches = [
            (InventoryItem(sku="SKU-1", name="Lọc gió", category="Lọc"), 100.0),
            (InventoryItem(sku="SKU-2", name="Phụ tùng lẻ", category="  "), 90.0),
            (InventoryItem(sku="SKU-3", name="Má phanh", category="đèn"), 80.0),
            (InventoryItem(sku="SKU-4", name="Bóng đèn", category="Đèn"), 70.0),
        ]

        options = _category_filter_options(matches)
        self.assertEqual(options, ["Lọc", "Đèn", "đèn", "Chưa phân loại"])
        self.assertEqual(
            [item.sku for item, _ in _filter_inventory_matches(matches, [])],
            ["SKU-1", "SKU-2", "SKU-3", "SKU-4"],
        )
        self.assertEqual(
            [item.sku for item, _ in _filter_inventory_matches(matches, ["Lọc", "Chưa phân loại"])],
            ["SKU-1", "SKU-2"],
        )

    def test_search_results_can_be_filtered_by_category_and_resets_on_new_query(
        self,
    ) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            items = [
                InventoryItem(
                    sku=f"FLT-BRK-{index:02}",
                    name=f"Phụ tùng phanh {index}",
                    category="Phanh",
                )
                for index in range(26)
            ] + [
                InventoryItem(
                    sku="FLT-OIL-01",
                    name="Phụ tùng lọc dầu",
                    category="Lọc",
                ),
                InventoryItem(
                    sku="FLT-NONE-01",
                    name="Phụ tùng chưa phân loại",
                    category="",
                ),
                InventoryItem(
                    sku="OTHER-LIGHT-01",
                    name="Bóng đèn pha",
                    category="Đèn",
                ),
            ]
            SQLiteInventoryCache(database_path).replace_all(items)
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                category_filter = next(
                    element
                    for element in app.multiselect
                    if element.key == "results_category_filter"
                )
                self.assertEqual(
                    category_filter.options,
                    ["Lọc", "Phanh", "Đèn", "Chưa phân loại"],
                )
                self.assertFalse(category_filter.disabled)
                category_filter.set_value(["Đèn"])
                app.run()
                self.assertIn(
                    "add_search_result_OTHER-LIGHT-01",
                    [element.key for element in app.button],
                )
                next(
                    element
                    for element in app.multiselect
                    if element.key == "results_category_filter"
                ).set_value([])
                app.run()

                next(
                    element
                    for element in app.text_input
                    if element.label == "Hàng hóa"
                ).set_value("Phụ tùng")
                app.run()

                category_filter = next(
                    element
                    for element in app.multiselect
                    if element.key == "results_category_filter"
                )
                self.assertEqual(
                    category_filter.options,
                    ["Lọc", "Phanh", "Đèn", "Chưa phân loại"],
                )

                # Move to page 2, then filter to a single category to ensure page resets to 1.
                next(
                    element
                    for element in app.number_input
                    if element.key == "results_page"
                ).set_value(2)
                app.run()
                self.assertEqual(app.session_state["results_page"], 2)

                next(
                    element
                    for element in app.multiselect
                    if element.key == "results_category_filter"
                ).set_value(["Lọc"])
                app.run()

                self.assertFalse(app.exception)
                self.assertEqual(app.session_state["results_page"], 1)
                self.assertTrue(
                    any(
                        "Tìm thấy 1 mặt hàng phù hợp với “Phụ tùng” (đang lọc từ 28 kết quả)" in element.value
                        for element in app.caption
                    )
                )
                self.assertNotIn(
                    "Danh mục: Lọc",
                    [element.value for element in app.caption],
                )
                self.assertTrue(
                    any(
                        "**FLT-OIL-01 · Tồn: 0 cái · Giá bán: Chưa thiết lập**" == element.value
                        for element in app.markdown
                    )
                )
                self.assertIn(
                    "add_search_result_FLT-OIL-01",
                    [element.key for element in app.button],
                )
                self.assertNotIn(
                    "add_search_result_FLT-BRK-00",
                    [element.key for element in app.button],
                )

                # Filter uncategorized items explicitly.
                next(
                    element
                    for element in app.multiselect
                    if element.key == "results_category_filter"
                ).set_value(["Chưa phân loại"])
                app.run()
                self.assertIn(
                    "add_search_result_FLT-NONE-01",
                    [element.key for element in app.button],
                )

                # Changing query clears the stale category selection without raising.
                next(
                    element
                    for element in app.text_input
                    if element.label == "Hàng hóa"
                ).set_value("OTHER-LIGHT-01")
                app.run()
                self.assertFalse(app.exception)
                self.assertEqual(app.session_state["results_category_filter"], [])
                self.assertIn(
                    "add_search_result_OTHER-LIGHT-01",
                    [element.key for element in app.button],
                )
            finally:
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path

    def test_provisional_invoice_allows_per_order_item_name_edit_and_draft_restore(
        self,
    ) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            SQLiteInventoryCache(database_path).create(
                InventoryItem(
                    sku="SKU-NAME",
                    name="Tên gốc trong kho",
                    quantity=5,
                    purchase_price=10_000,
                    sale_price=20_000,
                )
            )
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                next(
                    element
                    for element in app.text_input
                    if element.label == "Hàng hóa"
                ).set_value("SKU-NAME")
                app.run()
                next(
                    element
                    for element in app.button
                    if element.key == "add_search_result_SKU-NAME"
                ).click()
                app.run()

                # Clearing item name disables submission and shows an error.
                next(
                    element
                    for element in app.text_input
                    if element.key == "sale_name_SKU-NAME"
                ).set_value("   ")
                app.run()
                self.assertTrue(
                    any("Tên hàng không được để trống." in element.value for element in app.error)
                )
                self.assertTrue(
                    next(
                        element
                        for element in app.button
                        if element.key == "submit_provisional_invoice"
                    ).disabled
                )

                # Edit item name for this order, save draft, restore draft, and submit.
                next(
                    element
                    for element in app.text_input
                    if element.key == "sale_name_SKU-NAME"
                ).set_value("Tên riêng trên đơn này")
                app.run()
                next(
                    element
                    for element in app.button
                    if element.key == "save_provisional_sale_draft"
                ).click()
                app.run()
                draft_id = next(iter(app.session_state["sale_saved_drafts"]))
                next(
                    element
                    for element in app.button
                    if element.key == f"continue_sale_draft_{draft_id}"
                ).click()
                app.run()
                self.assertEqual(
                    app.session_state["sale_name_SKU-NAME"],
                    "Tên riêng trên đơn này",
                )

                next(
                    element
                    for element in app.button
                    if element.key == "submit_provisional_invoice"
                ).click()
                app.run()

                self.assertFalse(app.exception)
                # Inventory name must remain untouched.
                self.assertEqual(
                    SQLiteInventoryCache(database_path).get("SKU-NAME").name,
                    "Tên gốc trong kho",
                )
                sales = SQLiteSalesRepository(database_path)
                sale_id = sales.list_sales()[0].sale_id
                self.assertEqual(
                    sales.sale_lines(sale_id)[0].name,
                    "Tên riêng trên đơn này",
                )
            finally:
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path

    def test_provisional_invoice_hides_print_button_and_allows_editable_customer(
        self,
    ) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            SQLiteInventoryCache(database_path).create(
                InventoryItem(
                    sku="SKU-CUST",
                    name="Phụ tùng khách",
                    quantity=5,
                    purchase_price=10_000,
                    sale_price=20_000,
                )
            )
            sales = SQLiteSalesRepository(database_path)
            existing = sales.create_customer("Anh Hùng")
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                next(
                    element
                    for element in app.text_input
                    if element.label == "Hàng hóa"
                ).set_value("SKU-CUST")
                app.run()
                next(
                    element
                    for element in app.button
                    if element.key == "add_search_result_SKU-CUST"
                ).click()
                app.run()

                # Print button is hidden.
                self.assertEqual(app.get("html"), [])

                # Customer field defaults to editable "Khách lẻ".
                customer_input = next(
                    element
                    for element in app.text_input
                    if element.key == "sale_customer_name_input"
                )
                self.assertEqual(customer_input.value, "Khách lẻ")

                # Leaving "Khách lẻ" does not create a customer record.
                next(
                    element
                    for element in app.button
                    if element.key == "submit_provisional_invoice"
                ).click()
                app.run()
                first_sale = sales.list_sales()[0]
                self.assertEqual(first_sale.customer_name, "Khách lẻ")
                self.assertEqual([c.name for c in sales.list_customers()], ["Anh Hùng"])

                # Typing an existing customer name (case-insensitive) reuses that customer.
                next(
                    element
                    for element in app.button
                    if element.key == "add_search_result_SKU-CUST"
                ).click()
                app.run()
                next(
                    element
                    for element in app.text_input
                    if element.key == "sale_customer_name_input"
                ).set_value("anh hùng")
                app.run()
                next(
                    element
                    for element in app.button
                    if element.key == "submit_provisional_invoice"
                ).click()
                app.run()
                second_sale = next(
                    sale for sale in sales.list_sales() if sale.sale_id != first_sale.sale_id
                )
                self.assertEqual(second_sale.customer_id, existing.customer_id)
                self.assertEqual([c.name for c in sales.list_customers()], ["Anh Hùng"])

                # Typing a new customer name creates that customer with the sale.
                next(
                    element
                    for element in app.button
                    if element.key == "add_search_result_SKU-CUST"
                ).click()
                app.run()
                next(
                    element
                    for element in app.text_input
                    if element.key == "sale_customer_name_input"
                ).set_value("Chị Lan")
                app.run()
                next(
                    element
                    for element in app.button
                    if element.key == "submit_provisional_invoice"
                ).click()
                app.run()
                self.assertFalse(app.exception)
                third_sale = next(
                    sale
                    for sale in sales.list_sales()
                    if sale.sale_id not in {first_sale.sale_id, second_sale.sale_id}
                )
                self.assertEqual(third_sale.customer_name, "Chị Lan")
                self.assertEqual(
                    sorted(c.name for c in sales.list_customers()),
                    ["Anh Hùng", "Chị Lan"],
                )
            finally:
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path


if __name__ == "__main__":
    unittest.main()
