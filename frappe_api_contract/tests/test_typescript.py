from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.typescript import generate_declarations, tool_root
from frappe_api_contract.tests.support import (
	install_fake_openapi_typescript,
	install_frappe_stub,
)
from frappe_api_contract.utils.console import Console

install_frappe_stub()

SPEC = {
	"openapi": "3.0.3",
	"info": {"title": "demo", "version": "1.0.0"},
	"paths": {"/api/method/demo.api.ping": {"get": {"operationId": "demo_api_ping_get", "parameters": []}}},
}

TOOL_ROOT = "frappe_api_contract.generator.typescript.tool_root"


class ToolRootTest(unittest.TestCase):
	def test_tool_root_is_this_application(self) -> None:
		self.assertEqual((tool_root() / "package.json").name, "package.json")
		self.assertTrue((tool_root() / "frappe_api_contract").is_dir())


class GenerationTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-ts-")
		self.root = Path(self._temporary.name)
		self.tools = self.root / "tools"
		self.spec = self.root / "openapi.json"
		self.spec.write_text(json.dumps(SPEC), encoding="utf-8")
		self.output = self.root / "frontend" / "src" / "generated" / "api.d.ts"

	def tearDown(self) -> None:
		self._temporary.cleanup()

	def generate(self) -> None:
		with mock.patch(TOOL_ROOT, return_value=self.tools):
			generate_declarations(self.spec, self.output, Console())

	def test_generates_declarations_with_the_local_cli(self) -> None:
		install_fake_openapi_typescript(self.tools)

		self.generate()

		self.assertIn("/api/method/demo.api.ping", self.output.read_text(encoding="utf-8"))

	def test_missing_dependency_reports_yarn(self) -> None:
		with self.assertRaises(ContractError) as raised:
			self.generate()

		self.assertIn("yarn install", str(raised.exception))
		self.assertIn(str(self.tools), str(raised.exception))

	def test_failing_cli_is_reported(self) -> None:
		script = self.tools / "node_modules" / ".bin" / "openapi-typescript"
		script.parent.mkdir(parents=True)
		script.write_text("#!/bin/sh\necho 'unsupported schema' >&2\nexit 3\n", encoding="utf-8")
		script.chmod(0o755)

		with self.assertRaises(ContractError) as raised:
			self.generate()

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

		self.generate()
		self.assertEqual(self.output.read_text(encoding="utf-8"), "node cli")


if __name__ == "__main__":
	unittest.main()


if __name__ == "__main__":
	unittest.main()
