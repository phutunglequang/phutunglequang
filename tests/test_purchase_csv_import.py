import csv
import sqlite3
import tempfile
import unittest
from pathlib import Path

from import_purchase_csv import (
    PurchaseImport,
    PurchaseLine,
    apply_purchase_import,
    read_purchase_csv,
)
from inventory import InventoryItem, SQLiteInventoryCache


class PurchaseCsvImportTests(unittest.TestCase):
    def test_import_adds_stock_preserves_existing_details_and_rejects_replay(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            database = SQLiteInventoryCache(database_path)
            database.create(
                InventoryItem(
                    sku="EXISTING-1",
                    name="Tên đã quản lý",
                    category="Phanh",
                    quantity=2,
                    purchase_price=40,
                    sale_price=80,
                    has_invoice=True,
                    image_path="existing-product.png",
                )
            )
            purchase = PurchaseImport(
                receipt_id="RCPT-1",
                source_document="receipt.pdf",
                source_document_type="Purchase receipt",
                received_at="2026-11-26T02:42:00+00:00",
                lines=(
                    PurchaseLine("EXISTING-1", "Tên trên phiếu", 4, "cái", 65, 260),
                    PurchaseLine("NEW-1", "Phụ tùng mới", 3, "cái", 70, 210),
                ),
            )

            apply_purchase_import(database_path, purchase)

            existing = database.get("EXISTING-1")
            new_item = database.get("NEW-1")
            self.assertEqual(existing.quantity, 6)
            self.assertEqual(existing.name, "Tên đã quản lý")
            self.assertEqual(existing.category, "Phanh")
            self.assertEqual(existing.purchase_price, 65)
            self.assertEqual(existing.sale_price, 80)
            self.assertTrue(existing.has_invoice)
            self.assertEqual(existing.image_path, "existing-product.png")
            self.assertEqual(new_item.quantity, 3)
            self.assertEqual(new_item.purchase_price, 70)
            self.assertEqual(new_item.sale_price, 0)
            self.assertFalse(new_item.has_invoice)

            with sqlite3.connect(database_path) as connection:
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM purchase_receipts").fetchone()[0],
                    1,
                )
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM purchase_lines").fetchone()[0],
                    2,
                )
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM stock_movements").fetchone()[0],
                    2,
                )

            with self.assertRaisesRegex(ValueError, "already been imported"):
                apply_purchase_import(database_path, purchase)
            self.assertEqual(database.get("EXISTING-1").quantity, 6)

    def test_csv_rejects_line_total_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "receipt.csv"
            columns = [
                "receipt_id",
                "sku",
                "name",
                "quantity",
                "unit_cost_vnd",
                "line_total_vnd",
            ]
            with csv_path.open("w", encoding="utf-8", newline="") as output:
                writer = csv.DictWriter(output, fieldnames=columns)
                writer.writeheader()
                writer.writerow(
                    {
                        "receipt_id": "RCPT-1",
                        "sku": "SKU-1",
                        "name": "Phụ tùng",
                        "quantity": 2,
                        "unit_cost_vnd": 100,
                        "line_total_vnd": 250,
                    }
                )

            with self.assertRaisesRegex(ValueError, "line_total_vnd"):
                read_purchase_csv(csv_path)

    def test_csv_accepts_sku_with_slash(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            csv_path = Path(directory) / "receipt.csv"
            columns = ["receipt_id", "sku", "name", "quantity", "unit_cost_vnd"]
            with csv_path.open("w", encoding="utf-8", newline="") as output:
                writer = csv.DictWriter(output, fieldnames=columns)
                writer.writeheader()
                writer.writerow(
                    {
                        "receipt_id": "RCPT-SLASH",
                        "sku": "PT/001",
                        "name": "Phụ tùng",
                        "quantity": 2,
                        "unit_cost_vnd": 100,
                    }
                )

            purchase = read_purchase_csv(csv_path)

            self.assertEqual(purchase.lines[0].sku, "PT/001")


if __name__ == "__main__":
    unittest.main()
