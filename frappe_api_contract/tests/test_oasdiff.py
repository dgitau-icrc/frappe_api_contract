from __future__ import annotations

import os
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

import frappe

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.tests.support import (
	install_fake_oasdiff,
	install_frappe_stub,
	reset_frappe_stub,
)
from frappe_api_contract.utils import oasdiff
from frappe_api_contract.utils.oasdiff import Executable, find_binary, run_breaking_change_check, verify

install_frappe_stub()


class FindBinaryTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-oasdiff-")
		self.root = Path(self._temporary.name)
		self.binary = install_fake_oasdiff(self.root / "bin")
		self.no_env = mock.patch.dict(os.environ, {}, clear=True)
		self.no_env.start()
		self.addCleanup(self.no_env.stop)
		self.addCleanup(self._temporary.cleanup)

	def no_path_lookup(self):
		return mock.patch.object(oasdiff.shutil, "which", return_value=None)

	def test_explicit_binary_wins(self) -> None:
		with self.no_path_lookup():
			self.assertEqual(find_binary(str(self.binary)), self.binary)

	def test_missing_explicit_binary_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			find_binary(str(self.root / "nope"))

		self.assertIn("--oasdiff", str(raised.exception))

	def test_environment_variable_is_used(self) -> None:
		with self.no_path_lookup(), mock.patch.dict(os.environ, {oasdiff.BINARY_ENV_VAR: str(self.binary)}):
			self.assertEqual(find_binary(), self.binary)

	def test_missing_environment_binary_is_reported(self) -> None:
		with mock.patch.dict(os.environ, {oasdiff.BINARY_ENV_VAR: str(self.root / "nope")}):
			with self.assertRaises(ContractError) as raised:
				find_binary()

		self.assertIn(oasdiff.BINARY_ENV_VAR, str(raised.exception))

	def test_path_lookup_is_used(self) -> None:
		with mock.patch.object(oasdiff.shutil, "which", return_value=str(self.binary)):
			self.assertEqual(find_binary(), self.binary)

	def test_common_install_locations_are_used(self) -> None:
		with (
			self.no_path_lookup(),
			mock.patch.object(oasdiff, "common_locations", return_value=[self.root / "nope", self.binary]),
		):
			self.assertEqual(find_binary(), self.binary)

	def test_binary_in_the_bench_tools_folder_is_found(self) -> None:
		bench = self.root / "frappe-bench"
		tools_binary = install_fake_oasdiff(bench / oasdiff.BENCH_TOOLS_FOLDER)

		with (
			self.no_path_lookup(),
			mock.patch.object(frappe.utils, "get_bench_path", return_value=str(bench)),
		):
			self.assertEqual(find_binary(), tools_binary)

	def test_missing_binary_reports_install_options(self) -> None:
		with self.no_path_lookup(), mock.patch.object(oasdiff, "common_locations", return_value=[]):
			with self.assertRaises(ContractError) as raised:
				find_binary()

		message = str(raised.exception)
		self.assertIn("go install", message)
		self.assertIn(oasdiff.BINARY_ENV_VAR, message)
		self.assertIn("podman run", message)
		self.assertIn(str(oasdiff.bench_tools() / "oasdiff"), message)

	def test_common_locations_include_gobin_first(self) -> None:
		with mock.patch.dict(os.environ, {"GOBIN": "/opt/go/bin"}):
			self.assertEqual(oasdiff.common_locations()[0], Path("/opt/go/bin") / "oasdiff")

	def test_common_locations_include_the_bench_tools_folder(self) -> None:
		bench = self.root / "bench"
		with (
			mock.patch.dict(os.environ, {}, clear=True),
			mock.patch.object(frappe.utils, "get_bench_path", return_value=str(bench)),
		):
			self.assertEqual(
				oasdiff.common_locations()[:2],
				[
					bench / oasdiff.BENCH_TOOLS_FOLDER / "oasdiff",
					bench / "env" / "bin" / "oasdiff",
				],
			)

	def test_install_hint_starts_with_the_bench_tools_folder(self) -> None:
		self.assertIn("bench", oasdiff.install_hint().splitlines()[1])


class VerifyTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-oasdiff-verify-")
		self.root = Path(self._temporary.name)
		self.addCleanup(self._temporary.cleanup)

	def script(self, body: str) -> Path:
		binary = self.root / oasdiff.BINARY_NAME
		binary.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
		binary.chmod(0o755)
		return binary

	def test_a_working_binary_is_returned_with_its_version(self) -> None:
		binary = self.script("echo 'oasdiff version 1.45.0'")

		self.assertEqual(verify(str(binary)), Executable(path=binary, version="oasdiff version 1.45.0"))

	def test_the_version_is_read_from_stderr_when_stdout_is_empty(self) -> None:
		binary = self.script("echo 'oasdiff version 1.45.0' >&2")

		self.assertEqual(verify(str(binary)).version, "oasdiff version 1.45.0")

	def test_a_binary_that_silently_succeeds_reports_an_unknown_version(self) -> None:
		binary = self.script("exit 0")

		self.assertEqual(verify(str(binary)), Executable(path=binary, version="unknown version"))

	def test_a_binary_with_a_failing_version_check_is_reported(self) -> None:
		binary = self.script("echo 'cannot execute' >&2; exit 3")

		with self.assertRaises(ContractError) as raised:
			verify(str(binary))

		message = str(raised.exception)
		self.assertIn("is not usable", message)
		self.assertIn("cannot execute", message)
		self.assertIn("go install", message)

	def test_a_failing_version_check_without_output_is_reported(self) -> None:
		binary = self.script("exit 1")

		with self.assertRaises(ContractError) as raised:
			verify(str(binary))

		self.assertIn("exited with 1", str(raised.exception))

	def test_a_binary_that_cannot_be_run_is_reported(self) -> None:
		binary = self.script("exit 0")

		with mock.patch.object(oasdiff.subprocess, "run", side_effect=OSError("permission denied")):
			with self.assertRaises(ContractError) as raised:
				verify(str(binary))

		message = str(raised.exception)
		self.assertIn("cannot be run", message)
		self.assertIn("permission denied", message)

	def test_a_missing_binary_is_reported_before_running_anything(self) -> None:
		with (
			mock.patch.object(oasdiff.shutil, "which", return_value=None),
			mock.patch.object(oasdiff, "common_locations", return_value=[]),
			mock.patch.dict(os.environ, {}, clear=True),
			mock.patch.object(oasdiff.subprocess, "run") as run,
		):
			with self.assertRaises(ContractError) as raised:
				verify()

		run.assert_not_called()
		self.assertIn("oasdiff was not found", str(raised.exception))

	def test_the_binary_is_invoked_with_the_version_flag(self) -> None:
		binary = self.script("echo 'oasdiff version 1.45.0'")

		with mock.patch.object(oasdiff.subprocess, "run", wraps=subprocess.run) as run:
			verify(str(binary))

		self.assertEqual(run.call_args.args[0], [str(binary), oasdiff.VERSION_FLAG])


class DeclarationTest(unittest.TestCase):
	def test_pyproject_declares_oasdiff_as_an_external_dependency(self) -> None:
		project = tomllib.loads(
			(Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8")
		)

		self.assertIn("oasdiff", project["tool"]["frappe-api-contract"])
		self.assertNotIn("oasdiff", project["project"]["dependencies"])


class RunCheckTest(unittest.TestCase):
	def setUp(self) -> None:
		reset_frappe_stub()
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-oasdiff-run-")
		self.root = Path(self._temporary.name)
		self.baseline = self.root / "base.json"
		self.baseline.write_text("{}", encoding="utf-8")
		self.revision = self.root / "new.json"
		self.revision.write_text("{}", encoding="utf-8")
		self.addCleanup(self._temporary.cleanup)

	def test_exit_code_1_means_breaking(self) -> None:
		script = self.root / "failing"
		script.write_text("#!/bin/sh\necho 'ERR endpoint-removed'\nexit 1\n", encoding="utf-8")
		script.chmod(0o755)

		breaking, report = run_breaking_change_check(self.baseline, self.revision, "ERR", str(script))

		self.assertTrue(breaking)
		self.assertIn("endpoint-removed", report)

	def test_exit_code_0_means_no_change(self) -> None:
		script = self.root / "clean"
		script.write_text("#!/bin/sh\necho 'No changes'\nexit 0\n", encoding="utf-8")
		script.chmod(0o755)

		breaking, report = run_breaking_change_check(self.baseline, self.revision, "ERR", str(script))

		self.assertFalse(breaking)
		self.assertIn("No changes", report)

	def test_other_exit_codes_are_errors(self) -> None:
		script = self.root / "broken"
		script.write_text("#!/bin/sh\necho 'invalid spec' >&2\nexit 4\n", encoding="utf-8")
		script.chmod(0o755)

		with self.assertRaises(ContractError) as raised:
			run_breaking_change_check(self.baseline, self.revision, "ERR", str(script))

		self.assertIn("invalid spec", str(raised.exception))

	def test_a_failing_oasdiff_invocation_is_reported(self) -> None:
		binary = self.root / "oasdiff"
		binary.write_text("#!/bin/sh\n", encoding="utf-8")
		binary.chmod(0o755)

		with mock.patch.object(oasdiff.subprocess, "run", side_effect=OSError("boom")):
			with self.assertRaises(ContractError) as raised:
				run_breaking_change_check(self.baseline, self.revision, binary=str(binary))

		self.assertIn("Failed to run", str(raised.exception))


if __name__ == "__main__":
	unittest.main()
