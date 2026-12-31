from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from inventory import InventoryItem, SQLiteInventoryCache
from sales import SaleLineRequest, SQLiteSalesRepository
from ui.common import _format_vnd, _parse_vnd
from ui.constants import INVOICE_HEADING, TAB_SALE, TAB_SEARCH, TIMEZONE_NAME

def _remove_sale_cart_item(sku: str) -> None:
    cart = list(st.session_state.get("sale_cart_skus", []))
    st.session_state["sale_cart_skus"] = [item_sku for item_sku in cart if item_sku != sku]
    st.session_state.pop(f"sale_name_{sku}", None)
    st.session_state.pop(f"sale_quantity_{sku}", None)
    st.session_state.pop(f"sale_price_{sku}", None)


def _add_sale_cart_item(item: InventoryItem) -> None:
    cart = list(st.session_state.get("sale_cart_skus", []))
    quantity_key = f"sale_quantity_{item.sku}"
    if item.sku in cart:
        quantity = int(st.session_state.get(quantity_key, 1))
        if quantity >= item.quantity:
            st.session_state["sale_error"] = (
                f"Đã đạt số lượng tồn kho tối đa của {item.sku}."
            )
            return
        st.session_state[quantity_key] = quantity + 1
    else:
        if item.quantity <= 0:
            st.session_state["sale_error"] = f"Mã {item.sku} đã hết hàng."
            return
        st.session_state["sale_cart_skus"] = [*cart, item.sku]
        st.session_state[f"sale_name_{item.sku}"] = item.name
        st.session_state[quantity_key] = 1
        st.session_state[f"sale_price_{item.sku}"] = _format_vnd(item.sale_price)
    st.session_state["sale_cart_notice"] = f"Đã thêm {item.name} vào đơn hàng."


def _submit_sale(sales: SQLiteSalesRepository) -> None:
    selected_skus = list(st.session_state.get("sale_cart_skus", []))
    customer_selection = str(
        st.session_state.get("sale_customer_selection", "") or ""
    ).strip()
    payment_method = str(
        st.session_state.get("sale_payment_method", "cash")
    )
    payment_status_key = (
        "provisional_sale_payment_unpaid"
        if st.session_state.get("main_tabs") == TAB_SEARCH
        else "sale_payment_unpaid"
    )
    payment_status = (
        "unpaid"
        if st.session_state.get(payment_status_key, False)
        else "paid"
    )
    try:
        existing_customers = sales.list_customers()
        existing_customer_ids = {
            customer.customer_id for customer in existing_customers
        }
        customer_id_by_name = {
            customer.name.strip().casefold(): customer.customer_id
            for customer in existing_customers
        }
        if customer_selection in existing_customer_ids:
            customer_id = customer_selection
            customer_name = None
        elif not customer_selection or customer_selection.casefold() == "khách lẻ":
            customer_id = None
            customer_name = None
        elif customer_selection.casefold() in customer_id_by_name:
            customer_id = customer_id_by_name[customer_selection.casefold()]
            customer_name = None
        else:
            customer_id = None
            customer_name = customer_selection
        lines: list[SaleLineRequest] = []
        for sku in selected_skus:
            name_key = f"sale_name_{sku}"
            item_name = str(st.session_state.get(name_key, "")).strip()
            if name_key in st.session_state and not item_name:
                raise ValueError(f"Tên hàng của {sku} không được để trống.")
            quantity = int(st.session_state.get(f"sale_quantity_{sku}", 0))
            price = _parse_vnd(
                str(st.session_state.get(f"sale_price_{sku}", "")),
                f"Giá bán của {sku}",
            )
            if not price.is_integer():
                raise ValueError(f"Giá bán của {sku} phải là số nguyên VND.")
            lines.append(
                SaleLineRequest(
                    sku=sku,
                    quantity=quantity,
                    unit_price_vnd=int(price),
                    item_name=item_name,
                )
            )
        sale_id = sales.create_sale(
            lines=lines,
            customer_id=customer_id,
            idempotency_key=st.session_state.setdefault(
                "sale_idempotency_key", str(uuid.uuid4())
            ),
            customer_name=customer_name,
            payment_method=payment_method,
            payment_status=payment_status,
        )
    except (ValueError, sqlite3.Error) as exc:
        st.session_state["sale_error"] = str(exc)
        return

    st.session_state["sale_success"] = sale_id
    active_draft_id = st.session_state.pop("active_sale_draft_id", None)
    if active_draft_id:
        drafts = dict(st.session_state.get("sale_saved_drafts", {}))
        drafts.pop(str(active_draft_id), None)
        st.session_state["sale_saved_drafts"] = drafts
    st.session_state["sale_cart_skus"] = []
    st.session_state["sale_customer_selection"] = ""
    st.session_state["sale_payment_method"] = "cash"
    st.session_state["sale_payment_unpaid"] = False
    st.session_state["provisional_sale_payment_unpaid"] = False
    for sku in selected_skus:
        st.session_state.pop(f"sale_name_{sku}", None)
        st.session_state.pop(f"sale_quantity_{sku}", None)
        st.session_state.pop(f"sale_price_{sku}", None)
    st.session_state["sale_idempotency_key"] = str(uuid.uuid4())


def _sale_cart_validity(inventory: SQLiteInventoryCache) -> tuple[bool, bool]:
    prices_valid = True
    stock_valid = True
    for sku in st.session_state.get("sale_cart_skus", []):
        item = inventory.get(sku)
        if item is None:
            stock_valid = False
            continue

        name_key = f"sale_name_{sku}"
        if name_key in st.session_state and not str(st.session_state.get(name_key, "")).strip():
            prices_valid = False

        quantity = int(st.session_state.get(f"sale_quantity_{sku}", 0))
        if quantity < 1 or quantity > item.quantity:
            stock_valid = False
        try:
            price = _parse_vnd(
                str(st.session_state.get(f"sale_price_{sku}", "")),
                f"Giá bán của {sku}",
            )
            if not price.is_integer():
                prices_valid = False
        except ValueError:
            prices_valid = False
    return prices_valid, stock_valid


def _clear_active_sale_cart() -> None:
    skus = list(st.session_state.get("sale_cart_skus", []))
    st.session_state["sale_cart_skus"] = []
    st.session_state["sale_customer_selection"] = ""
    st.session_state["sale_payment_method"] = "cash"
    st.session_state["sale_payment_unpaid"] = False
    st.session_state["provisional_sale_payment_unpaid"] = False
    for sku in skus:
        st.session_state.pop(f"sale_name_{sku}", None)
        st.session_state.pop(f"sale_quantity_{sku}", None)
        st.session_state.pop(f"sale_price_{sku}", None)


def _save_sale_draft() -> None:
    skus = list(st.session_state.get("sale_cart_skus", []))
    if not skus:
        st.session_state["sale_draft_notice"] = "Chưa có mặt hàng để tạm lưu."
        return

    draft_id = str(
        st.session_state.get("active_sale_draft_id")
        or uuid.uuid4()
    )
    drafts = dict(st.session_state.get("sale_saved_drafts", {}))
    drafts[draft_id] = {
        "name": str(
            st.session_state.get("sale_customer_selection", "")
            or "Khách lẻ"
        ).strip(),
        "skus": skus,
        "names": {
            sku: str(st.session_state.get(f"sale_name_{sku}", ""))
            for sku in skus
        },
        "quantities": {
            sku: int(st.session_state.get(f"sale_quantity_{sku}", 1))
            for sku in skus
        },
        "prices": {
            sku: str(st.session_state.get(f"sale_price_{sku}", ""))
            for sku in skus
        },
        "payment_method": str(
            st.session_state.get("sale_payment_method", "cash")
        ),
        "payment_unpaid": bool(
            st.session_state.get("provisional_sale_payment_unpaid", False)
        ),
        "created_at": datetime.now().isoformat(timespec="minutes"),
    }
    st.session_state["sale_saved_drafts"] = drafts
    st.session_state["active_sale_draft_id"] = draft_id
    st.session_state["sale_draft_notice"] = "Đã tạm lưu đơn hàng."
    _clear_active_sale_cart()
    st.rerun()


def _load_sale_draft(draft_id: str) -> None:
    drafts = dict(st.session_state.get("sale_saved_drafts", {}))
    draft = drafts.get(draft_id)
    if draft is None:
        return
    _clear_active_sale_cart()
    st.session_state["active_sale_draft_id"] = draft_id
    st.session_state["sale_cart_skus"] = list(draft["skus"])
    st.session_state["sale_customer_selection"] = (
        "" if draft["name"] == "Khách lẻ" else draft["name"]
    )
    st.session_state["sale_payment_method"] = draft["payment_method"]
    st.session_state["provisional_sale_payment_unpaid"] = bool(
        draft["payment_unpaid"]
    )
    for sku in draft["skus"]:
        saved_name = draft.get("names", {}).get(sku)
        if saved_name is not None:
            st.session_state[f"sale_name_{sku}"] = str(saved_name)
        st.session_state[f"sale_quantity_{sku}"] = int(
            draft["quantities"].get(sku, 1)
        )
        st.session_state[f"sale_price_{sku}"] = str(
            draft["prices"].get(sku, "")
        )
    st.session_state["sale_draft_notice"] = "Đã mở lại đơn tạm lưu."
    st.rerun()


def _delete_sale_draft(draft_id: str) -> None:
    drafts = dict(st.session_state.get("sale_saved_drafts", {}))
    drafts.pop(draft_id, None)
    st.session_state["sale_saved_drafts"] = drafts
    if st.session_state.get("active_sale_draft_id") == draft_id:
        st.session_state.pop("active_sale_draft_id", None)
    st.session_state["sale_draft_notice"] = "Đã xóa đơn tạm lưu."


def _render_provisional_invoice(
    inventory: SQLiteInventoryCache,
    sales: SQLiteSalesRepository,
) -> None:
    if st.session_state.get("main_tabs") != TAB_SALE:
        if error := st.session_state.pop("sale_error", None):
            st.error(error)
        if sale_id := st.session_state.pop("sale_success", None):
            st.success(f"Đã chốt đơn {sale_id[:8]}, trừ kho và cập nhật doanh thu.")

    if notice := st.session_state.pop("sale_draft_notice", None):
        st.toast(notice, duration=4)

    saved_drafts = dict(st.session_state.get("sale_saved_drafts", {}))
    if saved_drafts:
        st.markdown("**Đơn hàng tạm lưu**")
        for draft_id, draft in reversed(list(saved_drafts.items())):
            draft_label = (
                f"{draft['name']} · {len(draft['skus'])} mã hàng · "
                f"{draft['created_at']}"
            )
            with st.container(border=True):
                st.write(draft_label)
                continue_column, delete_column = st.columns([1, 1])
                with continue_column:
                    st.button(
                        "Tiếp tục",
                        key=f"continue_sale_draft_{draft_id}",
                        on_click=_load_sale_draft,
                        args=(draft_id,),
                        width="stretch",
                    )
                with delete_column:
                    st.button(
                        "Xóa",
                        key=f"delete_sale_draft_{draft_id}",
                        on_click=_delete_sale_draft,
                        args=(draft_id,),
                        width="stretch",
                    )

    cart_skus = list(st.session_state.get("sale_cart_skus", []))
    if not cart_skus:
        return

    with st.container(key="provisional_invoice", width="stretch", gap="xsmall"):
        st.markdown(
            """
            <style>
            .st-key-provisional_invoice {
                padding: 0.75rem;
                border: 1px solid rgba(128, 128, 128, 0.4);
                border-radius: 0.75rem;
                background-color: var(--secondary-background-color);
            }
            .st-key-provisional_invoice h3 {
                color: var(--primary-color);
                margin-bottom: 0.35rem;
            }
            .st-key-provisional_invoice [class*="st-key-provisional_invoice_line_"] {
                padding: 0.1rem 0;
                border-top: 1px solid rgba(128, 128, 128, 0.25);
            }
            .st-key-provisional_invoice [data-testid="stMarkdownContainer"],
            .st-key-provisional_invoice [data-testid="stCaptionContainer"] {
                width: 100%;
                max-width: none;
                margin: 0;
                white-space: normal;
                overflow-wrap: anywhere;
            }
            .st-key-provisional_invoice [data-testid="stMarkdownContainer"] p,
            .st-key-provisional_invoice [data-testid="stCaptionContainer"] p {
                margin: 0;
                line-height: 1.2;
            }
            .st-key-provisional_invoice [data-testid="stCaptionContainer"] {
                font-size: 0.85rem; /* font size of mã hàng */
            }
            .st-key-provisional_invoice [data-testid="stNumberInputContainer"] {
                border: none;
                border-radius: 0;
                background: transparent;
                box-shadow: none;
                height: auto;
                min-height: 1.5rem;
                width: fit-content;
                margin-left: auto;
            }
            .st-key-provisional_invoice [data-testid="stNumberInputField"] {
                flex: 0 0 auto;
                width: 2.5rem;
                padding: 0 0.25rem 0 0;
                line-height: 1.2;
                text-align: right;
            }
            .st-key-provisional_invoice [data-testid="stNumberInput"] button {
                width: 1.5rem;
                height: 1.5rem;
                min-height: 1.5rem;
                background: transparent;
            }
            [class*="st-key-provisional_invoice_line_"] [data-testid="stTextInput"],
            [class*="st-key-provisional_invoice_line_"] [data-testid="stTextInput"] > div,
            [class*="st-key-provisional_invoice_line_"] [data-testid="stTextInputContainer"],
            [class*="st-key-provisional_invoice_line_"] [data-testid="stTextInputRootElement"],
            [class*="st-key-provisional_invoice_line_"] [data-testid="stTextInput"] [data-baseweb="input"],
            [class*="st-key-provisional_invoice_line_"] [data-testid="stTextInput"] [data-baseweb="base-input"] {
                border: none !important;
                border-radius: 0 !important;
                background: transparent !important;
                background-color: transparent !important;
                box-shadow: none !important;
            }
            [class*="st-key-provisional_invoice_line_"] [data-testid="stTextInput"] input {
                border: none !important;
                background: transparent !important;
                background-color: transparent !important;
                color: inherit;
                box-shadow: none !important;
                padding-left: 0;
            }
            [class*="st-key-provisional_invoice_head_"] [data-testid="stCaptionContainer"] {
                width: auto;
                white-space: nowrap;
                flex: 0 0 auto;
                margin-left: auto;
            }
            [class*="st-key-provisional_invoice_line_"] [data-testid="stTextInput"] input[aria-label="Giá bán"] {
                font-size: 0.85rem; /* Kích thước của Giá Hàng */
            }
            [class*="st-key-provisional_invoice_line_"] [data-testid="stColumn"]:first-child [data-testid="stMarkdownContainer"] {
                /* font-size: 1.85rem; */
                font-size: 0.85rem; /* Kích thước của Giá Hàng*/
            }
            [class*="st-key-provisional_invoice_line_"] [data-testid="stColumn"]:last-child [data-testid="stElementContainer"] {
                width: fit-content;
                margin-left: auto;
            }
            [class*="st-key-provisional_invoice_line_"] [data-testid="stColumn"]:last-child button {
                min-height: 1.6rem;
                /* min-width: 6rem; */
                height: 1.6rem;
                padding: 0 0.5rem;
                font-size: 0.8rem;
                line-height: 1;
            }
            .st-key-provisional_invoice_header [data-testid="stColumn"]:nth-child(2) [data-testid="stMarkdownContainer"] {
                box-sizing: border-box;
                padding-right: 3.25rem;
            }
            .st-key-provisional_invoice_payment [data-testid="stElementContainer"] {
                max-width: 100%;
                margin-left: auto;
            }
            .st-key-provisional_invoice_payment [data-testid="stSelectbox"] {
                max-width: 100%;
            }
            .st-key-provisional_invoice [data-testid="stMetricLabel"] [data-testid="stMarkdownContainer"] {
                font-size: 0.82rem;
            }
            .st-key-provisional_invoice [data-testid="stMetricLabel"] p,
            .st-key-provisional_invoice [data-testid="stMetricValue"] {
                font-weight: 700;
                line-height: 1.2;
            }
            .st-key-provisional_invoice [data-testid="stMetricValue"] {
                font-size: 1.15rem;
            }
            [data-testid="stToastContainer"] ol > li:not(:first-child) {
                display: none !important;
            }
            @media print {
                @page { margin: 12mm; }
                body * { visibility: hidden !important; }
                .st-key-provisional_invoice,
                .st-key-provisional_invoice * {
                    visibility: visible !important;
                }
                .st-key-provisional_invoice {
                    position: absolute !important;
                    left: 0 !important;
                    top: 0 !important;
                    width: 100% !important;
                }
                .st-key-provisional_invoice button {
                    display: none !important;
                }
                .st-key-provisional_invoice_header [data-testid="stColumn"]:nth-child(2) [data-testid="stMarkdownContainer"] {
                    padding-right: 0.25rem !important;
                }
                .st-key-provisional_invoice input {
                    color: #000 !important;
                }
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
        st.subheader(INVOICE_HEADING)
        current_date = datetime.now(ZoneInfo(TIMEZONE_NAME)).strftime("%d/%m/%Y")
        st.caption(f"Ngày: {current_date}")
        customer_label, customer_input = st.columns(
            [1, 5],
            vertical_alignment="center",
        )
        customers = sales.list_customers()
        customer_by_id = {customer.customer_id: customer for customer in customers}
        current_selection = str(
            st.session_state.get("sale_customer_selection", "") or ""
        ).strip()
        if current_selection in customer_by_id:
            initial_customer_display = customer_by_id[current_selection].name
        elif current_selection:
            initial_customer_display = current_selection
        else:
            initial_customer_display = "Khách lẻ"
        if st.session_state.get("_synced_sale_customer_selection") != current_selection:
            st.session_state["sale_customer_name_input"] = initial_customer_display
            st.session_state["_synced_sale_customer_selection"] = current_selection

        def _sync_customer_name_input() -> None:
            typed_name = str(
                st.session_state.get("sale_customer_name_input", "") or ""
            ).strip()
            if not typed_name or typed_name.casefold() == "khách lẻ":
                st.session_state["sale_customer_selection"] = ""
            else:
                st.session_state["sale_customer_selection"] = typed_name
            st.session_state["_synced_sale_customer_selection"] = st.session_state[
                "sale_customer_selection"
            ]

        with customer_label:
            st.markdown("**Khách hàng**")
        with customer_input:
            st.text_input(
                "Khách hàng",
                key="sale_customer_name_input",
                on_change=_sync_customer_name_input,
                placeholder="Khách lẻ",
                label_visibility="collapsed",
            )

        with st.container(key="provisional_invoice_header", width="stretch"):
            header_columns = st.columns([3, 2, 2, 1])
            for column, label in zip(header_columns, ("Tên hàng", "SL", "Thành tiền")):
                with column:
                    st.markdown(
                        f"**{label}**",
                        width="stretch",
                        text_alignment="right" if label == "SL" else "left",
                    )

        if notice := st.session_state.pop("sale_cart_notice", None):
            st.toast(notice, duration=4)

        subtotal = 0
        with st.container(
            key="provisional_invoice_items",
            width="stretch",
            gap=None,
        ):
            for sku in cart_skus:
                item = inventory.get(sku)
                if item is None:
                    st.error(f"Không tìm thấy mã {sku}; hãy xóa mã này khỏi đơn.")
                    continue

                name_key = f"sale_name_{sku}"
                quantity_key = f"sale_quantity_{sku}"
                price_key = f"sale_price_{sku}"
                st.session_state.setdefault(name_key, item.name)
                st.session_state.setdefault(quantity_key, 1 if item.quantity > 0 else 0)
                st.session_state.setdefault(price_key, _format_vnd(item.sale_price))
                with st.container(
                    key=f"provisional_invoice_line_{sku}",
                    width="stretch",
                    gap=None,
                ):
                    with st.container(
                        key=f"provisional_invoice_head_{sku}",
                        horizontal=True,
                        vertical_alignment="center",
                        gap="small",
                    ):
                        st.text_input(
                            "Tên hàng",
                            key=name_key,
                            label_visibility="collapsed",
                            help="Chỉ áp dụng cho đơn hàng này, không đổi tên trong kho",
                            width="stretch",
                        )
                        st.caption(
                            sku,
                            width="content",
                            text_alignment="right",
                        )
                    if not str(st.session_state.get(name_key, "")).strip():
                        st.error("Tên hàng không được để trống.")
                    price_column, quantity_column, total_column, remove_column = st.columns(
                        [3, 2, 2, 1],
                        vertical_alignment="center",
                    )
                    with price_column:
                        st.text_input(
                            "Giá bán",
                            key=price_key,
                            label_visibility="collapsed",
                            help="Chỉ áp dụng cho đơn tạm tính này",
                        )
                    with quantity_column:
                        st.number_input(
                            "SL",
                            min_value=1 if item.quantity > 0 else 0,
                            step=1,
                            key=quantity_key,
                            disabled=item.quantity <= 0,
                            help=f"Tồn hiện tại: {item.quantity} {item.unit}",
                            label_visibility="collapsed",
                        )

                    quantity = int(st.session_state.get(quantity_key, 1))
                    try:
                        price = _parse_vnd(
                            str(st.session_state.get(price_key, "")),
                            f"Giá bán của {sku}",
                        )
                        if not price.is_integer():
                            raise ValueError("Giá phải là số nguyên VND.")
                        line_total = quantity * int(price)
                        subtotal += line_total
                        total_text = f"{_format_vnd(line_total)} đ"
                    except ValueError as exc:
                        total_text = "—"
                        st.error(str(exc))
                    with total_column:
                        st.write(total_text)
                    with remove_column:
                        with st.container(horizontal_alignment="right"):
                            st.button(
                                "Bỏ",
                                key=f"remove_sale_item_{sku}",
                                on_click=_remove_sale_cart_item,
                                args=(sku,),
                            )
                    if quantity < 1 or quantity > item.quantity:
                        st.error(
                            "Số lượng bán phải từ 1 đến tồn kho hiện tại "
                            f"({item.quantity})."
                        )

        prices_valid, stock_valid = _sale_cart_validity(inventory)
        total_column, payment_column = st.columns(
            [3, 1.4],
            vertical_alignment="center",
        )
        with total_column:
            st.metric("Tổng tạm tính", f"{_format_vnd(subtotal)} đ")
        with payment_column:
            with st.container(
                key="provisional_invoice_payment",
                horizontal_alignment="right",
            ):
                st.selectbox(
                    "Hình thức thanh toán",
                    ["cash", "bank_transfer"],
                    format_func=lambda value: (
                        "Tiền mặt" if value == "cash" else "Chuyển khoản"
                    ),
                    key="sale_payment_method",
                    width=192,
                )
                st.checkbox(
                    "Khách chưa thanh toán",
                    key="provisional_sale_payment_unpaid",
                    width="content",
                )
        _, draft_column, submit_column = st.columns(
            [2, 1, 1],
            vertical_alignment="center",
        )
        with draft_column:
            st.button(
                "Tạm lưu đơn hàng",
                key="save_provisional_sale_draft",
                on_click=_save_sale_draft,
                width="stretch",
            )
        with submit_column:
            st.button(
                "Chốt Đơn và Trừ Kho",
                type="primary",
                key="submit_provisional_invoice",
                on_click=_submit_sale,
                args=(sales,),
                disabled=not prices_valid or not stock_valid,
                width="stretch",
            )


def _render_sale_entry(
    inventory: SQLiteInventoryCache,
    sales: SQLiteSalesRepository,
) -> None:
    search_query = st.text_input(
        "Tìm mặt hàng cần bán",
        placeholder="Nhập mã hàng, tên hoặc nhà sản xuất...",
        key="sale_search_query",
    )
    matches = inventory.search(search_query, limit=25) if search_query.strip() else []
    if matches:
        item_by_sku = {item.sku: item for item, _ in matches}
        selected_sku = st.selectbox(
            "Chọn mặt hàng",
            list(item_by_sku),
            format_func=lambda sku: (
                f"{item_by_sku[sku].name} · {sku} · Tồn {item_by_sku[sku].quantity}"
            ),
            key="sale_item_selection",
        )
        if st.button(
            "Thêm vào đơn hàng",
            key="add_sale_item",
            disabled=item_by_sku[selected_sku].quantity <= 0,
        ):
            _add_sale_cart_item(item_by_sku[selected_sku])
            st.rerun()
    elif search_query.strip():
        st.info("Không tìm thấy mặt hàng phù hợp.")

    cart_skus = list(st.session_state.get("sale_cart_skus", []))
    prices_valid, stock_valid = _sale_cart_validity(inventory)
    if st.session_state.get("main_tabs") == TAB_SALE:
        if error := st.session_state.pop("sale_error", None):
            st.error(error)
        if sale_id := st.session_state.pop("sale_success", None):
            st.success(f"Đã tạo đơn {sale_id[:8]} và cập nhật tồn kho.")
    st.checkbox(
        "Khách chưa thanh toán",
        key="sale_payment_unpaid",
    )
    st.button(
        "Tạo đơn và trừ kho",
        type="primary",
        key="submit_sale",
        on_click=_submit_sale,
        args=(sales,),
        disabled=not cart_skus or not prices_valid or not stock_valid,
    )
