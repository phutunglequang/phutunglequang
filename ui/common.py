from __future__ import annotations

import hashlib
import math
import os
import re
import tempfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import streamlit as st
from PIL import Image
try:
    from streamlit.errors import StreamlitSecretNotFoundError
except ImportError:  # Streamlit 1.40
    StreamlitSecretNotFoundError = FileNotFoundError

from config import resolve_database_path, resolve_product_images_dir
from inventory import SQLiteInventoryCache, InventoryItem
from ui.constants import (
    MAX_PRODUCT_IMAGE_BYTES as _MAX_PRODUCT_IMAGE_BYTES,
    MAX_PRODUCT_IMAGE_PIXELS as _MAX_PRODUCT_IMAGE_PIXELS,
    PRODUCT_IMAGE_FORMATS as _PRODUCT_IMAGE_FORMATS,
    TIMEZONE_NAME,
)

def _secret(name: str, default: Any = None) -> Any:
    try:
        return st.secrets.get(name, default)
    except StreamlitSecretNotFoundError:
        return default


def _configured_database_path() -> Path:
    return resolve_database_path(secret_path=_secret("sqlite_path"))


def get_database() -> SQLiteInventoryCache:
    return SQLiteInventoryCache(_configured_database_path())


def _product_images_dir(database: SQLiteInventoryCache) -> Path:
    if database.path.resolve() == _configured_database_path().resolve():
        return resolve_product_images_dir(
            database_path=database.path,
            secret_dir=_secret("product_images_dir"),
        )
    return database.path.parent / "product_images"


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
    return _product_images_dir(database) / image_path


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
    image_directory = _product_images_dir(database)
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


def _show_database_error(exc: Exception) -> None:
    st.error(f"Thao tác với SQLite chưa hoàn tất: {exc}")


def _format_local_timestamp(value: str) -> str:
    if not value:
        return "—"
    return (
        datetime.fromisoformat(value)
        .astimezone(ZoneInfo(TIMEZONE_NAME))
        .strftime("%d/%m/%Y %H:%M")
    )
