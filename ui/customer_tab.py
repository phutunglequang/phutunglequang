from __future__ import annotations

import sqlite3

import streamlit as st

from sales import SQLiteSalesRepository

def _render_customer_management(sales: SQLiteSalesRepository) -> None:
    if success := st.session_state.pop("customer_success", None):
        st.success(success)
    with st.form("customer_form", clear_on_submit=True):
        name = st.text_input("Tên khách hàng *", key="customer_name")
        phone = st.text_input("Số điện thoại", key="customer_phone")
        loyalty_tier = st.text_input(
            "Hạng thân thiết",
            placeholder="Thân thiết, VIP...",
            key="customer_loyalty_tier",
        )
        notes = st.text_area("Ghi chú khách hàng", key="customer_notes")
        submitted = st.form_submit_button("Thêm khách hàng", type="primary")
    if submitted:
        try:
            customer = sales.create_customer(name, phone, loyalty_tier, notes)
        except ValueError as exc:
            st.error(str(exc))
        except sqlite3.Error as exc:
            st.error(f"Không thể lưu khách hàng: {exc}")
        else:
            st.session_state["customer_success"] = f"Đã thêm khách hàng {customer.name}."
            st.rerun()

    customers = sales.list_customers(active_only=False)
    if not customers:
        st.info("Danh sách khách hàng đang trống.")
        return
    st.dataframe(
        [
            {
                "Tên khách hàng": customer.name,
                "Điện thoại": customer.phone or "",
                "Hạng thân thiết": customer.loyalty_tier,
                "Ghi chú": customer.notes,
                "Trạng thái": "Đang hoạt động" if customer.active else "Ngừng hoạt động",
            }
            for customer in customers
        ],
        hide_index=True,
    )
