import gc
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from streamlit.testing.v1 import AppTest

from inventory import InventoryItem, SQLiteInventoryCache
from sales import SQLiteSalesRepository
from ui.bulk_edit_tab import _build_bulk_edit_updates, _rows_from_items


class BulkEditTests(unittest.TestCase):
    def test_bulk_update_updates_only_changed_rows_and_records_stock_movements(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            inventory = SQLiteInventoryCache(database_path)
            SQLiteSalesRepository(database_path)

            first = InventoryItem(
                sku="SKU-1",
                name="Lọc dầu",
                category="Lọc",
                brand="Kho A",
                manufacturer="Denso",
                quantity=5,
                unit="cái",
                location="K1",
                purchase_price=50_000,
                sale_price=80_000,
                image_path="img1.jpg",
            )
            second = InventoryItem(
                sku="SKU-2",
                name="Bugi",
                category="Đánh lửa",
                brand="Kho B",
                quantity=3,
                purchase_price=30_000,
                sale_price=45_000,
            )
            inventory.create(first)
            inventory.create(second)

            updated_first = InventoryItem(
                sku="SKU-1",
                name="Lọc dầu Toyota",
                category="Lọc",
                brand="Kho C",
                manufacturer="Denso",
                has_invoice=True,
                quantity=8,
                unit="hộp",
                location="K2",
                purchase_price=55_000,
                sale_price=90_000,
                notes="Đã kiểm kho",
                image_path="should-not-overwrite.jpg",
            )

            saved = inventory.bulk_update(
                [updated_first, second],
                reference_id="batch-1",
                created_by="tester",
            )

            self.assertEqual(len(saved), 1)
            reloaded_first = inventory.get("SKU-1")
            reloaded_second = inventory.get("SKU-2")
            self.assertEqual(reloaded_first.name, "Lọc dầu Toyota")
            self.assertEqual(reloaded_first.brand, "Kho C")
            self.assertTrue(reloaded_first.has_invoice)
            self.assertEqual(reloaded_first.quantity, 8)
            self.assertEqual(reloaded_first.unit, "hộp")
            self.assertEqual(reloaded_first.location, "K2")
            self.assertEqual(reloaded_first.purchase_price, 55_000.0)
            self.assertEqual(reloaded_first.sale_price, 90_000.0)
            self.assertEqual(reloaded_first.notes, "Đã kiểm kho")
            self.assertEqual(reloaded_first.image_path, "img1.jpg")
            self.assertEqual(reloaded_second, second)

            with sqlite3.connect(database_path) as connection:
                movements = connection.execute(
                    "SELECT sku, type, quantity_delta, reference_id, created_by "
                    "FROM stock_movements ORDER BY sku"
                ).fetchall()
            self.assertEqual(
                movements,
                [("SKU-1", "bulk_edit", 3, "batch-1", "tester")],
            )

    def test_bulk_update_rolls_back_when_any_item_is_missing_or_archived(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            inventory = SQLiteInventoryCache(database_path)
            SQLiteSalesRepository(database_path)
            inventory.create(InventoryItem(sku="SKU-OK", name="Hợp lệ", quantity=2))
            inventory.create(
                InventoryItem(sku="SKU-ARCH", name="Đã xóa", quantity=1, archived=True)
            )

            with self.assertRaisesRegex(ValueError, "không còn tồn tại"):
                inventory.bulk_update(
                    [
                        InventoryItem(sku="SKU-OK", name="Tên mới", quantity=10),
                        InventoryItem(sku="SKU-MISSING", name="Thiếu", quantity=1),
                    ]
                )
            self.assertEqual(inventory.get("SKU-OK").name, "Hợp lệ")
            self.assertEqual(inventory.get("SKU-OK").quantity, 2)

            with self.assertRaisesRegex(ValueError, "đã bị xóa"):
                inventory.bulk_update(
                    [
                        InventoryItem(sku="SKU-OK", name="Tên mới", quantity=10),
                        InventoryItem(sku="SKU-ARCH", name="Sửa xóa", quantity=5),
                    ]
                )
            self.assertEqual(inventory.get("SKU-OK").name, "Hợp lệ")
            self.assertEqual(inventory.get("SKU-OK").quantity, 2)

            with sqlite3.connect(database_path) as connection:
                count = connection.execute("SELECT COUNT(*) FROM stock_movements").fetchone()[0]
            self.assertEqual(count, 0)

    def test_bulk_update_works_without_stock_movements_table(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            inventory = SQLiteInventoryCache(database_path)
            inventory.create(InventoryItem(sku="SKU-1", name="Cũ", quantity=1))

            saved = inventory.bulk_update(
                [InventoryItem(sku="SKU-1", name="Mới", quantity=4)]
            )

            self.assertEqual(len(saved), 1)
            self.assertEqual(inventory.get("SKU-1").name, "Mới")
            self.assertEqual(inventory.get("SKU-1").quantity, 4)

    def test_build_bulk_edit_updates_validates_and_filters_changes(self) -> None:
        first = InventoryItem(sku="SKU-1", name="Một", quantity=2, unit="cái")
        second = InventoryItem(sku="SKU-2", name="Hai", quantity=3, unit="bộ")
        original = {"SKU-1": first, "SKU-2": second}

        rows = _rows_from_items([first, second])
        rows[0]["Nơi nhập"] = "NCC Mới"
        rows[0]["Hóa Đơn"] = True
        rows[0]["Đơn vị"] = ""
        rows[0]["Giá bán"] = 120_000
        rows[0]["Tồn kho"] = 5

        changed = _build_bulk_edit_updates(original, rows)
        self.assertEqual(len(changed), 1)
        self.assertEqual(changed[0].sku, "SKU-1")
        self.assertEqual(changed[0].brand, "NCC Mới")
        self.assertTrue(changed[0].has_invoice)
        self.assertEqual(changed[0].unit, "cái")
        self.assertEqual(changed[0].sale_price, 120_000.0)
        self.assertEqual(changed[0].quantity, 5)

        bad_name = _rows_from_items([first, second])
        bad_name[0]["Tên phụ tùng"] = "   "
        with self.assertRaisesRegex(ValueError, "không được để trống"):
            _build_bulk_edit_updates(original, bad_name)

        bad_qty = _rows_from_items([first, second])
        bad_qty[1]["Tồn kho"] = 1.5
        with self.assertRaisesRegex(ValueError, "số nguyên không âm"):
            _build_bulk_edit_updates(original, bad_qty)

        bad_price = _rows_from_items([first, second])
        bad_price[1]["Giá nhập"] = -10
        with self.assertRaisesRegex(ValueError, "không âm"):
            _build_bulk_edit_updates(original, bad_price)

        missing_sku = _rows_from_items([first])
        with self.assertRaisesRegex(ValueError, "đã thay đổi"):
            _build_bulk_edit_updates(original, missing_sku)

    def test_bulk_edit_tab_renders_filters_and_saves(self) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            inventory = SQLiteInventoryCache(database_path)
            SQLiteSalesRepository(database_path)
            inventory.create(
                InventoryItem(
                    sku="SKU-A",
                    name="Má phanh trước",
                    category="Phanh",
                    brand="Kho 1",
                    quantity=4,
                    purchase_price=100_000,
                    sale_price=150_000,
                )
            )
            inventory.create(
                InventoryItem(
                    sku="SKU-B",
                    name="Lọc gió động cơ",
                    category="Lọc",
                    brand="Kho 2",
                    quantity=6,
                    purchase_price=50_000,
                    sale_price=90_000,
                )
            )
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                app.session_state["main_tabs"] = "Sửa hàng loạt"
                app.run()

                self.assertFalse(app.exception)
                self.assertTrue(
                    any(
                        "Chỉnh sửa hàng hóa hàng loạt" in element.value
                        for element in app.subheader
                    )
                )
                bulk_tables = [
                    element
                    for element in app.dataframe
                    if "Mã hàng" in list(element.value.columns)
                ]
                self.assertEqual(len(bulk_tables), 1)
                self.assertEqual(len(bulk_tables[0].value), 2)

                # Filter by category
                next(
                    element
                    for element in app.selectbox
                    if element.key == "bulk_edit_category"
                ).set_value("Phanh")
                app.run()
                self.assertFalse(app.exception)
                bulk_tables = [
                    element
                    for element in app.dataframe
                    if "Mã hàng" in list(element.value.columns)
                ]
                self.assertEqual(len(bulk_tables), 1)
                self.assertEqual(len(bulk_tables[0].value), 1)
                self.assertEqual(bulk_tables[0].value.iloc[0]["Mã hàng"], "SKU-A")

                # Saving without changes shows info message
                next(
                    element
                    for element in app.button
                    if element.label == "Lưu thay đổi"
                ).click()
                app.run()
                self.assertFalse(app.exception)
                self.assertTrue(
                    any(
                        "Không có thay đổi nào để lưu." in element.value
                        for element in app.info
                    )
                )

                # Reload increments revision cleanly
                previous_revision = int(app.session_state["bulk_edit_revision"]) if "bulk_edit_revision" in app.session_state else 0
                next(
                    element
                    for element in app.button
                    if element.label == "Tải lại từ kho"
                ).click()
                app.run()
                self.assertFalse(app.exception)
                self.assertEqual(
                    app.session_state["bulk_edit_revision"],
                    previous_revision + 1,
                )

                # Simulate edited rows returned by st.data_editor and save
                edited_rows = _rows_from_items([inventory.get("SKU-A")])
                edited_rows[0]["Giá bán"] = 175_000
                edited_rows[0]["Tồn kho"] = 9
                with mock.patch("streamlit.data_editor", return_value=edited_rows):
                    next(
                        element
                        for element in app.button
                        if element.label == "Lưu thay đổi"
                    ).click()
                    app.run()
                self.assertFalse(app.exception)
                updated = inventory.get("SKU-A")
                self.assertEqual(updated.sale_price, 175_000.0)
                self.assertEqual(updated.quantity, 9)
                self.assertTrue(
                    any(
                        "Đã lưu thay đổi cho 1 mã hàng." in element.value
                        for element in app.success
                    )
                )
                with sqlite3.connect(database_path) as connection:
                    movements = connection.execute(
                        "SELECT sku, type, quantity_delta FROM stock_movements"
                    ).fetchall()
                self.assertEqual(movements, [("SKU-A", "bulk_edit", 5)])
            finally:
                gc.collect()
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path


if __name__ == "__main__":
    unittest.main()
