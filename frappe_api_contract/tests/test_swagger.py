from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import frappe

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.tests.support import install_frappe_stub
from frappe_api_contract.www import swagger

install_frappe_stub()

DOCUMENT = {
	"openapi": "3.0.3",
	"info": {"title": "demo_app API", "version": "1.2.3"},
	"paths": {"/api/method/demo_app.api.ping": {"get": {"operationId": "ping"}}},
}


class Context(dict):
	"""A frappe._dict stand-in: attribute and key access on the same values."""

	__getattr__ = dict.__getitem__
	__setattr__ = dict.__setitem__


class SwaggerPageTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-swagger-")
		self.bench = Path(self._temporary.name)
		self.site = self.bench / "sites" / "demo.localhost"
		self.site.mkdir(parents=True)
		spec_file = self.site / "openapi" / "demo_app.json"
		spec_file.parent.mkdir(parents=True)
		spec_file.write_text(json.dumps(DOCUMENT), encoding="utf-8")

		patches = [
			mock.patch.object(frappe, "get_installed_apps", return_value=["demo_app"]),
			mock.patch.object(
				frappe, "get_site_path", side_effect=lambda *joins: str(self.site.joinpath(*joins))
			),
			mock.patch.object(frappe.utils, "get_bench_path", return_value=str(self.bench)),
		]
		for patch in patches:
			patch.start()
			self.addCleanup(patch.stop)

		previous_site = getattr(frappe.local, "site", None)
		previous_redirect = getattr(frappe.local.flags, "redirect_location", None)
		previous_form_dict = frappe.form_dict

		def restore_local() -> None:
			if previous_site is None:
				frappe.local.__dict__.pop("site", None)
			else:
				frappe.local.site = previous_site
			if previous_redirect is None:
				frappe.local.flags.__dict__.pop("redirect_location", None)
			else:
				frappe.local.flags.redirect_location = previous_redirect
			frappe.form_dict = previous_form_dict

		self.addCleanup(restore_local)
		frappe.session.user = "Administrator"
		frappe.form_dict = {}
		frappe.local.site = "demo.localhost"

	def tearDown(self) -> None:
		self._temporary.cleanup()

	def test_context_lists_the_apps_and_embeds_the_document(self) -> None:
		context = Context()

		swagger.get_context(context)

		self.assertEqual([spec.app for spec in context.specs], ["demo_app"])
		self.assertEqual(context.selected.app, "demo_app")
		self.assertEqual(json.loads(context.document_json), DOCUMENT)
		self.assertEqual(context.problems, [])
		self.assertEqual(context.title, "API contracts")
		self.assertEqual(context.no_cache, 1)
		self.assertNotIn("site", context)
		self.assertNotIn("folder", context)
		self.assertEqual(context.operation_count, 1)
		self.assertEqual(context.method_counts, {"GET": 1})
		self.assertEqual([group.tag for group in context.operation_groups], ["default"])
		self.assertEqual(context.controller_method_count, 0)
		self.assertEqual(context.csrf_token, "")

	def test_context_navigates_doctype_methods(self) -> None:
		document = {
			"openapi": "3.0.3",
			"info": {"title": "demo_app API", "version": "1.2.3"},
			"paths": {
				"/api/method/demo_app.api.ping": {"get": {"operationId": "ping", "tags": ["demo_app.api"]}},
				"/api/method/run_doc_method": {
					"post": {
						"operationId": "run_doc_method_post",
						"tags": ["DocType methods"],
						"x-frappe-doctype-methods": [
							{"doctype": "Task", "method": "complete"},
							{"doctype": "Task", "method": "snooze"},
						],
					}
				},
			},
		}
		(self.site / "openapi" / "demo_app.json").write_text(json.dumps(document), encoding="utf-8")
		context = Context()

		swagger.get_context(context)

		self.assertEqual(context.controller_method_count, 2)
		self.assertEqual(
			[group.tag for group in context.operation_groups], ["demo_app.api", "DocType methods"]
		)
		self.assertEqual(context.operation_count, 2)

	def test_context_is_empty_without_published_contracts(self) -> None:
		for path in (self.site / "openapi").glob("*.json"):
			path.unlink()
		context = Context()

		swagger.get_context(context)

		self.assertEqual(context.specs, [])
		self.assertIsNone(context.selected)
		self.assertEqual(json.loads(context.document_json), {})
		self.assertEqual(context.operation_groups, [])
		self.assertEqual(context.operation_count, 0)

	def test_selected_app_comes_from_the_query_string(self) -> None:
		frappe.form_dict = {"app": "missing_app"}
		context = Context()

		swagger.get_context(context)

		self.assertIsNone(context.selected)
		self.assertEqual(json.loads(context.document_json), {})

	def test_guests_are_sent_to_the_login_page(self) -> None:
		frappe.session.user = "Guest"
		self.addCleanup(setattr, frappe.session, "user", "Administrator")

		with self.assertRaises(frappe.Redirect):
			swagger.get_context(Context())

		self.assertEqual(frappe.local.flags.redirect_location, "/login?redirect-to=/swagger")

	def test_bundled_assets_are_used_when_the_app_assets_are_served(self) -> None:
		bundle = self.bench / "bundle"
		bundle.mkdir()
		(bundle / "swagger-ui-bundle.js").write_text("// bundle", encoding="utf-8")
		(bundle / "swagger-ui.css").write_text("/* css */", encoding="utf-8")
		(self.bench / "sites" / "assets" / "frappe_api_contract").mkdir(parents=True)

		with mock.patch.object(swagger, "bundle_dir", return_value=bundle):
			assets = swagger.swagger_assets()

		self.assertEqual(assets["bundle"], "/assets/frappe_api_contract/dist/swagger-ui/swagger-ui-bundle.js")
		self.assertEqual(assets["css"], "/assets/frappe_api_contract/dist/swagger-ui/swagger-ui.css")

	def test_cdn_assets_are_the_fallback(self) -> None:
		assets = swagger.swagger_assets()

		self.assertEqual(
			assets["bundle"], "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/swagger-ui-bundle.js"
		)

	def test_a_broken_published_contract_is_reported(self) -> None:
		(self.site / "openapi" / "demo_app.json").write_text("{not json", encoding="utf-8")
		context = Context()

		swagger.get_context(context)

		self.assertEqual(context.specs, [])
		self.assertIsNone(context.selected)
		self.assertEqual(json.loads(context.document_json), {})
		self.assertEqual(len(context.problems), 1)

	def test_a_contract_that_cannot_be_read_is_reported(self) -> None:
		with mock.patch.object(swagger, "read_spec", side_effect=ContractError("Cannot read contract")):
			context = Context()
			swagger.get_context(context)

		self.assertEqual(context.specs[0].app, "demo_app")
		self.assertEqual(json.loads(context.document_json), {})
		self.assertIn("Cannot read contract", context.problems)

	def test_a_failing_csrf_lookup_is_ignored(self) -> None:
		sessions = types.ModuleType("frappe.sessions")
		sessions.get_csrf_token = mock.Mock(side_effect=RuntimeError("no session"))

		with mock.patch.dict(sys.modules, {"frappe.sessions": sessions}):
			self.assertEqual(swagger.csrf_token(), "")


if __name__ == "__main__":
	unittest.main()
