from __future__ import annotations

import dataclasses
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.pipeline import (
	ContractRequest,
	Specification,
	_publish_to_site,
	_write_specification,
	_write_typescript,
	app_version,
	run,
)
from frappe_api_contract.tests.support import (
	ApiPackage,
	install_fake_openapi_typescript,
	install_fake_prettier,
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

DOCTYPES = {
	"module/__init__.py": "",
	"module/doctype/__init__.py": "",
	"module/doctype/task/__init__.py": "",
	"module/doctype/task/task.json": '{"name": "Task"}',
	"module/doctype/task/task.py": '''
import frappe


class Task:
	@frappe.whitelist()
	def complete(self, status: str = "done") -> str:
		"""Complete the task."""
		return status
''',
}


class CheckModeTest(unittest.TestCase):
	def setUp(self) -> None:
		reset_frappe_stub()
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-check-")
		self.root = Path(self._temporary.name)
		self._package = ApiPackage({"sample.py": SAMPLE}, extra=DOCTYPES)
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
		self.typescript_file = self.typescript_folder / "sample.ts"

	def tearDown(self) -> None:
		self._package.__exit__(None, None, None)
		self._temporary.cleanup()

	def request(
		self,
		check: bool,
		frontend: bool = True,
		*,
		spec_file: Path | None = None,
		site: bool = True,
		scan_folder: Path | None = None,
		include_doctype_methods: bool = False,
	) -> ContractRequest:
		return ContractRequest(
			app=self.package.app,
			api_folder=self.package.api_folder,
			site_spec_file=self.site_spec_file if site else None,
			spec_file=spec_file,
			scan_folder=scan_folder,
			include_doctype_methods=include_doctype_methods,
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

	def check(self, frontend: bool = True, **options) -> tuple[int, str]:
		output = io.StringIO()
		with redirect_stdout(output):
			code = run(self.request(check=True, frontend=frontend, **options))
		return code, output.getvalue()

	def test_generation_writes_the_site_copy_and_the_declarations(self) -> None:
		self.generate()
		self.assertTrue(self.site_spec_file.is_file())
		self.assertFalse((self.root / "openapi" / "openapi.json").exists())
		self.assertTrue(self.typescript_file.is_file())

	def test_generation_publishes_the_specification_to_the_site(self) -> None:
		output = io.StringIO()
		with redirect_stdout(output):
			code = run(self.request(check=False))

		self.assertEqual(code, 0)
		document = json.loads(self.site_spec_file.read_text(encoding="utf-8"))
		self.assertIn("/api/method/demo_app.api.sample.list_items", document["paths"])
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

	def test_formatted_declarations_pass_the_check(self) -> None:
		install_fake_prettier(self.frontend)
		self.generate()

		code, output = self.check()

		self.assertEqual(code, 0)
		self.assertIn("[PASS] TypeScript declarations are up to date", output)
		self.assertTrue(
			self.typescript_file.read_text(encoding="utf-8").startswith(
				f"// formatted as {self.typescript_file}\n"
			)
		)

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

	def test_missing_declarations_fail(self) -> None:
		code, output = self.check()

		self.assertEqual(code, 1)
		self.assertIn("[FAIL] TypeScript declarations are missing", output)
		self.assertIn("Run generate-api-contract without --check", output)
		self.assertFalse(self.typescript_folder.exists())
		self.assertFalse(self.site_spec_file.exists())

	def test_check_without_a_frontend_skips_the_declarations(self) -> None:
		code, output = self.check(frontend=False)

		self.assertEqual(code, 0)
		self.assertIn("[PASS] OpenAPI validation", output)
		self.assertIn("[SKIP] TypeScript declarations", output)

	def test_check_leaves_the_repository_untouched(self) -> None:
		self.generate()
		before = {path: path.stat().st_mtime_ns for path in self.root.rglob("*") if path.is_file()}

		code, _ = self.check()

		self.assertEqual(code, 0)
		after = {path: path.stat().st_mtime_ns for path in self.root.rglob("*") if path.is_file()}
		self.assertEqual(before, after)
		self.assertEqual([path for path in self.root.rglob("frappe-api-contract-*")], [])

	def test_spec_file_is_written_without_a_site(self) -> None:
		spec_file = self.root / "contract" / "openapi.json"
		output = io.StringIO()
		with redirect_stdout(output):
			code = run(self.request(check=False, frontend=False, site=False, spec_file=spec_file))

		self.assertEqual(code, 0)
		self.assertTrue(spec_file.is_file())
		self.assertIn("Wrote the specification", output.getvalue())
		self.assertFalse(self.site_spec_file.exists())

	def test_check_mode_never_writes_the_spec_file(self) -> None:
		spec_file = self.root / "openapi.json"
		output = io.StringIO()
		with redirect_stdout(output):
			code = run(self.request(check=True, frontend=False, site=False, spec_file=spec_file))

		self.assertEqual(code, 0)
		self.assertFalse(spec_file.exists())
		self.assertIn("[SKIP] Specification file", output.getvalue())

	def test_nothing_to_write_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			run(self.request(check=False, frontend=False, site=False))

		self.assertIn("Nothing to write", str(raised.exception))

	def test_application_scope_documents_doctype_methods(self) -> None:
		output = io.StringIO()
		with redirect_stdout(output):
			code = run(
				self.request(
					check=False,
					frontend=False,
					scan_folder=self.package.package,
					include_doctype_methods=True,
				)
			)

		self.assertEqual(code, 0)
		document = json.loads(self.site_spec_file.read_text(encoding="utf-8"))
		operation = document["paths"]["/api/method/run_doc_method"]["post"]
		self.assertEqual(operation["x-frappe-doctype-methods"][0]["doctype"], "Task")

	def test_check_mode_reports_the_doctype_methods(self) -> None:
		code, output = self.check(
			scan_folder=self.package.package,
			include_doctype_methods=True,
		)

		self.assertEqual(code, 1)  # the declarations were never generated in this test
		self.assertIn("[PASS] DocType controller methods (1 method(s))", output)

	def test_verbose_check_lists_changed_stale_files_and_the_first_difference(self) -> None:
		self.generate()
		self.typescript_file.write_text("// stale\n", encoding="utf-8")
		stale = self.typescript_folder / "removed.ts"
		stale.write_text("export {};\n", encoding="utf-8")
		request = dataclasses.replace(self.request(check=True), console=Console(verbose=True))

		output = io.StringIO()
		with redirect_stdout(output):
			code = run(request)

		report = output.getvalue()
		self.assertEqual(code, 1)
		self.assertIn("changed: sample.ts", report)
		self.assertIn("stale:   removed.ts", report)
		self.assertIn("committed sample.ts", report)

	def test_an_unwritable_site_copy_is_reported(self) -> None:
		blocker = self.root / "blocked"
		blocker.write_text("", encoding="utf-8")
		request = dataclasses.replace(
			self.request(check=False),
			site_spec_file=blocker / "openapi" / "demo_app.json",
		)

		with self.assertRaises(ContractError) as raised:
			run(request)

		self.assertIn("Cannot publish the contract", str(raised.exception))

	def test_an_unwritable_spec_file_is_reported(self) -> None:
		blocker = self.root / "blocked"
		blocker.write_text("", encoding="utf-8")
		request = dataclasses.replace(
			self.request(check=False, site=False, frontend=False),
			spec_file=blocker / "openapi.json",
		)

		with self.assertRaises(ContractError) as raised:
			run(request)

		self.assertIn("Cannot write the specification", str(raised.exception))

	def test_optional_outputs_are_skipped_when_absent(self) -> None:
		specification = Specification(
			text="{}",
			endpoints=(),
			controller_methods=(),
			modules=(),
			module_prefix=None,
			diagnostics=(),
		)
		request = self.request(check=False)

		_write_typescript(dataclasses.replace(request, typescript_folder=None), specification)
		_publish_to_site(dataclasses.replace(request, site_spec_file=None), specification)
		_write_specification(dataclasses.replace(request, spec_file=None), specification)

	def test_no_declarations_to_generate_is_reported(self) -> None:
		specification = Specification(
			text="{}",
			endpoints=(),
			controller_methods=(),
			modules=(),
			module_prefix=None,
			diagnostics=(),
		)

		output = io.StringIO()
		with redirect_stdout(output):
			_write_typescript(self.request(check=False), specification)

		self.assertIn("the TypeScript declarations are skipped", output.getvalue())
		self.assertFalse(self.typescript_folder.exists())

	def test_app_version_falls_back_when_the_app_cannot_be_imported(self) -> None:
		self.assertEqual(app_version("frappe_api_contract_missing_app"), "0.0.0")


if __name__ == "__main__":
	unittest.main()
