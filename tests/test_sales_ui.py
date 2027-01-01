import gc
import os
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from streamlit.testing.v1 import AppTest

from inventory import InventoryItem, SQLiteInventoryCache
from sales import SaleLineRequest, SQLiteSalesRepository
from ui import dashboard


class SalesUITests(unittest.TestCase):
    def test_overview_can_select_month_for_revenue_and_profit(self) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            inventory = SQLiteInventoryCache(database_path)
            inventory.create(
                InventoryItem(
                    sku="SKU-OVERVIEW",
                    name="Mặt hàng tổng quan",
                    quantity=10,
                    purchase_price=10_000,
                    sale_price=20_000,
                )
            )
            sales = SQLiteSalesRepository(database_path)
            may_lines = [SaleLineRequest("SKU-OVERVIEW", quantity=2, unit_price_vnd=20_000)]
            may_sale_id = sales.create_sale(
                may_lines,
                customer_id=None,
                idempotency_key="overview-may-sale",
            )
            sales.update_sale(
                may_sale_id,
                may_lines,
                customer_id=None,
                payment_method="cash",
                sale_date=date(2024, 5, 15),
            )
            june_lines = [SaleLineRequest("SKU-OVERVIEW", quantity=1, unit_price_vnd=30_000)]
            june_sale_id = sales.create_sale(
                june_lines,
                customer_id=None,
                idempotency_key="overview-june-sale",
            )
            sales.update_sale(
                june_sale_id,
                june_lines,
                customer_id=None,
                payment_method="cash",
                sale_date=date(2024, 6, 12),
            )
            today_lines = [
                SaleLineRequest("SKU-OVERVIEW", quantity=1, unit_price_vnd=15_000)
            ]
            today_sale_id = sales.create_sale(
                today_lines,
                customer_id=None,
                idempotency_key="overview-today-sale",
            )
            sales.update_sale(
                today_sale_id,
                today_lines,
                customer_id=None,
                payment_method="cash",
                sale_date=datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date(),
            )
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            app = None
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                app.session_state["main_tabs"] = "Tổng quan"
                app.run()
                next(
                    element
                    for element in app.date_input
                    if element.label == "Tháng báo cáo"
                ).set_value(date(2024, 5, 1))
                app.run()
                hidden_metrics = {element.label: element.value for element in app.metric}
                self.assertNotIn("Lợi nhuận tháng", hidden_metrics)
                self.assertNotIn("Lợi nhuận hôm nay", hidden_metrics)
                next(
                    element
                    for element in app.checkbox
                    if element.label == "Hiện lợi nhuận"
                ).set_value(True)
                app.run()

                metrics = {element.label: element.value for element in app.metric}
                self.assertEqual(metrics["Doanh thu tháng"], "40 000 đ")
                self.assertEqual(metrics["Doanh thu hôm nay"], "15 000 đ")
                self.assertEqual(metrics["Lợi nhuận tháng"], "20 000 đ")
                self.assertEqual(metrics["Lợi nhuận hôm nay"], "5 000 đ")
                self.assertEqual(metrics["Tổng số mã hàng"], "1")
                self.assertNotIn("Tổng tiền vốn", metrics)
                self.assertFalse(
                    next(
                        element
                        for element in app.checkbox
                        if element.label == "Hiện số tiền vốn"
                    ).value
                )
                self.assertTrue(
                    any("05/2024" in element.value for element in app.subheader)
                )
                next(
                    element
                    for element in app.checkbox
                    if element.label == "Hiện số tiền vốn"
                ).set_value(True)
                app.run()
                metrics = {element.label: element.value for element in app.metric}
                self.assertEqual(metrics["Tổng tiền vốn"], "60 000 đ")
                self.assertFalse(app.exception)
            finally:
                app = None
                gc.collect()
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path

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

    def test_history_highlights_unpaid_and_deletes_sale_restoring_stock(self) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            inventory = SQLiteInventoryCache(database_path)
            inventory.create(
                InventoryItem(
                    sku="SKU-DEL",
                    name="Mặt hàng xóa đơn",
                    quantity=5,
                    purchase_price=10_000,
                    sale_price=15_000,
                )
            )
            sales = SQLiteSalesRepository(database_path)
            unpaid_id = sales.create_sale(
                [SaleLineRequest("SKU-DEL", quantity=2, unit_price_vnd=15_000)],
                customer_id=None,
                idempotency_key="sale-ui-delete-unpaid",
                payment_status="unpaid",
            )
            self.assertEqual(inventory.get("SKU-DEL").quantity, 3)
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            try:
                app = AppTest.from_file(str(app_path), default_timeout=30).run()
                app.session_state["main_tabs"] = "Lịch sử bán"
                app.run()

                # Unpaid expander receives the light-red styling CSS marker.
                self.assertTrue(
                    any(
                        "history_sale_unpaid_" in element.value
                        for element in app.markdown
                    )
                )

                # Open editor and verify delete button sits alongside save and cancel.
                next(
                    element
                    for element in app.button
                    if element.key == f"edit_sale_{unpaid_id}"
                ).click()
                app.run()
                button_keys = [element.key for element in app.button]
                self.assertIn(f"save_sale_edit_{unpaid_id}", button_keys)
                self.assertIn(f"cancel_sale_edit_{unpaid_id}", button_keys)
                self.assertIn(f"request_delete_sale_{unpaid_id}", button_keys)

                # Request delete, abort once, then request delete and confirm.
                next(
                    element
                    for element in app.button
                    if element.key == f"request_delete_sale_{unpaid_id}"
                ).click()
                app.run()
                next(
                    element
                    for element in app.button
                    if element.key == f"abort_delete_sale_{unpaid_id}"
                ).click()
                app.run()
                self.assertEqual(len(sales.list_sales()), 1)

                next(
                    element
                    for element in app.button
                    if element.key == f"request_delete_sale_{unpaid_id}"
                ).click()
                app.run()
                next(
                    element
                    for element in app.button
                    if element.key == f"confirm_delete_sale_{unpaid_id}"
                ).click()
                app.run()

                self.assertFalse(app.exception)
                self.assertEqual(sales.list_sales(), [])
                self.assertEqual(inventory.get("SKU-DEL").quantity, 5)
                self.assertTrue(
                    any("Đã xóa đơn" in element.value for element in app.success)
                )
            finally:
                gc.collect()
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path

    def test_run_backup_script_handles_success_failure_missing_and_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            scripts_dir = Path(directory) / "scripts"
            scripts_dir.mkdir()
            ok_script = scripts_dir / "ok.sh"
            ok_script.write_text(
                "#!/bin/bash\necho 'backup ok'\n",
                encoding="utf-8",
            )
            fail_script = scripts_dir / "fail.sh"
            fail_script.write_text(
                "#!/bin/bash\necho 'backup failed' >&2\nexit 2\n",
                encoding="utf-8",
            )
            slow_script = scripts_dir / "slow.sh"
            slow_script.write_text(
                "#!/bin/bash\necho 'starting'\nsleep 5\n",
                encoding="utf-8",
            )

            ok_result = dashboard._run_backup_script(ok_script)
            self.assertTrue(ok_result.ok)
            self.assertEqual(ok_result.returncode, 0)
            self.assertIn("backup ok", ok_result.output)

            fail_result = dashboard._run_backup_script(fail_script)
            self.assertFalse(fail_result.ok)
            self.assertEqual(fail_result.returncode, 2)
            self.assertIn("backup failed", fail_result.output)

            missing_result = dashboard._run_backup_script(scripts_dir / "missing.sh")
            self.assertFalse(missing_result.ok)
            self.assertIn("Không tìm thấy script sao lưu", missing_result.message)

            timeout_result = dashboard._run_backup_script(slow_script, timeout_seconds=1)
            self.assertFalse(timeout_result.ok)
            self.assertIn("quá thời gian chờ", timeout_result.message)

    def test_overview_backup_button_runs_script_on_each_click(self) -> None:
        previous_database_path = os.environ.get("INVENTORY_SQLITE_PATH")
        with tempfile.TemporaryDirectory() as directory:
            database_path = Path(directory) / "inventory.sqlite3"
            SQLiteInventoryCache(database_path)
            os.environ["INVENTORY_SQLITE_PATH"] = str(database_path)
            app_path = Path(__file__).resolve().parents[1] / "app.py"
            first_result = dashboard.BackupRunResult(
                ok=True,
                message="Sao lưu hoàn tất lúc 27/12/2026 17:50:00.",
                output="=== Done 1 ===",
                returncode=0,
            )
            second_result = dashboard.BackupRunResult(
                ok=False,
                message="Sao lưu thất bại (mã thoát 1).",
                output="ERROR: rclone failed",
                returncode=1,
            )
            try:
                with mock.patch(
                    "ui.dashboard._run_backup_script",
                    side_effect=[first_result, second_result],
                ) as mocked_run:
                    app = AppTest.from_file(str(app_path), default_timeout=30).run()
                    app.session_state["main_tabs"] = "Tổng quan"
                    app.run()

                    next(
                        element
                        for element in app.button
                        if element.key == "run_backup_button"
                    ).click()
                    app.run()
                    self.assertFalse(app.exception)
                    self.assertEqual(mocked_run.call_count, 1)
                    self.assertEqual(
                        [element.value for element in app.success],
                        [first_result.message],
                    )
                    self.assertTrue(
                        any("=== Done 1 ===" in element.value for element in app.code)
                    )

                    next(
                        element
                        for element in app.button
                        if element.key == "run_backup_button"
                    ).click()
                    app.run()
                    self.assertFalse(app.exception)
                    self.assertEqual(mocked_run.call_count, 2)
                    self.assertEqual(
                        [element.value for element in app.error],
                        [second_result.message],
                    )
                    self.assertTrue(
                        any(
                            "ERROR: rclone failed" in element.value
                            for element in app.code
                        )
                    )
            finally:
                gc.collect()
                if previous_database_path is None:
                    os.environ.pop("INVENTORY_SQLITE_PATH", None)
                else:
                    os.environ["INVENTORY_SQLITE_PATH"] = previous_database_path


if __name__ == "__main__":
    unittest.main()
