from __future__ import annotations

import copy
import unittest
from typing import Any

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.validation import validate_document
from frappe_api_contract.tests.support import install_frappe_stub

install_frappe_stub()


def document() -> dict:
	return {
		"openapi": "3.0.3",
		"info": {"title": "Demo API", "version": "1.0.0"},
		"paths": {
			"/api/method/demo.api.ping": {
				"get": {
					"operationId": "demo_api_ping_get",
					"summary": "Ping",
					"responses": {
						"200": {
							"description": "ok",
							"content": {"application/json": {"schema": {"type": "object"}}},
						}
					},
				}
			}
		},
		"components": {
			"schemas": {
				"Thing": {
					"type": "object",
					"properties": {"name": {"type": "string"}},
					"required": ["name"],
				}
			},
			"securitySchemes": {
				"frappe_session": {"type": "apiKey", "in": "cookie", "name": "sid"},
			},
		},
		"security": [{"frappe_session": []}],
	}


class ValidationTest(unittest.TestCase):
	def assertInvalid(self, doc: dict, message: str) -> None:
		with self.assertRaises(ContractError) as raised:
			validate_document(doc)
		self.assertIn(message, str(raised.exception))

	def test_a_valid_document_passes(self) -> None:
		validate_document(document())

	def test_openapi_version_is_required(self) -> None:
		doc = document()
		doc.pop("openapi")
		self.assertInvalid(doc, "openapi")

		doc = document()
		doc["openapi"] = "2.0"
		self.assertInvalid(doc, "OpenAPI 3.x")

	def test_info_is_required(self) -> None:
		doc = document()
		doc["info"] = "nope"
		self.assertInvalid(doc, "info: missing")

	def test_info_title_and_version_are_required(self) -> None:
		for key in ("title", "version"):
			doc = document()
			doc["info"].pop(key)
			self.assertInvalid(doc, "'title' and 'version' are required")

	def test_components_are_required(self) -> None:
		doc = document()
		doc.pop("components")
		self.assertInvalid(doc, "components: missing")

	def test_at_least_one_schema_is_required(self) -> None:
		doc = document()
		doc["components"]["schemas"] = {}
		self.assertInvalid(doc, "at least one schema is required")

		doc = document()
		doc["components"]["schemas"] = []
		self.assertInvalid(doc, "at least one schema is required")

	def test_component_names_are_checked(self) -> None:
		doc = document()
		doc["components"]["schemas"]["Bad Name"] = {"type": "object"}
		self.assertInvalid(doc, "invalid name")

	def test_paths_are_required(self) -> None:
		for paths in ({}, [], "nope"):
			doc = document()
			doc["paths"] = paths
			self.assertInvalid(doc, "at least one path is required")

	def test_paths_must_start_with_a_slash(self) -> None:
		doc = document()
		doc["paths"] = {"no-slash": doc["paths"]["/api/method/demo.api.ping"]}
		self.assertInvalid(doc, "must start with '/'")

	def test_a_path_needs_operations(self) -> None:
		doc = document()
		doc["paths"]["/api/method/demo.api.ping"] = {}
		self.assertInvalid(doc, "no operations")

		doc = document()
		doc["paths"]["/api/method/demo.api.ping"] = "nope"
		self.assertInvalid(doc, "no operations")

	def test_unknown_path_keys_are_rejected(self) -> None:
		doc = document()
		doc["paths"]["/api/method/demo.api.ping"]["trace"] = {}
		self.assertInvalid(doc, "unsupported key")

	def test_operations_must_be_objects(self) -> None:
		doc = document()
		doc["paths"]["/api/method/demo.api.ping"]["get"] = "nope"
		self.assertInvalid(doc, "operation must be an object")

	def test_operation_ids_are_required_and_unique(self) -> None:
		doc = document()
		doc["paths"]["/api/method/demo.api.ping"]["get"]["operationId"] = ""
		self.assertInvalid(doc, "operationId is required")

		doc = document()
		doc["paths"]["/api/method/demo.api.ping"]["post"] = copy.deepcopy(
			doc["paths"]["/api/method/demo.api.ping"]["get"]
		)
		self.assertInvalid(doc, "duplicate operationId")

	def test_parameters_are_validated(self) -> None:
		def with_parameter(**values: Any) -> dict:
			doc = document()
			doc["paths"]["/api/method/demo.api.ping"]["get"]["parameters"] = [values]
			return doc

		self.assertInvalid(with_parameter(schema={}), "parameter name is required")
		self.assertInvalid(with_parameter(name="q", **{"in": "body"}), "invalid 'in'")
		self.assertInvalid(
			with_parameter(name="q", **{"in": "query"}, schema="nope"), "schema must be an object"
		)
		self.assertInvalid(with_parameter(schema={}, **{"in": "query"}), "parameter name is required")

		doc = document()
		doc["paths"]["/api/method/demo.api.ping"]["get"]["parameters"] = ["nope"]
		self.assertInvalid(doc, "parameter must be an object")

	def test_request_bodies_need_content(self) -> None:
		doc = document()
		doc["paths"]["/api/method/demo.api.ping"]["post"] = {
			"operationId": "demo_api_ping_post",
			"requestBody": {"content": {}},
			"responses": {"200": {"description": "ok"}},
		}
		self.assertInvalid(doc, "requestBody.content is required")

	def test_request_body_schemas_are_validated(self) -> None:
		doc = document()
		doc["paths"]["/api/method/demo.api.ping"]["post"] = {
			"operationId": "demo_api_ping_post",
			"requestBody": {"content": {"application/json": {"schema": {"type": "array"}}}},
			"responses": {"200": {"description": "ok"}},
		}
		self.assertInvalid(doc, "array schemas need 'items'")

	def test_responses_are_required(self) -> None:
		for responses in ({}, [], "nope"):
			doc = document()
			doc["paths"]["/api/method/demo.api.ping"]["get"]["responses"] = responses
			self.assertInvalid(doc, "responses are required")

	def test_response_codes_and_descriptions_are_validated(self) -> None:
		doc = document()
		doc["paths"]["/api/method/demo.api.ping"]["get"]["responses"] = {"999x": {"description": "ok"}}
		self.assertInvalid(doc, "invalid response code")

		doc = document()
		doc["paths"]["/api/method/demo.api.ping"]["get"]["responses"] = {"200": "nope"}
		self.assertInvalid(doc, "must be an object")

		doc = document()
		doc["paths"]["/api/method/demo.api.ping"]["get"]["responses"] = {"200": {}}
		self.assertInvalid(doc, "needs a description")

		doc = document()
		doc["paths"]["/api/method/demo.api.ping"]["get"]["responses"] = {
			"200": {"description": "ok", "content": {"application/json": {"schema": "nope"}}}
		}
		self.assertInvalid(doc, "schema must be an object")

	def test_references_must_resolve(self) -> None:
		doc = document()
		doc["paths"]["/api/method/demo.api.ping"]["get"]["responses"]["200"]["content"]["application/json"][
			"schema"
		] = {"$ref": "#/components/schemas/Missing"}
		self.assertInvalid(doc, "does not resolve")

		doc = document()
		doc["components"]["schemas"]["Thing"]["properties"]["name"] = {"$ref": "https://example.org/x"}
		self.assertInvalid(doc, "unsupported $ref")

	def test_schema_types_are_checked(self) -> None:
		doc = document()
		doc["components"]["schemas"]["Thing"]["type"] = "thing"
		self.assertInvalid(doc, "invalid type")

	def test_composition_lists_must_be_non_empty(self) -> None:
		for key in ("anyOf", "oneOf", "allOf"):
			doc = document()
			doc["components"]["schemas"]["Thing"][key] = []
			self.assertInvalid(doc, f"'{key}' must be a non-empty list")

			doc = document()
			doc["components"]["schemas"]["Thing"][key] = "nope"
			self.assertInvalid(doc, f"'{key}' must be a non-empty list")

	def test_composition_branches_are_validated(self) -> None:
		doc = document()
		doc["components"]["schemas"]["Thing"]["anyOf"] = [{"type": "nope"}]
		self.assertInvalid(doc, "invalid type")

	def test_enum_values_are_checked(self) -> None:
		doc = document()
		doc["components"]["schemas"]["Thing"]["enum"] = []
		self.assertInvalid(doc, "'enum' must be a non-empty list")

		doc = document()
		doc["components"]["schemas"]["Thing"]["enum"] = "nope"
		self.assertInvalid(doc, "'enum' must be a non-empty list")

	def test_properties_must_be_an_object(self) -> None:
		doc = document()
		doc["components"]["schemas"]["Thing"]["properties"] = []
		self.assertInvalid(doc, "'properties' must be an object")

	def test_required_lists_are_checked(self) -> None:
		doc = document()
		doc["components"]["schemas"]["Thing"]["required"] = "name"
		self.assertInvalid(doc, "'required' must be a list")

		doc = document()
		doc["components"]["schemas"]["Thing"]["required"] = ["missing"]
		self.assertInvalid(doc, "undeclared properties")

	def test_array_items_and_additional_properties_are_validated(self) -> None:
		doc = document()
		doc["components"]["schemas"]["Thing"] = {"type": "array", "items": {"type": "nope"}}
		self.assertInvalid(doc, "invalid type")

		doc = document()
		doc["components"]["schemas"]["Thing"] = {
			"type": "object",
			"additionalProperties": {"type": "nope"},
		}
		self.assertInvalid(doc, "invalid type")

		doc = document()
		doc["components"]["schemas"]["Thing"] = {"type": "object", "additionalProperties": "nope"}
		validate_document(doc)  # a boolean/absent additionalProperties is fine

	def test_security_schemes_must_exist(self) -> None:
		doc = document()
		doc["security"] = [{"missing": []}]
		self.assertInvalid(doc, "unknown scheme")

	def test_missing_security_schemes_section_is_tolerated(self) -> None:
		doc = document()
		doc["components"].pop("securitySchemes")
		doc.pop("security")
		validate_document(doc)


if __name__ == "__main__":
	unittest.main()
