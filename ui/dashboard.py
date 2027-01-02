from __future__ import annotations

import calendar
import shutil
import subprocess
import threading
from copy import copy
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

import streamlit as st
from openpyxl import load_workbook

from config import PROJECT_ROOT
from inventory import SQLiteInventoryCache
from sales import SQLiteSalesRepository
from ui.common import _format_vnd
from ui.constants import DASHBOARD_HEADING, TIMEZONE_NAME

DEFAULT_BACKUP_SCRIPT = PROJECT_ROOT / "scripts" / "backup.sh"
DEFAULT_BACKUP_TIMEOUT_SECONDS = 300
_BACKUP_LOCK = threading.Lock()


@dataclass(frozen=True)
class BackupRunResult:
    ok: bool
    message: str
    output: str = ""
    returncode: int | None = None
    ran_at: str = ""


def _coerce_output_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _join_process_output(
    stdout: str | bytes | None,
    stderr: str | bytes | None,
) -> str:
    return "\n".join(
        text.strip()
        for text in (_coerce_output_text(stdout), _coerce_output_text(stderr))
        if text.strip()
    )


def _run_backup_script(
    script_path: Path = DEFAULT_BACKUP_SCRIPT,
    *,
    timeout_seconds: int = DEFAULT_BACKUP_TIMEOUT_SECONDS,
) -> BackupRunResult:
    ran_at = datetime.now(ZoneInfo(TIMEZONE_NAME)).strftime("%d/%m/%Y %H:%M:%S")
    if not script_path.is_file():
        return BackupRunResult(
            ok=False,
            message=f"Không tìm thấy script sao lưu: {script_path}",
            ran_at=ran_at,
        )
    bash_path = shutil.which("bash")
    if bash_path is None:
        return BackupRunResult(
            ok=False,
            message="Không tìm thấy `bash` trên máy để chạy scripts/backup.sh.",
            ran_at=ran_at,
        )
    if not _BACKUP_LOCK.acquire(blocking=False):
        return BackupRunResult(
            ok=False,
            message="Đang có một tiến trình sao lưu khác đang chạy. Vui lòng chờ hoàn tất.",
            ran_at=ran_at,
        )
    try:
        completed = subprocess.run(
            [bash_path, str(script_path)],
            cwd=str(script_path.parent.parent),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return BackupRunResult(
            ok=False,
            message=f"Sao lưu quá thời gian chờ ({timeout_seconds} giây).",
            output=_join_process_output(exc.stdout, exc.stderr),
            ran_at=ran_at,
        )
    except OSError as exc:
        return BackupRunResult(
            ok=False,
            message=f"Không thể chạy scripts/backup.sh: {exc}",
            ran_at=ran_at,
        )
    finally:
        _BACKUP_LOCK.release()

    output = _join_process_output(completed.stdout, completed.stderr)
    if completed.returncode == 0:
        return BackupRunResult(
            ok=True,
            message=f"Sao lưu hoàn tất lúc {ran_at}.",
            output=output,
            returncode=0,
            ran_at=ran_at,
        )
    return BackupRunResult(
        ok=False,
        message=f"Sao lưu thất bại (mã thoát {completed.returncode}).",
        output=output,
        returncode=completed.returncode,
        ran_at=ran_at,
    )


def _render_backup_section() -> None:
    st.divider()
    st.subheader("Sao lưu dữ liệu")
    st.caption(
        "Chạy `scripts/backup.sh` để sao lưu cơ sở dữ liệu SQLite và ảnh sản phẩm."
    )
    if st.button("Chạy sao lưu", key="run_backup_button"):
        with st.spinner("Đang chạy sao lưu..."):
            result = _run_backup_script()
        st.session_state["last_backup_result"] = {
            "ok": result.ok,
            "message": result.message,
            "output": result.output,
        }
    last_result = st.session_state.get("last_backup_result")
    if isinstance(last_result, dict):
        if last_result.get("ok"):
            st.success(last_result["message"])
        else:
            st.error(last_result["message"])
        output = last_result.get("output")
        if output:
            with st.expander(
                "Xem chi tiết log sao lưu",
                expanded=not last_result.get("ok"),
            ):
                st.code(output, language="text")

def _month_bounds(selected_month: date) -> tuple[str, str]:
    local_timezone = ZoneInfo(TIMEZONE_NAME)
    month_start = datetime(
        selected_month.year,
        selected_month.month,
        1,
        tzinfo=local_timezone,
    )
    next_month_start = (
        datetime(selected_month.year + 1, 1, 1, tzinfo=local_timezone)
        if selected_month.month == 12
        else datetime(
            selected_month.year,
            selected_month.month + 1,
            1,
            tzinfo=local_timezone,
        )
    )
    return (
        month_start.astimezone(timezone.utc).isoformat(timespec="seconds"),
        next_month_start.astimezone(timezone.utc).isoformat(timespec="seconds"),
    )


def _day_bounds(selected_day: date) -> tuple[str, str]:
    local_timezone = ZoneInfo(TIMEZONE_NAME)
    next_day = selected_day + timedelta(days=1)
    day_start = datetime(
        selected_day.year,
        selected_day.month,
        selected_day.day,
        tzinfo=local_timezone,
    )
    next_day_start = datetime(
        next_day.year,
        next_day.month,
        next_day.day,
        tzinfo=local_timezone,
    )
    return (
        day_start.astimezone(timezone.utc).isoformat(timespec="seconds"),
        next_day_start.astimezone(timezone.utc).isoformat(timespec="seconds"),
    )


def _year_bounds(selected_year: int) -> tuple[str, str]:
    local_timezone = ZoneInfo(TIMEZONE_NAME)
    year_start = datetime(selected_year, 1, 1, tzinfo=local_timezone)
    next_year_start = datetime(selected_year + 1, 1, 1, tzinfo=local_timezone)
    return (
        year_start.astimezone(timezone.utc).isoformat(timespec="seconds"),
        next_year_start.astimezone(timezone.utc).isoformat(timespec="seconds"),
    )


def _build_tax_report_workbook(
    sales: SQLiteSalesRepository,
    selected_year: int,
    template_path: Path = PROJECT_ROOT / "docs" / "SO_SACH_THEO_TT_152.xlsx",
) -> bytes:
    start, end = _year_bounds(selected_year)
    records = sales.list_sales(limit=None, start=start, end=end)
    workbook = load_workbook(template_path)
    sheet = workbook["S1a"]

    for merged_range in ("A5:C5", "A6:C6", "A7:C7"):
        sheet.unmerge_cells(merged_range)
        sheet.merge_cells(merged_range.replace(":C", ":D"))
    sheet["A7"] = f"Kỳ kê khai: Năm {selected_year}"
    sheet["D9"] = "Hình thức thanh toán"
    sheet["D10"] = "D"
    sheet.column_dimensions["D"].width = 24

    first_data_row = 11
    template_data_rows = 7
    additional_rows = max(0, len(records) - template_data_rows)
    if additional_rows:
        sheet.insert_rows(18, additional_rows)
    total_row = 18 + additional_rows
    for row in range(9, total_row + 1):
        sheet.cell(row, 4)._style = copy(sheet.cell(row, 3)._style)
    for row in range(18, total_row):
        for column in range(1, 4):
            sheet.cell(row, column)._style = copy(sheet.cell(17, column)._style)
        sheet.cell(row, 4)._style = copy(sheet.cell(17, 3)._style)
        sheet.row_dimensions[row].height = sheet.row_dimensions[17].height

    for row, sale in enumerate(records, start=first_data_row):
        sold_at = datetime.fromisoformat(sale.sold_at).astimezone(
            ZoneInfo(TIMEZONE_NAME)
        )
        lines = sales.sale_lines(sale.sale_id)
        details = "; ".join(f"{line.name} x {line.quantity}" for line in lines)
        sheet.cell(row, 1, sold_at.date())
        sheet.cell(row, 1).number_format = "dd/mm/yyyy"
        sheet.cell(row, 2, f"Bán hàng: {details}" if details else "Bán hàng")
        sheet.cell(row, 3, sale.total_vnd)
        sheet.cell(row, 3).number_format = "#,##0"
        sheet.cell(
            row,
            4,
            "Tiền mặt" if sale.payment_method == "cash" else "Chuyển khoản",
        )
    sheet.cell(total_row, 2, "Tổng cộng")
    sheet.cell(total_row, 3, sum(sale.total_vnd for sale in records))
    sheet.cell(total_row, 3).number_format = "#,##0"
    sheet.print_area = f"A1:D{sheet.max_row}"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True

    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def _render_store_dashboard(sales: SQLiteSalesRepository) -> bool:
    inventory = SQLiteInventoryCache(sales.path)
    local_now = datetime.now(ZoneInfo(TIMEZONE_NAME))
    report_date_column, payment_filter_column = st.columns(2)
    with report_date_column:
        selected_date = st.date_input(
            "Tháng báo cáo",
            value=local_now.date(),
            max_value=local_now.date(),
            format="DD/MM/YYYY",
            key="dashboard_month",
        )
    month_start, next_month_start = _month_bounds(selected_date)
    st.subheader(f"{DASHBOARD_HEADING} · {selected_date.strftime('%m/%Y')}")
    st.caption("Chọn một ngày trong tháng cần xem; báo cáo sẽ tính toàn bộ tháng đó.")
    with payment_filter_column:
        payment_filter = st.selectbox(
            "Hình thức thanh toán",
            ["all", "cash", "bank_transfer"],
            format_func=lambda value: {
                "all": "Tất cả",
                "cash": "Tiền mặt",
                "bank_transfer": "Chuyển khoản",
            }[value],
            key="dashboard_payment_filter",
        )
    revenue, profit = sales.monthly_totals(
        month_start,
        next_month_start,
        payment_filter,
    )
    today_start, next_day_start = _day_bounds(local_now.date())
    today_revenue, today_profit = sales.monthly_totals(
        today_start,
        next_day_start,
        payment_filter,
    )
    daily_totals = sales.daily_revenue(
        month_start,
        next_month_start,
        payment_filter,
    )
    item_count, stock_capital = inventory.stock_summary()
    profit_column, capital_column = st.columns(2)
    with profit_column:
        show_profit = st.checkbox("Hiện lợi nhuận", value=False, key="show_store_profit")
    with capital_column:
        show_capital = st.checkbox("Hiện số tiền vốn", value=False, key="show_store_capital")
    metric_values = [
        ("Doanh thu tháng", f"{_format_vnd(revenue)} đ"),
        ("Doanh thu hôm nay", f"{_format_vnd(today_revenue)} đ"),
        ("Tổng số mã hàng", f"{item_count:,}".replace(",", " ")),
    ]
    if show_profit:
        metric_values.append(("Lợi nhuận tháng", f"{_format_vnd(profit)} đ"))
        metric_values.append(("Lợi nhuận hôm nay", f"{_format_vnd(today_profit)} đ"))
    if show_capital:
        metric_values.append(("Tổng tiền vốn", f"{_format_vnd(stock_capital)} đ"))

    metrics = st.columns(len(metric_values))
    for column, (label, value) in zip(metrics, metric_values):
        with column:
            st.metric(label, value)

    days_in_month = calendar.monthrange(selected_date.year, selected_date.month)[1]
    last_day = (
        min(days_in_month, local_now.day)
        if (selected_date.year, selected_date.month) == (local_now.year, local_now.month)
        else days_in_month
    )
    chart_data = [
        {
            "Ngày": f"{day:02d}",
            "Doanh thu": daily_totals.get(
                date(selected_date.year, selected_date.month, day).isoformat(),
                0,
            ),
        }
        for day in range(1, last_day + 1)
    ]
    st.caption(f"Doanh thu theo ngày trong tháng {selected_date.strftime('%m/%Y')}")
    st.line_chart(chart_data, x="Ngày", y="Doanh thu", height=180)
    st.divider()
    st.subheader("Báo cáo thuế")
    tax_year = st.number_input(
        "Năm báo cáo thuế",
        min_value=2000,
        max_value=local_now.year,
        value=local_now.year,
        step=1,
        key="dashboard_tax_year",
    )
    st.caption(
        "Xuất sổ chi tiết doanh thu theo mẫu S1a; báo cáo gồm các đơn hàng "
        "hoàn tất trong năm đã chọn."
    )
    st.download_button(
        "Tải báo cáo thuế Excel",
        data=lambda: _build_tax_report_workbook(sales, int(tax_year)),
        file_name=f"bao_cao_thue_S1a_{tax_year}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key="download_tax_report",
    )
    _render_backup_section()
    return show_profit
