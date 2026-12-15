from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import frappe

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.tests.support import install_frappe_stub
from frappe_api_contract.utils import specs

install_frappe_stub()

DOCUMENT = {
	"openapi": "3.0.3",
	"info": {"title": "demo_app API", "version": "1.2.3"},
	"paths": {"/api/method/demo_app.api.ping": {"get": {"operationId": "ping"}}},
}


class ScanSpecsTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-specs-")
		self.root = Path(self._temporary.name)
		self.site = self.root / "sites" / "demo.localhost"
		self.site.mkdir(parents=True)

		patches = [
			mock.patch.object(frappe, "get_installed_apps", return_value=["demo_app", "other_app"]),
			mock.patch.object(
				frappe, "get_site_path", side_effect=lambda *joins: str(self.site.joinpath(*joins))
			),
		]
		for patch in patches:
			patch.start()
			self.addCleanup(patch.stop)

	def tearDown(self) -> None:
		self._temporary.cleanup()

	def write_spec(self, app: str, text: str) -> Path:
		path = specs.spec_path(app)
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_text(text, encoding="utf-8")
		return path

	def test_specs_live_in_the_site_folder(self) -> None:
		self.assertEqual(specs.spec_path("demo_app"), self.site / "openapi" / "demo_app.json")
		self.assertEqual(specs.site_folder(), self.site / "openapi")

	def test_finds_the_published_specification_of_each_app(self) -> None:
		path = self.write_spec("demo_app", json.dumps(DOCUMENT))

		found, problems = specs.scan_specs()

		self.assertEqual(problems, [])
		self.assertEqual([spec.app for spec in found], ["demo_app"])
		self.assertEqual(found[0].title, "demo_app API")
		self.assertEqual(found[0].version, "1.2.3")
		self.assertEqual(found[0].endpoints, 1)
		self.assertEqual(found[0].path, path)

	def test_missing_site_folder_yields_nothing(self) -> None:
		self.assertEqual(specs.scan_specs(), ([], []))

	def test_apps_without_a_published_specification_are_skipped(self) -> None:
		self.write_spec("demo_app", json.dumps(DOCUMENT))

		found, problems = specs.scan_specs()

		self.assertEqual([spec.app for spec in found], ["demo_app"])
		self.assertEqual(problems, [])

	def test_specification_of_an_uninstalled_app_is_ignored(self) -> None:
		self.write_spec("gone_app", json.dumps(DOCUMENT))

		self.assertEqual(specs.scan_specs(), ([], []))

	def test_unreadable_specification_is_reported(self) -> None:
		path = self.write_spec("demo_app", "{not json")

		found, problems = specs.scan_specs()

		self.assertEqual(found, [])
		self.assertEqual(len(problems), 1)
		self.assertIn(str(path), problems[0])

	def test_read_spec_returns_the_document(self) -> None:
		self.write_spec("demo_app", json.dumps(DOCUMENT))
		found, _ = specs.scan_specs()

		self.assertEqual(specs.read_spec(found[0]), DOCUMENT)

	def test_read_spec_reports_a_broken_file(self) -> None:
		path = self.write_spec("demo_app", "{not json")
		spec = specs.PublishedSpec(app="demo_app", title="", version="", endpoints=0, path=path)

		with self.assertRaises(ContractError):
			specs.read_spec(spec)


GROUPED = {
	"openapi": "3.0.3",
	"info": {"title": "demo_app API", "version": "1.2.3"},
	"paths": {
		"/api/method/demo_app.api.reports.monthly": {
			"parameters": [],
			"get": {
				"operationId": "monthly_get",
				"summary": "Monthly report.",
				"tags": ["demo_app.api.reports"],
			},
		},
		"/api/method/demo_app.api.user.list": {
			"get": {"operationId": "list_get", "summary": "List.", "tags": ["demo_app.api.user"]},
			"post": {"operationId": "list_post", "summary": "Create.", "tags": ["demo_app.api.user"]},
		},
		"/api/method/run_doc_method": {
			"post": {
				"operationId": "run_doc_method_post",
				"summary": "Run a controller method.",
				"tags": ["DocType methods"],
				"x-frappe-doctype-methods": [{"doctype": "Task", "method": "complete"}],
			}
		},
	},
}


class NavigationTest(unittest.TestCase):
	def test_operations_are_sorted_by_tag_path_and_method(self) -> None:
		found = specs.operations(GROUPED)

		self.assertEqual(
			[(item.tag, item.method, item.path) for item in found],
			[
				("demo_app.api.reports", "GET", "/api/method/demo_app.api.reports.monthly"),
				("demo_app.api.user", "GET", "/api/method/demo_app.api.user.list"),
				("demo_app.api.user", "POST", "/api/method/demo_app.api.user.list"),
				("DocType methods", "POST", "/api/method/run_doc_method"),
			],
		)

	def test_operation_groups_follow_the_tags(self) -> None:
		groups = specs.operation_groups(GROUPED)

		self.assertEqual(
			[group.tag for group in groups],
			["demo_app.api.reports", "demo_app.api.user", "DocType methods"],
		)
		self.assertEqual(len(groups[1].operations), 2)
		self.assertEqual(groups[1].operations[1].operation_id, "list_post")

	def test_method_counts_follow_the_method_order(self) -> None:
		self.assertEqual(specs.method_counts(GROUPED), {"GET": 2, "POST": 2})

	def test_controller_methods_are_read_from_the_extension(self) -> None:
		self.assertEqual(specs.controller_methods(GROUPED), [{"doctype": "Task", "method": "complete"}])
		self.assertEqual(specs.controller_methods(DOCUMENT), [])

	def test_an_empty_document_has_no_navigation(self) -> None:
		self.assertEqual(specs.operations({}), [])
		self.assertEqual(specs.operation_groups({}), [])
		self.assertEqual(specs.method_counts({}), {})


if __name__ == "__main__":
	unittest.main()
