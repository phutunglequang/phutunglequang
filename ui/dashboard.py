from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import streamlit as st

from inventory import SQLiteInventoryCache
from sales import SQLiteSalesRepository
from ui.common import _format_vnd
from ui.constants import DASHBOARD_HEADING, TIMEZONE_NAME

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


def _render_store_dashboard(sales: SQLiteSalesRepository) -> bool:
    inventory = SQLiteInventoryCache(sales.path)
    local_now = datetime.now(ZoneInfo(TIMEZONE_NAME))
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
    today_revenue, _ = sales.monthly_totals(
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
    show_profit = st.checkbox("Hiện lợi nhuận", value=False, key="show_store_profit")
    show_capital = st.checkbox("Hiện số tiền vốn", value=False, key="show_store_capital")
    metric_values = [
        ("Doanh thu tháng", f"{_format_vnd(revenue)} đ"),
        ("Doanh thu hôm nay", f"{_format_vnd(today_revenue)} đ"),
        ("Tổng số mã hàng", f"{item_count:,}".replace(",", " ")),
    ]
    if show_profit:
        metric_values.append(("Lợi nhuận tháng", f"{_format_vnd(profit)} đ"))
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
    return show_profit
