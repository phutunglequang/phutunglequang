import os
import tempfile
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

from intake import IntakeDraft
from inventory import InventoryItem, SQLiteInventoryCache
from ui.intake_tab import _apply_intake_table_edits


class IntakeQueueUITests(unittest.TestCase):
    def test_queue_editor_applies_manufacturer_and_invoice_columns(self) -> None:
        sku = "STAGED-MANUFACTURER"
        drafts = {
            sku: IntakeDraft(
                InventoryItem(sku=sku, name="Mặt hàng"),
                quantity_to_receive=1,
                is_new=True,
            )
        }

        _apply_intake_table_edits(
            drafts,
            [
                {
                    "Mã hàng": sku,
                    "Tên phụ tùng": "Mặt hàng",
                    "Số lượng nhập thêm": 1,
                    "Giá nhập": 100,
                    "Giá bán": 200,
                    "Danh mục": "",
                    "Nơi nhập": "",
                    "Nhà sản xuất": "Denso",
                    "Hóa Đơn": True,
                    "Đơn vị": "cái",
                    "Vị trí": "",
                    "Ghi chú": "",
                }
            ],
        )

        self.assertEqual(drafts[sku].item.manufacturer, "Denso")
        self.assertTrue(drafts[sku].item.has_invoice)

    def test_multiple_pending_items_render_one_editor_form(self) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory() as directory:
            os.environ["INVENTORY_SQLITE_PATH"] = str(
                Path(directory) / "inventory.sqlite3"
            )
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                for sku, name in (
                    ("STAGED-ONE", "Phụ tùng một"),
                    ("STAGED-TWO", "Phụ tùng hai"),
                ):
                    next(
                        element
                        for element in app.text_input
                        if element.label == "Mã hàng (SKU) *"
                    ).set_value(sku)
                    next(
                        element
                        for element in app.text_input
                        if element.label == "Tên phụ tùng *"
                    ).set_value(name)
                    next(
                        element
                        for element in app.number_input
                        if element.label == "Số lượng nhập"
                    ).set_value(1)
                    next(
                        element
                        for element in app.text_input
                        if element.label == "Giá nhập (VND)"
                    ).set_value("50 000")
                    next(
                        element
                        for element in app.button
                        if element.label == "Đưa vào danh sách chờ"
                    ).click()
                    app.run()

                app.session_state["main_tabs"] = "Nhập hàng"
                app.run()

                self.assertFalse(app.exception)
                metric_values = {
                    element.label: element.value
                    for element in app.metric
                }
                self.assertEqual(metric_values["Số mã"], "2")
                self.assertEqual(metric_values["Tổng số lượng nhập"], "2")
                self.assertEqual(metric_values["Tổng trị giá nhập"], "100 000 đ")
                self.assertEqual(metric_values["Mã mới / Cập nhật"], "2 / 0")
                editors = [
                    element
                    for element in app.dataframe
                    if element.key and element.key.startswith("intake_queue_editor_")
                ]
                self.assertEqual(len(editors), 1)
                self.assertEqual(len(editors[0].value), 2)
            finally:
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path

    def test_import_scroll_flag_selects_intake_tab(self) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory() as directory:
            os.environ["INVENTORY_SQLITE_PATH"] = str(
                Path(directory) / "inventory.sqlite3"
            )
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                app.session_state["scroll_to_intake_queue"] = True
                app.run()

                self.assertFalse(app.exception)
                self.assertEqual(app.session_state["main_tabs"], "Nhập hàng")
            finally:
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path

    def test_pending_item_can_be_edited_before_confirmation(self) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                next(element for element in app.text_input if element.label == "Mã hàng (SKU) *").set_value(
                    "STAGED-EDIT"
                )
                next(element for element in app.text_input if element.label == "Tên phụ tùng *").set_value(
                    "Tên ban đầu"
                )
                next(element for element in app.number_input if element.label == "Số lượng nhập").set_value(
                    3
                )
                next(element for element in app.button if element.label == "Đưa vào danh sách chờ").click()
                app.run()

                editor = next(
                    element
                    for element in app.dataframe
                    if element.key and element.key.startswith("intake_queue_editor_")
                )
                app.session_state[editor.key] = {
                    "edited_rows": {
                        0: {
                            "Tên phụ tùng": "Tên đã sửa",
                            "Số lượng nhập thêm": 5,
                        }
                    },
                    "added_rows": [],
                    "deleted_rows": [],
                }
                next(
                    element
                    for element in app.button
                    if element.label == "Lưu chỉnh sửa"
                ).click()
                app.run()

                staged = app.session_state["intake_drafts"]["STAGED-EDIT"]
                self.assertEqual(staged.item.name, "Tên đã sửa")
                self.assertEqual(staged.quantity_to_receive, 5)
                self.assertEqual(
                    SQLiteInventoryCache(database_path).get("STAGED-EDIT"),
                    None,
                )
                next(
                    element
                    for element in app.button
                    if element.label == "Xác nhận nhập kho"
                ).click()
                app.run()
                self.assertFalse(app.exception)

                item = SQLiteInventoryCache(database_path).get("STAGED-EDIT")
                self.assertIsNotNone(item)
                self.assertEqual(item.name, "Tên đã sửa")
                self.assertEqual(item.quantity, 5)
            finally:
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path


if __name__ == "__main__":
    unittest.main()
