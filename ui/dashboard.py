from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import streamlit as st

from sales import SQLiteSalesRepository
from ui.common import _format_vnd
from ui.constants import DASHBOARD_HEADING, TIMEZONE_NAME

def _current_month_bounds() -> tuple[datetime, str, str]:
    local_now = datetime.now(ZoneInfo(TIMEZONE_NAME))
    month_start = datetime(
        local_now.year,
        local_now.month,
        1,
        tzinfo=local_now.tzinfo,
    )
    next_month_start = (
        datetime(local_now.year + 1, 1, 1, tzinfo=local_now.tzinfo)
        if local_now.month == 12
        else datetime(local_now.year, local_now.month + 1, 1, tzinfo=local_now.tzinfo)
    )
    return (
        local_now,
        month_start.astimezone(timezone.utc).isoformat(timespec="seconds"),
        next_month_start.astimezone(timezone.utc).isoformat(timespec="seconds"),
    )


def _render_store_dashboard(sales: SQLiteSalesRepository) -> bool:
    local_now, month_start, next_month_start = _current_month_bounds()
    st.subheader(f"{DASHBOARD_HEADING} · {local_now.strftime('%m/%Y')}")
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
    daily_totals = sales.daily_revenue(
        month_start,
        next_month_start,
        payment_filter,
    )
    show_profit = st.checkbox("Hiện lợi nhuận", value=False, key="show_store_profit")
    metrics = st.columns(2 if show_profit else 1)
    with metrics[0]:
        st.metric("Doanh thu tháng", f"{_format_vnd(revenue)} đ")
    if show_profit:
        with metrics[1]:
            st.metric("Lợi nhuận tháng", f"{_format_vnd(profit)} đ")

    chart_data = [
        {
            "Ngày": f"{day:02d}",
            "Doanh thu": daily_totals.get(
                datetime(local_now.year, local_now.month, day).date().isoformat(),
                0,
            ),
        }
        for day in range(1, local_now.day + 1)
    ]
    st.caption("Doanh thu theo ngày trong tháng")
    st.line_chart(chart_data, x="Ngày", y="Doanh thu", height=180)
    return show_profit
