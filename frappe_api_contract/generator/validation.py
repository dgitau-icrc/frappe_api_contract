from __future__ import annotations

import re
from typing import Any

from frappe_api_contract.exceptions import ContractError

HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch")
PARAMETER_LOCATIONS = ("query", "header", "path", "cookie")
SCHEMA_TYPES = ("object", "array", "string", "number", "integer", "boolean")
COMPONENT_NAME_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")
REF_PATTERN = re.compile(r"^#/components/schemas/([A-Za-z0-9._-]+)$")


def validate_document(document: dict) -> None:
	"""Validate the structural rules of the generated OpenAPI document.

	Raises ``ContractError`` listing every problem found.
	"""
	errors: list[str] = []

	if not isinstance(document.get("openapi"), str) or not document["openapi"].startswith("3."):
		errors.append("openapi: expected an OpenAPI 3.x version string")

	info = document.get("info")
	if not isinstance(info, dict):
		errors.append("info: missing")
	elif not info.get("title") or not info.get("version"):
		errors.append("info: 'title' and 'version' are required")

	schemas = _components_schemas(document, errors)
	paths = document.get("paths")
	if not isinstance(paths, dict) or not paths:
		errors.append("paths: at least one path is required")
		paths = {}

	operation_ids: dict[str, str] = {}
	for path, path_item in paths.items():
		if not path.startswith("/"):
			errors.append(f"paths: '{path}' must start with '/'")
		if not isinstance(path_item, dict) or not path_item:
			errors.append(f"paths['{path}']: no operations")
			continue
		for method, operation in path_item.items():
			where = f"{method.upper()} {path}"
			if method not in HTTP_METHODS:
				errors.append(f"paths['{path}']: unsupported key '{method}'")
				continue
			_validate_operation(operation, where, schemas, operation_ids, errors)

	_validate_security(document, errors)

	if errors:
		raise ContractError("Generated OpenAPI document is invalid:\n- " + "\n- ".join(errors))


def _components_schemas(document: dict, errors: list[str]) -> dict:
	components = document.get("components")
	if not isinstance(components, dict):
		errors.append("components: missing")
		return {}

	schemas = components.get("schemas")
	if not isinstance(schemas, dict) or not schemas:
		errors.append("components.schemas: at least one schema is required")
		return {}

	for name, schema in schemas.items():
		if not COMPONENT_NAME_PATTERN.match(name):
			errors.append(f"components.schemas: invalid name '{name}'")
		_validate_schema(schema, f"components.schemas.{name}", schemas, errors)

	return schemas


def _validate_operation(
	operation: Any, where: str, schemas: dict, operation_ids: dict[str, str], errors: list[str]
) -> None:
	if not isinstance(operation, dict):
		errors.append(f"{where}: operation must be an object")
		return

	operation_id = operation.get("operationId")
	if not isinstance(operation_id, str) or not operation_id:
		errors.append(f"{where}: operationId is required")
	elif operation_id in operation_ids:
		errors.append(
			f"{where}: duplicate operationId '{operation_id}' (also used by {operation_ids[operation_id]})"
		)
	else:
		operation_ids[operation_id] = where

	for parameter in operation.get("parameters", []) or []:
		_validate_parameter(parameter, where, schemas, errors)

	request_body = operation.get("requestBody")
	if request_body is not None:
		content = request_body.get("content") if isinstance(request_body, dict) else None
		if not isinstance(content, dict) or not content:
			errors.append(f"{where}: requestBody.content is required")
		else:
			for media_type, media in content.items():
				_validate_schema(media.get("schema"), f"{where} requestBody {media_type}", schemas, errors)

	responses = operation.get("responses")
	if not isinstance(responses, dict) or not responses:
		errors.append(f"{where}: responses are required")
		return

	for status, response in responses.items():
		if not isinstance(status, str) or not (status.isdigit() or status == "default"):
			errors.append(f"{where}: invalid response code '{status}'")
		if not isinstance(response, dict):
			errors.append(f"{where}: response '{status}' must be an object")
			continue
		if not response.get("description"):
			errors.append(f"{where}: response '{status}' needs a description")
		for media_type, media in (response.get("content") or {}).items():
			_validate_schema(media.get("schema"), f"{where} {status} {media_type}", schemas, errors)


def _validate_parameter(parameter: Any, where: str, schemas: dict, errors: list[str]) -> None:
	if not isinstance(parameter, dict):
		errors.append(f"{where}: parameter must be an object")
		return
	if not parameter.get("name"):
		errors.append(f"{where}: parameter name is required")
	if parameter.get("in") not in PARAMETER_LOCATIONS:
		errors.append(f"{where}: parameter '{parameter.get('name')}' has invalid 'in'")
	_validate_schema(parameter.get("schema"), f"{where} parameter {parameter.get('name')}", schemas, errors)


def _validate_schema(schema: Any, where: str, schemas: dict, errors: list[str]) -> None:
	if not isinstance(schema, dict):
		errors.append(f"{where}: schema must be an object")
		return

	reference = schema.get("$ref")
	if reference is not None:
		match = REF_PATTERN.match(reference) if isinstance(reference, str) else None
		if not match:
			errors.append(f"{where}: unsupported $ref '{reference}'")
		elif match.group(1) not in schemas:
			errors.append(f"{where}: $ref '{reference}' does not resolve")
		return

	schema_type = schema.get("type")
	if schema_type is not None and schema_type not in SCHEMA_TYPES:
		errors.append(f"{where}: invalid type '{schema_type}'")

	for key in ("anyOf", "oneOf", "allOf"):
		branches = schema.get(key)
		if branches is None:
			continue
		if not isinstance(branches, list) or not branches:
			errors.append(f"{where}: '{key}' must be a non-empty list")
			continue
		for index, branch in enumerate(branches):
			_validate_schema(branch, f"{where}.{key}[{index}]", schemas, errors)

	if "enum" in schema and (not isinstance(schema["enum"], list) or not schema["enum"]):
		errors.append(f"{where}: 'enum' must be a non-empty list")

	properties = schema.get("properties")
	if properties is not None:
		if not isinstance(properties, dict):
			errors.append(f"{where}: 'properties' must be an object")
		else:
			for name, value in properties.items():
				_validate_schema(value, f"{where}.{name}", schemas, errors)

	required = schema.get("required")
	if required is not None:
		if not isinstance(required, list) or not all(isinstance(item, str) for item in required):
			errors.append(f"{where}: 'required' must be a list of property names")
		elif isinstance(properties, dict):
			missing = sorted(set(required) - set(properties))
			if missing:
				errors.append(f"{where}: 'required' lists undeclared properties: {', '.join(missing)}")

	if schema_type == "array" and "items" not in schema:
		errors.append(f"{where}: array schemas need 'items'")
	if "items" in schema:
		_validate_schema(schema["items"], f"{where}.items", schemas, errors)

	additional = schema.get("additionalProperties")
	if isinstance(additional, dict):
		_validate_schema(additional, f"{where}.additionalProperties", schemas, errors)


def _validate_security(document: dict, errors: list[str]) -> None:
	schemes = (document.get("components") or {}).get("securitySchemes") or {}
	for requirement in document.get("security", []) or []:
		for name in requirement:
			if name not in schemes:
				errors.append(f"security: unknown scheme '{name}'")
