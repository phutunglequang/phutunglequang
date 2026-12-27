from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import config
from ui import common


class ConfigTests(unittest.TestCase):
    def test_defaults_when_config_file_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            missing_config = Path(directory) / "missing.toml"
            with mock.patch.dict(os.environ, {}, clear=True):
                db_path = config.resolve_database_path(config_path=missing_config)
                images_dir = config.resolve_product_images_dir(
                    database_path=db_path,
                    config_path=missing_config,
                )

            self.assertEqual(db_path, config.PROJECT_ROOT / "data/inventory_cache.sqlite3")
            self.assertEqual(images_dir, db_path.parent / "product_images")

    def test_reads_relative_and_absolute_paths_from_toml(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            absolute_images = (Path(directory) / "images").resolve()
            config_path = Path(directory) / "config.toml"
            config_path.write_text(
                f"""
[paths]
sqlite_path = "custom_data/shop.sqlite3"
product_images_dir = '{absolute_images}'
""".strip(),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {}, clear=True):
                db_path = config.resolve_database_path(config_path=config_path)
                images_dir = config.resolve_product_images_dir(
                    database_path=db_path,
                    config_path=config_path,
                )

            self.assertEqual(db_path, config.PROJECT_ROOT / "custom_data/shop.sqlite3")
            self.assertEqual(images_dir, absolute_images)

    def test_empty_product_images_dir_falls_back_beside_database(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.toml"
            db_file = (Path(directory) / "db" / "inventory.sqlite3").resolve()
            config_path.write_text(
                f"""
[paths]
sqlite_path = '{db_file}'
product_images_dir = ""
""".strip(),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {}, clear=True):
                db_path = config.resolve_database_path(config_path=config_path)
                images_dir = config.resolve_product_images_dir(
                    database_path=db_path,
                    config_path=config_path,
                )

            self.assertEqual(db_path, db_file)
            self.assertEqual(images_dir, db_file.parent / "product_images")

    def test_override_priority_explicit_then_secret_then_env_then_config(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.toml"
            config_path.write_text(
                """
[paths]
sqlite_path = "from_config/db.sqlite3"
product_images_dir = "from_config/images"
""".strip(),
                encoding="utf-8",
            )
            env = {
                config.SQLITE_PATH_ENV: "from_env/db.sqlite3",
                config.PRODUCT_IMAGES_DIR_ENV: "from_env/images",
            }
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(
                    config.resolve_database_path("from_cli/db.sqlite3", secret_path="from_secret/db.sqlite3", config_path=config_path),
                    config.PROJECT_ROOT / "from_cli/db.sqlite3",
                )
                self.assertEqual(
                    config.resolve_database_path(secret_path="from_secret/db.sqlite3", config_path=config_path),
                    config.PROJECT_ROOT / "from_secret/db.sqlite3",
                )
                self.assertEqual(
                    config.resolve_database_path(config_path=config_path),
                    config.PROJECT_ROOT / "from_env/db.sqlite3",
                )
                self.assertEqual(
                    config.resolve_product_images_dir(explicit_dir="from_cli/images", secret_dir="from_secret/images", config_path=config_path),
                    config.PROJECT_ROOT / "from_cli/images",
                )
                self.assertEqual(
                    config.resolve_product_images_dir(secret_dir="from_secret/images", config_path=config_path),
                    config.PROJECT_ROOT / "from_secret/images",
                )
                self.assertEqual(
                    config.resolve_product_images_dir(config_path=config_path),
                    config.PROJECT_ROOT / "from_env/images",
                )

            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(
                    config.resolve_database_path(config_path=config_path),
                    config.PROJECT_ROOT / "from_config/db.sqlite3",
                )
                self.assertEqual(
                    config.resolve_product_images_dir(config_path=config_path),
                    config.PROJECT_ROOT / "from_config/images",
                )

    def test_rejects_unknown_key_and_non_string_value(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            unknown_key_config = Path(directory) / "unknown.toml"
            unknown_key_config.write_text(
                """
[paths]
image_dir = "images"
""".strip(),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "Khóa không được hỗ trợ"):
                config.resolve_database_path(config_path=unknown_key_config)

            bad_type_config = Path(directory) / "bad_type.toml"
            bad_type_config.write_text(
                """
[paths]
sqlite_path = 123
""".strip(),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "phải là chuỗi"):
                config.resolve_database_path(config_path=bad_type_config)

    def test_ui_common_uses_configured_images_dir_for_configured_database(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "db" / "inventory.sqlite3"
            custom_images_dir = Path(directory) / "custom_images"
            env = {
                config.SQLITE_PATH_ENV: str(db_path),
                config.PRODUCT_IMAGES_DIR_ENV: str(custom_images_dir),
            }
            with mock.patch.dict(os.environ, env):
                database = SimpleNamespace(path=db_path)
                self.assertEqual(
                    common._product_image_path(database, "sample.png"),
                    custom_images_dir / "sample.png",
                )

                other_database = SimpleNamespace(path=Path(directory) / "other" / "inventory.sqlite3")
                self.assertEqual(
                    common._product_image_path(other_database, "sample.png"),
                    other_database.path.parent / "product_images" / "sample.png",
                )

    def test_repo_config_toml_loads_default_paths(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                config.resolve_database_path(),
                config.PROJECT_ROOT / "data/inventory_cache.sqlite3",
            )
            self.assertEqual(
                config.resolve_product_images_dir(),
                config.PROJECT_ROOT / "data/product_images",
            )


if __name__ == "__main__":
    unittest.main()
