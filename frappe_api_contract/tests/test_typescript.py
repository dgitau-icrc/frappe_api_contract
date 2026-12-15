from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.typescript import (
	Formatter,
	_cli_command,
	_namespace,
	_run,
	generate_declarations,
	index_file,
	module_file,
	tool_root,
)
from frappe_api_contract.tests.support import (
	install_fake_openapi_typescript,
	install_fake_prettier,
	install_frappe_stub,
)
from frappe_api_contract.utils.console import Console

install_frappe_stub()

TOOL_ROOT = "frappe_api_contract.generator.typescript.tool_root"


def document(operation_id: str) -> dict:
	return {
		"openapi": "3.0.3",
		"info": {"title": "demo", "version": "1.0.0"},
		"paths": {
			"/api/method/demo.api.ping": {
				"get": {"operationId": operation_id, "parameters": []},
			}
		},
	}


class ToolRootTest(unittest.TestCase):
	def test_tool_root_is_this_application(self) -> None:
		self.assertTrue((tool_root() / "package.json").is_file())
		self.assertTrue((tool_root() / "frappe_api_contract").is_dir())


class ModuleFileTest(unittest.TestCase):
	def test_root_module(self) -> None:
		self.assertEqual(module_file("demo_app.api", "demo_app.api"), Path("__init__.ts"))

	def test_module_mirrors_the_api_folder(self) -> None:
		self.assertEqual(module_file("demo_app.api.user_access", "demo_app.api"), Path("user_access.ts"))

	def test_nested_modules_keep_their_folders(self) -> None:
		self.assertEqual(
			module_file("demo_app.api.reports.monthly", "demo_app.api"),
			Path("reports", "monthly.ts"),
		)

	def test_index_uses_one_namespace_per_module(self) -> None:
		path, text = index_file([Path("user_access.ts"), Path("reports", "monthly.ts"), Path("__init__.ts")])

		self.assertEqual(path, Path("index.ts"))
		self.assertIn('export * as user_access from "./user_access";', text)
		self.assertIn('export * as reports_monthly from "./reports/monthly";', text)
		self.assertIn('export * as root from "./__init__";', text)

	def test_index_keeps_namespace_names_unique(self) -> None:
		_, text = index_file([Path("a-b.ts"), Path("a", "b.ts")])

		self.assertIn("export * as a_b from", text)
		self.assertIn("export * as a_b_2 from", text)


class GenerationTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-ts-")
		self.root = Path(self._temporary.name)
		self.tools = self.root / "tools"
		self.output = self.root / "frontend" / "src" / "types" / "api"

	def tearDown(self) -> None:
		self._temporary.cleanup()

	def generate(self, documents: dict[Path, dict]) -> dict[Path, str]:
		with mock.patch(TOOL_ROOT, return_value=self.tools):
			return generate_declarations(documents, self.output, Console())

	def test_writes_one_file_per_module_plus_an_index(self) -> None:
		install_fake_openapi_typescript(self.tools)

		files = self.generate(
			{
				Path("user_access.ts"): document("demo_api_user_access_get"),
				Path("reports", "monthly.ts"): document("demo_api_reports_monthly_get"),
			}
		)

		self.assertEqual(
			sorted(files),
			[Path("index.ts"), Path("reports", "monthly.ts"), Path("user_access.ts")],
		)
		self.assertTrue((self.output / "user_access.ts").is_file())
		self.assertTrue((self.output / "reports" / "monthly.ts").is_file())
		self.assertIn(
			"/api/method/demo.api.ping", (self.output / "user_access.ts").read_text(encoding="utf-8")
		)
		index = (self.output / "index.ts").read_text(encoding="utf-8")
		self.assertIn('export * as user_access from "./user_access";', index)
		self.assertIn('export * as reports_monthly from "./reports/monthly";', index)

	def test_each_file_only_holds_its_own_paths(self) -> None:
		install_fake_openapi_typescript(self.tools)
		first = document("demo_api_first_get")
		second = {
			"openapi": "3.0.3",
			"info": {"title": "demo", "version": "1.0.0"},
			"paths": {"/api/method/demo.api.second": {"get": {"operationId": "demo_api_second_get"}}},
		}

		self.generate({Path("first.ts"): first, Path("second.ts"): second})

		first_text = (self.output / "first.ts").read_text(encoding="utf-8")
		self.assertIn("demo_api_first_get", first_text)
		self.assertNotIn("demo_api_second_get", first_text)

	def test_declarations_are_formatted_with_the_frontend_prettier(self) -> None:
		install_fake_openapi_typescript(self.tools)
		install_fake_prettier(self.output.parents[2])

		self.generate({Path("user_access.ts"): document("demo_api_user_access_get")})

		text = (self.output / "user_access.ts").read_text(encoding="utf-8")
		self.assertTrue(text.startswith(f"// formatted as {self.output / 'user_access.ts'}\n"))
		index = (self.output / "index.ts").read_text(encoding="utf-8")
		self.assertTrue(index.startswith(f"// formatted as {self.output / 'index.ts'}\n"))

	def test_declarations_are_left_as_is_without_prettier(self) -> None:
		install_fake_openapi_typescript(self.tools)

		self.generate({Path("user_access.ts"): document("demo_api_user_access_get")})

		text = (self.output / "user_access.ts").read_text(encoding="utf-8")
		self.assertTrue(text.startswith("// generated by the fake openapi-typescript"))

	def test_check_mode_formats_from_the_committed_folder(self) -> None:
		install_fake_openapi_typescript(self.tools)
		install_fake_prettier(self.output.parents[2])
		staging = self.root / "staging"

		with mock.patch(TOOL_ROOT, return_value=self.tools):
			texts = generate_declarations(
				{Path("user_access.ts"): document("demo_api_user_access_get")},
				staging,
				Console(),
				committed_dir=self.output,
			)

		expected = f"// formatted as {self.output / 'user_access.ts'}\n"
		self.assertTrue(texts[Path("user_access.ts")].startswith(expected))
		self.assertTrue((staging / "user_access.ts").is_file())

	def test_failing_prettier_is_reported(self) -> None:
		install_fake_openapi_typescript(self.tools)
		script = self.output.parents[2] / "node_modules" / ".bin" / "prettier"
		script.parent.mkdir(parents=True)
		script.write_text("#!/bin/sh\necho 'invalid prettier config' >&2\nexit 2\n", encoding="utf-8")
		script.chmod(0o755)

		with self.assertRaises(ContractError) as raised:
			self.generate({Path("user_access.ts"): document("demo_api_user_access_get")})

		self.assertIn("invalid prettier config", str(raised.exception))

	def test_missing_dependency_reports_yarn(self) -> None:
		with self.assertRaises(ContractError) as raised:
			self.generate({Path("user_access.ts"): document("demo")})

		self.assertIn("yarn install", str(raised.exception))
		self.assertIn(str(self.tools), str(raised.exception))

	def test_failing_cli_is_reported(self) -> None:
		script = self.tools / "node_modules" / ".bin" / "openapi-typescript"
		script.parent.mkdir(parents=True)
		script.write_text("#!/bin/sh\necho 'unsupported schema' >&2\nexit 3\n", encoding="utf-8")
		script.chmod(0o755)

		with self.assertRaises(ContractError) as raised:
			self.generate({Path("user_access.ts"): document("demo")})

		self.assertIn("unsupported schema", str(raised.exception))

	def test_cli_script_is_run_with_node(self) -> None:
		if not shutil.which("node"):
			self.skipTest("node is not installed")

		script = self.tools / "node_modules" / "openapi-typescript" / "bin" / "cli.js"
		script.parent.mkdir(parents=True)
		script.write_text(
			"const fs = require('fs');"
			"const args = process.argv.slice(2);"
			"fs.writeFileSync(args[args.indexOf('--output') + 1], 'node cli');",
			encoding="utf-8",
		)

		self.generate({Path("user_access.ts"): document("demo")})

		self.assertEqual((self.output / "user_access.ts").read_text(encoding="utf-8"), "node cli")

	def test_a_prettier_that_cannot_start_is_reported(self) -> None:
		formatter = Formatter(command=("prettier",), directory=self.root)

		with mock.patch(
			"frappe_api_contract.generator.typescript.subprocess.run", side_effect=OSError("boom")
		):
			with self.assertRaises(ContractError) as raised:
				formatter.format("export {};", self.output / "user_access.ts")

		self.assertIn("Failed to run prettier", str(raised.exception))

	def test_a_cli_that_cannot_start_is_reported(self) -> None:
		with (
			mock.patch(
				"frappe_api_contract.generator.typescript._cli_command",
				return_value=["openapi-typescript"],
			),
			mock.patch(
				"frappe_api_contract.generator.typescript.subprocess.run", side_effect=OSError("boom")
			),
		):
			with self.assertRaises(ContractError) as raised:
				_run(self.root / "spec.json", self.root / "out.ts")

		self.assertIn("Failed to run openapi-typescript", str(raised.exception))

	def test_a_cli_that_writes_nothing_is_reported(self) -> None:
		script = self.tools / "node_modules" / ".bin" / "openapi-typescript"
		script.parent.mkdir(parents=True)
		script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
		script.chmod(0o755)

		with self.assertRaises(ContractError) as raised:
			self.generate({Path("user_access.ts"): document("demo")})

		self.assertIn("did not write", str(raised.exception))

	def test_the_cli_script_needs_node(self) -> None:
		script = self.tools / "node_modules" / "openapi-typescript" / "bin" / "cli.js"
		script.parent.mkdir(parents=True)
		script.write_text("", encoding="utf-8")

		with (
			mock.patch(TOOL_ROOT, return_value=self.tools),
			mock.patch("frappe_api_contract.generator.typescript.shutil.which", return_value=None),
		):
			with self.assertRaises(ContractError) as raised:
				_cli_command()

		self.assertIn("Node.js", str(raised.exception))

	def test_namespace_names_are_valid_identifiers(self) -> None:
		names: dict[str, int] = {}

		self.assertEqual(_namespace(Path("1foo.ts"), names), "_1foo")
		self.assertEqual(_namespace(Path("1foo.ts"), names), "_1foo_2")


if __name__ == "__main__":
	unittest.main()
