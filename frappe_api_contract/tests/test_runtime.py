from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import frappe

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.tests.support import install_fake_schemathesis, install_frappe_stub
from frappe_api_contract.utils import runtime_reports, schemathesis
from frappe_api_contract.utils.schemathesis import (
	Executable,
	find,
	install_hint,
	redact,
	redact_arguments,
	test_arguments,
	verify,
)

install_frappe_stub()

SECRET = "token abc123"


class FindTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-schemathesis-")
		self.root = Path(self._temporary.name)
		self.binary = install_fake_schemathesis(self.root / "bin")
		self.addCleanup(self._temporary.cleanup)
		self._environment = mock.patch.dict(os.environ, {}, clear=True)
		self._environment.start()
		self.addCleanup(self._environment.stop)

	def no_path_lookup(self):
		return mock.patch.object(schemathesis.shutil, "which", return_value=None)

	def test_an_explicit_binary_wins(self) -> None:
		with self.no_path_lookup():
			self.assertEqual(find(str(self.binary)), Executable(self.binary))

	def test_a_missing_explicit_binary_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			find(str(self.root / "nope"))

		self.assertIn("--schemathesis", str(raised.exception))

	def test_the_environment_variable_is_used(self) -> None:
		with (
			self.no_path_lookup(),
			mock.patch.dict(os.environ, {schemathesis.BINARY_ENV_VAR: str(self.binary)}),
		):
			self.assertEqual(find(), Executable(self.binary))

	def test_a_missing_environment_binary_is_reported(self) -> None:
		with mock.patch.dict(os.environ, {schemathesis.BINARY_ENV_VAR: str(self.root / "nope")}):
			with self.assertRaises(ContractError) as raised:
				find()

		self.assertIn(schemathesis.BINARY_ENV_VAR, str(raised.exception))

	def test_the_path_is_searched(self) -> None:
		with mock.patch.object(schemathesis.shutil, "which", return_value=str(self.binary)):
			self.assertEqual(find(), Executable(self.binary))

	def test_the_usual_install_locations_are_searched(self) -> None:
		with (
			self.no_path_lookup(),
			mock.patch.object(schemathesis, "common_locations", return_value=[self.binary]),
		):
			self.assertEqual(find(), Executable(self.binary))

	def test_uvx_runs_the_tool_when_nothing_is_installed(self) -> None:
		def which(name, *arguments, **keywords):
			return "/usr/bin/uvx" if name == schemathesis.UVX_BINARY else None

		with mock.patch.object(schemathesis.shutil, "which", side_effect=which):
			self.assertEqual(find(), Executable(Path("/usr/bin/uvx"), prefix=("schemathesis",)))

	def test_a_missing_tool_lists_the_installation_options(self) -> None:
		with self.no_path_lookup():
			with self.assertRaises(ContractError) as raised:
				find()

		message = str(raised.exception)
		self.assertIn("Schemathesis was not found", message)
		self.assertIn("uvx schemathesis", message)
		self.assertIn("pipx install schemathesis", message)
		self.assertIn(schemathesis.DOCUMENTATION_URL, message)

	def test_the_install_hint_names_the_bench_environment(self) -> None:
		self.assertIn("pip install schemathesis", install_hint())

	def test_the_common_locations_include_the_bench_environment(self) -> None:
		bench = self.root / "frappe-bench"
		with mock.patch.object(frappe.utils, "get_bench_path", return_value=str(bench)):
			self.assertEqual(
				schemathesis.common_locations()[:2],
				[
					bench / schemathesis.BENCH_TOOLS_FOLDER / "schemathesis",
					bench / "env" / "bin" / "schemathesis",
				],
			)

	def test_the_label_describes_the_launcher(self) -> None:
		self.assertEqual(Executable(self.binary).label, "schemathesis")
		self.assertEqual(Executable(Path("/usr/bin/uvx"), prefix=("schemathesis",)).label, "uvx schemathesis")


class VerifyTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-schemathesis-verify-")
		self.root = Path(self._temporary.name)
		self.addCleanup(self._temporary.cleanup)

	def script(self, body: str) -> Path:
		binary = self.root / "schemathesis"
		binary.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
		binary.chmod(0o755)
		return binary

	def test_a_working_binary_reports_its_version(self) -> None:
		binary = self.script("echo 'schemathesis 4.0.0'")

		self.assertEqual(verify(str(binary)), Executable(binary, version="schemathesis 4.0.0"))

	def test_the_version_is_read_from_stderr_when_stdout_is_empty(self) -> None:
		binary = self.script("echo 'schemathesis 4.0.0' >&2")

		self.assertEqual(verify(str(binary)).version, "schemathesis 4.0.0")

	def test_a_silent_binary_reports_an_unknown_version(self) -> None:
		binary = self.script("exit 0")

		self.assertEqual(verify(str(binary)).version, "unknown version")

	def test_a_failing_version_check_is_reported(self) -> None:
		binary = self.script("echo 'cannot start' >&2; exit 3")

		with self.assertRaises(ContractError) as raised:
			verify(str(binary))

		message = str(raised.exception)
		self.assertIn("is not usable", message)
		self.assertIn("cannot start", message)
		self.assertIn("uvx schemathesis", message)

	def test_a_silent_failure_is_reported(self) -> None:
		binary = self.script("exit 1")

		with self.assertRaises(ContractError) as raised:
			verify(str(binary))

		self.assertIn("exited with 1.", str(raised.exception))

	def test_a_binary_that_cannot_be_run_is_reported(self) -> None:
		binary = self.script("exit 0")

		with mock.patch.object(schemathesis.subprocess, "run", side_effect=OSError("denied")):
			with self.assertRaises(ContractError) as raised:
				verify(str(binary))

		self.assertIn("cannot be run", str(raised.exception))

	def test_a_timeout_is_reported(self) -> None:
		binary = self.script("exit 0")

		with mock.patch.object(
			schemathesis.subprocess, "run", side_effect=subprocess.TimeoutExpired("schemathesis", 1)
		):
			with self.assertRaises(ContractError) as raised:
				verify(str(binary))

		self.assertIn("did not answer", str(raised.exception))

	def test_a_missing_binary_runs_nothing(self) -> None:
		with (
			mock.patch.object(schemathesis.shutil, "which", return_value=None),
			mock.patch.object(schemathesis, "common_locations", return_value=[]),
			mock.patch.object(schemathesis.subprocess, "run") as run,
		):
			with self.assertRaises(ContractError):
				verify()

		run.assert_not_called()

	def test_uvx_is_invoked_with_the_package_before_the_version_flag(self) -> None:
		def which(name, *arguments, **keywords):
			return "/usr/bin/uvx" if name == schemathesis.UVX_BINARY else None

		with (
			mock.patch.object(schemathesis.shutil, "which", side_effect=which),
			mock.patch.object(
				schemathesis.subprocess,
				"run",
				return_value=subprocess.CompletedProcess([], 0, "schemathesis 4.0.0\n", ""),
			) as run,
		):
			verify()

		self.assertEqual(run.call_args.args[0], ["/usr/bin/uvx", "schemathesis", "--version"])

	def test_the_binary_is_invoked_with_the_version_flag(self) -> None:
		binary = self.script("echo 'schemathesis 4.0.0'")

		with mock.patch.object(schemathesis.subprocess, "run", wraps=subprocess.run) as run:
			verify(str(binary))

		self.assertEqual(run.call_args.args[0], [str(binary), "--version"])


class ArgumentsTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-schemathesis-arguments-")
		self.root = Path(self._temporary.name)
		self.addCleanup(self._temporary.cleanup)
		self.executable = Executable(Path("/opt/bin/schemathesis"), version="schemathesis 4.0.0")
		self.specification = self.root / "openapi.json"
		self.report = self.root / "schemathesis-report.json"

	def arguments(self, **overrides) -> list[str]:
		values = {
			"executable": self.executable,
			"specification": self.specification,
			"url": "https://test.localhost:8000",
			"report_file": self.report,
		}
		values.update(overrides)
		return test_arguments(**values)

	def test_the_command_targets_the_specification_and_the_url(self) -> None:
		arguments = self.arguments()

		self.assertEqual(
			arguments[:5],
			["/opt/bin/schemathesis", "run", str(self.specification), "--url", "https://test.localhost:8000"],
		)
		self.assertIn("--no-color", arguments)
		self.assertEqual(arguments[arguments.index("--output-sanitize") + 1], "true")

	def test_a_json_report_is_requested_at_a_fixed_path(self) -> None:
		arguments = self.arguments()

		self.assertEqual(arguments[arguments.index("--report") + 1], "json")
		self.assertEqual(arguments[arguments.index("--report-json-path") + 1], str(self.report))

	def test_the_authentication_headers_travel_in_a_configuration_file(self) -> None:
		configured = self.root / "run"
		configured.mkdir()
		config, environment = schemathesis.write_config(
			configured, {"Authorization": f"token {SECRET}", "X-Frappe-Site-Name": "dev.localhost"}
		)

		text = config.read_text(encoding="utf-8")
		self.assertIn("[headers]", text)
		self.assertIn('"Authorization" = "${SCHEMATHESIS_HEADER_0}"', text)
		self.assertIn('"X-Frappe-Site-Name" = "${SCHEMATHESIS_HEADER_1}"', text)
		self.assertNotIn(SECRET, text)
		self.assertEqual(
			environment,
			{"SCHEMATHESIS_HEADER_0": f"token {SECRET}", "SCHEMATHESIS_HEADER_1": "dev.localhost"},
		)

	def test_a_configuration_without_headers_is_still_written(self) -> None:
		config, environment = schemathesis.write_config(self.root, {})

		text = config.read_text(encoding="utf-8")
		self.assertNotIn("[headers]", text)
		self.assertEqual(environment, {})
		self.assertIn("[checks.positive_data_acceptance]", text)

	def test_the_configuration_carries_the_frappe_check_settings(self) -> None:
		config, _ = schemathesis.write_config(self.root, {})

		text = config.read_text(encoding="utf-8")
		self.assertIn("[checks.positive_data_acceptance]", text)
		self.assertIn("[checks.negative_data_rejection]", text)
		self.assertIn('"417"', text)
		self.assertIn('"404"', text)
		self.assertIn('"5xx"', text)

	def test_the_invalid_input_check_is_off_by_default(self) -> None:
		config, _ = schemathesis.write_config(self.root, {})

		self.assertIn("enabled = false", config.read_text(encoding="utf-8"))

	def test_the_invalid_input_check_can_be_requested(self) -> None:
		config, _ = schemathesis.write_config(self.root, {}, negative_checks=True)

		self.assertIn("enabled = true", config.read_text(encoding="utf-8"))

	def test_the_configuration_is_readable_by_its_owner_only(self) -> None:
		config, _ = schemathesis.write_config(self.root, {"Authorization": f"token {SECRET}"})

		self.assertEqual(config.stat().st_mode & 0o777, 0o600)

	def test_a_configuration_that_cannot_be_written_is_reported(self) -> None:
		blocked = self.root / "blocked"
		blocked.mkdir()
		(blocked / schemathesis.CONFIG_FILENAME).mkdir()

		with self.assertRaises(ContractError) as raised:
			schemathesis.write_config(blocked, {"A": "b"})

		self.assertIn("Cannot write the Schemathesis configuration", str(raised.exception))

	def test_the_configuration_precedes_the_run_command(self) -> None:
		config = self.root / "schemathesis.toml"

		arguments = self.arguments(config_file=config)

		self.assertEqual(arguments[:3], ["/opt/bin/schemathesis", "--config-file", str(config)])
		self.assertEqual(arguments[3], "run")

	def test_the_generation_limits_are_passed(self) -> None:
		arguments = self.arguments(max_examples=5, workers=4, seed=42)

		self.assertEqual(arguments[arguments.index("--max-examples") + 1], "5")
		self.assertEqual(arguments[arguments.index("--workers") + 1], "4")
		self.assertEqual(arguments[arguments.index("--seed") + 1], "42")

	def test_each_excluded_path_is_passed(self) -> None:
		arguments = self.arguments(exclude_paths=("/api/method/a", "/api/method/b"))

		excluded = [
			arguments[index + 1] for index, argument in enumerate(arguments) if argument == "--exclude-path"
		]
		self.assertEqual(excluded, ["/api/method/a", "/api/method/b"])

	def test_headers_are_never_passed_as_options(self) -> None:
		arguments = self.arguments(config_file=self.root / "schemathesis.toml")

		self.assertNotIn("--header", arguments)
		self.assertNotIn("-H", arguments)

	def test_uvx_keeps_the_package_before_the_run_command(self) -> None:
		arguments = self.arguments(executable=Executable(Path("/usr/bin/uvx"), prefix=("schemathesis",)))

		self.assertEqual(arguments[:4], ["/usr/bin/uvx", "schemathesis", "run", str(self.specification)])

	def test_the_secret_is_redacted_from_the_arguments(self) -> None:
		arguments = ["schemathesis", "--url", f"https://x.test/?token={SECRET}"]
		redacted = redact_arguments(arguments, (SECRET,))

		self.assertNotIn(SECRET, " ".join(redacted))
		self.assertIn(schemathesis.REDACTED, " ".join(redacted))
		self.assertIn(SECRET, " ".join(arguments))

	def test_redaction_replaces_the_longest_secret_first(self) -> None:
		text = redact("token abc123def, abc123", ("abc123", "abc123def"))

		self.assertEqual(text, "token <redacted>, <redacted>")

	def test_redaction_without_a_secret_returns_the_text(self) -> None:
		self.assertEqual(redact("nothing", ()), "nothing")
		self.assertEqual(redact_arguments(["a"], ()), ["a"])

	def test_the_displayed_command_quotes_the_values(self) -> None:
		self.assertEqual(
			schemathesis.display(["schemathesis", "--url", "https://x.test/a b"]),
			"schemathesis --url 'https://x.test/a b'",
		)

	def test_the_report_file_is_named_for_the_tool(self) -> None:
		self.assertEqual(schemathesis.report_file(self.root), self.root / "schemathesis-report.json")

	def test_the_announcement_names_the_tool_and_its_version(self) -> None:
		console = mock.MagicMock()

		schemathesis.announce(self.executable, console)

		console.detail.assert_called_once_with("Using schemathesis (schemathesis 4.0.0)")


class RunTest(unittest.TestCase):
	def test_the_arguments_are_passed_without_a_shell(self) -> None:
		completed = subprocess.CompletedProcess(["schemathesis"], 1, "output", "error")
		with mock.patch.object(schemathesis.subprocess, "run", return_value=completed) as run:
			self.assertEqual(schemathesis.run(["schemathesis", "run", "--url", "https://x.test"]), completed)

		self.assertEqual(run.call_args.args[0], ["schemathesis", "run", "--url", "https://x.test"])
		self.assertNotIn("shell", run.call_args.kwargs)
		self.assertTrue(run.call_args.kwargs["capture_output"])
		self.assertIsNone(run.call_args.kwargs["cwd"])

	def test_the_working_directory_can_be_kept_out_of_the_checkout(self) -> None:
		completed = subprocess.CompletedProcess(["schemathesis"], 0, "", "")
		with mock.patch.object(schemathesis.subprocess, "run", return_value=completed) as run:
			schemathesis.run(["schemathesis", "run"], Path("/tmp/run"))

		self.assertEqual(run.call_args.kwargs["cwd"], "/tmp/run")
		self.assertIsNone(run.call_args.kwargs["env"])

	def test_the_environment_carries_the_header_values(self) -> None:
		completed = subprocess.CompletedProcess(["schemathesis"], 0, "", "")
		with (
			mock.patch.dict(os.environ, {"KEEP": "kept"}, clear=True),
			mock.patch.object(schemathesis.subprocess, "run", return_value=completed) as run,
		):
			schemathesis.run(["schemathesis", "run"], None, {"SCHEMATHESIS_HEADER_0": SECRET})

		environment = run.call_args.kwargs["env"]
		self.assertEqual(environment["SCHEMATHESIS_HEADER_0"], SECRET)
		self.assertEqual(environment["KEEP"], "kept")
		self.assertNotIn(SECRET, " ".join(run.call_args.args[0]))

	def test_a_failed_invocation_is_reported(self) -> None:
		with mock.patch.object(schemathesis.subprocess, "run", side_effect=OSError("no such file")):
			with self.assertRaises(ContractError) as raised:
				schemathesis.run(["schemathesis", "run"])

		message = str(raised.exception)
		self.assertIn("Failed to run Schemathesis", message)
		self.assertIn("no such file", message)


def a_result(**overrides) -> runtime_reports.RuntimeResult:
	values = {
		"target_url": "https://test.localhost:8000",
		"app": "ucm",
		"api_folder": "ucm/api",
		"specification": "apps/ucm/openapi.json",
		"spec_origin": "provided",
		"operations": 12,
		"passed": 10,
		"failed": 4,
		"violations": (
			runtime_reports.Violation(
				type="ServerError",
				title="Server error",
				severity="critical",
				count=4,
				operations=("GET /api/method/a", "POST /api/method/b"),
			),
		),
		"duration": 12.34,
		"exit_code": 1,
		"timestamp": "2026-12-16T08:00:00+00:00",
		"schemathesis_version": "schemathesis 4.0.0",
		"seed": "987654",
		"command": "schemathesis run apps/ucm/openapi.json --url https://test.localhost:8000",
	}
	values.update(overrides)
	return runtime_reports.RuntimeResult(**values)


REPORT = {
	"schemathesis_version": "4.0.0",
	"operations": {"total": 12, "selected": 12, "tested": 9},
	"failures": [
		{
			"type": "ServerError",
			"title": "Server error",
			"severity": "critical",
			"count": 3,
			"operations": ["GET /api/method/a"],
		},
		{
			"type": "UndefinedStatusCode",
			"title": "Undocumented status code",
			"severity": "medium",
			"count": 5,
			"operations": ["POST /api/method/b"],
		},
	],
	"errors": [],
	"seed": 424242,
}


class ParsingTest(unittest.TestCase):
	def test_the_most_frequent_violation_comes_first(self) -> None:
		found = runtime_reports.violations(REPORT)

		self.assertEqual([violation.type for violation in found], ["UndefinedStatusCode", "ServerError"])

	def test_a_violation_carries_its_operations(self) -> None:
		found = runtime_reports.violations(REPORT)

		self.assertEqual(found[0].operations, ("POST /api/method/b",))
		self.assertEqual(found[0].endpoints, "`POST /api/method/b`")

	def test_a_violation_without_operations_says_so(self) -> None:
		found = runtime_reports.violations({"failures": [{"type": "Timeout"}]})

		self.assertEqual(found[0].count, 1)
		self.assertEqual(found[0].endpoints, "unknown operation")

	def test_an_unexpected_entry_is_skipped(self) -> None:
		self.assertEqual(runtime_reports.violations({"failures": [None, "nope"]}), ())

	def test_execution_errors_are_read_variously(self) -> None:
		document = {
			"errors": [
				{"title": "Schema loading failed"},
				{"message": "Internal error"},
				{"type": "Unknown"},
				{"other": True},
				"plain",
				"",
			]
		}

		self.assertEqual(
			runtime_reports.errors(document),
			("Schema loading failed", "Internal error", "Unknown", json.dumps({"other": True}), "plain"),
		)

	def test_the_counts_come_from_the_report(self) -> None:
		operations, passed, failed = runtime_reports.counts(REPORT, fallback_operations=12)

		self.assertEqual((operations, passed, failed), (9, 7, 8))

	def test_the_selected_count_is_the_fallback_for_the_tested_count(self) -> None:
		document = {"operations": {"total": 12, "selected": 6}, "failures": []}

		self.assertEqual(runtime_reports.counts(document, 12), (6, 6, 0))

	def test_a_report_without_operations_uses_the_documented_operations(self) -> None:
		self.assertEqual(runtime_reports.counts({}, 12), (12, 12, 0))

	def test_more_failures_than_operations_never_make_a_negative_count(self) -> None:
		document = {
			"operations": {"tested": 1},
			"failures": [{"count": 5, "operations": ["GET /a", "POST /b"]}],
		}

		self.assertEqual(runtime_reports.counts(document), (1, 0, 5))

	def test_execution_errors_count_as_failures(self) -> None:
		document = {"operations": {"tested": 2}, "failures": [], "errors": [{"title": "boom"}]}

		self.assertEqual(runtime_reports.counts(document), (2, 2, 1))

	def test_an_invalid_count_is_replaced(self) -> None:
		document = {"operations": {"tested": "many"}, "failures": [{"count": "lots"}]}

		self.assertEqual(runtime_reports.counts(document, 3), (3, 3, 1))

	def test_a_report_is_read(self) -> None:
		with tempfile.TemporaryDirectory(prefix="fac-runtime-report-") as directory:
			path = Path(directory) / "report.json"
			path.write_text(json.dumps(REPORT), encoding="utf-8")

			self.assertEqual(runtime_reports.read(path), REPORT)

	def test_an_unreadable_report_is_reported(self) -> None:
		with tempfile.TemporaryDirectory(prefix="fac-runtime-report-") as directory:
			path = Path(directory) / "report.json"
			path.write_text("not json", encoding="utf-8")

			with self.assertRaises(ContractError) as raised:
				runtime_reports.read(path)

		self.assertIn("Cannot read the Schemathesis report", str(raised.exception))

	def test_a_report_that_is_not_an_object_is_reported(self) -> None:
		with tempfile.TemporaryDirectory(prefix="fac-runtime-report-") as directory:
			path = Path(directory) / "report.json"
			path.write_text("[]", encoding="utf-8")

			with self.assertRaises(ContractError) as raised:
				runtime_reports.read(path)

		self.assertIn("is not a JSON object", str(raised.exception))


class OutcomeTest(unittest.TestCase):
	def test_a_clean_run_passed(self) -> None:
		clean = a_result(violations=(), failed=0, passed=12, exit_code=0)

		self.assertTrue(clean.ok)
		self.assertEqual(clean.outcome, "Passed")
		self.assertEqual(clean.failed_endpoints, ())

	def test_a_failed_run_names_the_checks_and_operations(self) -> None:
		failed = a_result()

		self.assertFalse(failed.ok)
		self.assertEqual(failed.outcome, "Failed — 4 failed checks across 2 operations")
		self.assertEqual(failed.failed_endpoints, ("GET /api/method/a", "POST /api/method/b"))

	def test_an_execution_error_is_named(self) -> None:
		broken = a_result(violations=(), failed=0, errors=("Schema loading failed",))

		self.assertFalse(broken.ok)
		self.assertEqual(broken.outcome, "Execution error — 1 error")

	def test_singulars_are_written_as_singulars(self) -> None:
		single = a_result(
			failed=1,
			violations=(
				runtime_reports.Violation("ServerError", "Server error", "critical", 1, ("GET /a",)),
			),
		)

		self.assertEqual(single.outcome, "Failed — 1 failed check across 1 operation")
		self.assertEqual(runtime_reports.plural(1, "error"), "1 error")
		self.assertEqual(runtime_reports.plural(2, "error"), "2 errors")


class MarkdownTest(unittest.TestCase):
	def test_the_report_names_what_was_tested(self) -> None:
		text = runtime_reports.render_markdown(a_result())

		self.assertIn("# API Runtime Contract Test", text)
		self.assertIn("**Target:** `https://test.localhost:8000`", text)
		self.assertIn("**Application:** `ucm`", text)
		self.assertIn("**API folder:** `ucm/api`", text)
		self.assertIn("**Specification:** `apps/ucm/openapi.json` (provided with `--spec-file`)", text)
		self.assertIn("**Schemathesis:** schemathesis 4.0.0", text)
		self.assertIn("**Started:** 2026-12-16T08:00:00+00:00", text)
		self.assertIn("**Duration:** 12.3 s", text)
		self.assertIn("**Operations tested:** 12", text)
		self.assertIn("**Checks:** 10 passed, 4 failed", text)

	def test_the_report_lists_the_violations_and_the_failed_endpoints(self) -> None:
		text = runtime_reports.render_markdown(a_result())

		self.assertIn("- **ServerError** (critical) — 4 failed checks — Server error", text)
		self.assertIn("Operations: `GET /api/method/a`, `POST /api/method/b`", text)
		self.assertIn("## Failed endpoints", text)
		self.assertIn("- `GET /api/method/a`", text)

	def test_the_report_carries_the_safety_notice(self) -> None:
		text = runtime_reports.render_markdown(a_result())

		self.assertIn(runtime_reports.SAFETY_NOTICE, text)
		self.assertIn("never against production", text)

	def test_the_report_explains_how_to_reproduce(self) -> None:
		text = runtime_reports.render_markdown(a_result())

		self.assertIn("## Reproduction", text)
		self.assertIn("**Seed:** 987654", text)
		self.assertIn("schemathesis run apps/ucm/openapi.json", text)
		self.assertIn(runtime_reports.REPRODUCTION_NOTICE, text)

	def test_a_generated_specification_is_described_as_generated(self) -> None:
		text = runtime_reports.render_markdown(a_result(specification="", spec_origin="generated"))

		self.assertIn("**Specification:** generated from the application code (`--app`)", text)
		self.assertIn("generate-api-contract --app <app> --spec-file openapi.json", text)

	def test_a_clean_run_says_no_violation_was_reported(self) -> None:
		text = runtime_reports.render_markdown(a_result(violations=(), failed=0, exit_code=0))

		self.assertIn("**Result:** Passed", text)
		self.assertIn("No contract violation reported.", text)
		self.assertNotIn("## Failed endpoints", text)
		self.assertNotIn("## Reproduction", text)

	def test_execution_errors_are_listed(self) -> None:
		text = runtime_reports.render_markdown(a_result(errors=("Schema loading failed",)))

		self.assertIn("## Execution errors", text)
		self.assertIn("- Schema loading failed", text)

	def test_the_secret_never_reaches_the_report(self) -> None:
		result = a_result(
			errors=(f"header Authorization: Bearer {SECRET} rejected",),
			command=f"schemathesis run spec.json --header Authorization: Bearer {SECRET}",
			specification=f"apps/ucm/{SECRET}.json",
		).sanitized(SECRET)

		text = runtime_reports.render_markdown(result)

		self.assertNotIn(SECRET, text)
		self.assertIn("<redacted>", text)

	def test_sanitizing_without_a_secret_keeps_the_result(self) -> None:
		result = a_result()

		self.assertIs(result.sanitized(None), result)
		self.assertIs(result.sanitized(()), result)

	def test_the_report_prints_an_unknown_authentication(self) -> None:
		text = runtime_reports.render_markdown(a_result(site="", auth_mode="", user=""))

		self.assertIn("**Site:** —", text)
		self.assertIn("**Authentication:** —", text)

	def test_the_report_prints_the_authentication_mode_without_a_user(self) -> None:
		text = runtime_reports.render_markdown(a_result(auth_mode="custom", user=""))

		self.assertIn("**Authentication:** `custom`", text)


class DocumentTest(unittest.TestCase):
	def test_the_machine_readable_report_holds_the_same_facts(self) -> None:
		document = runtime_reports.as_document(a_result())

		self.assertEqual(document["target_url"], "https://test.localhost:8000")
		self.assertEqual(document["specification"], {"path": "apps/ucm/openapi.json", "origin": "provided"})
		self.assertEqual(document["operations"], {"tested": 12, "passed": 10, "failed": 4})
		self.assertEqual(document["violations"][0]["type"], "ServerError")
		self.assertEqual(document["failed_endpoints"], ["GET /api/method/a", "POST /api/method/b"])
		self.assertEqual(document["duration_seconds"], 12.34)
		self.assertFalse(document["result"]["ok"])

	def test_a_generated_specification_has_no_path(self) -> None:
		document = runtime_reports.as_document(a_result(specification="", spec_origin="generated"))

		self.assertIsNone(document["specification"]["path"])
		self.assertEqual(document["specification"]["origin"], "generated")


class WriteTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-runtime-write-")
		self.root = Path(self._temporary.name)
		self.addCleanup(self._temporary.cleanup)

	def test_the_markdown_report_is_written_with_its_folder(self) -> None:
		path = self.root / "nested" / "run.md"

		self.assertEqual(runtime_reports.write_markdown(path, a_result()), path)
		self.assertIn("# API Runtime Contract Test", path.read_text(encoding="utf-8"))

	def test_the_json_report_is_written_with_its_folder(self) -> None:
		path = self.root / "nested" / "run.json"

		self.assertEqual(runtime_reports.write_json(path, a_result()), path)
		self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["operations"]["tested"], 12)

	def test_a_markdown_report_that_cannot_be_written_is_reported(self) -> None:
		blocked = self.root / "blocked"
		blocked.write_text("not a directory", encoding="utf-8")

		with self.assertRaises(ContractError) as raised:
			runtime_reports.write_markdown(blocked / "run.md", a_result())

		self.assertIn("Cannot write the runtime contract report", str(raised.exception))

	def test_a_json_report_that_cannot_be_written_is_reported(self) -> None:
		with mock.patch.object(Path, "write_text", side_effect=OSError("disk full")):
			with self.assertRaises(ContractError) as raised:
				runtime_reports.write_json(self.root / "run.json", a_result())

		self.assertIn("disk full", str(raised.exception))

	def test_the_summary_is_appended(self) -> None:
		target = self.root / "step-summary.md"

		runtime_reports.write_summary(target, a_result())
		runtime_reports.write_summary(target, a_result(violations=(), failed=0, exit_code=0))

		text = target.read_text(encoding="utf-8")
		self.assertEqual(text.count("# API Runtime Contract Test"), 2)
		self.assertIn("**Result:** Passed", text)

	def test_a_summary_that_cannot_be_written_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			runtime_reports.write_summary(self.root, a_result())

		self.assertIn("Cannot write the runtime contract summary", str(raised.exception))


if __name__ == "__main__":
	unittest.main()
