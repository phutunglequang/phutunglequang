from __future__ import annotations

import json
from pathlib import Path
from typing import Any


_MODEL_PATH = Path(__file__).with_name("data_model.json")
_SUPPORTED_FIELD_TYPES = {"string", "integer", "number", "boolean", "object", "array"}


def _load_model() -> dict[str, Any]:
    with _MODEL_PATH.open(encoding="utf-8") as model_file:
        model = json.load(model_file)

    if not isinstance(model, dict) or model.get("schema_version") != 1:
        raise ValueError(f"Unsupported data model format in {_MODEL_PATH}.")
    entities = model.get("entities")
    constants = model.get("constants")
    if not isinstance(entities, dict) or not isinstance(constants, dict):
        raise ValueError(f"Data model must define entities and constants in {_MODEL_PATH}.")

    for constant_name, values in constants.items():
        if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
            raise ValueError(f"Data model constant {constant_name!r} must be a list of strings.")

    for entity_name, entity in entities.items():
        if not isinstance(entity, dict) or not isinstance(entity.get("fields"), dict):
            raise ValueError(f"Entity {entity_name!r} must define a fields object.")
        fields = entity["fields"]
        primary_key = entity.get("primary_key")
        if not isinstance(primary_key, list) or not primary_key or not set(primary_key) <= fields.keys():
            raise ValueError(f"Entity {entity_name!r} must define primary_key fields.")
        for field_name, definition in fields.items():
            if (
                not isinstance(definition, dict)
                or definition.get("type") not in _SUPPORTED_FIELD_TYPES
                or not isinstance(definition.get("label"), str)
                or not isinstance(definition.get("required"), bool)
            ):
                raise ValueError(f"Invalid definition for {entity_name}.{field_name}.")
            enum_constant = definition.get("enum_constant")
            if enum_constant is not None and enum_constant not in constants:
                raise ValueError(
                    f"Unknown enum constant {enum_constant!r} on {entity_name}.{field_name}."
                )

    inventory = entities.get("inventory")
    if inventory is None:
        raise ValueError("Data model must define the inventory entity.")
    compatibility = inventory.get("compatibility")
    if not isinstance(compatibility, dict):
        raise ValueError("Inventory entity must define compatibility settings.")
    python_fields = compatibility.get("canonical_to_python_fields")
    search_fields = inventory.get("search_text_fields")
    sheet_fields = compatibility.get("google_sheets_export_fields")
    if not isinstance(python_fields, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in python_fields.items()
    ):
        raise ValueError("Inventory canonical_to_python_fields must map strings to strings.")
    if not set(python_fields) <= inventory["fields"].keys():
        raise ValueError("Inventory Python field mappings must reference declared canonical fields.")
    if not isinstance(search_fields, list) or not all(
        isinstance(field, str) and field in python_fields.values() for field in search_fields
    ):
        raise ValueError("Inventory search_text_fields must reference mapped Python fields.")
    if not isinstance(sheet_fields, list) or not all(
        isinstance(field, str) and field in python_fields.values() for field in sheet_fields
    ):
        raise ValueError("Inventory Google Sheets fields must reference mapped Python fields.")
    return model


DATA_MODEL = _load_model()
ENTITY_SCHEMAS = DATA_MODEL["entities"]
CONSTANTS = DATA_MODEL["constants"]
ROLE_VALUES = tuple(CONSTANTS["roles"])
PURCHASE_RECEIPT_STATUS_VALUES = tuple(CONSTANTS["purchase_receipt_statuses"])
SALE_STATUS_VALUES = tuple(CONSTANTS["sale_statuses"])
STOCK_MOVEMENT_TYPE_VALUES = tuple(CONSTANTS["stock_movement_types"])
SYNC_OUTBOX_STATUS_VALUES = tuple(CONSTANTS["sync_outbox_statuses"])
INVENTORY_CANONICAL_TO_PYTHON_FIELDS = ENTITY_SCHEMAS["inventory"]["compatibility"][
    "canonical_to_python_fields"
]
INVENTORY_SEARCH_FIELDS = tuple(ENTITY_SCHEMAS["inventory"]["search_text_fields"])
SHEET_COLUMNS = tuple(
    ENTITY_SCHEMAS["inventory"]["compatibility"]["google_sheets_export_fields"]
)


def validate_inventory_python_fields(python_fields: set[str]) -> None:
    configured_fields = set(INVENTORY_CANONICAL_TO_PYTHON_FIELDS.values())
    missing_fields = configured_fields - python_fields
    if missing_fields:
        missing = ", ".join(sorted(missing_fields))
        raise ValueError(f"data_model.json references missing InventoryItem fields: {missing}")
