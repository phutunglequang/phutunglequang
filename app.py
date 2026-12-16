from __future__ import annotations

import hashlib
import inspect
import math
import os
import re
import sqlite3
import tempfile
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import streamlit as st
from PIL import Image
from streamlit.errors import StreamlitSecretNotFoundError

from inventory import InventoryItem, SQLiteInventoryCache
from intake import (
    TEMPLATE_COLUMNS,
    IntakeDraft,
    apply_intake,
    build_csv_template,
    parse_intake_upload,
)
from sales import SaleLineRecord, SaleLineRequest, SaleRecord, SQLiteSalesRepository

_MAX_PRODUCT_IMAGE_BYTES = 10 * 1024 * 1024
_MAX_PRODUCT_IMAGE_PIXELS = 30_000_000
_MAX_INTAKE_FILE_BYTES = 20 * 1024 * 1024
_PRODUCT_IMAGE_FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


def _secret(name: str, default: Any = None) -> Any:
    try:
        return st.secrets.get(name, default)
    except StreamlitSecretNotFoundError:
        return default


def get_database() -> SQLiteInventoryCache:
    configured_path = Path(
        _secret("sqlite_path", os.getenv("INVENTORY_SQLITE_PATH", "data/inventory_cache.sqlite3"))
    )
    database_path = configured_path if configured_path.is_absolute() else Path(__file__).parent / configured_path
    return SQLiteInventoryCache(database_path)


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _format_vnd(amount: float) -> str:
    return f"{amount:,.0f}".replace(",", " ")


def _parse_vnd(value: str, field_name: str) -> float:
    normalized = value.strip()
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?: \d{3})+)(?:\.\d+)?", normalized):
        raise ValueError(f"{field_name} phải là số không âm; có thể dùng dấu cách phân cách hàng nghìn.")
    amount = float(normalized.replace(" ", ""))
    if not math.isfinite(amount):
        raise ValueError(f"{field_name} phải là số hữu hạn.")
    return amount


def _product_image_path(database: SQLiteInventoryCache, image_path: str) -> Path | None:
    if not image_path:
        return None
    if image_path in {".", ".."} or Path(image_path).name != image_path:
        raise ValueError("Ảnh sản phẩm có đường dẫn lưu không hợp lệ.")
    return database.path.parent / "product_images" / image_path


def _store_product_image(
    database: SQLiteInventoryCache,
    sku: str,
    image_bytes: bytes,
) -> str:
    if not image_bytes:
        raise ValueError("File ảnh đang trống.")
    if len(image_bytes) > _MAX_PRODUCT_IMAGE_BYTES:
        raise ValueError("Ảnh sản phẩm không được vượt quá 10 MB.")
    try:
        with Image.open(BytesIO(image_bytes)) as image:
            image_format = image.format
            width, height = image.size
            image.verify()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("File tải lên không phải ảnh hợp lệ.") from exc
    if image_format not in _PRODUCT_IMAGE_FORMATS:
        raise ValueError("Chỉ hỗ trợ ảnh JPG, PNG hoặc WebP.")
    if width * height > _MAX_PRODUCT_IMAGE_PIXELS:
        raise ValueError("Ảnh có kích thước quá lớn; tối đa 30 megapixel.")

    sku_hash = hashlib.sha256(sku.encode("utf-8")).hexdigest()[:16]
    content_hash = hashlib.sha256(image_bytes).hexdigest()[:16]
    filename = f"{sku_hash}_{content_hash}{_PRODUCT_IMAGE_FORMATS[image_format]}"
    image_directory = database.path.parent / "product_images"
    image_directory.mkdir(parents=True, exist_ok=True)
    destination = image_directory / filename
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=image_directory, prefix=".upload-", suffix=".tmp", delete=False
        ) as temporary_file:
            temporary_file.write(image_bytes)
            temporary_path = Path(temporary_file.name)
        os.replace(temporary_path, destination)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
    return filename


def _remove_product_image(database: SQLiteInventoryCache, image_path: str) -> None:
    path = _product_image_path(database, image_path)
    if path is not None:
        path.unlink(missing_ok=True)


def _show_product_image(
    item: InventoryItem,
    database: SQLiteInventoryCache,
    width: int,
) -> None:
    path = _product_image_path(database, item.image_path)
    if path is None:
        st.caption("Chưa có ảnh minh họa.")
    elif path.is_file():
        st.image(str(path), caption=item.name, width=width)
    else:
        st.warning(f"Không tìm thấy file ảnh của mã hàng {item.sku}.")


def _current_month_bounds() -> tuple[datetime, str, str]:
    local_now = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh"))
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


def _format_local_timestamp(value: str) -> str:
    if not value:
        return "—"
    return (
        datetime.fromisoformat(value)
        .astimezone(ZoneInfo("Asia/Ho_Chi_Minh"))
        .strftime("%d/%m/%Y %H:%M")
    )


def _render_store_dashboard(sales: SQLiteSalesRepository) -> bool:
    local_now, month_start, next_month_start = _current_month_bounds()
    st.subheader(f"Tổng quan cửa hàng · {local_now.strftime('%m/%Y')}")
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


def _remove_sale_cart_item(sku: str) -> None:
    cart = list(st.session_state.get("sale_cart_skus", []))
    st.session_state["sale_cart_skus"] = [item_sku for item_sku in cart if item_sku != sku]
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
        if st.session_state.get("main_tabs") == "Tìm hàng"
        else "sale_payment_unpaid"
    )
    payment_status = (
        "unpaid"
        if st.session_state.get(payment_status_key, False)
        else "paid"
    )
    try:
        existing_customer_ids = {
            customer.customer_id for customer in sales.list_customers()
        }
        customer_id = (
            customer_selection
            if customer_selection in existing_customer_ids
            else None
        )
        customer_name = (
            customer_selection if customer_selection and not customer_id else None
        )
        lines: list[SaleLineRequest] = []
        for sku in selected_skus:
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
    if st.session_state.get("main_tabs") != "Bán hàng":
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
            [class*="st-key-provisional_invoice_line_"] [data-testid="stTextInput"] {
                background: transparent;
            }
            [class*="st-key-provisional_invoice_line_"] [data-testid="stTextInput"] > div,
            [class*="st-key-provisional_invoice_line_"] [data-testid="stTextInputContainer"] {
                border: none;
                border-radius: 0;
                background: transparent;
                box-shadow: none;
            }
            [class*="st-key-provisional_invoice_line_"] [data-testid="stTextInput"] [data-baseweb="input"] {
                border: none !important;
                border-radius: 0 !important;
                background: transparent !important;
                box-shadow: none !important;
            }
            [class*="st-key-provisional_invoice_line_"] [data-testid="stTextInput"] input {
                border: none !important;
                background: transparent !important;
                color: inherit;
                box-shadow: none !important;
            }
            [class*="st-key-provisional_invoice_line_"] [data-testid="stColumn"]:first-child [data-testid="stMarkdownContainer"] {
                /* font-size: 1.85rem; */
                font-size: 0.85rem; /* Kích thước của Giá Hàng*/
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
        st.subheader("HÓA ĐƠN TẠM TÍNH")
        customer_label, customer_input, print_column = st.columns([1, 4, 1])
        customers = sales.list_customers()
        customer_by_id = {customer.customer_id: customer for customer in customers}

        def _format_customer_option(customer_id: str) -> str:
            if not customer_id:
                return "Khách lẻ"
            customer = customer_by_id.get(customer_id)
            return customer.name if customer else customer_id

        with customer_label:
            st.markdown("**Khách hàng**")
        with customer_input:
            st.selectbox(
                "Khách hàng",
                [""] + list(customer_by_id),
                format_func=_format_customer_option,
                key="sale_customer_selection",
                placeholder="Chọn hoặc nhập tên",
                accept_new_options=True,
                label_visibility="collapsed",
            )
        with print_column:
            st.html(
                """
                <button type="button" onclick="window.print()">IN</button>
                """,
                width="content",
                unsafe_allow_javascript=True,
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
            gap=0,
        ):
            for sku in cart_skus:
                item = inventory.get(sku)
                if item is None:
                    st.error(f"Không tìm thấy mã {sku}; hãy xóa mã này khỏi đơn.")
                    continue

                quantity_key = f"sale_quantity_{sku}"
                price_key = f"sale_price_{sku}"
                st.session_state.setdefault(quantity_key, 1 if item.quantity > 0 else 0)
                st.session_state.setdefault(price_key, _format_vnd(item.sale_price))
                with st.container(
                    key=f"provisional_invoice_line_{sku}",
                    width="stretch",
                    gap=None,
                ):
                    st.write(item.name)
                    st.caption(sku)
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
        total_column, payment_column, draft_column, submit_column = st.columns(
            [2, 2, 1, 1],
            vertical_alignment="center",
        )
        with total_column:
            st.metric("Tổng tạm tính", f"{_format_vnd(subtotal)} đ")
        with payment_column:
            st.selectbox(
                "Hình thức thanh toán",
                ["cash", "bank_transfer"],
                format_func=lambda value: (
                    "Tiền mặt" if value == "cash" else "Chuyển khoản"
                ),
                key="sale_payment_method",
            )
            st.checkbox(
                "Khách chưa thanh toán",
                key="provisional_sale_payment_unpaid",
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
        placeholder="Nhập mã hàng, tên hoặc dòng xe...",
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
    if st.session_state.get("main_tabs") == "Bán hàng":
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
        "error",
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
    for line in lines:
        st.session_state[f"sale_edit_quantity_{sale.sale_id}_{line.sku}"] = line.quantity
        st.session_state[f"sale_edit_price_{sale.sale_id}_{line.sku}"] = _format_vnd(
            line.unit_price_vnd
        )
        st.session_state[f"sale_edit_remove_{sale.sale_id}_{line.sku}"] = False


def _cancel_sale_edit(sale_id: str) -> None:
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
        item = item_by_sku.get(line.sku)
        name = item.name if item else line.name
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
    save_column, cancel_column = st.columns(2)
    with save_column:
        st.button(
            "Lưu thay đổi",
            type="primary",
            key=f"save_sale_edit_{sale_id}",
            on_click=_save_sale_edit,
            args=(sale, sales, inventory),
        )
    with cancel_column:
        st.button(
            "Hủy chỉnh sửa",
            key=f"cancel_sale_edit_{sale_id}",
            on_click=_cancel_sale_edit,
            args=(sale_id,),
        )


def _render_sales_history(
    sales: SQLiteSalesRepository,
    inventory: SQLiteInventoryCache,
    show_profit: bool,
) -> None:
    if success := st.session_state.pop("sale_edit_success", None):
        st.success(success)
    if success := st.session_state.pop("sale_paid_success", None):
        st.success(success)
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
    st.dataframe(rows, hide_index=True)

    for sale in records:
        time_label = _format_local_timestamp(sale.sold_at)
        is_editing = st.session_state.get("active_sale_edit_id") == sale.sale_id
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


def _save_item(
    item: InventoryItem,
    is_new: bool,
    database: SQLiteInventoryCache,
    previous_sku: str | None = None,
) -> None:
    old_sku = previous_sku.strip() if previous_sku else item.sku
    previous_item = database.get(old_sku)
    try:
        if is_new:
            database.create(item)
        elif previous_sku and previous_sku.strip() != item.sku:
            database.rename_sku(previous_sku.strip(), item)
        else:
            database.upsert(item)
    except sqlite3.Error:
        previous_image = previous_item.image_path if previous_item else ""
        if item.image_path and item.image_path != previous_image:
            try:
                _remove_product_image(database, item.image_path)
            except OSError as exc:
                st.warning(f"Không dọn được file ảnh tải lên: {exc}")
        raise
    if previous_item and previous_item.image_path != item.image_path:
        try:
            _remove_product_image(database, previous_item.image_path)
        except OSError as exc:
            st.warning(f"Đã lưu mặt hàng nhưng không xóa được ảnh cũ: {exc}")


def _delete_item(
    sku: str,
    database: SQLiteInventoryCache,
) -> None:
    item = database.get(sku)
    database.delete(sku)
    if item and item.image_path:
        try:
            _remove_product_image(database, item.image_path)
        except OSError as exc:
            st.warning(f"Đã xóa mã hàng nhưng không xóa được file ảnh: {exc}")


def _select_result_panel(sku: str, mode: str) -> None:
    selection = (sku, mode)
    if st.session_state.get("active_result_panel") == selection:
        st.session_state.pop("active_result_panel", None)
    else:
        st.session_state["active_result_panel"] = selection


def _sync_results_page(source_key: str, target_key: str) -> None:
    st.session_state[target_key] = st.session_state[source_key]


def _show_database_error(exc: Exception) -> None:
    st.error(f"Thao tác với SQLite chưa hoàn tất: {exc}")


def _show_item_editor(
    item: InventoryItem,
    database: SQLiteInventoryCache,
    key: str,
    *,
    close_button: bool = False,
) -> None:
    _item_form(
        item,
        key=key,
        database=database,
        allow_sku_edit=True,
        secondary_submit_label="Đóng biểu mẫu" if close_button else None,
    )
    close_key = f"cancelled_item_form_{key}"
    if st.session_state.pop(close_key, False):
        st.session_state.pop("active_result_panel", None)
        st.rerun()

    submitted_key = f"submitted_item_{key}"
    if submitted_key in st.session_state:
        updated_item = st.session_state.pop(submitted_key)
        try:
            _save_item(
                updated_item,
                False,
                database,
                previous_sku=item.sku,
            )
            st.success(f"Đã cập nhật {updated_item.sku}.")
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))
        except sqlite3.Error as exc:
            _show_database_error(exc)

    if st.checkbox("Xác nhận xóa mã hàng này", key=f"confirm_delete_{key}"):
        if st.button("Xóa khỏi kho", type="secondary", key=f"delete_{key}"):
            try:
                _delete_item(item.sku, database)
                st.session_state.pop("active_result_panel", None)
                st.success(f"Đã xóa {item.sku}.")
                st.rerun()
            except sqlite3.Error as exc:
                _show_database_error(exc)


def _show_item_details(item: InventoryItem, database: SQLiteInventoryCache) -> None:
    with st.container(border=True, key="selected_result_panel"):
        st.subheader(f"Chi tiết: {item.name} · {item.sku}")
        _show_product_image(item, database, width=360)
        left, right = st.columns(2)
        with left:
            st.write(f"**Mã hàng:** {item.sku}")
            st.write(f"**Danh mục:** {item.category or '—'}")
            st.write(f"**Nơi nhập:** {item.brand or '—'}")
            st.write(f"**Dòng xe tương thích:** {item.compatible_vehicle or '—'}")
            st.write(f"**Vị trí:** {item.location or '—'}")
        with right:
            st.write(f"**Tồn kho:** {item.quantity} {item.unit}")
            st.write(f"**Giá nhập:** {_format_vnd(item.purchase_price)} đ")
            sale_price = f"{_format_vnd(item.sale_price)} đ" if item.sale_price else "Chưa thiết lập"
            st.write(f"**Giá bán:** {sale_price}")
            st.write(f"**Cập nhật:** {item.updated_at or '—'}")
        st.write(f"**Ghi chú:** {item.notes or '—'}")
        if st.button("Đóng chi tiết", key=f"close_result_details_{item.sku}"):
            st.session_state.pop("active_result_panel", None)
            st.rerun()


def _search_inventory(
    database: SQLiteInventoryCache,
    query: str,
    show_all: bool,
) -> list[tuple[InventoryItem, float]]:
    if show_all:
        return database.search("")
    if query.strip():
        return database.search(query)
    return []


def _item_form(
    item: InventoryItem | None = None,
    key: str = "new",
    database: SQLiteInventoryCache | None = None,
    *,
    allow_sku_edit: bool = False,
    quantity_label: str = "Số lượng",
    submit_label: str | None = None,
    secondary_submit_label: str | None = None,
    defer_image_storage: bool = False,
) -> InventoryItem:
    values = item or InventoryItem(sku="", name="")
    with st.form(f"item_form_{key}"):
        sku = st.text_input(
            "Mã hàng (SKU) *",
            value=values.sku,
            disabled=item is not None and not allow_sku_edit,
        )
        name = st.text_input("Tên phụ tùng *", value=values.name)
        col1, col2 = st.columns(2)
        with col1:
            category = st.text_input("Danh mục", value=values.category)
            source = st.text_input("Nơi nhập", value=values.brand)
            quantity = st.number_input(
                quantity_label,
                min_value=0,
                step=1,
                value=values.quantity,
            )
            purchase_price = st.text_input("Giá nhập (VND)", value=_format_vnd(values.purchase_price))
        with col2:
            compatible_vehicle = st.text_input("Dòng xe tương thích", value=values.compatible_vehicle)
            unit = st.text_input("Đơn vị", value=values.unit)
            location = st.text_input("Vị trí lưu kho", value=values.location)
            sale_price = st.text_input("Giá bán (VND)", value=_format_vnd(values.sale_price))
        notes = st.text_area("Ghi chú", value=values.notes)
        st.markdown("**Ảnh sản phẩm**")
        if values.image_path:
            if database is None:
                raise ValueError("Thiếu kết nối SQLite để hiển thị ảnh sản phẩm.")
            _show_product_image(values, database, width=240)
        uploaded_image = st.file_uploader(
            "Tải ảnh lên (JPG, PNG, WebP; tối đa 10 MB)",
            type=["jpg", "jpeg", "png", "webp"],
            key=f"product_image_{key}",
        )
        remove_image = False
        if values.image_path:
            remove_image = st.checkbox("Xóa ảnh hiện tại", key=f"remove_product_image_{key}")
        primary_label = submit_label or ("Lưu thay đổi" if item else "Thêm mã hàng")
        if secondary_submit_label:
            primary_action, secondary_action = st.columns(2)
            with primary_action:
                submitted = st.form_submit_button(
                    primary_label,
                    type="primary",
                    key=f"submit_{key}",
                )
            with secondary_action:
                secondary_submitted = st.form_submit_button(
                    secondary_submit_label,
                    key=f"cancel_{key}",
                )
        else:
            submitted = st.form_submit_button(
                primary_label,
                type="primary",
                key=f"submit_{key}",
            )
            secondary_submitted = False

    if secondary_submitted:
        st.session_state[f"cancelled_item_form_{key}"] = True
        return values
    if not submitted:
        return values
    sku = sku.strip()
    name = name.strip()
    if not sku or not name:
        st.error("Mã hàng và tên phụ tùng không được để trống.")
        return values
    try:
        purchase_price_value = _parse_vnd(purchase_price, "Giá nhập")
        sale_price_value = _parse_vnd(sale_price, "Giá bán")
        image_path = values.image_path
        if uploaded_image is not None:
            if database is None:
                raise ValueError("Thiếu kết nối SQLite để lưu ảnh sản phẩm.")
            if defer_image_storage:
                st.session_state[f"pending_product_image_{key}"] = uploaded_image.getvalue()
                st.session_state[f"pending_product_image_removed_{key}"] = False
            else:
                image_path = _store_product_image(
                    database=database,
                    sku=sku,
                    image_bytes=uploaded_image.getvalue(),
                )
        elif remove_image:
            image_path = ""
            if defer_image_storage:
                st.session_state.pop(f"pending_product_image_{key}", None)
                st.session_state[f"pending_product_image_removed_{key}"] = True
    except ValueError as exc:
        st.error(str(exc))
        return values
    except OSError as exc:
        st.error(f"Không thể lưu ảnh sản phẩm: {exc}")
        return values
    result = InventoryItem(
        sku=sku,
        name=name,
        category=category.strip(),
        brand=source.strip(),
        compatible_vehicle=compatible_vehicle.strip(),
        quantity=int(quantity),
        unit=unit.strip() or "cái",
        location=location.strip(),
        purchase_price=purchase_price_value,
        sale_price=sale_price_value,
        notes=notes.strip(),
        updated_at=_timestamp(),
        image_path=image_path,
    )
    st.session_state[f"submitted_item_{key}"] = result
    return result


def _stage_intake_item(
    database: SQLiteInventoryCache,
    drafts: dict[str, IntakeDraft],
    submitted_item: InventoryItem,
    *,
    was_existing: bool,
    form_key: str,
) -> None:
    sku = submitted_item.sku
    current = database.get(sku)
    if was_existing and current is None:
        raise ValueError(f"Mã hàng {sku} không còn tồn tại trong kho.")
    if not was_existing and current is not None:
        raise ValueError(f"Mã hàng {sku} đã tồn tại; hãy chọn sửa mã hàng có sẵn.")
    if submitted_item.quantity <= 0:
        raise ValueError("Số lượng nhập phải lớn hơn 0.")

    previous_draft = drafts.get(sku)
    image_key = f"pending_product_image_{form_key}"
    removed_key = f"pending_product_image_removed_{form_key}"
    uploaded_image = st.session_state.pop(image_key, None)
    image_removed = st.session_state.pop(removed_key, False)
    image_bytes = (
        None
        if image_removed
        else uploaded_image
        if uploaded_image is not None
        else previous_draft.image_bytes
        if previous_draft
        else None
    )
    saved_item = replace(
        submitted_item,
        quantity=current.quantity if current else 0,
    )
    drafts[sku] = IntakeDraft(
        item=saved_item,
        quantity_to_receive=submitted_item.quantity,
        is_new=current is None,
        image_bytes=image_bytes,
    )
    st.session_state["intake_queue_editor_revision"] = (
        int(st.session_state.get("intake_queue_editor_revision", 0)) + 1
    )


def _commit_intake_drafts(
    database: SQLiteInventoryCache,
    drafts: dict[str, IntakeDraft],
) -> str:
    receipt_id = st.session_state.setdefault("intake_receipt_id", uuid.uuid4().hex)
    previous_images: dict[str, str] = {}
    new_images: dict[str, str] = {}
    prepared: list[IntakeDraft] = []
    try:
        for draft in drafts.values():
            current = database.get(draft.item.sku)
            previous_images[draft.item.sku] = current.image_path if current else ""
            item = draft.item
            if draft.image_bytes is not None:
                image_path = _store_product_image(
                    database,
                    item.sku,
                    draft.image_bytes,
                )
                new_images[item.sku] = image_path
                item = replace(item, image_path=image_path)
            prepared.append(replace(draft, item=item, image_bytes=None))

        source_documents = st.session_state.get("intake_source_documents", [])
        source_document = ", ".join(source_documents) or "Nhập thủ công trên ứng dụng"
        receipt_id = apply_intake(
            database.path,
            prepared,
            receipt_id=receipt_id,
            source_document=source_document,
            source_document_type="Streamlit intake",
        )
    except (OSError, ValueError, sqlite3.Error):
        for sku, image_path in new_images.items():
            try:
                current = database.get(sku)
            except sqlite3.Error as cleanup_error:
                st.warning(
                    f"Không kiểm tra được ảnh tạm của {sku}; cần dọn thủ công nếu không dùng: "
                    f"{cleanup_error}"
                )
                continue
            if current is None or current.image_path != image_path:
                try:
                    _remove_product_image(database, image_path)
                except OSError as cleanup_error:
                    st.warning(f"Không dọn được ảnh chưa xác nhận: {cleanup_error}")
        raise

    for sku, old_image in previous_images.items():
        try:
            current = database.get(sku)
        except sqlite3.Error as exc:
            st.warning(f"Đã xác nhận nhập hàng nhưng không kiểm tra được ảnh cũ của {sku}: {exc}")
            continue
        if old_image and current and old_image != current.image_path:
            try:
                _remove_product_image(database, old_image)
            except (OSError, sqlite3.Error) as exc:
                st.warning(f"Đã nhập hàng nhưng không xóa được ảnh cũ của {sku}: {exc}")
    return receipt_id


def _apply_intake_table_edits(drafts: dict[str, IntakeDraft], edited_rows: Any) -> None:
    records = (
        edited_rows
        if isinstance(edited_rows, list)
        else edited_rows.to_dict("records")
    )
    edited_by_sku: dict[str, dict[str, Any]] = {}
    for row in records:
        sku = str(row.get("Mã hàng", "") or "").strip()
        if not sku or sku in edited_by_sku:
            raise ValueError("Danh sách chỉnh sửa có mã hàng trống hoặc bị lặp.")
        edited_by_sku[sku] = row
    if edited_by_sku.keys() != drafts.keys():
        raise ValueError("Danh sách mã hàng đã thay đổi; hãy tải lại danh sách chờ.")

    updated_drafts: dict[str, IntakeDraft] = {}
    for sku, draft in drafts.items():
        row = edited_by_sku[sku]
        name = str(row.get("Tên phụ tùng", "") or "").strip()
        if not name:
            raise ValueError(f"Tên phụ tùng của {sku} không được để trống.")
        try:
            quantity_value = float(row["Số lượng nhập thêm"])
            purchase_price = float(row["Giá nhập"])
            sale_price = float(row["Giá bán"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Số lượng hoặc giá của {sku} không hợp lệ.") from exc
        if (
            not math.isfinite(quantity_value)
            or not quantity_value.is_integer()
            or quantity_value < 1
        ):
            raise ValueError(f"Số lượng nhập của {sku} phải là số nguyên dương.")
        if not math.isfinite(purchase_price) or purchase_price < 0:
            raise ValueError(f"Giá nhập của {sku} phải là số không âm.")
        if not math.isfinite(sale_price) or sale_price < 0:
            raise ValueError(f"Giá bán của {sku} phải là số không âm.")

        item = replace(
            draft.item,
            name=name,
            category=str(row.get("Danh mục", "") or "").strip(),
            brand=str(row.get("Nơi nhập", "") or "").strip(),
            compatible_vehicle=str(row.get("Dòng xe tương thích", "") or "").strip(),
            unit=str(row.get("Đơn vị", "") or "").strip() or "cái",
            location=str(row.get("Vị trí", "") or "").strip(),
            purchase_price=purchase_price,
            sale_price=sale_price,
            notes=str(row.get("Ghi chú", "") or "").strip(),
        )
        updated_drafts[sku] = replace(
            draft,
            item=item,
            quantity_to_receive=int(quantity_value),
        )
    drafts.update(updated_drafts)


def _render_intake_scroll_anchor() -> None:
    anchor_html = """
    <div id="intake-queue-anchor"></div>
    <script>
      window.requestAnimationFrame(() => {
        document.getElementById("intake-queue-anchor")
          ?.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    </script>
    """
    if "unsafe_allow_javascript" in inspect.signature(st.html).parameters:
        st.html(anchor_html, unsafe_allow_javascript=True)
    else:
        st.markdown(
            '<a id="intake-queue-anchor"></a>'
            '<a href="#intake-queue-anchor">Đi tới danh sách chờ xác nhận</a>',
            unsafe_allow_html=True,
        )


def _render_intake_queue(
    database: SQLiteInventoryCache,
    drafts: dict[str, IntakeDraft],
) -> None:
    if st.session_state.pop("scroll_to_intake_queue", False):
        _render_intake_scroll_anchor()
    st.subheader(f"Danh sách chờ xác nhận ({len(drafts):,} mã)")
    if not drafts:
        st.info("Các mặt hàng đã thêm hoặc import sẽ xuất hiện ở đây để bạn kiểm tra.")
        return

    total_quantity = sum(
        draft.quantity_to_receive for draft in drafts.values()
    )
    total_purchase_value = sum(
        draft.quantity_to_receive * draft.item.purchase_price
        for draft in drafts.values()
    )
    new_items = sum(1 for draft in drafts.values() if draft.is_new)
    updated_items = len(drafts) - new_items
    summary_columns = st.columns(4)
    with summary_columns[0]:
        st.metric("Số mã", f"{len(drafts):,}")
    with summary_columns[1]:
        st.metric("Tổng số lượng nhập", f"{total_quantity:,}")
    with summary_columns[2]:
        st.metric("Tổng trị giá nhập", f"{_format_vnd(total_purchase_value)} đ")
    with summary_columns[3]:
        st.metric(
            "Mã mới / Cập nhật",
            f"{new_items:,} / {updated_items:,}",
        )

    current_items = database.get_many(drafts)
    preview_rows = []
    for sku, draft in drafts.items():
        current = current_items.get(sku)
        current_quantity = current.quantity if current else 0
        preview_rows.append(
            {
                "Mã hàng": sku,
                "Thao tác": "Tạo mới" if draft.is_new else "Cập nhật + nhập thêm",
                "Tên phụ tùng": draft.item.name,
                "Tồn hiện tại": current_quantity,
                "Số lượng nhập thêm": draft.quantity_to_receive,
                "Tồn sau xác nhận": current_quantity + draft.quantity_to_receive,
                "Đơn vị": draft.item.unit,
                "Danh mục": draft.item.category,
                "Nơi nhập": draft.item.brand,
                "Dòng xe tương thích": draft.item.compatible_vehicle,
                "Giá nhập": draft.item.purchase_price,
                "Giá bán": draft.item.sale_price,
                "Vị trí": draft.item.location,
                "Ghi chú": draft.item.notes,
            }
        )

    st.caption(
        "Có thể sửa trực tiếp các ô trong bảng. Bấm “Lưu chỉnh sửa” để cập nhật bản nháp, "
        "hoặc bấm “Xác nhận nhập kho” để áp dụng các ô đang sửa và ghi phiếu."
    )
    revision = int(st.session_state.get("intake_queue_editor_revision", 0))
    with st.form(f"intake_queue_editor_form_{revision}"):
        edited_rows = st.data_editor(
            preview_rows,
            key=f"intake_queue_editor_{revision}",
            hide_index=True,
            num_rows="fixed",
            disabled=[
                "Mã hàng",
                "Thao tác",
                "Tồn hiện tại",
                "Tồn sau xác nhận",
            ],
            column_config={
                "Tên phụ tùng": st.column_config.TextColumn(required=True),
                "Số lượng nhập thêm": st.column_config.NumberColumn(
                    min_value=1,
                    step=1,
                    required=True,
                ),
                "Giá nhập": st.column_config.NumberColumn(
                    min_value=0,
                    step=1,
                    format="%.0f",
                ),
                "Giá bán": st.column_config.NumberColumn(
                    min_value=0,
                    step=1,
                    format="%.0f",
                ),
            },
            use_container_width=True,
        )
        save_edits, confirm_intake = st.columns(2)
        with save_edits:
            save_edits_clicked = st.form_submit_button("Lưu chỉnh sửa")
        with confirm_intake:
            confirm_intake_clicked = st.form_submit_button(
                "Xác nhận nhập kho",
                type="primary",
            )

    if save_edits_clicked or confirm_intake_clicked:
        try:
            _apply_intake_table_edits(drafts, edited_rows)
        except ValueError as exc:
            st.error(str(exc))
        else:
            if save_edits_clicked:
                st.session_state["intake_queue_editor_revision"] = revision + 1
                st.rerun()
            try:
                receipt_id = _commit_intake_drafts(database, drafts)
            except ValueError as exc:
                st.error(str(exc))
            except sqlite3.Error as exc:
                _show_database_error(exc)
            except OSError as exc:
                st.error(f"Không thể lưu ảnh sản phẩm: {exc}")
            else:
                quantity_total = sum(
                    draft.quantity_to_receive for draft in drafts.values()
                )
                st.session_state["intake_success"] = (
                    f"Đã xác nhận phiếu {receipt_id[:8]}: {len(drafts)} mã, "
                    f"tổng nhập {quantity_total:,} sản phẩm."
                )
                drafts.clear()
                st.session_state.pop("intake_source_documents", None)
                st.session_state.pop("intake_receipt_id", None)
                st.session_state["intake_queue_editor_revision"] = revision + 1
                st.rerun()

    if st.session_state.get("intake_remove_sku") not in drafts:
        st.session_state["intake_remove_sku"] = ""
    remove_sku = st.selectbox(
        "Chọn mã cần bỏ khỏi danh sách chờ",
        [""] + list(drafts),
        format_func=lambda sku: "Chọn mã hàng..." if not sku else sku,
        key="intake_remove_sku",
    )
    remove_column, clear_column = st.columns(2)
    with remove_column:
        if st.button("Bỏ mã đã chọn", disabled=not remove_sku, key="remove_intake_line"):
            drafts.pop(remove_sku, None)
            st.session_state["intake_queue_editor_revision"] = revision + 1
            st.rerun()
    with clear_column:
        if st.button("Xóa toàn bộ danh sách chờ", key="clear_intake_queue"):
            drafts.clear()
            st.session_state.pop("intake_source_documents", None)
            st.session_state.pop("intake_receipt_id", None)
            st.session_state["intake_queue_editor_revision"] = revision + 1
            st.rerun()

    st.warning(
        "Xác nhận sẽ cộng số lượng nhập vào tồn kho hiện tại và lưu phiếu nhập. "
        "Các thay đổi trong danh sách chờ chưa ảnh hưởng dữ liệu thật."
    )


def _render_intake_tab(database: SQLiteInventoryCache) -> None:
    drafts: dict[str, IntakeDraft] = st.session_state.setdefault("intake_drafts", {})
    st.subheader("Thêm hoặc sửa mặt hàng")
    operation = st.radio(
        "Loại nhập",
        ["Thêm mã mới", "Nhập thêm / sửa mã đã có"],
        horizontal=True,
        key="intake_operation",
    )
    if operation == "Thêm mã mới":
        _item_form(
            key="intake_new",
            database=database,
            quantity_label="Số lượng nhập",
            submit_label="Đưa vào danh sách chờ",
            defer_image_storage=True,
        )
        submitted_key = "submitted_item_intake_new"
        if submitted_key in st.session_state:
            submitted_item = st.session_state.pop(submitted_key)
            try:
                _stage_intake_item(
                    database,
                    drafts,
                    submitted_item,
                    was_existing=False,
                    form_key="intake_new",
                )
                st.success(f"Đã đưa {submitted_item.sku} vào danh sách chờ.")
            except (ValueError, sqlite3.Error) as exc:
                st.error(str(exc))
    else:
        selected_sku = st.text_input(
            "Nhập chính xác mã hàng cần nhập thêm hoặc sửa",
            key="intake_existing_sku",
        ).strip()
        if not selected_sku:
            st.caption("Có thể tìm SKU ở tab “Tìm hàng”, rồi nhập SKU tại đây.")
        else:
            existing = database.get(selected_sku)
            if existing is None:
                st.info(f"Không tìm thấy mã hàng {selected_sku}.")
            else:
                staged = drafts.get(selected_sku)
                base_item = staged.item if staged else existing
                default_quantity = staged.quantity_to_receive if staged else 0
                form_item = replace(base_item, quantity=default_quantity)
                form_key = f"intake_existing_{selected_sku}"
                _item_form(
                    item=form_item,
                    key=form_key,
                    database=database,
                    quantity_label="Số lượng nhập thêm",
                    submit_label="Đưa thay đổi vào danh sách chờ",
                    defer_image_storage=True,
                )
                submitted_key = f"submitted_item_{form_key}"
                if submitted_key in st.session_state:
                    submitted_item = st.session_state.pop(submitted_key)
                    try:
                        _stage_intake_item(
                            database,
                            drafts,
                            submitted_item,
                            was_existing=True,
                            form_key=form_key,
                        )
                        st.success(
                            f"Đã đưa thay đổi của {selected_sku} vào danh sách chờ."
                        )
                    except (ValueError, sqlite3.Error) as exc:
                        st.error(str(exc))

    st.divider()
    st.subheader("Import CSV hoặc Excel")
    st.caption(
        "Tải mẫu CSV để xem các cột. File Excel cần là định dạng .xlsx; "
        "ô trống ở các cột tùy chọn sẽ giữ thông tin hiện có nếu mã hàng đã tồn tại."
    )
    template_column, upload_column = st.columns([1, 2])
    with template_column:
        st.download_button(
            "Tải mẫu CSV",
            data=build_csv_template().encode("utf-8"),
            file_name="mau_nhap_hang.csv",
            mime="text/csv",
            key="download_intake_template",
        )
    with upload_column:
        uploaded_file = st.file_uploader(
            "Chọn file .csv hoặc .xlsx",
            type=["csv", "xlsx"],
            key="intake_upload_file",
        )
        if st.button(
            "Đọc file và đưa vào danh sách chờ",
            disabled=uploaded_file is None,
            key="stage_intake_upload",
        ):
            try:
                file_bytes = uploaded_file.getvalue()
                if len(file_bytes) > _MAX_INTAKE_FILE_BYTES:
                    raise ValueError("File nhập hàng không được vượt quá 20 MB.")
                imported = parse_intake_upload(
                    uploaded_file.name,
                    file_bytes,
                    database,
                )
                imported_skus = {draft.item.sku for draft in imported}
                overlaps = sorted(set(drafts) & imported_skus)
                if overlaps:
                    preview = ", ".join(overlaps[:5])
                    suffix = "…" if len(overlaps) > 5 else ""
                    raise ValueError(
                        "Các mã sau đã có trong danh sách chờ: "
                        f"{preview}{suffix}. Hãy bỏ chúng khỏi danh sách trước khi import lại."
                    )
                for draft in imported:
                    drafts[draft.item.sku] = draft
                sources = st.session_state.setdefault("intake_source_documents", [])
                if uploaded_file.name not in sources:
                    sources.append(uploaded_file.name)
                st.session_state["intake_queue_editor_revision"] = (
                    int(st.session_state.get("intake_queue_editor_revision", 0)) + 1
                )
                st.session_state["scroll_to_intake_queue"] = True
                st.session_state["intake_success"] = (
                    f"Đã đọc {len(imported)} mã hàng từ {uploaded_file.name} "
                    "và đưa vào danh sách chờ."
                )
                st.rerun()
            except (OSError, ValueError, sqlite3.Error) as exc:
                st.error(f"Không thể import file: {exc}")

    with st.expander("Gợi ý các cột trong file nhập"):
        st.dataframe(
            [
                {
                    "Tên cột": header,
                    "Bắt buộc": "Có" if required else "Không",
                    "Ý nghĩa": description,
                }
                for header, required, description in TEMPLATE_COLUMNS
            ],
            hide_index=True,
            use_container_width=True,
        )
    _render_intake_queue(database, drafts)


def main() -> None:
    st.set_page_config(page_title="Phụ Tùng Lê Quang", page_icon="🚗", layout="wide")
    st.title("Tra cứu phụ tùng")
    if "intake_success" in st.session_state:
        st.success(st.session_state.pop("intake_success"))

    try:
        database = get_database()
        sales_repository = SQLiteSalesRepository(database.path)
    except sqlite3.Error as exc:
        _show_database_error(exc)
        st.stop()

    if st.session_state.get("scroll_to_intake_queue", False):
        st.session_state["main_tabs"] = "Nhập hàng"

    tab_labels = [
        "Tìm hàng",
        "Bán hàng",
        "Lịch sử bán",
        "Khách hàng",
        "Nhập hàng",
        "Tổng quan",
    ]
    (
        tab_search,
        tab_sale,
        tab_history,
        tab_customers,
        tab_intake,
        tab_overview,
    ) = st.tabs(tab_labels, key="main_tabs", on_change="rerun")

    with tab_overview:
        show_profit = _render_store_dashboard(sales_repository)
    with tab_sale:
        _render_sale_entry(database, sales_repository)
    with tab_history:
        _render_sales_history(sales_repository, database, show_profit)
    with tab_customers:
        _render_customer_management(sales_repository)
    with tab_search:
        _render_provisional_invoice(database, sales_repository)
        st.markdown(
            """
            <style>
            .st-key-inventory_search_panel {
                padding: 0.75rem;
                border: 1px solid rgba(128, 128, 128, 0.4);
                border-radius: 0.75rem;
                background-color: var(--secondary-background-color);
            }
            .st-key-selected_inventory_result,
            .st-key-selected_result_panel {
                background-color: color-mix(
                    in srgb,
                    var(--secondary-background-color) 92%,
                    var(--primary-color) 8%
                );
                border-color: color-mix(
                    in srgb,
                    var(--secondary-background-color) 68%,
                    var(--primary-color) 32%
                );
            }
            </style>
            """,
            unsafe_allow_html=True,
        )
        with st.container(key="inventory_search_panel", width="stretch"):
            st.markdown("**Tìm mặt hàng**")
            query = st.text_input(
                "Tìm mặt hàng",
                placeholder="Mã hàng, tên, nơi nhập hoặc dòng xe...",
                help="Tìm gần đúng trong dữ liệu SQLite local. Có thể bỏ trống và bật xem toàn bộ kho.",
                key="inventory_query",
                label_visibility="collapsed",
            )
            show_all = st.checkbox(
                "Xem toàn bộ kho",
                help="Hiển thị danh sách tất cả mã hàng, mỗi trang tối đa 25 mã.",
                key="show_all_inventory",
            )

            page_size = 25
            all_matches = _search_inventory(database, query, show_all)
            total = len(all_matches)
            pages = max(1, (total + page_size - 1) // page_size)
            results_filter = (query.strip(), show_all)
            if st.session_state.get("results_filter") != results_filter:
                st.session_state["results_filter"] = results_filter
                st.session_state["results_page"] = 1
                st.session_state["results_page_bottom"] = 1
                st.session_state.pop("active_result_panel", None)
            st.session_state["results_page"] = min(
                max(1, int(st.session_state.get("results_page", 1))),
                pages,
            )
            st.session_state["results_page_bottom"] = st.session_state["results_page"]
            if pages > 1:
                page = st.number_input(
                    "Trang kết quả",
                    min_value=1,
                    max_value=pages,
                    step=1,
                    key="results_page",
                    on_change=_sync_results_page,
                    args=("results_page", "results_page_bottom"),
                )
            else:
                page = 1
            start = (int(page) - 1) * page_size
            page_matches = all_matches[start : start + page_size]
            if show_all:
                st.caption(
                    f"Tổng kho: {total:,} mã hàng · Trang {int(page)}/{pages} · 25 mã/trang."
                )
            elif query.strip():
                st.caption(
                    f"Tìm thấy {total:,} mặt hàng phù hợp với “{query}” · Trang {int(page)}/{pages}."
                )

            if page_matches:
                active_panel = st.session_state.get("active_result_panel")
                for item, _ in page_matches:
                    is_selected = active_panel in (
                        (item.sku, "edit"),
                        (item.sku, "details"),
                    )
                    with st.container(
                        border=True,
                        key="selected_inventory_result" if is_selected else None,
                    ):
                        image_column, info_column = st.columns([1, 4])
                        with image_column:
                            _show_product_image(item, database, width=120)
                        with info_column:
                            st.markdown(f"**{item.name}**")
                            summary = [item.sku]
                            summary.append(f"Tồn: {item.quantity} {item.unit}")
                            sale_price = f"{_format_vnd(item.sale_price)} đ" if item.sale_price else "Chưa thiết lập"
                            summary.append(f"Giá bán: {sale_price}")
                            st.caption(" · ".join(summary))
                            if item.compatible_vehicle:
                                st.caption(f"Dòng xe: {item.compatible_vehicle}")
                            if item.location:
                                st.caption(f"Vị trí: {item.location}")
                            add_column, details_column, edit_column = st.columns(3)
                            with add_column:
                                st.button(
                                    "Thêm vào đơn hàng",
                                    key=f"add_search_result_{item.sku}",
                                    disabled=(
                                        item.quantity <= 0
                                        or (
                                            item.sku
                                            in st.session_state.get("sale_cart_skus", [])
                                            and int(
                                                st.session_state.get(
                                                    f"sale_quantity_{item.sku}",
                                                    1,
                                                )
                                            )
                                            >= item.quantity
                                        )
                                    ),
                                    on_click=_add_sale_cart_item,
                                    args=(item,),
                                )
                            with details_column:
                                st.button(
                                    "Xem chi tiết",
                                    key=f"details_result_{item.sku}",
                                    on_click=_select_result_panel,
                                    args=(item.sku, "details"),
                                )
                            with edit_column:
                                st.button(
                                    "Chỉnh sửa",
                                    key=f"edit_result_{item.sku}",
                                    on_click=_select_result_panel,
                                    args=(item.sku, "edit"),
                                )
                    if active_panel == (item.sku, "edit"):
                        with st.container(
                            border=True,
                            key="selected_result_panel",
                        ):
                            st.subheader(f"Chỉnh sửa: {item.name} · {item.sku}")
                            _show_item_editor(
                                item,
                                database,
                                key=f"result_{item.sku}",
                                close_button=True,
                            )
                    elif active_panel == (item.sku, "details"):
                        _show_item_details(item, database)
            elif show_all or query.strip():
                st.info("Chưa có mã hàng phù hợp. Hãy thử từ khóa khác hoặc thêm mặt hàng mới.")
            else:
                st.info("Nhập từ khóa để tìm hàng hoặc bật “Xem toàn bộ kho” để duyệt danh sách.")
            if pages > 1:
                st.number_input(
                    "Trang kết quả",
                    min_value=1,
                    max_value=pages,
                    step=1,
                    key="results_page_bottom",
                    on_change=_sync_results_page,
                    args=("results_page_bottom", "results_page"),
                )

    with tab_intake:
        _render_intake_tab(database)


if __name__ == "__main__":
    main()
