from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from frappe_api_contract.commands.compare import compare_specifications
from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.pipeline import ContractRequest, build_specification, run
from frappe_api_contract.tests.support import (
	ApiPackage,
	install_fake_oasdiff,
	install_fake_openapi_typescript,
	install_frappe_stub,
	reset_frappe_stub,
)
from frappe_api_contract.utils import oasdiff
from frappe_api_contract.utils.console import Console
from frappe_api_contract.utils.oasdiff import verify

install_frappe_stub()

TOOL_ROOT = "frappe_api_contract.generator.typescript.tool_root"

SAMPLE = '''
import frappe
from typing import TypedDict


class Item(TypedDict):
	"""An item."""

	name: str
	quantity: int


@frappe.whitelist()
def list_items(limit: int = 10) -> list[Item]:
	"""List items."""
	return []
'''

CHANGED = '''
import frappe
from typing import TypedDict


class Item(TypedDict):
	"""An item."""

	name: str
	quantity: int


@frappe.whitelist()
def list_items(limit: int = 10, status: str = "open") -> list[Item]:
	"""List items."""
	return []
'''

BREAKING = '''
import frappe
from typing import TypedDict


class Item(TypedDict):
	"""An item."""

	name: str
	quantity: int


@frappe.whitelist()
def list_items(status: str, limit: int = 10) -> list[Item]:
	"""List items."""
	return []
'''


class EndToEndTest(unittest.TestCase):
	def setUp(self) -> None:
		reset_frappe_stub()
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-e2e-")
		self.root = Path(self._temporary.name)
		self._package = ApiPackage({"sample.py": SAMPLE})
		self.package = self._package.__enter__()
		self.tools = self.root / "tools"
		install_fake_openapi_typescript(self.tools)
		self._tools = mock.patch(TOOL_ROOT, return_value=self.tools)
		self._tools.start()
		self.addCleanup(self._tools.stop)
		self.frontend = self.root / "frontend"
		self.frontend.mkdir()
		self.site_spec_file = self.root / "sites" / "demo.localhost" / "openapi" / "demo_app.json"
		self.typescript_folder = self.frontend / "src" / "types" / "api"

	def tearDown(self) -> None:
		self._package.__exit__(None, None, None)
		self._temporary.cleanup()

	def request(self, check: bool) -> ContractRequest:
		return ContractRequest(
			app=self.package.app,
			api_folder=self.package.api_folder,
			site_spec_file=self.site_spec_file,
			frontend=self.frontend,
			typescript_folder=self.typescript_folder,
			check=check,
			console=Console(),
		)

	def generate(self) -> int:
		with redirect_stdout(io.StringIO()):
			return run(self.request(check=False))

	def check(self) -> tuple[int, str]:
		output = io.StringIO()
		with redirect_stdout(output):
			code = run(self.request(check=True))
		return code, output.getvalue()

	def replace_api(self, source: str) -> None:
		(self.package.api_folder / "sample.py").write_text(source, encoding="utf-8")
		sys.modules.pop("demo_app.api.sample", None)

	def test_generated_contract_describes_the_api(self) -> None:
		self.assertEqual(self.generate(), 0)

		document = json.loads(self.site_spec_file.read_text(encoding="utf-8"))
		operation = document["paths"]["/api/method/demo_app.api.sample.list_items"]["get"]
		self.assertEqual(operation["operationId"], "demo_app_api_sample_list_items_get")
		self.assertEqual(
			[parameter["name"] for parameter in operation["parameters"]],
			["limit"],
		)
		declaration = self.typescript_folder / "sample.ts"
		self.assertIn("/api/method/demo_app.api.sample.list_items", declaration.read_text(encoding="utf-8"))
		self.assertIn(
			'export * as sample from "./sample";',
			(self.typescript_folder / "index.ts").read_text(encoding="utf-8"),
		)

	def test_contract_change_is_detected(self) -> None:
		self.generate()
		self.replace_api(CHANGED)

		code, output = self.check()

		self.assertEqual(code, 1)
		self.assertIn("[FAIL] TypeScript declarations are outdated", output)

	def test_check_passes_again_after_regeneration(self) -> None:
		self.generate()
		self.replace_api(CHANGED)
		self.generate()

		code, output = self.check()

		self.assertEqual(code, 0)
		self.assertIn("Contract validation successful.", output)

	def test_breaking_change_is_reported_without_failing_the_comparison(self) -> None:
		self.generate()
		self.replace_api(BREAKING)
		specification = build_specification(self.package.app, self.package.api_folder, Console())
		binary = install_fake_oasdiff(self.root / "bin")

		with (
			mock.patch.dict(os.environ, {"PATH": f"{binary.parent}:{os.environ.get('PATH', '')}"}),
			mock.patch.object(oasdiff, "common_locations", return_value=[]),
		):
			comparison = compare_specifications(
				app=self.package.app,
				folder=self.package.api_folder,
				baseline_revision="published",
				base_commit="0" * 40,
				baseline=self.site_spec_file.read_text(encoding="utf-8"),
				current=specification,
				tool=verify(),
			)

		self.assertGreaterEqual(comparison.counts["warnings"], 1)
		self.assertGreaterEqual(comparison.counts["breaking"], 1)
		self.assertEqual(comparison.counts["potential"], 0)
		self.assertEqual(
			{finding.check for finding in comparison.findings},
			{"new-required-request-parameter"},
		)

	def test_missing_oasdiff_is_reported(self) -> None:
		with (
			mock.patch.dict(
				os.environ, {"PATH": str(self.root / "empty"), oasdiff.AUTO_INSTALL_ENV_VAR: "0"}
			),
			mock.patch.object(oasdiff, "common_locations", return_value=[]),
		):
			with self.assertRaises(ContractError) as raised:
				oasdiff.report("changelog", self.site_spec_file, self.site_spec_file, "json")

		self.assertIn("oasdiff was not found", str(raised.exception))


if __name__ == "__main__":
	unittest.main()
