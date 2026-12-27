from __future__ import annotations

import hashlib
import math
import sqlite3
from dataclasses import replace
from typing import Any

import streamlit as st

from inventory import InventoryItem, SQLiteInventoryCache, _as_bool
from ui.common import _show_database_error
from ui.constants import BULK_EDIT_HEADING

_PAGE_SIZE_OPTIONS = ("50", "100", "200", "Tất cả")
_ALL_CATEGORIES = "Tất cả"
_EDITABLE_FIELDS = (
    "name",
    "category",
    "brand",
    "manufacturer",
    "has_invoice",
    "quantity",
    "unit",
    "location",
    "purchase_price",
    "sale_price",
    "notes",
)


def _cell_text(row: dict[str, Any], key: str) -> str:
    value = row.get(key, "")
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    return str(value).strip()


def _build_bulk_edit_updates(
    original_items: dict[str, InventoryItem],
    edited_rows: Any,
) -> list[InventoryItem]:
    records = (
        edited_rows
        if isinstance(edited_rows, list)
        else edited_rows.to_dict("records")
    )
    edited_by_sku: dict[str, dict[str, Any]] = {}
    for row in records:
        sku = _cell_text(row, "Mã hàng")
        if not sku or sku in edited_by_sku:
            raise ValueError("Danh sách chỉnh sửa có mã hàng trống hoặc bị lặp.")
        edited_by_sku[sku] = row
    if edited_by_sku.keys() != original_items.keys():
        raise ValueError("Danh sách mã hàng đã thay đổi; hãy bấm “Tải lại từ kho”.")

    changed_items: list[InventoryItem] = []
    for sku, current in original_items.items():
        row = edited_by_sku[sku]
        name = _cell_text(row, "Tên phụ tùng")
        if not name:
            raise ValueError(f"Tên phụ tùng của {sku} không được để trống.")
        try:
            quantity_value = float(row["Tồn kho"])
            purchase_price = float(row["Giá nhập"])
            sale_price = float(row["Giá bán"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Tồn kho hoặc giá của {sku} không hợp lệ.") from exc
        if (
            not math.isfinite(quantity_value)
            or not quantity_value.is_integer()
            or quantity_value < 0
        ):
            raise ValueError(f"Tồn kho của {sku} phải là số nguyên không âm.")
        if not math.isfinite(purchase_price) or purchase_price < 0:
            raise ValueError(f"Giá nhập của {sku} phải là số không âm.")
        if not math.isfinite(sale_price) or sale_price < 0:
            raise ValueError(f"Giá bán của {sku} phải là số không âm.")
        try:
            has_invoice = _as_bool(row.get("Hóa Đơn", current.has_invoice))
        except ValueError as exc:
            raise ValueError(f"Giá trị Hóa Đơn của {sku} không hợp lệ.") from exc

        updated = replace(
            current,
            name=name,
            category=_cell_text(row, "Danh mục"),
            brand=_cell_text(row, "Nơi nhập"),
            manufacturer=_cell_text(row, "Nhà sản xuất"),
            has_invoice=has_invoice,
            quantity=int(quantity_value),
            unit=_cell_text(row, "Đơn vị") or "cái",
            location=_cell_text(row, "Vị trí"),
            purchase_price=purchase_price,
            sale_price=sale_price,
            notes=_cell_text(row, "Ghi chú"),
        )
        if any(
            getattr(updated, field_name) != getattr(current, field_name)
            for field_name in _EDITABLE_FIELDS
        ):
            changed_items.append(updated)
    return changed_items


def _filter_items(
    database: SQLiteInventoryCache,
    query: str,
    category: str,
) -> list[InventoryItem]:
    if query.strip():
        items = [item for item, _ in database.search(query)]
    else:
        items = database.list_items()
    if category != _ALL_CATEGORIES:
        items = [item for item in items if item.category == category]
    return items


def _rows_from_items(items: list[InventoryItem]) -> list[dict[str, Any]]:
    return [
        {
            "Mã hàng": item.sku,
            "Tên phụ tùng": item.name,
            "Danh mục": item.category,
            "Nơi nhập": item.brand,
            "Nhà sản xuất": item.manufacturer,
            "Hóa Đơn": item.has_invoice,
            "Tồn kho": item.quantity,
            "Đơn vị": item.unit,
            "Vị trí": item.location,
            "Giá nhập": item.purchase_price,
            "Giá bán": item.sale_price,
            "Ghi chú": item.notes,
        }
        for item in items
    ]


def _render_bulk_edit_tab(database: SQLiteInventoryCache) -> None:
    st.subheader(BULK_EDIT_HEADING)
    st.caption(
        "Sửa trực tiếp các ô như bảng tính (hỗ trợ copy/paste nhiều ô theo hàng dọc hoặc ngang "
        "khi mở qua localhost/HTTPS). Cột **Mã hàng** được khóa để giữ nguyên tham chiếu; "
        "muốn đổi SKU hoặc ảnh sản phẩm, dùng tab **Tìm hàng**."
    )
    if "bulk_edit_success" in st.session_state:
        st.success(st.session_state.pop("bulk_edit_success"))

    all_items = database.list_items()
    categories = sorted({item.category for item in all_items if item.category})
    category_options = [_ALL_CATEGORIES, *categories]
    if st.session_state.get("bulk_edit_category") not in category_options:
        st.session_state["bulk_edit_category"] = _ALL_CATEGORIES

    filter_col, category_col, size_col = st.columns([2, 1, 1])
    with filter_col:
        query = st.text_input(
            "Lọc hàng hóa",
            placeholder="Mã hàng, tên, nơi nhập hoặc nhà sản xuất...",
            key="bulk_edit_query",
        )
    with category_col:
        category = st.selectbox(
            "Danh mục",
            category_options,
            key="bulk_edit_category",
        )
    with size_col:
        page_size_option = st.selectbox(
            "Số dòng / trang",
            _PAGE_SIZE_OPTIONS,
            key="bulk_edit_page_size",
        )

    matched_items = _filter_items(database, query, category)
    total = len(matched_items)
    if not matched_items:
        st.info("Không có mặt hàng nào phù hợp với bộ lọc hiện tại.")
        return

    filter_state = (query.strip(), category, page_size_option)
    if st.session_state.get("bulk_edit_filter_state") != filter_state:
        st.session_state["bulk_edit_filter_state"] = filter_state
        st.session_state["bulk_edit_page"] = 1

    if page_size_option == "Tất cả":
        pages = 1
        page = 1
        visible_items = matched_items
    else:
        page_size = int(page_size_option)
        pages = max(1, (total + page_size - 1) // page_size)
        current_page = min(max(1, int(st.session_state.get("bulk_edit_page", 1))), pages)
        st.session_state["bulk_edit_page"] = current_page
        if pages > 1:
            page = int(
                st.number_input(
                    f"Trang ({current_page}/{pages})",
                    min_value=1,
                    max_value=pages,
                    step=1,
                    key="bulk_edit_page",
                )
            )
        else:
            page = 1
        start = (page - 1) * page_size
        visible_items = matched_items[start : start + page_size]

    st.caption(
        f"Đang hiển thị {len(visible_items):,}/{total:,} mã hàng · Trang {page}/{pages}. "
        "Bấm **Lưu thay đổi** để ghi toàn bộ dòng đã sửa vào SQLite "
        "(thay đổi **Tồn kho** sẽ tự ghi lịch sử điều chỉnh)."
    )

    revision = int(st.session_state.get("bulk_edit_revision", 0))
    editor_token = hashlib.sha256(
        repr((filter_state, page, revision)).encode("utf-8")
    ).hexdigest()[:12]
    original_by_sku = {item.sku: item for item in visible_items}
    rows = _rows_from_items(visible_items)

    with st.form(f"bulk_edit_form_{editor_token}"):
        edited_rows = st.data_editor(
            rows,
            key=f"bulk_edit_editor_{editor_token}",
            hide_index=True,
            num_rows="fixed",
            disabled=["Mã hàng"],
            column_config={
                "Mã hàng": st.column_config.TextColumn(),
                "Tên phụ tùng": st.column_config.TextColumn(required=True),
                "Hóa Đơn": st.column_config.CheckboxColumn(),
                "Tồn kho": st.column_config.NumberColumn(
                    min_value=0,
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
            width="stretch",
        )
        save_col, reload_col = st.columns(2)
        with save_col:
            save_clicked = st.form_submit_button(
                "Lưu thay đổi",
                type="primary",
            )
        with reload_col:
            reload_clicked = st.form_submit_button("Tải lại từ kho")

    if reload_clicked:
        st.session_state["bulk_edit_revision"] = revision + 1
        st.rerun()

    if save_clicked:
        try:
            changed_items = _build_bulk_edit_updates(original_by_sku, edited_rows)
            if not changed_items:
                st.info("Không có thay đổi nào để lưu.")
                return
            updated_items = database.bulk_update(changed_items, created_by="streamlit")
        except ValueError as exc:
            st.error(str(exc))
            return
        except sqlite3.Error as exc:
            _show_database_error(exc)
            return

        quantity_changes = sum(
            1
            for item in updated_items
            if item.quantity != original_by_sku[item.sku].quantity
        )
        message = f"Đã lưu thay đổi cho {len(updated_items):,} mã hàng."
        if quantity_changes:
            message += f" Đã ghi {quantity_changes:,} dòng điều chỉnh tồn kho."
        st.session_state["bulk_edit_success"] = message
        st.session_state["bulk_edit_revision"] = revision + 1
        st.rerun()
