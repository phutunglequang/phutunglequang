import unittest
from dataclasses import fields

from data_model import (
    ENTITY_SCHEMAS,
    INVENTORY_CANONICAL_TO_PYTHON_FIELDS,
    INVENTORY_SEARCH_FIELDS,
    ROLE_VALUES,
    SHEET_COLUMNS,
    validate_inventory_python_fields,
)
from inventory import InventoryItem


class DataModelTests(unittest.TestCase):
    def test_inventory_contract_matches_python_model_and_integrations(self) -> None:
        python_fields = {field.name for field in fields(InventoryItem)}
        mapped_fields = set(INVENTORY_CANONICAL_TO_PYTHON_FIELDS.values())

        self.assertIn("manufacturer", python_fields)
        self.assertIn("has_invoice", python_fields)
        self.assertIs(
            ENTITY_SCHEMAS["inventory"]["fields"]["has_invoice"]["default"],
            False,
        )
        self.assertNotIn("compatible_vehicle", python_fields)
        self.assertLessEqual(mapped_fields, python_fields)
        self.assertLessEqual(set(INVENTORY_SEARCH_FIELDS), python_fields)
        self.assertLessEqual(set(SHEET_COLUMNS), python_fields)
        self.assertEqual(
            SHEET_COLUMNS,
            tuple(ENTITY_SCHEMAS["inventory"]["compatibility"]["google_sheets_export_fields"]),
        )

    def test_schema_constants_include_defined_access_roles(self) -> None:
        self.assertEqual(ROLE_VALUES, ("employee", "manager", "admin"))

    def test_inventory_contract_rejects_missing_python_fields(self) -> None:
        with self.assertRaisesRegex(ValueError, "missing InventoryItem fields"):
            validate_inventory_python_fields({"sku", "name"})


if __name__ == "__main__":
    unittest.main()
