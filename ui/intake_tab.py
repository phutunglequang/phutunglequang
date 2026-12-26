from __future__ import annotations

import inspect
import math
import sqlite3
import uuid
from dataclasses import replace
from typing import Any

import streamlit as st

from intake import TEMPLATE_COLUMNS, IntakeDraft, apply_intake, build_csv_template, parse_intake_upload
from inventory import InventoryItem, SQLiteInventoryCache, _as_bool
from ui.common import (
    _format_vnd,
    _remove_product_image,
    _show_database_error,
    _store_product_image,
)
from ui.constants import (
    INTAKE_IMPORT_HEADING,
    INTAKE_ITEM_HEADING,
    INTAKE_QUEUE_HEADING,
    MAX_INTAKE_FILE_BYTES as _MAX_INTAKE_FILE_BYTES,
)
from ui.inventory_tab import _item_form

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
            manufacturer=str(row.get("Nhà sản xuất", "") or "").strip(),
            has_invoice=_as_bool(row.get("Hóa Đơn", draft.item.has_invoice)),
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
    st.subheader(f"{INTAKE_QUEUE_HEADING} ({len(drafts):,} mã)")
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
                "Nhà sản xuất": draft.item.manufacturer,
                "Hóa Đơn": draft.item.has_invoice,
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
                "Hóa Đơn": st.column_config.CheckboxColumn(),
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
    st.subheader(INTAKE_ITEM_HEADING)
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
    st.subheader(INTAKE_IMPORT_HEADING)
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
