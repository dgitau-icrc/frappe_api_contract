from __future__ import annotations

import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from frappe_api_contract.tests.support import (
	ApiPackage,
	install_fake_openapi_typescript,
	install_frappe_stub,
	reset_frappe_stub,
)

install_frappe_stub()

try:
	from click.testing import CliRunner
	from frappe.utils.bench_helper import CliCtxObj

	from frappe_api_contract.commands import commands
	from frappe_api_contract.commands.generate import (
		CommandError,
		default_api_folder,
		generate_api_contract,
		require_option,
	)
except ImportError:  # pragma: no cover - click is a Frappe dependency
	CliRunner = None

SAMPLE = '''
import frappe


@frappe.whitelist()
def ping() -> str:
	"""Ping."""
	return "pong"
'''


@unittest.skipIf(CliRunner is None, "click is not installed")
class CommandTest(unittest.TestCase):
	def setUp(self) -> None:
		reset_frappe_stub()
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-cli-")
		self._package = ApiPackage({"sample.py": SAMPLE})
		self.package = self._package.__enter__()
		app = self.package.app
		patches = [
			mock.patch("frappe.get_installed_apps", return_value=["frappe", app]),
			mock.patch("frappe.get_all_apps", return_value=["frappe", app]),
			mock.patch("frappe.get_app_path", return_value=str(self.package.package)),
			mock.patch("frappe.get_site_path", side_effect=self.site_path),
			mock.patch("frappe.init", return_value=None),
			mock.patch("frappe.connect", return_value=None),
			mock.patch("frappe.destroy", return_value=None),
		]
		for patch in patches:
			patch.start()
			self.addCleanup(patch.stop)
		self.runner = CliRunner()

	def site_path(self, *joins: str) -> str:
		return str(Path(self._temporary.name) / "sites" / "test_site" / Path(*joins))

	def tearDown(self) -> None:
		self._package.__exit__(None, None, None)
		self._temporary.cleanup()

	def invoke(self, **options):
		arguments = []
		for name, value in options.items():
			if value is True:
				arguments.append(f"--{name.replace('_', '-')}")
			elif value is not None:
				arguments.extend([f"--{name.replace('_', '-')}", str(value)])
		return self.runner.invoke(
			generate_api_contract, arguments, obj=CliCtxObj(["test_site"], False, False, False)
		)

	def test_commands_are_registered(self) -> None:
		self.assertEqual(
			sorted(command.name for command in commands),
			["compare-api-contract", "generate-api-contract"],
		)

	def test_default_api_folder_follows_the_application(self) -> None:
		app_paths = types.SimpleNamespace(package=self.package.package)
		self.assertEqual(default_api_folder(app_paths), f"{self.package.package.name}/api")

		app_paths.package = Path(self._temporary.name) / "no_api"
		self.assertIsNone(default_api_folder(app_paths))

	def test_missing_options_are_usage_errors_without_a_terminal(self) -> None:
		with mock.patch("sys.stdin.isatty", return_value=False), mock.patch.dict("os.environ", {"CI": "yes"}):
			with self.assertRaises(Exception) as raised:
				require_option(None, "Backend Frappe application (--app)", "--app")

		self.assertIn("--app", str(raised.exception))

	def test_missing_options_are_prompted_for_at_a_terminal(self) -> None:
		with (
			mock.patch("sys.stdin.isatty", return_value=True),
			mock.patch.dict("os.environ", {}, clear=True),
			mock.patch("click.prompt", return_value="demo_app") as prompt,
		):
			self.assertEqual(require_option(None, "Backend Frappe application (--app)", "--app"), "demo_app")

		prompt.assert_called_once()

	def test_generates_the_openapi_file_by_default(self) -> None:
		result = self.invoke(app=self.package.app, api_folder=self.package.api_folder)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertTrue((self.package.root / "openapi" / "openapi.json").is_file())

	def test_publishes_the_contract_to_the_site(self) -> None:
		result = self.invoke(app=self.package.app, api_folder=self.package.api_folder)

		self.assertEqual(result.exit_code, 0, result.output)
		published = Path(self.site_path("openapi")) / f"{self.package.app}.json"
		self.assertTrue(published.is_file())
		self.assertIn("Published to this site", result.output)

	def test_unresolvable_site_folder_skips_publishing(self) -> None:
		with mock.patch("frappe.get_site_path", side_effect=RuntimeError("no site")):
			result = self.invoke(app=self.package.app, api_folder=self.package.api_folder)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("will not be published", result.output)
		self.assertTrue((self.package.root / "openapi" / "openapi.json").is_file())

	def test_frontend_defaults_to_the_app_frontend_folder(self) -> None:
		frontend = self.package.root / "frontend"
		frontend.mkdir()
		tools = Path(self._temporary.name) / "tools"
		install_fake_openapi_typescript(tools)

		with mock.patch("frappe_api_contract.generator.typescript.tool_root", return_value=tools):
			result = self.invoke(app=self.package.app, api_folder=self.package.api_folder)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertTrue((frontend / "src" / "generated" / "api" / "sample.ts").is_file())
		self.assertTrue((frontend / "src" / "generated" / "api" / "index.ts").is_file())

	def test_relative_api_folder_is_taken_from_the_app_root(self) -> None:
		result = self.invoke(app=self.package.app, api_folder=f"{self.package.package.name}/api")

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertTrue((self.package.root / "openapi" / "openapi.json").is_file())

	def test_check_mode_returns_success_for_current_artifacts(self) -> None:
		self.invoke(app=self.package.app, api_folder=self.package.api_folder)
		result = self.invoke(app=self.package.app, api_folder=self.package.api_folder, check=True)

		self.assertEqual(result.exit_code, 0, result.output)

	def test_check_mode_returns_failure_for_outdated_artifacts(self) -> None:
		result = self.invoke(app=self.package.app, api_folder=self.package.api_folder, check=True)

		self.assertEqual(result.exit_code, 1, result.output)
		self.assertIn("[FAIL] OpenAPI specification is missing", result.output)

	def test_unknown_app_is_a_command_error(self) -> None:
		result = self.invoke(app="missing_app", api_folder=self.package.api_folder)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("Unknown application", result.output)
		self.assertIsInstance(result.exception, (CommandError, SystemExit))


if __name__ == "__main__":
	unittest.main()
