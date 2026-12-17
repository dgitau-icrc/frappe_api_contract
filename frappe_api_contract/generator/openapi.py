from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any

from frappe_api_contract.generator.annotations import REF_PREFIX, SchemaBuilder
from frappe_api_contract.generator.discovery import ApiEndpoint, ControllerMethod, Parameter

OPENAPI_VERSION = "3.0.3"
ENDPOINT_PREFIX = "/api/method/"
ERROR_SCHEMA_NAME = "FrappeError"
REQUEST_BODY_METHODS = ("POST", "PUT", "PATCH")
CONTROLLER_METHOD_PATH = "/api/method/run_doc_method"
CONTROLLER_METHOD_TAG = "DocType methods"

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

# The status codes Frappe itself answers for a whitelisted call, from frappe.exceptions.
# Documenting them keeps a runtime contract test from reporting Frappe's own error envelope,
# a validation failure (417) or a missing document (404) as an undocumented status.
FRAPPE_ERROR_RESPONSES: dict[str, str] = {
	"400": "The request is invalid: a CSRF token is missing, or a parameter cannot be parsed.",
	"401": "Not authenticated: the session or the API key is missing or has expired.",
	"403": "Not permitted, or the session has expired.",
	"404": "The requested document, page or DocType does not exist.",
	"409": "A document with the same name already exists.",
	"415": "Unsupported media type for the request body.",
	"417": "Validation failed: `frappe.throw` answers 417 with the user-facing message.",
	"429": "The request was rate limited.",
	"500": "Unhandled exception inside the whitelisted method.",
}


@dataclass(frozen=True)
class ModuleDocument:
	"""The OpenAPI document of a single API module, used for the per-file declarations."""

	module: str
	document: dict


@dataclass(frozen=True)
class OpenApiDocument:
	document: dict
	modules: tuple[ModuleDocument, ...]
	diagnostics: tuple[str, ...]


def build_document(
	*,
	app: str,
	version: str,
	description: str,
	endpoints: list[ApiEndpoint],
	controller_methods: list[ControllerMethod] | None = None,
) -> OpenApiDocument:
	"""Build a deterministic OpenAPI 3.0 document, plus one document per API module."""
	builder = SchemaBuilder()
	error_ref = builder.add_named(ERROR_SCHEMA_NAME, ERROR_SCHEMA)
	info = {"title": f"{app} API", "version": version, "description": description}

	paths: dict[str, dict] = {}
	paths_by_module: dict[str, dict] = {}
	for endpoint in sorted(endpoints, key=lambda item: item.dotted_path):
		path = f"{ENDPOINT_PREFIX}{endpoint.dotted_path}"
		operations = {
			method.lower(): _operation(endpoint, method, builder, error_ref)
			for method in sorted(endpoint.http_methods)
		}
		paths[path] = operations
		paths_by_module.setdefault(endpoint.module, {})[path] = operations

	if controller_methods:
		paths[CONTROLLER_METHOD_PATH] = {
			"post": _controller_method_operation(controller_methods, builder, error_ref)
		}

	document = _assemble(info, paths, builder.schemas)
	modules = tuple(
		ModuleDocument(
			module=module,
			document=_assemble(info, module_paths, _reachable_schemas(module_paths, builder.schemas)),
		)
		for module, module_paths in sorted(paths_by_module.items())
	)

	return OpenApiDocument(document=document, modules=modules, diagnostics=tuple(builder.diagnostics))


def _assemble(info: dict, paths: dict, schemas: dict) -> dict:
	return {
		"openapi": OPENAPI_VERSION,
		"info": dict(info),
		"paths": dict(sorted(paths.items())),
		"components": {
			"schemas": dict(sorted(schemas.items())),
			"securitySchemes": SECURITY_SCHEMES,
		},
		"security": [{"frappe_session": []}, {"frappe_token": []}],
	}


def _reachable_schemas(paths: dict, schemas: dict) -> dict:
	"""Only the component schemas a module's paths actually reference, transitively."""
	needed: list[str] = []
	seen: set[str] = set()
	stack: list = [paths]

	while stack:
		node = stack.pop()
		if isinstance(node, dict):
			reference = node.get("$ref")
			if isinstance(reference, str) and reference.startswith(REF_PREFIX):
				name = reference[len(REF_PREFIX) :]
				if name not in seen:
					seen.add(name)
					needed.append(name)
					stack.append(schemas.get(name, {}))
			stack.extend(node.values())
		elif isinstance(node, list):
			stack.extend(node)

	return {name: schemas[name] for name in sorted(needed) if name in schemas}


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
	example: dict[str, Any] = {}
	for parameter in endpoint.parameters:
		if parameter.required:
			required.append(parameter.name)
		properties[parameter.name] = _parameter_schema(endpoint, parameter, builder)
		value = _example_value(
			builder,
			parameter.annotation,
			inspect.Parameter.empty if parameter.required else parameter.default,
		)
		if value is not None:
			example[parameter.name] = value

	body: dict[str, Any] = {"type": "object", "properties": properties, "additionalProperties": True}
	if required:
		body["required"] = required

	media: dict[str, Any] = {"schema": body}
	if example:
		media["example"] = example

	return {"required": bool(required), "content": {"application/json": media}}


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


def _example_value(builder: SchemaBuilder, annotation: Any, default: Any) -> Any:
	"""The declared default when it is JSON, else an example derived from the annotation."""
	if default is not inspect.Parameter.empty:
		value = SchemaBuilder.json_default(default)
		if value is not None:
			return value
	return builder.example(annotation)


def _controller_method_operation(
	methods: list[ControllerMethod], builder: SchemaBuilder, error_ref: dict
) -> dict:
	"""One operation for every whitelisted controller method Frappe runs via run_doc_method."""
	ordered = sorted(methods, key=lambda item: (item.doctype, item.method))
	doctypes = sorted({item.doctype for item in ordered})
	names = sorted({item.method for item in ordered})
	builder.diagnose(
		f"{len(ordered)} DocType controller method(s) are documented through "
		f"{CONTROLLER_METHOD_PATH}: their arguments are typed, their results are open objects"
	)

	return {
		"operationId": "run_doc_method_post",
		"summary": f"Run one of {len(ordered)} whitelisted DocType controller method(s)",
		"description": _controller_description(ordered),
		"tags": [CONTROLLER_METHOD_TAG],
		"requestBody": {
			"required": True,
			"content": {
				"application/json": {
					"schema": _controller_request_schema(ordered, doctypes, names, builder),
					"example": _controller_example(ordered, builder),
				}
			},
		},
		"responses": _controller_responses(error_ref),
		"x-frappe-method": "frappe.handler.run_doc_method",
		"x-frappe-doctype-methods": [_controller_entry(item, builder) for item in ordered],
	}


def _controller_request_schema(
	methods: list[ControllerMethod], doctypes: list[str], names: list[str], builder: SchemaBuilder
) -> dict:
	"""The run_doc_method body: which document, which method, with which arguments."""
	arguments: dict[str, dict] = {}
	required: list[str] = []
	for item in methods:
		if not item.parameters:
			continue
		arguments[item.method] = _arguments_schema(item, builder)
		if any(parameter.required for parameter in item.parameters):
			required.append(item.method)

	args: dict = {
		"type": "object",
		"additionalProperties": True,
		"description": "Keyword arguments of the selected method; see x-frappe-doctype-methods.",
	}
	if arguments:
		args["properties"] = dict(sorted(arguments.items()))
		if required:
			args["required"] = sorted(set(required))

	return {
		"type": "object",
		"required": ["method"],
		"properties": {
			"method": {
				"type": "string",
				"enum": names,
				"description": "Whitelisted method of the DocType controller.",
			},
			"dt": {
				"type": "string",
				"enum": doctypes,
				"description": "DocType that owns the method.",
			},
			"dn": {
				"type": "string",
				"description": "Name of the document to run the method on; the DocType name for a single.",
			},
			"args": args,
		},
	}


def _controller_example(methods: list[ControllerMethod], builder: SchemaBuilder) -> dict:
	"""A ready-to-send run_doc_method body, taken from the first documented method."""
	first = methods[0]
	args: dict[str, Any] = {}
	for parameter in first.parameters:
		value = _example_value(
			builder,
			parameter.annotation,
			inspect.Parameter.empty if parameter.required else parameter.default,
		)
		if value is not None:
			args[parameter.name] = value

	example: dict[str, Any] = {"method": first.method, "dt": first.doctype, "dn": "name"}
	if args:
		example["args"] = args
	return example


def _controller_description(methods: list[ControllerMethod]) -> str:
	lines = [
		"Whitelisted DocType controller methods have no `/api/method/...` URL of their own: "
		"Frappe runs them through `frappe.handler.run_doc_method`.",
		"",
		"Send `dt` (the DocType), `dn` (the document name, or the DocType name for a single) and "
		"`method` (the whitelisted method), with the method's arguments in `args`.",
		"",
		"| DocType | Method | Arguments | Access |",
		"| --- | --- | --- | --- |",
	]
	for item in methods:
		lines.append(
			f"| {_cell(item.doctype)} | `{item.method}` | {_arguments_cell(item)} | "
			f"{'guest or session' if item.allow_guest else 'session'} |"
		)
	return "\n".join(lines)


def _arguments_cell(method: ControllerMethod) -> str:
	if not method.parameters:
		return "—"

	parts = []
	for parameter in method.parameters:
		text = f"`{parameter.name}` ({_annotation_name(parameter.annotation)})"
		if parameter.required:
			text += " required"
		parts.append(text)
	return "<br>".join(parts)


def _controller_entry(method: ControllerMethod, builder: SchemaBuilder) -> dict:
	return {
		"doctype": method.doctype,
		"method": method.method,
		"summary": method.summary,
		"description": method.description,
		"httpMethods": sorted(method.http_methods),
		"allowGuest": method.allow_guest,
		"arguments": _arguments_schema(method, builder),
	}


def _arguments_schema(method: ControllerMethod, builder: SchemaBuilder) -> dict:
	properties: dict[str, dict] = {}
	required: list[str] = []
	for parameter in method.parameters:
		if parameter.required:
			required.append(parameter.name)
		properties[parameter.name] = _parameter_schema(method, parameter, builder)

	schema: dict = {"type": "object", "properties": properties, "additionalProperties": True}
	if required:
		schema["required"] = sorted(required)
	return schema


def _controller_responses(error_ref: dict) -> dict:
	return {
		"200": {
			"description": "Successful response. Frappe wraps the method result in `message`.",
			"content": {
				"application/json": {
					"schema": {"type": "object", "properties": {"message": {}}, "required": ["message"]}
				}
			},
		},
		**_error_responses(error_ref),
	}


def _error_responses(error_ref: dict) -> dict:
	"""The error envelope of every status code Frappe itself answers with."""
	return {
		status: {
			"description": description,
			"content": {"application/json": {"schema": error_ref}},
		}
		for status, description in FRAPPE_ERROR_RESPONSES.items()
	}


def _cell(value: str) -> str:
	"""A Markdown table cell: no pipes, no line breaks."""
	return " ".join(value.replace("|", "\\|").split())


def _annotation_name(annotation: Any) -> str:
	if annotation is inspect.Parameter.empty:
		return "any"
	return getattr(annotation, "__name__", None) or str(annotation)


def _responses(endpoint: ApiEndpoint, builder: SchemaBuilder, error_ref: dict) -> dict:
	payload = builder.build(endpoint.return_annotation)
	if endpoint.return_annotation is inspect.Parameter.empty:
		builder.diagnose(
			f"{endpoint.dotted_path}: no return annotation, the response is documented as an open object"
		)

	success: dict = {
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
	}
	example = builder.example(endpoint.return_annotation)
	if example is not None:
		success["content"]["application/json"]["example"] = {"message": example}

	return {
		"200": success,
		**_error_responses(error_ref),
	}
