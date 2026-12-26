import sqlite3
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook

from intake import (
    IntakeDraft,
    apply_intake,
    build_csv_template,
    parse_intake_upload,
)
from inventory import InventoryItem, SQLiteInventoryCache


class InventoryIntakeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temporary_directory.name) / "inventory.sqlite3"
        self.database = SQLiteInventoryCache(self.database_path)
        self.database.create(
            InventoryItem(
                sku="EXISTING-1",
                name="Tên cũ",
                category="Phanh",
                quantity=3,
                unit="cái",
                purchase_price=40,
                sale_price=80,
                has_invoice=True,
                notes="Ghi chú cũ",
            )
        )

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_csv_stages_existing_and_new_items_and_confirm_adds_stock_atomically(self) -> None:
        content = (
            build_csv_template()
            + "EXISTING-1,Tên mới,4,cái,65,90,,,,,,\n"
            + "NEW-1,Mặt hàng mới,2,bộ,30,50,Nhóm,,Denso,yes,Vị trí,Ghi chú\n"
        ).encode("utf-8")
        drafts = parse_intake_upload("intake.csv", content, self.database)

        self.assertEqual(len(drafts), 2)
        self.assertEqual(drafts[1].item.manufacturer, "Denso")
        self.assertFalse(drafts[0].is_new)
        self.assertTrue(drafts[1].is_new)
        receipt_id = apply_intake(
            self.database_path,
            drafts,
            receipt_id="INTAKE-1",
            source_document="intake.csv",
        )

        existing = self.database.get("EXISTING-1")
        new_item = self.database.get("NEW-1")
        self.assertEqual(receipt_id, "INTAKE-1")
        self.assertEqual(existing.quantity, 7)
        self.assertEqual(existing.name, "Tên mới")
        self.assertEqual(existing.category, "Phanh")
        self.assertEqual(existing.purchase_price, 65)
        self.assertEqual(existing.sale_price, 90)
        self.assertTrue(existing.has_invoice)
        self.assertEqual(new_item.quantity, 2)
        self.assertEqual(new_item.category, "Nhóm")
        self.assertEqual(new_item.manufacturer, "Denso")
        self.assertTrue(new_item.has_invoice)
        with sqlite3.connect(self.database_path) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT sku, quantity FROM purchase_lines ORDER BY sku"
                ).fetchall(),
                [("EXISTING-1", 4), ("NEW-1", 2)],
            )
            self.assertEqual(
                connection.execute(
                    "SELECT sku, quantity_delta, type FROM stock_movements ORDER BY sku"
                ).fetchall(),
                [("EXISTING-1", 4, "receipt"), ("NEW-1", 2, "receipt")],
            )

    def test_manufacturer_header_and_legacy_vehicle_header_are_supported(self) -> None:
        self.assertIn("Nhà sản xuất", build_csv_template())
        for header, value, sku in (
            ("Nhà sản xuất", "Denso", "NEW-MAKER"),
            ("Dòng xe tương thích", "Toyota Vios", "NEW-LEGACY"),
        ):
            content = (
                f"Mã hàng (SKU),Tên phụ tùng,Số lượng nhập,{header}\n"
                f"{sku},Mặt hàng,1,{value}\n"
            ).encode("utf-8")
            draft = parse_intake_upload("intake.csv", content, self.database)[0]
            self.assertEqual(draft.item.manufacturer, value)

    def test_invoice_header_parses_yes_no_true_false_and_preserves_blank(self) -> None:
        content = (
            "Mã hàng (SKU),Tên phụ tùng,Số lượng nhập,Hóa Đơn\n"
            "NEW-YES,Item,1,yes\n"
            "NEW-FALSE,Item,1,false\n"
            "EXISTING-1,Item,1,\n"
        ).encode("utf-8")
        drafts = parse_intake_upload("intake.csv", content, self.database)

        self.assertEqual(
            [draft.item.has_invoice for draft in drafts],
            [True, False, True],
        )

        for raw_value, expected in (("true", True), ("no", False), ("1", True), ("0", False)):
            payload = (
                "Mã hàng (SKU),Tên phụ tùng,Số lượng nhập,Hóa Đơn\n"
                f"SKU-{raw_value},Item,1,{raw_value}\n"
            ).encode("utf-8")
            draft = parse_intake_upload("intake.csv", payload, self.database)[0]
            self.assertIs(draft.item.has_invoice, expected)

    def test_invoice_header_rejects_unrecognized_values(self) -> None:
        content = (
            "Mã hàng (SKU),Tên phụ tùng,Số lượng nhập,Hóa Đơn\n"
            "SKU-INVALID,Item,1,maybe\n"
        ).encode("utf-8")
        with self.assertRaisesRegex(ValueError, "boolean"):
            parse_intake_upload("intake.csv", content, self.database)

    def test_duplicate_skus_in_upload_are_rejected(self) -> None:
        content = (
            build_csv_template()
            + "NEW-1,Mặt hàng,1,cái,10,20,,,,,,\n"
            + "NEW-1,Mặt hàng trùng,2,cái,10,20,,,,,,\n"
        ).encode("utf-8")

        with self.assertRaisesRegex(ValueError, "bị lặp"):
            parse_intake_upload("intake.csv", content, self.database)

    def test_sku_with_slash_is_accepted_by_upload_and_confirmation(self) -> None:
        content = (
            build_csv_template()
            + "PT/001,Mặt hàng có slash,2,cái,100,200,,,,,,\n"
        ).encode("utf-8")
        draft = parse_intake_upload("intake.csv", content, self.database)[0]

        apply_intake(self.database_path, [draft], receipt_id="INTAKE-SLASH")

        item = self.database.get("PT/001")
        self.assertIsNotNone(item)
        self.assertEqual(item.quantity, 2)

    def test_receipt_id_replay_does_not_add_stock_twice(self) -> None:
        draft = IntakeDraft(
            InventoryItem(sku="EXISTING-1", name="Tên cập nhật", quantity=3),
            quantity_to_receive=2,
            is_new=False,
        )
        apply_intake(self.database_path, [draft], receipt_id="INTAKE-REPLAY")

        with self.assertRaisesRegex(ValueError, "đã tồn tại"):
            apply_intake(self.database_path, [draft], receipt_id="INTAKE-REPLAY")

        self.assertEqual(self.database.get("EXISTING-1").quantity, 5)

    def test_confirmation_rolls_back_all_lines_if_a_new_sku_conflicts(self) -> None:
        drafts = [
            IntakeDraft(
                InventoryItem(sku="NEW-1", name="Mã mới"),
                quantity_to_receive=2,
                is_new=True,
            ),
            IntakeDraft(
                InventoryItem(sku="EXISTING-1", name="Tên cũ"),
                quantity_to_receive=1,
                is_new=True,
            ),
        ]

        with self.assertRaisesRegex(ValueError, "đã được tạo"):
            apply_intake(self.database_path, drafts, receipt_id="INTAKE-ROLLBACK")

        self.assertIsNone(self.database.get("NEW-1"))
        self.assertEqual(self.database.get("EXISTING-1").quantity, 3)
        with sqlite3.connect(self.database_path) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM sqlite_master "
                    "WHERE type = 'table' AND name = 'purchase_receipts'"
                ).fetchone()[0],
                0,
            )

    def test_excel_xlsx_upload_is_supported(self) -> None:
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["Mã hàng (SKU)", "Tên phụ tùng", "Số lượng nhập"])
        sheet.append(["NEW-1", "Mặt hàng mới", 3])
        binary = BytesIO()
        workbook.save(binary)
        drafts = parse_intake_upload("intake.xlsx", binary.getvalue(), self.database)
        binary.close()

        self.assertEqual(drafts[0].item.sku, "NEW-1")
        self.assertEqual(drafts[0].quantity_to_receive, 3)


if __name__ == "__main__":
    unittest.main()
