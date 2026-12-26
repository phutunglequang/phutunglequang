from io import BytesIO
import sqlite3
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from ui.common import (
    _format_vnd,
    _parse_vnd,
    _product_image_path,
    _store_product_image,
)
from ui.inventory_tab import (
    _delete_item,
    _save_item,
    _search_inventory,
)
from inventory import InventoryItem, SQLiteInventoryCache
from sales import SaleLineRequest, SQLiteSalesRepository


class LocalInventoryStorageTests(unittest.TestCase):
    def test_vnd_display_uses_space_thousands_separator(self) -> None:
        self.assertEqual(_format_vnd(65_000), "65 000")
        self.assertEqual(_format_vnd(1_234_000), "1 234 000")

    def test_vnd_input_accepts_grouped_values_and_rejects_bad_grouping(self) -> None:
        self.assertEqual(_parse_vnd("1 234 000", "Giá bán"), 1_234_000)
        self.assertEqual(_parse_vnd("1234.5", "Giá nhập"), 1234.5)
        with self.assertRaises(ValueError):
            _parse_vnd("1 23 000", "Giá bán")

    def test_product_image_is_validated_and_stored_under_database_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = SQLiteInventoryCache(Path(directory) / "inventory.sqlite3")
            buffer = BytesIO()
            Image.new("RGB", (2, 2), color="red").save(buffer, format="PNG")

            filename = _store_product_image(database, "SKU-1", buffer.getvalue())

            stored_path = _product_image_path(database, filename)
            self.assertTrue(stored_path.is_file())
            self.assertEqual(stored_path.parent, Path(directory) / "product_images")
            item = InventoryItem(sku="SKU-1", name="Phụ tùng", image_path=filename)
            _save_item(item, True, database)
            self.assertEqual(database.get("SKU-1").image_path, filename)

            replacement = BytesIO()
            Image.new("RGB", (2, 2), color="blue").save(replacement, format="PNG")
            replacement_filename = _store_product_image(
                database, "SKU-1", replacement.getvalue()
            )
            _save_item(
                InventoryItem(
                    sku="SKU-1",
                    name="Phụ tùng",
                    image_path=replacement_filename,
                ),
                False,
                database,
            )
            self.assertFalse(stored_path.exists())
            replacement_path = _product_image_path(database, replacement_filename)
            self.assertTrue(replacement_path.is_file())

            _delete_item("SKU-1", database)
            self.assertFalse(replacement_path.exists())
            with self.assertRaisesRegex(ValueError, "không phải ảnh hợp lệ"):
                _store_product_image(database, "SKU-1", b"not an image")

    def test_inventory_list_requires_explicit_all_mode_when_search_is_empty(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = SQLiteInventoryCache(Path(directory) / "inventory.sqlite3")
            first = InventoryItem(sku="SKU-1", name="Phụ tùng một")
            second = InventoryItem(sku="SKU-2", name="Phụ tùng hai")
            database.replace_all([first, second])

            self.assertEqual(_search_inventory(database, "", False), [])
            self.assertEqual(
                [item.sku for item, _ in _search_inventory(database, "", True)],
                ["SKU-1", "SKU-2"],
            )

    def test_create_update_and_delete_use_only_local_sqlite(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            database = SQLiteInventoryCache(database_path)
            original = InventoryItem(sku="SKU-1", name="Phụ tùng", quantity=2)
            updated = InventoryItem(sku="SKU-1", name="Tên cập nhật", quantity=5)

            _save_item(original, True, database)
            _save_item(updated, False, database)

            reloaded_database = SQLiteInventoryCache(database_path)
            self.assertEqual(reloaded_database.get("SKU-1"), updated)

            _delete_item("SKU-1", reloaded_database)
            self.assertIsNone(reloaded_database.get("SKU-1"))

    def test_deleting_sold_item_hides_it_but_preserves_sales_history(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            database = SQLiteInventoryCache(database_path)
            database.create(
                InventoryItem(sku="SKU-1", name="Phụ tùng", quantity=2, sale_price=100)
            )
            sales = SQLiteSalesRepository(database_path)
            sale_id = sales.create_sale(
                [SaleLineRequest("SKU-1", quantity=1, unit_price_vnd=100)],
                customer_id=None,
                idempotency_key="delete-item-sale",
            )

            _delete_item("SKU-1", database)

            archived_item = database.get("SKU-1")
            self.assertIsNotNone(archived_item)
            self.assertTrue(archived_item.archived)
            self.assertEqual(database.list_items(), [])
            self.assertEqual(database.count(), 0)
            self.assertEqual(
                [(line.sku, line.name, line.quantity) for line in sales.sale_lines(sale_id)],
                [("SKU-1", "Phụ tùng", 1)],
            )
            with self.assertRaisesRegex(ValueError, "Không tìm thấy mã hàng SKU-1"):
                sales.create_sale(
                    [SaleLineRequest("SKU-1", quantity=1, unit_price_vnd=100)],
                    customer_id=None,
                    idempotency_key="deleted-item-new-sale",
                )

    def test_adding_existing_sku_does_not_overwrite_local_item(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = SQLiteInventoryCache(Path(directory) / "inventory.sqlite3")
            original = InventoryItem(sku="SKU-1", name="Phụ tùng ban đầu")
            database.create(original)

            with self.assertRaises(sqlite3.IntegrityError):
                _save_item(InventoryItem(sku="SKU-1", name="Bị trùng"), True, database)

            self.assertEqual(database.get("SKU-1"), original)

    def test_item_can_be_renamed_with_references_updated(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            database = SQLiteInventoryCache(database_path)
            original = InventoryItem(
                sku="SKU-OLD",
                name="Phụ tùng cũ",
                quantity=3,
                has_invoice=True,
            )
            database.create(original)

            sales = SQLiteSalesRepository(database_path)
            sale_id = sales.create_sale(
                [SaleLineRequest("SKU-OLD", quantity=1, unit_price_vnd=100)],
                customer_id=None,
                idempotency_key="rename-sku-sale",
            )

            renamed = InventoryItem(
                sku="SKU-NEW",
                name="Phụ tùng cũ",
                quantity=2,
                has_invoice=True,
            )
            database.rename_sku("SKU-OLD", renamed)

            self.assertIsNone(database.get("SKU-OLD"))
            self.assertEqual(database.get("SKU-NEW"), renamed)
            self.assertEqual(
                [(line.sku, line.quantity) for line in sales.sale_lines(sale_id)],
                [("SKU-NEW", 1)],
            )

            with sqlite3.connect(database_path) as connection:
                movement = connection.execute(
                    "SELECT sku, quantity_delta FROM stock_movements"
                ).fetchone()
            self.assertEqual(movement, ("SKU-NEW", -1))

    def test_save_item_renames_sku(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = SQLiteInventoryCache(Path(directory) / "inventory.sqlite3")
            original = InventoryItem(sku="SKU-OLD", name="Tên cũ")
            database.create(original)
            renamed = InventoryItem(sku="SKU-NEW", name="Tên mới")

            _save_item(renamed, False, database, previous_sku="SKU-OLD")

            self.assertIsNone(database.get("SKU-OLD"))
            self.assertEqual(database.get("SKU-NEW"), renamed)


if __name__ == "__main__":
    unittest.main()
