from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from frappe_api_contract.generator.pipeline import ContractRequest, run
from frappe_api_contract.tests.support import (
	ApiPackage,
	install_fake_openapi_typescript,
	install_frappe_stub,
	reset_frappe_stub,
)
from frappe_api_contract.utils.console import Console

install_frappe_stub()

TOOL_ROOT = "frappe_api_contract.generator.typescript.tool_root"

SAMPLE = '''
import frappe
from typing import TypedDict


class Item(TypedDict):
	name: str


@frappe.whitelist()
def list_items(limit: int = 10) -> list[Item]:
	"""List items."""
	return []
'''


class CheckModeTest(unittest.TestCase):
	def setUp(self) -> None:
		reset_frappe_stub()
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-check-")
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
		self.openapi_file = self.root / "openapi" / "openapi.json"
		self.site_spec_file = self.root / "sites" / "demo.localhost" / "openapi" / "demo_app.json"
		self.typescript_folder = self.frontend / "src" / "generated" / "api"
		self.typescript_file = self.typescript_folder / "sample.ts"

	def tearDown(self) -> None:
		self._package.__exit__(None, None, None)
		self._temporary.cleanup()

	def request(self, check: bool, frontend: bool = True) -> ContractRequest:
		return ContractRequest(
			app=self.package.app,
			api_folder=self.package.api_folder,
			openapi_file=self.openapi_file,
			site_spec_file=self.site_spec_file,
			frontend=self.frontend if frontend else None,
			typescript_folder=self.typescript_folder if frontend else None,
			check=check,
			console=Console(),
		)

	def generate(self) -> str:
		output = io.StringIO()
		with redirect_stdout(output):
			code = run(self.request(check=False))
		self.assertEqual(code, 0)
		return output.getvalue()

	def check(self, frontend: bool = True) -> tuple[int, str]:
		output = io.StringIO()
		with redirect_stdout(output):
			code = run(self.request(check=True, frontend=frontend))
		return code, output.getvalue()

	def test_generation_writes_both_artifacts(self) -> None:
		self.generate()
		self.assertTrue(self.openapi_file.is_file())
		self.assertTrue(self.typescript_file.is_file())

	def test_generation_publishes_a_copy_to_the_site(self) -> None:
		output = io.StringIO()
		with redirect_stdout(output):
			code = run(self.request(check=False))

		self.assertEqual(code, 0)
		self.assertEqual(
			self.site_spec_file.read_text(encoding="utf-8"), self.openapi_file.read_text(encoding="utf-8")
		)
		self.assertIn("Published to this site", output.getvalue())

	def test_check_mode_does_not_publish_to_the_site(self) -> None:
		code, _ = self.check()

		self.assertEqual(code, 1)
		self.assertFalse(self.site_spec_file.exists())

	def test_current_artifacts_pass(self) -> None:
		self.generate()
		code, output = self.check()

		self.assertEqual(code, 0)
		self.assertIn("[PASS] API discovery", output)
		self.assertIn("[PASS] OpenAPI validation", output)
		self.assertIn("[PASS] TypeScript declarations are up to date", output)
		self.assertIn("Contract validation successful.", output)

	def test_outdated_openapi_fails_without_writing(self) -> None:
		self.generate()
		self.openapi_file.write_text('{"openapi": "3.0.3"}\n', encoding="utf-8")

		code, output = self.check()

		self.assertEqual(code, 1)
		self.assertIn("[FAIL] OpenAPI specification is outdated", output)
		self.assertIn("Run generate-api-contract without --check", output)
		self.assertEqual(self.openapi_file.read_text(encoding="utf-8"), '{"openapi": "3.0.3"}\n')

	def test_outdated_typescript_fails(self) -> None:
		self.generate()
		self.typescript_file.write_text("// stale\n", encoding="utf-8")

		code, output = self.check()

		self.assertEqual(code, 1)
		self.assertIn("[FAIL] TypeScript declarations are outdated", output)
		self.assertEqual(self.typescript_file.read_text(encoding="utf-8"), "// stale\n")

	def test_stale_declaration_of_a_removed_module_is_pruned(self) -> None:
		self.generate()
		orphan = self.typescript_folder / "gone.ts"
		orphan.write_text("// orphan\n", encoding="utf-8")

		code, output = self.check()
		self.assertEqual(code, 1)
		self.assertIn("[FAIL] TypeScript declarations are outdated", output)

		self.generate()
		self.assertFalse(orphan.exists())
		self.assertTrue(self.typescript_file.is_file())
		self.assertTrue((self.typescript_folder / "index.ts").is_file())

	def test_missing_artifacts_fail(self) -> None:
		code, output = self.check()

		self.assertEqual(code, 1)
		self.assertIn("[FAIL] OpenAPI specification is missing", output)
		self.assertIn("[FAIL] TypeScript declarations are missing", output)
		self.assertFalse(self.openapi_file.exists())
		self.assertFalse(self.typescript_folder.exists())

	def test_check_only_covers_openapi_without_a_frontend(self) -> None:
		self.generate()
		code, output = self.check(frontend=False)

		self.assertEqual(code, 0)
		self.assertNotIn("TypeScript", output)

	def test_check_leaves_the_repository_untouched(self) -> None:
		self.generate()
		before = {path: path.stat().st_mtime_ns for path in self.root.rglob("*") if path.is_file()}

		code, _ = self.check()

		self.assertEqual(code, 0)
		after = {path: path.stat().st_mtime_ns for path in self.root.rglob("*") if path.is_file()}
		self.assertEqual(before, after)
		self.assertEqual([path for path in self.root.rglob("frappe-api-contract-*")], [])


if __name__ == "__main__":
	unittest.main()
