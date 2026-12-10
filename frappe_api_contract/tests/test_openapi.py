from __future__ import annotations

import inspect
import json
import unittest
from typing import TypedDict

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.discovery import ApiEndpoint, Parameter
from frappe_api_contract.generator.openapi import build_document
from frappe_api_contract.generator.validation import validate_document
from frappe_api_contract.tests.support import install_frappe_stub

install_frappe_stub()

ENDPOINT_PATH = "/api/method/demo_app.api.sample.list_items"


class Item(TypedDict):
	name: str


def endpoint(
	function: str = "list_items",
	methods: tuple[str, ...] = ("GET",),
	parameters: tuple[Parameter, ...] = (),
	return_annotation=inspect.Parameter.empty,
	allow_guest: bool = False,
	description: str = "",
) -> ApiEndpoint:
	return ApiEndpoint(
		module="demo_app.api.sample",
		function=function,
		http_methods=methods,
		allow_guest=allow_guest,
		summary=f"{function} summary",
		description=description,
		parameters=parameters,
		return_annotation=return_annotation,
	)


def build(endpoints: list[ApiEndpoint]):
	return build_document(app="demo_app", version="1.2.3", description="Demo API", endpoints=endpoints)


def document(endpoints: list[ApiEndpoint]) -> dict:
	return build(endpoints).document


def operation(doc: dict, method: str = "get", path: str = ENDPOINT_PATH) -> dict:
	return doc["paths"][path][method]


def message_schema(doc: dict, method: str = "get") -> dict:
	return operation(doc, method)["responses"]["200"]["content"]["application/json"]["schema"]["properties"][
		"message"
	]


class StructureTest(unittest.TestCase):
	def test_document_has_required_members(self) -> None:
		doc = document([endpoint(return_annotation=list[Item])])

		self.assertEqual(doc["openapi"], "3.0.3")
		self.assertEqual(
			doc["info"], {"title": "demo_app API", "version": "1.2.3", "description": "Demo API"}
		)
		self.assertEqual(list(doc["paths"]), [ENDPOINT_PATH])
		self.assertIn("FrappeError", doc["components"]["schemas"])
		self.assertIn("frappe_session", doc["components"]["securitySchemes"])
		validate_document(doc)

	def test_response_wraps_result_in_message(self) -> None:
		doc = document([endpoint(return_annotation=list[Item])])
		payload = operation(doc)["responses"]["200"]["content"]["application/json"]["schema"]

		self.assertEqual(payload["required"], ["message"])
		self.assertEqual(
			message_schema(doc), {"type": "array", "items": {"$ref": "#/components/schemas/Item"}}
		)
		self.assertEqual(
			operation(doc)["responses"]["500"]["content"]["application/json"]["schema"]["$ref"],
			"#/components/schemas/FrappeError",
		)

	def test_operation_ids_are_unique_and_stable(self) -> None:
		doc = document([endpoint(methods=("GET", "POST"))])
		operations = doc["paths"][ENDPOINT_PATH]
		self.assertEqual(
			sorted(item["operationId"] for item in operations.values()),
			["demo_app_api_sample_list_items_get", "demo_app_api_sample_list_items_post"],
		)

	def test_get_uses_query_parameters_and_post_uses_request_body(self) -> None:
		parameters = (
			Parameter(name="limit", annotation=int, required=False, default=10),
			Parameter(name="name", annotation=str, required=True),
		)
		doc = document([endpoint(methods=("GET", "POST"), parameters=parameters)])

		self.assertEqual(
			operation(doc)["parameters"],
			[
				{
					"name": "limit",
					"in": "query",
					"required": False,
					"schema": {"type": "integer", "default": 10},
				},
				{"name": "name", "in": "query", "required": True, "schema": {"type": "string"}},
			],
		)
		body = operation(doc, "post")["requestBody"]
		self.assertTrue(body["required"])
		self.assertEqual(sorted(body["content"]["application/json"]["schema"]["required"]), ["name"])

	def test_guest_endpoints_allow_anonymous_access(self) -> None:
		doc = document([endpoint(allow_guest=True)])
		self.assertTrue(operation(doc)["x-frappe-allow-guest"])
		self.assertIn({}, operation(doc)["security"])
		self.assertNotIn("security", operation(document([endpoint()])))

	def test_missing_return_annotation_is_diagnosed(self) -> None:
		result = build([endpoint()])
		self.assertEqual(message_schema(result.document), {})
		self.assertTrue(any("no return annotation" in message for message in result.diagnostics))

	def test_generation_is_deterministic(self) -> None:
		endpoints = [
			endpoint(function="b", methods=("POST",), return_annotation=Item),
			endpoint(function="a"),
		]
		first = json.dumps(document(endpoints), indent=2, sort_keys=True)
		second = json.dumps(document(list(reversed(endpoints))), indent=2, sort_keys=True)

		self.assertEqual(first, second)
		self.assertNotIn("/tmp", first)


class ValidationTest(unittest.TestCase):
	def test_dangling_reference_is_rejected(self) -> None:
		doc = document([endpoint(return_annotation=Item)])
		message_schema(doc)["$ref"] = "#/components/schemas/Missing"

		with self.assertRaises(ContractError) as raised:
			validate_document(doc)

		self.assertIn("does not resolve", str(raised.exception))

	def test_duplicate_operation_ids_are_rejected(self) -> None:
		doc = document([endpoint(methods=("GET", "POST"))])
		operations = doc["paths"][ENDPOINT_PATH]
		operations["post"]["operationId"] = operations["get"]["operationId"]

		with self.assertRaises(ContractError) as raised:
			validate_document(doc)

		self.assertIn("duplicate operationId", str(raised.exception))

	def test_array_without_items_is_rejected(self) -> None:
		doc = document([endpoint(return_annotation=Item)])
		message_schema(doc).clear()
		message_schema(doc)["type"] = "array"

		with self.assertRaises(ContractError) as raised:
			validate_document(doc)

		self.assertIn("need 'items'", str(raised.exception))

	def test_missing_responses_are_rejected(self) -> None:
		doc = document([endpoint()])
		operation(doc)["responses"] = {}

		with self.assertRaises(ContractError):
			validate_document(doc)


if __name__ == "__main__":
	unittest.main()
