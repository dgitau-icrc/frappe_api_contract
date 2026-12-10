from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any

from frappe_api_contract.generator.annotations import SchemaBuilder
from frappe_api_contract.generator.discovery import ApiEndpoint

OPENAPI_VERSION = "3.0.3"
ENDPOINT_PREFIX = "/api/method/"
ERROR_SCHEMA_NAME = "FrappeError"
REQUEST_BODY_METHODS = ("POST", "PUT", "PATCH")

SECURITY_SCHEMES: dict[str, dict] = {
	"frappe_session": {
		"type": "apiKey",
		"in": "cookie",
		"name": "sid",
		"description": "Frappe session cookie, set by /api/method/login.",
	},
	"frappe_token": {
		"type": "apiKey",
		"in": "header",
		"name": "Authorization",
		"description": "API key and secret: `token <api_key>:<api_secret>`.",
	},
}

ERROR_SCHEMA: dict = {
	"type": "object",
	"description": "Frappe error envelope. Frappe answers failed whitelisted calls with these members.",
	"properties": {
		"exc_type": {"type": "string", "description": "Exception class name."},
		"exception": {"type": "string", "description": "Traceback of the failure."},
		"_server_messages": {"type": "string", "description": "JSON-encoded list of user-facing messages."},
		"_error_message": {"type": "string"},
	},
}


@dataclass(frozen=True)
class OpenApiDocument:
	document: dict
	diagnostics: tuple[str, ...]


def build_document(
	*,
	app: str,
	version: str,
	description: str,
	endpoints: list[ApiEndpoint],
) -> OpenApiDocument:
	"""Build a deterministic OpenAPI 3.0 document for the given endpoints."""
	builder = SchemaBuilder()
	error_ref = builder.add_named(ERROR_SCHEMA_NAME, ERROR_SCHEMA)

	paths: dict[str, dict] = {}
	for endpoint in sorted(endpoints, key=lambda item: item.dotted_path):
		path = f"{ENDPOINT_PREFIX}{endpoint.dotted_path}"
		paths[path] = {
			method.lower(): _operation(endpoint, method, builder, error_ref)
			for method in sorted(endpoint.http_methods)
		}

	document = {
		"openapi": OPENAPI_VERSION,
		"info": {"title": f"{app} API", "version": version, "description": description},
		"paths": dict(sorted(paths.items())),
		"components": {
			"schemas": dict(sorted(builder.schemas.items())),
			"securitySchemes": SECURITY_SCHEMES,
		},
		"security": [{"frappe_session": []}, {"frappe_token": []}],
	}

	return OpenApiDocument(document=document, diagnostics=tuple(builder.diagnostics))


def _operation(endpoint: ApiEndpoint, method: str, builder: SchemaBuilder, error_ref: dict) -> dict:
	operation: dict = {
		"operationId": f"{endpoint.dotted_path.replace('.', '_')}_{method.lower()}",
		"summary": endpoint.summary,
		"tags": [endpoint.module],
		"responses": _responses(endpoint, builder, error_ref),
		"x-frappe-method": endpoint.dotted_path,
		"x-frappe-http-methods": sorted(endpoint.http_methods),
	}

	if endpoint.description:
		operation["description"] = endpoint.description
	if endpoint.allow_guest:
		operation["x-frappe-allow-guest"] = True
		operation["security"] = [{}, {"frappe_session": []}, {"frappe_token": []}]

	if method in REQUEST_BODY_METHODS:
		operation["requestBody"] = _request_body(endpoint, builder)
	else:
		parameters = _query_parameters(endpoint, builder)
		if parameters:
			operation["parameters"] = parameters

	return operation


def _request_body(endpoint: ApiEndpoint, builder: SchemaBuilder) -> dict:
	properties: dict[str, dict] = {}
	required: list[str] = []
	for parameter in endpoint.parameters:
		if parameter.required:
			required.append(parameter.name)
		properties[parameter.name] = _parameter_schema(endpoint, parameter, builder)

	body: dict[str, Any] = {"type": "object", "properties": properties, "additionalProperties": True}
	if required:
		body["required"] = required

	return {"required": bool(required), "content": {"application/json": {"schema": body}}}


def _query_parameters(endpoint: ApiEndpoint, builder: SchemaBuilder) -> list[dict]:
	parameters = []
	for parameter in endpoint.parameters:
		parameters.append(
			{
				"name": parameter.name,
				"in": "query",
				"required": parameter.required,
				"schema": _parameter_schema(endpoint, parameter, builder),
			}
		)
	return parameters


def _parameter_schema(endpoint: ApiEndpoint, parameter, builder: SchemaBuilder) -> dict:
	schema = builder.build(parameter.annotation)
	if not schema and parameter.annotation is inspect.Parameter.empty:
		builder.diagnose(
			f"{endpoint.dotted_path}: parameter '{parameter.name}' has no annotation, "
			"documented as an open value"
		)
	if not parameter.required:
		default = SchemaBuilder.json_default(parameter.default)
		if default is not None:
			schema = {**schema, "default": default}
	return schema


def _responses(endpoint: ApiEndpoint, builder: SchemaBuilder, error_ref: dict) -> dict:
	payload = builder.build(endpoint.return_annotation)
	if endpoint.return_annotation is inspect.Parameter.empty:
		builder.diagnose(
			f"{endpoint.dotted_path}: no return annotation, the response is documented as an open object"
		)

	return {
		"200": {
			"description": "Successful response. Frappe wraps the method result in `message`.",
			"content": {
				"application/json": {
					"schema": {
						"type": "object",
						"properties": {"message": payload},
						"required": ["message"],
					}
				}
			},
		},
		"403": {
			"description": "Not permitted, or the session has expired.",
			"content": {"application/json": {"schema": error_ref}},
		},
		"500": {
			"description": "Unhandled exception inside the whitelisted method.",
			"content": {"application/json": {"schema": error_ref}},
		},
	}
