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


if __name__ == "__main__":
	unittest.main()
