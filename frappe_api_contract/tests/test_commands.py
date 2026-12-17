from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.tests.support import (
	ApiPackage,
	git,
	install_fake_oasdiff,
	install_fake_openapi_typescript,
	install_frappe_stub,
	reset_frappe_stub,
)
from frappe_api_contract.utils import oasdiff as oasdiff_module

install_frappe_stub()

try:
	from click.testing import CliRunner
	from frappe.utils.bench_helper import CliCtxObj

	from frappe_api_contract.commands import commands
	from frappe_api_contract.commands.compare import compare_api_contract
	from frappe_api_contract.commands.generate import (
		CommandError,
		default_api_folder,
		generate_api_contract,
		require_option,
	)
except ImportError:  # pragma: no cover - click is a Frappe dependency
	CliRunner = None

GIT = shutil.which("git")

SAMPLE = '''
import frappe


@frappe.whitelist()
def ping() -> str:
	"""Ping."""
	return "pong"
'''

BREAKING_SAMPLE = '''
import frappe


@frappe.whitelist()
def ping(status: str) -> str:
	"""Ping."""
	return "pong"
'''

CHANGED_SAMPLE = '''
import frappe


@frappe.whitelist()
def ping(status: str = "ok") -> str:
	"""Ping."""
	return "pong"
'''

APPLICATION_FILES = {
	"module/__init__.py": "",
	"module/tools.py": '''
import frappe


@frappe.whitelist()
def ping() -> str:
	"""Ping from a module."""
	return "pong"
''',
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


@unittest.skipIf(CliRunner is None, "click is not installed")
class CommandTest(unittest.TestCase):
	def setUp(self) -> None:
		reset_frappe_stub()
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-cli-")
		self._package = ApiPackage({"sample.py": SAMPLE}, extra=APPLICATION_FILES)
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

	def invoke(self, sites: list[str] | None = None, **options):
		return self.runner.invoke(
			generate_api_contract,
			self.arguments(options),
			obj=CliCtxObj(["test_site"] if sites is None else sites, False, False, False),
		)

	def published(self) -> Path:
		return Path(self.site_path("openapi")) / f"{self.package.app}.json"

	def invoke_compare(self, sites: list[str] | None = None, **options):
		return self.runner.invoke(
			compare_api_contract,
			self.arguments(options),
			obj=CliCtxObj(["test_site"] if sites is None else sites, False, False, False),
		)

	@staticmethod
	def arguments(options: dict) -> list[str]:
		arguments = []
		for name, value in options.items():
			if value is True:
				arguments.append(f"--{name.replace('_', '-')}")
			elif value is not None:
				arguments.extend([f"--{name.replace('_', '-')}", str(value)])
		return arguments

	def commit(self) -> None:
		git(self.package.root, "init", "--quiet")
		git(self.package.root, "add", ".")
		git(self.package.root, "commit", "--quiet", "-m", "baseline")

	def test_commands_are_registered(self) -> None:
		self.assertEqual(
			sorted(command.name for command in commands),
			["compare-api-contract", "generate-api-contract", "test-api-contract"],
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

	def test_saves_the_contract_on_the_site_only(self) -> None:
		result = self.invoke(app=self.package.app, api_folder=self.package.api_folder)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertTrue((Path(self.site_path("openapi")) / f"{self.package.app}.json").is_file())
		self.assertFalse((self.package.root / "openapi").exists())

	def test_publishes_the_contract_to_the_site(self) -> None:
		result = self.invoke(app=self.package.app, api_folder=self.package.api_folder)

		self.assertEqual(result.exit_code, 0, result.output)
		published = Path(self.site_path("openapi")) / f"{self.package.app}.json"
		self.assertTrue(published.is_file())
		self.assertIn("Published to this site", result.output)

	def test_unresolvable_site_folder_skips_publishing(self) -> None:
		with mock.patch("frappe.get_site_path", side_effect=RuntimeError("no site")):
			result = self.invoke(app=self.package.app, api_folder=self.package.api_folder)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("will not be published", result.output)
		self.assertIn("Nothing to write", result.output)
		self.assertFalse((self.package.root / "openapi").exists())

	def test_frontend_folder_receives_the_declarations(self) -> None:
		frontend = self.package.root / "frontend"
		frontend.mkdir()
		tools = Path(self._temporary.name) / "tools"
		install_fake_openapi_typescript(tools)

		with mock.patch("frappe_api_contract.generator.typescript.tool_root", return_value=tools):
			result = self.invoke(
				app=self.package.app,
				api_folder=self.package.api_folder,
				frontend_folder="frontend",
			)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertTrue((frontend / "src" / "types" / "api" / "sample.ts").is_file())
		self.assertTrue((frontend / "src" / "types" / "api" / "index.ts").is_file())

	def test_without_a_frontend_folder_no_declarations_are_written(self) -> None:
		frontend = self.package.root / "frontend"
		frontend.mkdir()

		result = self.invoke(
			app=self.package.app,
			api_folder=self.package.api_folder,
			verbose=True,
		)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("No --frontend-folder", result.output)
		self.assertTrue(self.published().is_file())
		self.assertFalse((frontend / "src").exists())

	def test_relative_api_folder_is_taken_from_the_app_root(self) -> None:
		result = self.invoke(app=self.package.app, api_folder=f"{self.package.package.name}/api")

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertTrue((Path(self.site_path("openapi")) / f"{self.package.app}.json").is_file())

	def test_check_mode_passes_for_the_current_api(self) -> None:
		result = self.invoke(app=self.package.app, api_folder=self.package.api_folder, check=True)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("[PASS] OpenAPI validation", result.output)
		self.assertIn("[SKIP] TypeScript declarations", result.output)

	def test_check_mode_reports_missing_declarations(self) -> None:
		frontend = self.package.root / "frontend"
		frontend.mkdir()
		tools = Path(self._temporary.name) / "tools"
		install_fake_openapi_typescript(tools)

		with mock.patch("frappe_api_contract.generator.typescript.tool_root", return_value=tools):
			result = self.invoke(
				app=self.package.app,
				api_folder=self.package.api_folder,
				frontend_folder="frontend",
				check=True,
			)

		self.assertEqual(result.exit_code, 1, result.output)
		self.assertIn("[FAIL] TypeScript declarations are missing", result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_compare_passes_when_the_revision_matches(self) -> None:
		self.commit()
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		result = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			revision="HEAD",
			oasdiff=binary,
		)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("API warnings against 'HEAD'", result.output)
		self.assertIn("0 warnings (0 breaking, 0 potential)", result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_compare_defaults_to_the_tracked_remote_branch(self) -> None:
		self.commit()
		git(self.package.root, "branch", "--move", "develop")
		git(self.package.root, "remote", "add", "upstream", str(self.package.root))
		git(self.package.root, "update-ref", "refs/remotes/upstream/develop", "HEAD")
		git(self.package.root, "branch", "--set-upstream-to=upstream/develop", "develop")
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		result = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			oasdiff=binary,
			verbose=True,
		)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("Baseline revision: upstream/develop", result.output)
		self.assertIn("API warnings against 'upstream/develop'", result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_compare_keeps_an_explicit_revision_over_the_tracked_branch(self) -> None:
		self.commit()
		git(self.package.root, "branch", "--move", "develop")
		git(self.package.root, "remote", "add", "upstream", str(self.package.root))
		git(self.package.root, "update-ref", "refs/remotes/upstream/develop", "HEAD")
		git(self.package.root, "branch", "--set-upstream-to=upstream/develop", "develop")
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		result = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			revision="HEAD",
			oasdiff=binary,
		)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("API warnings against 'HEAD'", result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_compare_unknown_app_is_a_command_error(self) -> None:
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		result = self.invoke_compare(app="missing_app", api_folder=self.package.api_folder, oasdiff=binary)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("Unknown application", result.output)
		self.assertIsInstance(result.exception, (CommandError, SystemExit))

	@unittest.skipUnless(GIT, "git is not installed")
	def test_compare_installs_a_missing_oasdiff_and_continues(self) -> None:
		self.commit()
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")
		real_which = shutil.which

		def which(name, *arguments, **keywords):
			"""Hide oasdiff from PATH; git and everything else still resolve."""
			return None if name == oasdiff_module.BINARY_NAME else real_which(name, *arguments, **keywords)

		with (
			mock.patch.dict(os.environ, {"OASDIFF_BIN": ""}),
			mock.patch.object(oasdiff_module.shutil, "which", side_effect=which),
			mock.patch.object(oasdiff_module, "common_locations", return_value=[]),
			mock.patch.object(oasdiff_module, "install", return_value=binary) as install,
		):
			result = self.invoke_compare(app=self.package.app, api_folder=self.package.api_folder)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("API warnings against 'HEAD'", result.output)
		install.assert_called_once()

	@unittest.skipUnless(GIT, "git is not installed")
	def test_compare_reports_a_failed_automatic_install(self) -> None:
		self.commit()

		with (
			mock.patch.dict(os.environ, {"PATH": str(Path(self._temporary.name) / "empty")}),
			mock.patch.object(oasdiff_module, "common_locations", return_value=[]),
			mock.patch.object(
				oasdiff_module, "install", side_effect=ContractError("Cannot download: no network")
			),
		):
			result = self.invoke_compare(app=self.package.app, api_folder=self.package.api_folder)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("no network", result.output)
		self.assertIn("go install", result.output)
		self.assertIn(oasdiff_module.RELEASES_URL, result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_compare_reports_when_the_automatic_install_is_disabled(self) -> None:
		self.commit()

		with (
			mock.patch.dict(
				os.environ,
				{"PATH": str(Path(self._temporary.name) / "empty"), oasdiff_module.AUTO_INSTALL_ENV_VAR: "0"},
			),
			mock.patch.object(oasdiff_module, "common_locations", return_value=[]),
		):
			result = self.invoke_compare(app=self.package.app, api_folder=self.package.api_folder)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("oasdiff was not found", result.output)
		self.assertIn(oasdiff_module.AUTO_INSTALL_ENV_VAR, result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_compare_reports_an_unusable_oasdiff(self) -> None:
		self.commit()
		binary = Path(self._temporary.name) / "bin" / "oasdiff"
		binary.parent.mkdir(parents=True)
		binary.write_text("#!/bin/sh\nexit 4\n", encoding="utf-8")
		binary.chmod(0o755)

		result = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			oasdiff=binary,
		)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("is not usable", result.output)
		self.assertIn("exited with 4", result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_compare_reports_a_breaking_change_without_failing(self) -> None:
		self.commit()
		(self.package.api_folder / "sample.py").write_text(BREAKING_SAMPLE, encoding="utf-8")
		sys.modules.pop("demo_app.api.sample", None)
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		result = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			oasdiff=binary,
		)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("warnings (", result.output)
		self.assertNotIn("0 warnings (", result.output)
		self.assertIn("advisory only, they never fail this command", result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_compare_never_passes_fail_on(self) -> None:
		self.commit()
		record = Path(self._temporary.name) / "arguments.txt"
		recorder = Path(self._temporary.name) / "recording-oasdiff"
		recorder.write_text(
			f'#!/bin/sh\nprintf "%s\\n" "$@" >> "{record}"\necho "[]"\n',
			encoding="utf-8",
		)
		recorder.chmod(0o755)

		result = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			oasdiff=recorder,
		)

		self.assertEqual(result.exit_code, 0, result.output)
		arguments = record.read_text(encoding="utf-8").splitlines()
		self.assertIn("changelog", arguments)
		self.assertNotIn("--fail-on", arguments)
		self.assertNotIn("--fail-on-diff", arguments)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_reports_are_written_to_the_report_directory(self) -> None:
		self.commit()
		(self.package.api_folder / "sample.py").write_text(BREAKING_SAMPLE, encoding="utf-8")
		sys.modules.pop("demo_app.api.sample", None)
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		result = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			oasdiff=binary,
			report_dir="api-contract/reports",
		)

		self.assertEqual(result.exit_code, 0, result.output)
		directory = self.package.root / "api-contract" / "reports"
		files = sorted(directory.glob("*.md"))
		self.assertEqual(len(files), 1)
		self.assertIn("-HEAD-", files[0].name)

		report = files[0].read_text(encoding="utf-8")
		self.assertIn("# API Warnings", report)
		self.assertIn("warnings (", report)
		self.assertIn("- **breaking**", report)
		self.assertIn("status", report)
		self.assertIn("advisory", report)
		self.assertIn("Report:", result.output)
		self.assertIn(files[0].name, result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_reports_are_not_written_without_a_report_directory(self) -> None:
		self.commit()
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		result = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			oasdiff=binary,
		)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertFalse((self.package.root / "api-contract").exists())
		self.assertNotIn("Report:", result.output)
		self.assertIn("No report saved", result.output)
		self.assertIn("--report", result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_the_default_report_is_not_saved_when_there_are_no_warnings(self) -> None:
		self.commit()
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		result = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			oasdiff=binary,
			report=True,
		)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertFalse((self.package.root / "api-contract").exists())
		self.assertIn("No warnings: no report saved.", result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_the_default_report_folder_is_new_for_each_run_with_warnings(self) -> None:
		self.commit()
		(self.package.api_folder / "sample.py").write_text(BREAKING_SAMPLE, encoding="utf-8")
		sys.modules.pop("demo_app.api.sample", None)
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		first = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			oasdiff=binary,
			report=True,
		)
		second = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			oasdiff=binary,
			report=True,
		)

		self.assertEqual(first.exit_code, 0, first.output)
		self.assertEqual(second.exit_code, 0, second.output)
		parent = self.package.root / "api-contract" / "reports"
		reports_written = sorted(parent.glob("*.md"))
		self.assertEqual(len(reports_written), 2)
		for path in reports_written:
			self.assertIn("-HEAD-", path.name)
			self.assertIn("# API Warnings", path.read_text(encoding="utf-8"))
		self.assertIn("api-contract/reports/", first.output)
		self.assertNotEqual(reports_written[0].name, reports_written[1].name)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_an_explicit_report_directory_wins_over_the_default(self) -> None:
		self.commit()
		(self.package.api_folder / "sample.py").write_text(BREAKING_SAMPLE, encoding="utf-8")
		sys.modules.pop("demo_app.api.sample", None)
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		result = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			oasdiff=binary,
			report=True,
			report_dir="custom-reports",
		)

		self.assertEqual(result.exit_code, 0, result.output)
		files = list((self.package.root / "custom-reports").glob("*.md"))
		self.assertEqual(len(files), 1)
		self.assertFalse((self.package.root / "api-contract" / "reports").exists())

	@unittest.skipUnless(GIT, "git is not installed")
	def test_an_explicit_markdown_file_is_written_as_given(self) -> None:
		self.commit()
		(self.package.api_folder / "sample.py").write_text(BREAKING_SAMPLE, encoding="utf-8")
		sys.modules.pop("demo_app.api.sample", None)
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		result = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			oasdiff=binary,
			report_dir="reports/custom.md",
		)

		self.assertEqual(result.exit_code, 0, result.output)
		path = self.package.root / "reports" / "custom.md"
		self.assertTrue(path.is_file())
		self.assertIn("# API Warnings", path.read_text(encoding="utf-8"))

	@unittest.skipUnless(GIT, "git is not installed")
	def test_a_new_api_folder_is_compared_with_an_empty_baseline(self) -> None:
		self.commit()
		extra = self.package.package / "extra_api"
		extra.mkdir()
		(extra / "__init__.py").write_text("", encoding="utf-8")
		(extra / "tools.py").write_text(SAMPLE, encoding="utf-8")
		sys.modules.pop("demo_app.extra_api.tools", None)
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		result = self.invoke_compare(
			app=self.package.app,
			api_folder="demo_app/extra_api",
			oasdiff=binary,
			report_dir="api-contract/reports",
		)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("does not exist at", result.output)
		self.assertIn("baseline is empty", result.output)
		self.assertIn("No warnings: no report saved.", result.output)
		self.assertFalse((self.package.root / "api-contract").exists())

	@unittest.skipUnless(GIT, "git is not installed")
	def test_the_summary_file_receives_the_markdown(self) -> None:
		self.commit()
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		result = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			oasdiff=binary,
			summary_file="step-summary.md",
		)

		self.assertEqual(result.exit_code, 0, result.output)
		summary = (self.package.root / "step-summary.md").read_text(encoding="utf-8")
		self.assertIn("# API Warnings", summary)
		self.assertIn("Completed — no warnings", summary)
		self.assertIn("Summary appended to", result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_the_github_step_summary_is_used_by_default(self) -> None:
		self.commit()
		summary = Path(self._temporary.name) / "github-step-summary.md"
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		with mock.patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}):
			result = self.invoke_compare(
				app=self.package.app,
				api_folder=self.package.api_folder,
				oasdiff=binary,
			)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("# API Warnings", summary.read_text(encoding="utf-8"))

	@unittest.skipUnless(GIT, "git is not installed")
	def test_a_repository_that_is_not_a_checkout_is_rejected(self) -> None:
		self.commit()
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")
		outside = Path(self._temporary.name) / "outside"
		outside.mkdir()

		result = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			oasdiff=binary,
			repository=outside,
		)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("not inside a git repository", result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_a_repository_that_is_not_a_directory_is_rejected(self) -> None:
		self.commit()
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")
		file = Path(self._temporary.name) / "not-a-directory"
		file.write_text("", encoding="utf-8")

		result = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			oasdiff=binary,
			repository=file,
		)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("--repository is not a directory", result.output)

	def test_unknown_app_is_a_command_error(self) -> None:
		result = self.invoke(app="missing_app", api_folder=self.package.api_folder)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("Unknown application", result.output)
		self.assertIsInstance(result.exception, (CommandError, SystemExit))

	@unittest.skipUnless(GIT, "git is not installed")
	def test_compare_works_without_a_site(self) -> None:
		self.commit()
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		result = self.invoke_compare(
			sites=[],
			app=self.package.app,
			api_folder=self.package.api_folder,
			oasdiff=binary,
		)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("API warnings against 'HEAD'", result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_compare_validates_the_frontend_declarations(self) -> None:
		self.commit()
		frontend = self.package.root / "frontend"
		frontend.mkdir()
		tools = Path(self._temporary.name) / "tools"
		install_fake_openapi_typescript(tools)
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		with mock.patch("frappe_api_contract.generator.typescript.tool_root", return_value=tools):
			generated = self.invoke(
				app=self.package.app,
				api_folder=self.package.api_folder,
				frontend_folder="frontend",
			)
			self.assertEqual(generated.exit_code, 0, generated.output)

			result = self.invoke_compare(
				app=self.package.app,
				api_folder=self.package.api_folder,
				oasdiff=binary,
				frontend_folder="frontend",
			)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("API warnings against 'HEAD'", result.output)
		self.assertIn("[PASS] TypeScript declarations are up to date", result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_compare_fails_when_the_frontend_declarations_are_stale(self) -> None:
		self.commit()
		frontend = self.package.root / "frontend"
		frontend.mkdir()
		tools = Path(self._temporary.name) / "tools"
		install_fake_openapi_typescript(tools)
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		with mock.patch("frappe_api_contract.generator.typescript.tool_root", return_value=tools):
			generated = self.invoke(
				app=self.package.app,
				api_folder=self.package.api_folder,
				frontend_folder="frontend",
			)
			self.assertEqual(generated.exit_code, 0, generated.output)

			(self.package.api_folder / "sample.py").write_text(CHANGED_SAMPLE, encoding="utf-8")
			sys.modules.pop("demo_app.api.sample", None)

			result = self.invoke_compare(
				app=self.package.app,
				api_folder=self.package.api_folder,
				oasdiff=binary,
				frontend_folder="frontend",
			)

		self.assertEqual(result.exit_code, 1, result.output)
		self.assertIn("API warnings against 'HEAD'", result.output)
		self.assertIn("[FAIL] TypeScript declarations are outdated", result.output)

	@unittest.skipUnless(GIT, "git is not installed")
	def test_compare_reports_missing_frontend_declarations(self) -> None:
		self.commit()
		(self.package.root / "frontend").mkdir()
		tools = Path(self._temporary.name) / "tools"
		install_fake_openapi_typescript(tools)
		binary = install_fake_oasdiff(Path(self._temporary.name) / "bin")

		with mock.patch("frappe_api_contract.generator.typescript.tool_root", return_value=tools):
			result = self.invoke_compare(
				app=self.package.app,
				api_folder=self.package.api_folder,
				oasdiff=binary,
				frontend_folder="frontend",
			)

		self.assertEqual(result.exit_code, 1, result.output)
		self.assertIn("[FAIL] TypeScript declarations are missing", result.output)

	def test_compare_frontend_output_requires_a_frontend_folder(self) -> None:
		result = self.invoke_compare(
			app=self.package.app,
			api_folder=self.package.api_folder,
			frontend_output="src/client/api",
		)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("--frontend-output needs --frontend-folder", result.output)

	def test_the_site_is_optional_and_the_spec_file_is_written(self) -> None:
		result = self.invoke(
			sites=[],
			app=self.package.app,
			api_folder=self.package.api_folder,
			spec_file="openapi.json",
		)

		self.assertEqual(result.exit_code, 0, result.output)
		written = self.package.root / "openapi.json"
		self.assertTrue(written.is_file())
		document = json.loads(written.read_text(encoding="utf-8"))
		self.assertIn("/api/method/demo_app.api.sample.ping", document["paths"])
		self.assertIn("Wrote the specification", result.output)
		self.assertFalse(self.published().exists())

	def test_without_any_output_the_command_is_a_usage_error(self) -> None:
		result = self.invoke(sites=[], app=self.package.app, api_folder=self.package.api_folder)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("Nothing to generate", result.output)
		self.assertIn("--frontend-folder", result.output)

	def test_frontend_only_generation_writes_no_json(self) -> None:
		frontend = self.package.root / "frontend"
		frontend.mkdir()
		tools = Path(self._temporary.name) / "tools"
		install_fake_openapi_typescript(tools)

		with mock.patch("frappe_api_contract.generator.typescript.tool_root", return_value=tools):
			result = self.invoke(
				sites=[],
				app=self.package.app,
				api_folder=self.package.api_folder,
				frontend_folder="frontend",
			)

		self.assertEqual(result.exit_code, 0, result.output)
		declarations = frontend / "src" / "types" / "api"
		self.assertTrue((declarations / "sample.ts").is_file())
		self.assertIn("Generated TypeScript declarations", result.output)
		self.assertNotIn("Wrote the specification", result.output)
		self.assertFalse(self.published().exists())

	def test_the_whole_application_is_documented_without_an_api_folder(self) -> None:
		frontend = self.package.root / "frontend"
		frontend.mkdir()
		tools = Path(self._temporary.name) / "tools"
		install_fake_openapi_typescript(tools)

		with mock.patch("frappe_api_contract.generator.typescript.tool_root", return_value=tools):
			result = self.invoke(app=self.package.app, frontend_folder="frontend")

		self.assertEqual(result.exit_code, 0, result.output)
		document = json.loads(self.published().read_text(encoding="utf-8"))
		self.assertIn("/api/method/demo_app.module.tools.ping", document["paths"])
		self.assertIn("/api/method/run_doc_method", document["paths"])
		methods = document["paths"]["/api/method/run_doc_method"]["post"]["x-frappe-doctype-methods"]
		self.assertEqual([(item["doctype"], item["method"]) for item in methods], [("Task", "complete")])

		declarations = frontend / "src" / "types" / "api"
		self.assertTrue((declarations / "api" / "sample.ts").is_file())
		self.assertTrue((declarations / "module" / "tools.ts").is_file())
		self.assertFalse((declarations / "module" / "doctype").exists())

	def test_frontend_output_requires_a_frontend_folder(self) -> None:
		result = self.invoke(
			app=self.package.app,
			api_folder=self.package.api_folder,
			frontend_output="src/client/api",
		)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("--frontend-output needs --frontend-folder", result.output)

	def test_check_mode_never_writes_the_spec_file(self) -> None:
		result = self.invoke(
			app=self.package.app,
			api_folder=self.package.api_folder,
			spec_file="openapi.json",
			check=True,
		)

		self.assertEqual(result.exit_code, 0, result.output)
		self.assertIn("[SKIP] Specification file", result.output)
		self.assertFalse((self.package.root / "openapi.json").exists())

	def test_spec_file_must_be_json(self) -> None:
		result = self.invoke(
			sites=[],
			app=self.package.app,
			api_folder=self.package.api_folder,
			spec_file="openapi.yaml",
		)

		self.assertEqual(result.exit_code, 2, result.output)
		self.assertIn("must be a .json file", result.output)


if __name__ == "__main__":
	unittest.main()
