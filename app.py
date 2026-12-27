from __future__ import annotations

import sqlite3

import streamlit as st

from sales import SQLiteSalesRepository
from ui.bulk_edit_tab import _render_bulk_edit_tab
from ui.common import _show_database_error, get_database
from ui.constants import APP_NAME, PAGE_TITLE, TAB_INTAKE, TAB_LABELS
from ui.customer_tab import _render_customer_management
from ui.dashboard import _render_store_dashboard
from ui.intake_tab import _render_intake_tab
from ui.inventory_tab import _render_inventory_tab
from ui.sales_entry import _render_sale_entry
from ui.sales_history import _render_sales_history


def main() -> None:
    st.set_page_config(page_title=APP_NAME, page_icon="\U0001F697", layout="wide")
    # st.title(PAGE_TITLE)
    if "intake_success" in st.session_state:
        st.success(st.session_state.pop("intake_success"))

    try:
        database = get_database()
        sales_repository = SQLiteSalesRepository(database.path)
    except sqlite3.Error as exc:
        _show_database_error(exc)
        st.stop()

    if st.session_state.get("scroll_to_intake_queue", False):
        st.session_state["main_tabs"] = TAB_INTAKE

    (
        tab_search,
        tab_sale,
        tab_history,
        tab_customers,
        tab_intake,
        tab_bulk_edit,
        tab_overview,
    ) = st.tabs(TAB_LABELS, key="main_tabs", on_change="rerun")

    with tab_overview:
        show_profit = _render_store_dashboard(sales_repository)
    with tab_sale:
        _render_sale_entry(database, sales_repository)
    with tab_history:
        _render_sales_history(sales_repository, database, show_profit)
    with tab_customers:
        _render_customer_management(sales_repository)
    with tab_search:
        _render_inventory_tab(database, sales_repository)
    with tab_intake:
        _render_intake_tab(database)
    with tab_bulk_edit:
        _render_bulk_edit_tab(database)


if __name__ == "__main__":
    main()
