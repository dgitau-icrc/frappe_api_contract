from __future__ import annotations

import inspect
import json
import unittest
from typing import Literal, TypedDict

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.discovery import ApiEndpoint, ControllerMethod, Parameter
from frappe_api_contract.generator.openapi import build_document
from frappe_api_contract.generator.validation import validate_document
from frappe_api_contract.tests.support import install_frappe_stub

install_frappe_stub()

ENDPOINT_PATH = "/api/method/demo_app.api.sample.list_items"
CONTROLLER_PATH = "/api/method/run_doc_method"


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

	def test_every_frappe_error_status_is_documented(self) -> None:
		doc = document([endpoint(return_annotation=list[Item])])
		responses = operation(doc)["responses"]

		for status in ("400", "401", "403", "404", "409", "415", "417", "429", "500"):
			with self.subTest(status=status):
				self.assertIn(status, responses)
				self.assertTrue(responses[status]["description"])
				self.assertEqual(
					responses[status]["content"]["application/json"]["schema"]["$ref"],
					"#/components/schemas/FrappeError",
				)
		self.assertEqual(
			sorted(responses),
			["200", "400", "401", "403", "404", "409", "415", "417", "429", "500"],
		)
		validate_document(doc)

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


class ModuleSplitTest(unittest.TestCase):
	def endpoint(self, module: str, function: str, return_annotation=inspect.Parameter.empty) -> ApiEndpoint:
		return ApiEndpoint(
			module=module,
			function=function,
			http_methods=("GET",),
			allow_guest=False,
			summary=function,
			description="",
			parameters=(),
			return_annotation=return_annotation,
		)

	def test_one_document_per_module(self) -> None:
		result = build(
			[
				self.endpoint("demo_app.api.user_access", "search", Item),
				self.endpoint("demo_app.api.user_access", "list"),
				self.endpoint("demo_app.api.reports", "monthly"),
			]
		)

		self.assertEqual(
			[module.module for module in result.modules],
			["demo_app.api.reports", "demo_app.api.user_access"],
		)
		user_access = next(module for module in result.modules if module.module == "demo_app.api.user_access")
		self.assertEqual(
			sorted(user_access.document["paths"]),
			[
				"/api/method/demo_app.api.user_access.list",
				"/api/method/demo_app.api.user_access.search",
			],
		)

	def test_module_documents_only_carry_reachable_schemas(self) -> None:
		result = build(
			[
				self.endpoint("demo_app.api.items", "list", list[Item]),
				self.endpoint("demo_app.api.other", "ping"),
			]
		)

		items = next(module for module in result.modules if module.module == "demo_app.api.items")
		other = next(module for module in result.modules if module.module == "demo_app.api.other")

		self.assertEqual(sorted(items.document["components"]["schemas"]), ["FrappeError", "Item"])
		self.assertEqual(sorted(other.document["components"]["schemas"]), ["FrappeError"])
		validate_document(items.document)

	def test_module_documents_share_the_app_info(self) -> None:
		result = build([self.endpoint("demo_app.api.items", "list")])

		self.assertEqual(result.modules[0].document["info"], result.document["info"])
		self.assertEqual(result.modules[0].document["security"], result.document["security"])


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


class ControllerMethodTest(unittest.TestCase):
	def method(
		self,
		doctype: str = "Task",
		method: str = "complete",
		parameters: tuple[Parameter, ...] = (),
		allow_guest: bool = False,
	) -> ControllerMethod:
		return ControllerMethod(
			doctype=doctype,
			module=f"demo_app.module.doctype.{doctype.lower()}.{doctype.lower()}",
			method=method,
			http_methods=("POST",),
			allow_guest=allow_guest,
			summary=f"{method} summary",
			description="",
			parameters=parameters,
			return_annotation=inspect.Parameter.empty,
		)

	def build(self, controller_methods: list[ControllerMethod]):
		return build_document(
			app="demo_app",
			version="1.2.3",
			description="Demo API",
			endpoints=[endpoint()],
			controller_methods=controller_methods,
		)

	def test_controller_methods_share_one_run_doc_method_operation(self) -> None:
		result = self.build(
			[
				self.method(parameters=(Parameter(name="status", annotation=str, required=True),)),
				self.method(doctype="Note", method="pin", allow_guest=True),
			]
		)
		operation = result.document["paths"][CONTROLLER_PATH]["post"]
		properties = operation["requestBody"]["content"]["application/json"]["schema"]["properties"]

		self.assertEqual(operation["operationId"], "run_doc_method_post")
		self.assertEqual(properties["method"]["enum"], ["complete", "pin"])
		self.assertEqual(properties["dt"]["enum"], ["Note", "Task"])
		self.assertEqual(properties["args"]["properties"]["complete"]["required"], ["status"])
		self.assertEqual(
			operation["x-frappe-doctype-methods"][1]["arguments"]["properties"]["status"],
			{"type": "string"},
		)
		self.assertIn("| Task | `complete` | `status` (str) required | session |", operation["description"])
		self.assertIn("| Note | `pin` | — | guest or session |", operation["description"])
		self.assertEqual(operation["x-frappe-method"], "frappe.handler.run_doc_method")
		validate_document(result.document)

	def test_controller_methods_are_not_part_of_the_module_documents(self) -> None:
		result = self.build([self.method()])
		module = next(item for item in result.modules if item.module == "demo_app.api.sample")

		self.assertNotIn(CONTROLLER_PATH, module.document["paths"])
		self.assertEqual(list(module.document["paths"]), [ENDPOINT_PATH])

	def test_documents_without_controller_methods_have_no_run_doc_method_path(self) -> None:
		result = self.build([])

		self.assertNotIn(CONTROLLER_PATH, result.document["paths"])

	def test_controller_methods_are_deterministic(self) -> None:
		methods = [self.method(doctype="Note", method="pin"), self.method()]
		first = json.dumps(self.build(methods).document, indent=2, sort_keys=True)
		second = json.dumps(self.build(list(reversed(methods))).document, indent=2, sort_keys=True)

		self.assertEqual(first, second)


class ExampleTest(unittest.TestCase):
	def test_request_body_and_response_carry_examples(self) -> None:
		parameters = (
			Parameter(name="limit", annotation=int, required=False, default=10),
			Parameter(name="status", annotation=Literal["open", "closed"], required=True),
		)
		doc = document([endpoint(methods=("POST",), parameters=parameters, return_annotation=list[Item])])

		body = operation(doc, "post")["requestBody"]["content"]["application/json"]
		self.assertEqual(body["example"], {"limit": 10, "status": "open"})
		response = operation(doc, "post")["responses"]["200"]["content"]["application/json"]
		self.assertEqual(response["example"], {"message": [{"name": "string"}]})

	def test_no_example_without_an_annotation(self) -> None:
		parameters = (Parameter(name="payload", annotation=inspect.Parameter.empty, required=True),)
		doc = document([endpoint(methods=("POST",), parameters=parameters)])

		self.assertNotIn("example", operation(doc, "post")["requestBody"]["content"]["application/json"])

	def test_no_example_without_a_return_annotation(self) -> None:
		doc = document([endpoint()])

		self.assertNotIn("example", operation(doc)["responses"]["200"]["content"]["application/json"])

	def test_controller_request_has_a_ready_to_send_example(self) -> None:
		method = ControllerMethod(
			doctype="Task",
			module="demo_app.module.doctype.task.task",
			method="complete",
			http_methods=("POST",),
			allow_guest=False,
			summary="Complete the task.",
			description="",
			parameters=(Parameter(name="status", annotation=str, required=True),),
			return_annotation=inspect.Parameter.empty,
		)
		result = build_document(
			app="demo_app",
			version="1.2.3",
			description="Demo API",
			endpoints=[endpoint()],
			controller_methods=[method],
		)
		media = result.document["paths"][CONTROLLER_PATH]["post"]["requestBody"]["content"][
			"application/json"
		]

		self.assertEqual(
			media["example"],
			{"method": "complete", "dt": "Task", "dn": "name", "args": {"status": "string"}},
		)


if __name__ == "__main__":
	unittest.main()
