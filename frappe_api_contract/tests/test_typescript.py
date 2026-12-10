from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.typescript import detect_frontend, generate_declarations
from frappe_api_contract.tests.support import (
	install_fake_openapi_typescript,
	install_frappe_stub,
	make_frontend,
)
from frappe_api_contract.utils.console import Console

install_frappe_stub()

SPEC = {
	"openapi": "3.0.3",
	"info": {"title": "demo", "version": "1.0.0"},
	"paths": {"/api/method/demo.api.ping": {"get": {"operationId": "demo_api_ping_get", "parameters": []}}},
}


class PackageManagerTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-ts-")
		self.root = Path(self._temporary.name)

	def tearDown(self) -> None:
		self._temporary.cleanup()

	def test_detects_lockfiles(self) -> None:
		for lockfile, expected in (
			("pnpm-lock.yaml", "pnpm"),
			("yarn.lock", "yarn"),
			("bun.lockb", "bun"),
			("package-lock.json", "npm"),
		):
			frontend = make_frontend(self.root / expected, lockfile)
			self.assertEqual(detect_frontend(frontend).package_manager, expected)

	def test_unknown_project_defaults_to_npm(self) -> None:
		frontend = make_frontend(self.root / "plain")
		self.assertEqual(detect_frontend(frontend).package_manager, "npm")


class GenerationTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-ts-")
		self.root = Path(self._temporary.name)
		self.spec = self.root / "openapi.json"
		self.spec.write_text(json.dumps(SPEC), encoding="utf-8")
		self.output = self.root / "src" / "generated" / "api.d.ts"

	def tearDown(self) -> None:
		self._temporary.cleanup()

	def test_generates_declarations_with_the_local_cli(self) -> None:
		frontend = make_frontend(self.root / "frontend", "pnpm-lock.yaml")
		install_fake_openapi_typescript(frontend)

		generate_declarations(detect_frontend(frontend), self.spec, self.output, Console())

		self.assertIn("/api/method/demo.api.ping", self.output.read_text(encoding="utf-8"))

	def test_missing_dependency_reports_the_install_command(self) -> None:
		frontend = make_frontend(self.root / "frontend", "yarn.lock")

		with self.assertRaises(ContractError) as raised:
			generate_declarations(detect_frontend(frontend), self.spec, self.output, Console())

		self.assertIn("yarn add --dev openapi-typescript", str(raised.exception))

	def test_failing_cli_is_reported(self) -> None:
		frontend = make_frontend(self.root / "frontend")
		script = frontend / "node_modules" / ".bin" / "openapi-typescript"
		script.parent.mkdir(parents=True)
		script.write_text("#!/bin/sh\necho 'unsupported schema' >&2\nexit 3\n", encoding="utf-8")
		script.chmod(0o755)

		with self.assertRaises(ContractError) as raised:
			generate_declarations(detect_frontend(frontend), self.spec, self.output, Console())

		self.assertIn("unsupported schema", str(raised.exception))

	def test_cli_is_found_in_a_workspace_root(self) -> None:
		workspace = self.root / "workspace"
		frontend = make_frontend(workspace / "apps" / "frontend")
		install_fake_openapi_typescript(workspace)

		generate_declarations(detect_frontend(frontend), self.spec, self.output, Console())

		self.assertTrue(self.output.is_file())


if __name__ == "__main__":
	unittest.main()
