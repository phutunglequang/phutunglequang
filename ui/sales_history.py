from __future__ import annotations

import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from inventory import SQLiteInventoryCache
from sales import SaleRecord, SaleLineRequest, SQLiteSalesRepository
from ui.common import _format_local_timestamp, _format_vnd, _parse_vnd
from ui.constants import TIMEZONE_NAME

def _clear_sale_edit_state(sale_id: str) -> None:
    line_skus = [
        *st.session_state.get(f"sale_edit_skus_{sale_id}", []),
        *st.session_state.get(f"sale_edit_added_skus_{sale_id}", []),
    ]
    for sku in line_skus:
        for field in ("quantity", "price", "remove"):
            st.session_state.pop(f"sale_edit_{field}_{sale_id}_{sku}", None)
    for field in (
        "skus",
        "added_skus",
        "customer",
        "payment_method",
        "payment_status",
        "date",
        "error",
        "confirm_delete",
    ):
        st.session_state.pop(f"sale_edit_{field}_{sale_id}", None)
    if st.session_state.get("active_sale_edit_id") == sale_id:
        st.session_state.pop("active_sale_edit_id", None)


def _start_sale_edit(
    sale: SaleRecord,
    sales: SQLiteSalesRepository,
) -> None:
    active_sale_id = st.session_state.get("active_sale_edit_id")
    if active_sale_id:
        _clear_sale_edit_state(str(active_sale_id))
    _clear_sale_edit_state(sale.sale_id)

    lines = sales.sale_lines(sale.sale_id)
    st.session_state["active_sale_edit_id"] = sale.sale_id
    st.session_state[f"sale_edit_skus_{sale.sale_id}"] = [
        line.sku for line in lines
    ]
    st.session_state[f"sale_edit_added_skus_{sale.sale_id}"] = []
    st.session_state[f"sale_edit_customer_{sale.sale_id}"] = sale.customer_id or ""
    st.session_state[f"sale_edit_payment_method_{sale.sale_id}"] = sale.payment_method
    st.session_state[f"sale_edit_payment_status_{sale.sale_id}"] = sale.payment_status
    st.session_state[f"sale_edit_date_{sale.sale_id}"] = (
        datetime.fromisoformat(sale.sold_at)
        .astimezone(ZoneInfo(TIMEZONE_NAME))
        .date()
        if sale.sold_at
        else datetime.now(ZoneInfo(TIMEZONE_NAME)).date()
    )
    for line in lines:
        st.session_state[f"sale_edit_quantity_{sale.sale_id}_{line.sku}"] = line.quantity
        st.session_state[f"sale_edit_price_{sale.sale_id}_{line.sku}"] = _format_vnd(
            line.unit_price_vnd
        )
        st.session_state[f"sale_edit_remove_{sale.sale_id}_{line.sku}"] = False


def _cancel_sale_edit(sale_id: str) -> None:
    _clear_sale_edit_state(sale_id)


def _request_delete_sale(sale_id: str) -> None:
    st.session_state[f"sale_edit_confirm_delete_{sale_id}"] = True


def _abort_delete_sale(sale_id: str) -> None:
    st.session_state.pop(f"sale_edit_confirm_delete_{sale_id}", None)


def _delete_sale(sale_id: str, sales: SQLiteSalesRepository) -> None:
    try:
        sales.delete_sale(sale_id)
    except (ValueError, sqlite3.Error) as exc:
        st.session_state[f"sale_edit_error_{sale_id}"] = str(exc)
        return
    st.session_state["sale_delete_success"] = (
        f"Đã xóa đơn {sale_id[:8]} và hoàn lại tồn kho."
    )
    _clear_sale_edit_state(sale_id)


def _mark_sale_paid(sales: SQLiteSalesRepository, sale_id: str) -> None:
    try:
        sales.mark_sale_paid(sale_id)
    except (ValueError, sqlite3.Error) as exc:
        st.session_state[f"sale_paid_error_{sale_id}"] = str(exc)
        return
    st.session_state["sale_paid_success"] = f"Đơn {sale_id[:8]} đã được đánh dấu thanh toán."


def _save_sale_edit(
    sale: SaleRecord,
    sales: SQLiteSalesRepository,
    inventory: SQLiteInventoryCache,
) -> None:
    sale_id = sale.sale_id
    try:
        lines: list[SaleLineRequest] = []
        for sku in st.session_state.get(f"sale_edit_skus_{sale_id}", []):
            if st.session_state.get(f"sale_edit_remove_{sale_id}_{sku}", False):
                continue
            quantity = int(
                st.session_state[f"sale_edit_quantity_{sale_id}_{sku}"]
            )
            price = _parse_vnd(
                str(st.session_state.get(f"sale_edit_price_{sale_id}_{sku}", "")),
                f"Giá bán của {sku}",
            )
            if not price.is_integer():
                raise ValueError(f"Giá bán của {sku} phải là số nguyên VND.")
            lines.append(
                SaleLineRequest(
                    sku=sku,
                    quantity=quantity,
                    unit_price_vnd=int(price),
                )
            )

        for sku in st.session_state.get(f"sale_edit_added_skus_{sale_id}", []):
            quantity = int(
                st.session_state[f"sale_edit_quantity_{sale_id}_{sku}"]
            )
            price = _parse_vnd(
                str(st.session_state.get(f"sale_edit_price_{sale_id}_{sku}", "")),
                f"Giá bán của {sku}",
            )
            if not price.is_integer():
                raise ValueError(f"Giá bán của {sku} phải là số nguyên VND.")
            lines.append(
                SaleLineRequest(
                    sku=sku,
                    quantity=quantity,
                    unit_price_vnd=int(price),
                )
            )

        customer_selection = str(
            st.session_state.get(f"sale_edit_customer_{sale_id}", "") or ""
        ).strip()
        customer_ids = {
            customer.customer_id
            for customer in sales.list_customers(active_only=False)
        }
        customer_id = customer_selection if customer_selection in customer_ids else None
        customer_name = customer_selection if customer_selection and not customer_id else None
        sales.update_sale(
            sale_id,
            lines,
            customer_id=customer_id,
            customer_name=customer_name,
            payment_method=str(
                st.session_state[f"sale_edit_payment_method_{sale_id}"]
            ),
            payment_status=str(
                st.session_state[f"sale_edit_payment_status_{sale_id}"]
            ),
            sale_date=st.session_state[f"sale_edit_date_{sale_id}"],
        )
    except (ValueError, sqlite3.Error) as exc:
        st.session_state[f"sale_edit_error_{sale_id}"] = str(exc)
        return

    st.session_state["sale_edit_success"] = f"Đã cập nhật đơn {sale_id[:8]}."
    _clear_sale_edit_state(sale_id)


def _render_sale_editor(
    sale: SaleRecord,
    sales: SQLiteSalesRepository,
    inventory: SQLiteInventoryCache,
) -> None:
    sale_id = sale.sale_id
    lines = sales.sale_lines(sale_id)
    original_skus = {line.sku for line in lines}
    inventory_items = inventory.list_items()
    item_by_sku = {item.sku: item for item in inventory_items}

    st.markdown("**Chỉnh sửa chi tiết đơn hàng**")
    for line in lines:
        name = line.name
        st.markdown(f"**{name}** · {line.sku}")
        quantity_column, price_column, remove_column = st.columns([1, 2, 1])
        quantity_key = f"sale_edit_quantity_{sale_id}_{line.sku}"
        price_key = f"sale_edit_price_{sale_id}_{line.sku}"
        remove_key = f"sale_edit_remove_{sale_id}_{line.sku}"
        with quantity_column:
            st.number_input(
                "Số lượng",
                min_value=1,
                step=1,
                key=quantity_key,
            )
        with price_column:
            st.text_input("Đơn giá (VND)", key=price_key)
        with remove_column:
            st.checkbox("Xóa dòng", key=remove_key)

    added_skus_key = f"sale_edit_added_skus_{sale_id}"
    available_items = [
        item for item in inventory_items if item.sku not in original_skus
    ]
    with st.container():
        st.multiselect(
            "Thêm mặt hàng vào đơn",
            options=[item.sku for item in available_items],
            format_func=lambda sku: f"{item_by_sku[sku].name} · {sku}",
            key=added_skus_key,
        )
    for sku in st.session_state.get(added_skus_key, []):
        item = item_by_sku[sku]
        quantity_key = f"sale_edit_quantity_{sale_id}_{sku}"
        price_key = f"sale_edit_price_{sale_id}_{sku}"
        st.session_state.setdefault(quantity_key, 1)
        st.session_state.setdefault(price_key, _format_vnd(item.sale_price))
        st.markdown(f"**{item.name}** · {sku}")
        quantity_column, price_column = st.columns([1, 2])
        with quantity_column:
            st.number_input(
                "Số lượng",
                min_value=1,
                step=1,
                key=quantity_key,
            )
        with price_column:
            st.text_input("Đơn giá (VND)", key=price_key)

    customers = sales.list_customers(active_only=False)
    customer_by_id = {customer.customer_id: customer for customer in customers}
    customer_key = f"sale_edit_customer_{sale_id}"
    payment_key = f"sale_edit_payment_method_{sale_id}"
    payment_status_key = f"sale_edit_payment_status_{sale_id}"
    st.date_input("Ngày đơn hàng", key=f"sale_edit_date_{sale_id}")
    customer_column, payment_column, payment_status_column = st.columns(3)
    with customer_column:
        st.selectbox(
            "Khách hàng",
            options=[""] + list(customer_by_id),
            format_func=lambda customer_id: (
                "Khách lẻ"
                if not customer_id
                else customer_by_id[customer_id].name
                if customer_id in customer_by_id
                else customer_id
            ),
            key=customer_key,
            accept_new_options=True,
        )
    with payment_column:
        st.selectbox(
            "Hình thức thanh toán",
            options=["cash", "bank_transfer"],
            format_func=lambda value: (
                "Tiền mặt" if value == "cash" else "Chuyển khoản"
            ),
            key=payment_key,
        )
    with payment_status_column:
        st.selectbox(
            "Trạng thái thanh toán",
            options=["paid", "unpaid"],
            format_func=lambda value: (
                "Đã thanh toán" if value == "paid" else "Chưa thanh toán"
            ),
            key=payment_status_key,
        )

    if error := st.session_state.get(f"sale_edit_error_{sale_id}"):
        st.error(error)
    save_column, cancel_column, delete_column = st.columns(3)
    with save_column:
        st.button(
            "Lưu thay đổi",
            type="primary",
            key=f"save_sale_edit_{sale_id}",
            on_click=_save_sale_edit,
            args=(sale, sales, inventory),
            width="stretch",
        )
    with cancel_column:
        st.button(
            "Hủy chỉnh sửa",
            key=f"cancel_sale_edit_{sale_id}",
            on_click=_cancel_sale_edit,
            args=(sale_id,),
            width="stretch",
        )
    with delete_column:
        st.button(
            "Xóa đơn hàng",
            key=f"request_delete_sale_{sale_id}",
            on_click=_request_delete_sale,
            args=(sale_id,),
            width="stretch",
        )
    if st.session_state.get(f"sale_edit_confirm_delete_{sale_id}", False):
        st.warning(
            "Xác nhận xóa đơn hàng này? Tồn kho sẽ được hoàn lại tương ứng."
        )
        confirm_column, abort_column = st.columns(2)
        with confirm_column:
            st.button(
                "Xác nhận xóa",
                type="primary",
                key=f"confirm_delete_sale_{sale_id}",
                on_click=_delete_sale,
                args=(sale_id, sales),
                width="stretch",
            )
        with abort_column:
            st.button(
                "Không xóa",
                key=f"abort_delete_sale_{sale_id}",
                on_click=_abort_delete_sale,
                args=(sale_id,),
                width="stretch",
            )


def _style_history_row(row: pd.Series) -> list[str]:
    if row.get("Trạng thái") == "Chưa thanh toán":
        return ["background-color: rgba(239, 68, 68, 0.14)"] * len(row)
    return [""] * len(row)


def _render_sales_history(
    sales: SQLiteSalesRepository,
    inventory: SQLiteInventoryCache,
    show_profit: bool,
) -> None:
    if success := st.session_state.pop("sale_edit_success", None):
        st.success(success)
    if success := st.session_state.pop("sale_paid_success", None):
        st.success(success)
    if success := st.session_state.pop("sale_delete_success", None):
        st.success(success)
    st.markdown(
        """
        <style>
        [class*="st-key-history_sale_unpaid_"] [data-testid="stExpander"] > details {
            background-color: rgba(239, 68, 68, 0.10);
            border-color: rgba(239, 68, 68, 0.35);
            border-radius: 0.5rem;
        }
        [class*="st-key-history_sale_unpaid_"] [data-testid="stExpander"] > details > summary {
            background-color: rgba(239, 68, 68, 0.12);
        }
        [class*="st-key-save_sale_edit_"] button {
            background-color: #dcfce7;
            border-color: #86efac;
            color: #166534;
        }
        [class*="st-key-save_sale_edit_"] button:hover {
            background-color: #bbf7d0;
            border-color: #4ade80;
            color: #14532d;
        }
        [class*="st-key-save_sale_edit_"] button p {
            color: #166534;
        }
        [class*="st-key-save_sale_edit_"] button:hover p {
            color: #14532d;
        }
        [class*="st-key-request_delete_sale_"] button,
        [class*="st-key-confirm_delete_sale_"] button {
            background-color: #fee2e2;
            border-color: #fca5a5;
            color: #991b1b;
        }
        [class*="st-key-request_delete_sale_"] button:hover,
        [class*="st-key-confirm_delete_sale_"] button:hover {
            background-color: #fecaca;
            border-color: #f87171;
            color: #7f1d1d;
        }
        [class*="st-key-request_delete_sale_"] button p,
        [class*="st-key-confirm_delete_sale_"] button p {
            color: #991b1b;
        }
        [class*="st-key-request_delete_sale_"] button:hover p,
        [class*="st-key-confirm_delete_sale_"] button:hover p {
            color: #7f1d1d;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    payment_filter = st.selectbox(
        "Lọc hình thức thanh toán",
        ["all", "cash", "bank_transfer"],
        format_func=lambda value: {
            "all": "Tất cả",
            "cash": "Tiền mặt",
            "bank_transfer": "Chuyển khoản",
        }[value],
        key="history_payment_filter",
    )
    payment_status_filter = st.selectbox(
        "Lọc trạng thái thanh toán",
        ["all", "paid", "unpaid"],
        format_func=lambda value: {
            "all": "Tất cả",
            "paid": "Đã thanh toán",
            "unpaid": "Chưa thanh toán",
        }[value],
        key="history_payment_status_filter",
    )
    records = sales.list_sales(
        payment_method=payment_filter,
        payment_status=payment_status_filter,
    )
    if not records:
        st.info("Chưa có đơn hàng nào được ghi nhận.")
        return
    rows = []
    for sale in records:
        row = {
            "Mã đơn": sale.sale_id[:8],
            "Thời gian": _format_local_timestamp(sale.sold_at),
            "Khách hàng": sale.customer_name,
            "Thanh toán": (
                "Tiền mặt"
                if sale.payment_method == "cash"
                else "Chuyển khoản"
            ),
            "Trạng thái": (
                "Đã thanh toán"
                if sale.payment_status == "paid"
                else "Chưa thanh toán"
            ),
            "Số dòng hàng": sale.line_count,
            "Doanh thu": f"{_format_vnd(sale.total_vnd)} đ",
        }
        if show_profit:
            row["Lợi nhuận"] = f"{_format_vnd(sale.profit_vnd)} đ"
        rows.append(row)
    history_dataframe = pd.DataFrame(rows)
    st.dataframe(
        history_dataframe.style.apply(_style_history_row, axis=1),
        hide_index=True,
    )

    for sale in records:
        time_label = _format_local_timestamp(sale.sold_at)
        is_editing = st.session_state.get("active_sale_edit_id") == sale.sale_id
        container_key = (
            f"history_sale_unpaid_{sale.sale_id}"
            if sale.payment_status == "unpaid"
            else None
        )
        with st.container(key=container_key):
            with st.expander(
                f"{time_label} · {sale.sale_id[:8]} · {sale.customer_name} · "
                f"{_format_vnd(sale.total_vnd)} đ",
                expanded=is_editing,
            ):
                if is_editing:
                    _render_sale_editor(sale, sales, inventory)
                else:
                    for line in sales.sale_lines(sale.sale_id):
                        st.write(
                            f"{line.name} · {line.sku} — {line.quantity} × "
                            f"{_format_vnd(line.unit_price_vnd)} đ = "
                            f"{_format_vnd(line.line_total_vnd)} đ"
                        )
                        if show_profit:
                            st.caption(
                                f"Lợi nhuận dòng hàng: {_format_vnd(line.profit_vnd)} đ"
                            )
                    if show_profit:
                        st.write(f"**Lợi nhuận đơn:** {_format_vnd(sale.profit_vnd)} đ")
                    status_column, edit_column = st.columns(2)
                    with status_column:
                        if sale.payment_status == "unpaid":
                            st.warning("Chưa thanh toán")
                            st.button(
                                "Xác nhận đã thanh toán",
                                type="primary",
                                key=f"mark_sale_paid_{sale.sale_id}",
                                on_click=_mark_sale_paid,
                                args=(sales, sale.sale_id),
                            )
                        else:
                            st.success("Đã thanh toán")
                    with edit_column:
                        st.button(
                            "Chỉnh sửa đơn",
                            key=f"edit_sale_{sale.sale_id}",
                            on_click=_start_sale_edit,
                            args=(sale, sales),
                        )
