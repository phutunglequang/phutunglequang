from __future__ import annotations

import sqlite3

import streamlit as st

from inventory import InventoryItem, SQLiteInventoryCache
from sales import SQLiteSalesRepository
from ui.common import (
    _format_vnd,
    _parse_vnd,
    _remove_product_image,
    _show_database_error,
    _show_product_image,
    _store_product_image,
    _timestamp,
)
from ui.constants import SEARCH_PAGE_SIZE
from ui.sales_entry import _add_sale_cart_item, _render_provisional_invoice

_SEARCH_PAGE_SIZE_OPTIONS = (str(SEARCH_PAGE_SIZE), "50", "100", "200", "Tất cả")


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
                st.success(f"Đã xóa {item.sku} khỏi kho. Lịch sử giao dịch vẫn được giữ lại.")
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
            st.write(f"**Nhà sản xuất:** {item.manufacturer or '—'}")
            st.write(f"**Hóa Đơn:** {'Có' if item.has_invoice else 'Không'}")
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


_UNCATEGORIZED_LABEL = "Chưa phân loại"


def _category_label(item: InventoryItem) -> str:
    return item.category.strip() or _UNCATEGORIZED_LABEL


def _category_filter_options(matches: list[tuple[InventoryItem, float]]) -> list[str]:
    categories = {_category_label(item) for item, _ in matches}
    return _sort_category_labels(categories)


def _sort_category_labels(categories: set[str]) -> list[str]:
    return sorted(
        categories,
        key=lambda label: (label == _UNCATEGORIZED_LABEL, label.casefold(), label),
    )


def _filter_inventory_matches(
    matches: list[tuple[InventoryItem, float]],
    selected_categories: list[str] | tuple[str, ...],
) -> list[tuple[InventoryItem, float]]:
    if not selected_categories:
        return matches
    allowed = set(selected_categories)
    return [
        match
        for match in matches
        if _category_label(match[0]) in allowed
    ]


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
            manufacturer = st.text_input("Nhà sản xuất", value=values.manufacturer)
            has_invoice = st.checkbox("Hóa Đơn", value=values.has_invoice)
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
        manufacturer=manufacturer.strip(),
        has_invoice=has_invoice,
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


def _render_inventory_tab(
    database: SQLiteInventoryCache,
    sales: SQLiteSalesRepository,
) -> None:
    _render_provisional_invoice(database, sales)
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
        st.subheader("Tìm hàng")
        search_col, category_col, page_size_col = st.columns([2, 1, 1])
        with search_col:
            query = st.text_input(
                "Hàng hóa",
                placeholder="Mã hàng, tên, nơi nhập hoặc nhà sản xuất...",
                help="Tìm gần đúng trong dữ liệu SQLite local. Có thể bỏ trống và bật xem toàn bộ kho.",
                key="inventory_query",
            )
            show_all = st.checkbox(
                "Xem toàn bộ kho",
                help="Bật để duyệt danh sách toàn kho khi không nhập từ khóa.",
                key="show_all_inventory",
            )
        search_scope = (query.strip(), show_all)
        category_options = _sort_category_labels(
            {
                category.strip() or _UNCATEGORIZED_LABEL
                for category in database.list_categories()
            }
        )
        if st.session_state.get("results_search_scope") != search_scope:
            st.session_state["results_search_scope"] = search_scope
            st.session_state["results_category_filter"] = []
        else:
            current_categories = st.session_state.get("results_category_filter", [])
            st.session_state["results_category_filter"] = [
                category
                for category in current_categories
                if category in category_options
            ]

        with category_col:
            selected_categories = st.multiselect(
                "Danh mục",
                options=category_options,
                placeholder="Tất cả danh mục",
                key="results_category_filter",
                disabled=not category_options,
            )
        with page_size_col:
            page_size_option = st.selectbox(
                "Số dòng / trang",
                _SEARCH_PAGE_SIZE_OPTIONS,
                key="results_page_size",
            )

        if query.strip():
            base_matches = database.search(query)
        elif show_all or selected_categories:
            base_matches = database.search("")
        else:
            base_matches = []

        all_matches = _filter_inventory_matches(base_matches, selected_categories)
        base_total = len(base_matches)
        total = len(all_matches)
        page_size = (
            max(total, 1)
            if page_size_option == "Tất cả"
            else int(page_size_option)
        )
        pages = max(1, (total + page_size - 1) // page_size)
        results_filter = (
            query.strip(),
            show_all,
            tuple(selected_categories),
            page_size_option,
        )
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
            page_label = (
                f"Trang kết quả ({st.session_state['results_page']}/{pages})"
            )
            page = st.number_input(
                page_label,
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
        filter_suffix = (
            f" (đang lọc từ {base_total:,} kết quả)"
            if selected_categories
            else ""
        )
        if show_all or (selected_categories and not query.strip()):
            st.caption(
                f"Tổng kho: {total:,} mã hàng{filter_suffix} · Trang "
                f"{int(page)}/{pages} · {page_size_option} mã/trang."
            )
        elif query.strip():
            st.caption(
                f"Tìm thấy {total:,} mặt hàng phù hợp với “{query}”"
                f"{filter_suffix} · Trang {int(page)}/{pages} · "
                f"{page_size_option} mã/trang."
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
                        st.markdown(f"**{' · '.join(summary)}**")
                        if item.manufacturer:
                            st.caption(f"Nhà sản xuất: {item.manufacturer}")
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
                page_label,
                min_value=1,
                max_value=pages,
                step=1,
                key="results_page_bottom",
                on_change=_sync_results_page,
                args=("results_page_bottom", "results_page"),
            )
