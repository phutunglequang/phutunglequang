from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent
CONFIG_PATH = PROJECT_ROOT / "config.toml"
DEFAULT_SQLITE_PATH = "data/inventory_cache.sqlite3"
DEFAULT_PRODUCT_IMAGES_DIR_NAME = "product_images"
SQLITE_PATH_ENV = "INVENTORY_SQLITE_PATH"
PRODUCT_IMAGES_DIR_ENV = "INVENTORY_PRODUCT_IMAGES_DIR"
_SUPPORTED_PATH_KEYS = frozenset({"sqlite_path", "product_images_dir"})


def _load_paths_section(config_path: Path = CONFIG_PATH) -> dict[str, str]:
    if not config_path.is_file():
        return {}
    with config_path.open("rb") as config_file:
        raw_config = tomllib.load(config_file)
    paths_section = raw_config.get("paths", {})
    if not isinstance(paths_section, dict):
        raise ValueError(f"Mục [paths] trong {config_path} phải là một bảng TOML.")
    unknown_keys = sorted(set(paths_section) - _SUPPORTED_PATH_KEYS)
    if unknown_keys:
        joined = ", ".join(unknown_keys)
        raise ValueError(f"Khóa không được hỗ trợ trong [paths] của {config_path}: {joined}.")
    parsed: dict[str, str] = {}
    for key in _SUPPORTED_PATH_KEYS:
        if key not in paths_section:
            continue
        value = paths_section[key]
        if not isinstance(value, str):
            raise ValueError(f"paths.{key} trong {config_path} phải là chuỗi.")
        stripped = value.strip()
        if stripped:
            parsed[key] = stripped
    return parsed


def _normalize_path_override(value: Any, label: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, (str, Path)):
        text = str(value).strip()
        return text or None
    raise ValueError(f"{label} phải là chuỗi đường dẫn.")


def _resolve_relative_to_root(raw_path: str | Path) -> Path:
    path = Path(raw_path).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path


def resolve_database_path(
    explicit_path: str | Path | None = None,
    *,
    secret_path: Any = None,
    config_path: Path = CONFIG_PATH,
) -> Path:
    override = _normalize_path_override(explicit_path, "database path")
    if override is not None:
        return _resolve_relative_to_root(override)

    secret_override = _normalize_path_override(secret_path, "secrets.sqlite_path")
    if secret_override is not None:
        return _resolve_relative_to_root(secret_override)

    env_override = _normalize_path_override(os.getenv(SQLITE_PATH_ENV), SQLITE_PATH_ENV)
    if env_override is not None:
        return _resolve_relative_to_root(env_override)

    configured_paths = _load_paths_section(config_path)
    return _resolve_relative_to_root(configured_paths.get("sqlite_path", DEFAULT_SQLITE_PATH))


def resolve_product_images_dir(
    database_path: Path | None = None,
    explicit_dir: str | Path | None = None,
    *,
    secret_dir: Any = None,
    config_path: Path = CONFIG_PATH,
) -> Path:
    override = _normalize_path_override(explicit_dir, "product_images_dir")
    if override is not None:
        return _resolve_relative_to_root(override)

    secret_override = _normalize_path_override(secret_dir, "secrets.product_images_dir")
    if secret_override is not None:
        return _resolve_relative_to_root(secret_override)

    env_override = _normalize_path_override(
        os.getenv(PRODUCT_IMAGES_DIR_ENV),
        PRODUCT_IMAGES_DIR_ENV,
    )
    if env_override is not None:
        return _resolve_relative_to_root(env_override)

    configured_paths = _load_paths_section(config_path)
    configured_dir = configured_paths.get("product_images_dir")
    if configured_dir is not None:
        return _resolve_relative_to_root(configured_dir)

    resolved_database_path = (
        database_path
        if database_path is not None
        else resolve_database_path(config_path=config_path)
    )
    return resolved_database_path.parent / DEFAULT_PRODUCT_IMAGES_DIR_NAME
