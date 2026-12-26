import sqlite3
import tempfile
import unittest
from pathlib import Path

from inventory import GoogleSheetsMirror, InventoryItem, SQLiteInventoryCache


class FakeWorksheet:
    row_count = 1000

    def __init__(self) -> None:
        self.updates = []

    def get_all_values(self):
        return []

    def update(self, cell_range, values, value_input_option):
        self.updates.append((cell_range, values, value_input_option))


class InventoryCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.cache = SQLiteInventoryCache(Path(self.temporary_directory.name) / "inventory.sqlite3")

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_search_finds_approximate_match_across_item_fields(self) -> None:
        self.cache.upsert(
            InventoryItem(
                sku="FLT-001",
                name="Lọc dầu động cơ",
                brand="Bosch",
                manufacturer="Denso",
            )
        )
        self.cache.upsert(InventoryItem(sku="BRK-002", name="Má phanh trước"))

        results = self.cache.search("loc dau dong co")

        self.assertEqual(results[0][0].sku, "FLT-001")
        self.assertGreater(results[0][1], 0)
        self.assertEqual(self.cache.search("Denso")[0][0].sku, "FLT-001")

    def test_search_excludes_unrelated_items_but_keeps_close_typos(self) -> None:
        fortuner_item = InventoryItem(
            sku="SKU-1",
            name="Chụp bụi láp cho Toyota Fortuner",
        )
        self.cache.replace_all(
            [
                fortuner_item,
                InventoryItem(sku="SKU-2", name="Chụp bụi láp cho Toyota Camry"),
                InventoryItem(sku="SKU-3", name="Phụ tùng Forte"),
            ]
        )

        exact_matches = self.cache.search("fortuner")
        typo_matches = self.cache.search("forturner")

        self.assertEqual([item.sku for item, _ in exact_matches], ["SKU-1"])
        self.assertEqual([item.sku for item, _ in typo_matches], ["SKU-1"])

    def test_code_search_requires_literal_match_instead_of_fuzzy_match(self) -> None:
        self.cache.replace_all(
            [
                InventoryItem(sku="28113-A9200", name="Phụ tùng đúng mã"),
                InventoryItem(sku="28113-A0200", name="Phụ tùng gần mã"),
                InventoryItem(sku="28113-A9100", name="Phụ tùng khác mã"),
                InventoryItem(sku="MISC-001", name="Phớt A9200"),
            ]
        )

        exact_sku_matches = self.cache.search("28113-A9200")
        partial_code_matches = self.cache.search("A9200")

        self.assertEqual(
            [item.sku for item, _ in exact_sku_matches],
            ["28113-A9200"],
        )
        self.assertEqual(
            {item.sku for item, _ in partial_code_matches},
            {"28113-A9200", "MISC-001"},
        )

    def test_edit_search_can_find_by_name_or_sku(self) -> None:
        item = InventoryItem(sku="FLT-001", name="Lọc dầu động cơ")
        self.cache.upsert(item)

        by_name = self.cache.search_by_field("Lọc dầu", "name")
        by_sku = self.cache.search_by_field("FLT-001", "sku")

        self.assertEqual(by_name[0][0], item)
        self.assertEqual(by_sku[0][0], item)
        self.assertEqual(self.cache.search_by_field("", "name"), [])

    def test_search_scales_to_ten_thousand_cached_items(self) -> None:
        items = [
            InventoryItem(sku=f"SKU-{index:05}", name=f"Má phanh {index:05}")
            for index in range(9999)
        ]
        items.append(InventoryItem(sku="SKU-09999", name="Máy phát Toyota Vios"))
        self.cache.replace_all(items)

        results = self.cache.search("Toyota Vios", limit=1)

        self.assertEqual(self.cache.count(), 10_000)
        self.assertEqual(results[0][0].sku, "SKU-09999")

    def test_replace_all_removes_stale_rows_and_upsert_updates_item(self) -> None:
        self.cache.upsert(InventoryItem(sku="OLD", name="Hàng cũ"))
        self.cache.replace_all(
            [
                InventoryItem(
                    sku="NEW",
                    name="Hàng mới",
                    quantity=4,
                    image_path="new.png",
                    has_invoice=True,
                )
            ]
        )
        self.cache.upsert(
            InventoryItem(
                sku="NEW",
                name="Tên cập nhật",
                quantity=5,
                image_path="new.png",
                has_invoice=True,
            )
        )

        self.assertEqual(self.cache.count(), 1)
        self.assertIsNone(self.cache.get("OLD"))
        self.assertEqual(self.cache.get("NEW").name, "Tên cập nhật")
        self.assertEqual(self.cache.get("NEW").quantity, 5)
        self.assertEqual(self.cache.get("NEW").image_path, "new.png")
        self.assertTrue(self.cache.get("NEW").has_invoice)

    def test_stock_summary_counts_active_items_and_values_current_stock(self) -> None:
        self.cache.replace_all(
            [
                InventoryItem(
                    sku="SKU-1",
                    name="Mặt hàng một",
                    quantity=5,
                    purchase_price=10_000,
                ),
                InventoryItem(
                    sku="SKU-2",
                    name="Mặt hàng hai",
                    quantity=3,
                    purchase_price=5_000,
                ),
                InventoryItem(
                    sku="SKU-ARCHIVED",
                    name="Mặt hàng đã ẩn",
                    quantity=50,
                    purchase_price=1_000,
                    archived=True,
                ),
            ]
        )

        self.assertEqual(self.cache.stock_summary(), (2, 65_000))

    def test_existing_database_migrates_manufacturer_and_preserves_values(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "legacy.sqlite3"
            with sqlite3.connect(database_path) as connection:
                connection.execute(
                    """
                    CREATE TABLE inventory (
                        sku TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL,
                        brand TEXT NOT NULL, compatible_vehicle TEXT NOT NULL,
                        quantity INTEGER NOT NULL, unit TEXT NOT NULL, location TEXT NOT NULL,
                        purchase_price REAL NOT NULL, sale_price REAL NOT NULL,
                        notes TEXT NOT NULL, updated_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """INSERT INTO inventory VALUES (
                        'SKU-OLD', 'Legacy item', '', '', 'Bosch', 1, 'cái', '',
                        100, 150, '', ''
                    )"""
                )
            connection.close()

            migrated = SQLiteInventoryCache(database_path)

            with sqlite3.connect(database_path) as connection:
                columns = {
                    row[1]
                    for row in connection.execute("PRAGMA table_info(inventory)")
                }
            connection.close()
            self.assertIn("manufacturer", columns)
            self.assertNotIn("compatible_vehicle", columns)
            self.assertEqual(migrated.get("SKU-OLD").manufacturer, "Bosch")
            self.assertFalse(migrated.get("SKU-OLD").has_invoice)
            self.assertEqual(migrated.get("SKU-OLD").image_path, "")
            migrated.upsert(
                InventoryItem(
                    sku="SKU-OLD",
                    name="Legacy item",
                    manufacturer="Denso",
                    has_invoice=True,
                    image_path="legacy.png",
                )
            )
            self.assertEqual(migrated.get("SKU-OLD").manufacturer, "Denso")
            self.assertTrue(migrated.get("SKU-OLD").has_invoice)
            self.assertEqual(migrated.get("SKU-OLD").image_path, "legacy.png")

    def test_sheets_mirror_appends_after_existing_data_not_allocated_row_count(self) -> None:
        worksheet = FakeWorksheet()
        mirror = GoogleSheetsMirror(worksheet)

        mirror.upsert(InventoryItem(sku="SKU-1", name="Phụ tùng"))

        self.assertEqual(worksheet.updates[0][0], "A1")
        self.assertEqual(worksheet.updates[1][0], "A2")


if __name__ == "__main__":
    unittest.main()
