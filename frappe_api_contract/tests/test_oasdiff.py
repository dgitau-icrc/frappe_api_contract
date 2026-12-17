from __future__ import annotations

import hashlib
import io
import os
import subprocess
import tarfile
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
)
from frappe_api_contract.utils import oasdiff
from frappe_api_contract.utils.oasdiff import (
	Executable,
	Release,
	find_binary,
	report,
	verify,
)

install_frappe_stub()


def release_archive(name: str = oasdiff.BINARY_NAME, payload: bytes = b"#!/bin/sh\nexit 0\n") -> bytes:
	"""A tarball shaped like an oasdiff release asset."""
	buffer = io.BytesIO()
	member = tarfile.TarInfo(name)
	member.size = len(payload)
	member.mode = 0o755
	with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
		archive.addfile(member, io.BytesIO(payload))

	return buffer.getvalue()


class FindBinaryTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-oasdiff-")
		self.root = Path(self._temporary.name)
		self.binary = install_fake_oasdiff(self.root / "bin")
		self.no_env = mock.patch.dict(os.environ, {oasdiff.AUTO_INSTALL_ENV_VAR: "0"}, clear=True)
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

	def test_a_missing_binary_is_installed_automatically(self) -> None:
		with (
			self.no_path_lookup(),
			mock.patch.object(oasdiff, "common_locations", return_value=[]),
			mock.patch.object(oasdiff, "install", return_value=self.binary) as install,
			mock.patch.dict(os.environ, {oasdiff.AUTO_INSTALL_ENV_VAR: "1"}),
		):
			self.assertEqual(find_binary(), self.binary)

		install.assert_called_once_with(console=None)

	def test_the_automatic_install_can_be_disabled(self) -> None:
		with (
			self.no_path_lookup(),
			mock.patch.object(oasdiff, "common_locations", return_value=[]),
			mock.patch.object(oasdiff, "install") as install,
		):
			with self.assertRaises(ContractError) as raised:
				find_binary()

		install.assert_not_called()
		self.assertIn("oasdiff was not found", str(raised.exception))
		self.assertIn(oasdiff.AUTO_INSTALL_ENV_VAR, str(raised.exception))

	def test_a_failed_automatic_install_reports_the_options(self) -> None:
		with (
			self.no_path_lookup(),
			mock.patch.object(oasdiff, "common_locations", return_value=[]),
			mock.patch.object(oasdiff, "install", side_effect=ContractError("no network")),
			mock.patch.dict(os.environ, {oasdiff.AUTO_INSTALL_ENV_VAR: ""}),
		):
			with self.assertRaises(ContractError) as raised:
				find_binary()

		message = str(raised.exception)
		self.assertIn("no network", message)
		self.assertIn("go install", message)

	def test_the_automatic_install_flag_is_parsed(self) -> None:
		for value, expected in [
			("", True),
			("1", True),
			("yes", True),
			("0", False),
			("false", False),
			("off", False),
		]:
			with mock.patch.dict(os.environ, {oasdiff.AUTO_INSTALL_ENV_VAR: value}):
				self.assertEqual(oasdiff.auto_install_enabled(), expected, value)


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
			mock.patch.dict(os.environ, {oasdiff.AUTO_INSTALL_ENV_VAR: "0"}, clear=True),
			mock.patch.object(oasdiff.subprocess, "run") as run,
		):
			with self.assertRaises(ContractError) as raised:
				verify()

		run.assert_not_called()
		self.assertIn("oasdiff was not found", str(raised.exception))

	def test_a_missing_binary_is_installed_then_verified(self) -> None:
		binary = self.script("echo 'oasdiff version 1.45.0'")

		with (
			mock.patch.object(oasdiff.shutil, "which", return_value=None),
			mock.patch.object(oasdiff, "common_locations", return_value=[]),
			mock.patch.dict(os.environ, {}, clear=True),
			mock.patch.object(oasdiff, "install", return_value=binary) as install,
		):
			self.assertEqual(verify(), Executable(path=binary, version="oasdiff version 1.45.0"))

		install.assert_called_once_with(console=None)

	def test_the_binary_is_invoked_with_the_version_flag(self) -> None:
		binary = self.script("echo 'oasdiff version 1.45.0'")

		with mock.patch.object(oasdiff.subprocess, "run", wraps=subprocess.run) as run:
			verify(str(binary))

		self.assertEqual(run.call_args.args[0], [str(binary), oasdiff.VERSION_FLAG])


class InstallTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-oasdiff-install-")
		self.root = Path(self._temporary.name)
		self.addCleanup(self._temporary.cleanup)
		self.payload = release_archive()
		self.checksum = hashlib.sha256(self.payload).hexdigest()

	def pin(self, version: str = "1.45.0", checksums: dict[str, str] | None = None):
		return mock.patch.object(
			oasdiff,
			"release",
			return_value=Release(
				version, checksums if checksums is not None else {"linux_amd64": self.checksum}
			),
		)

	def test_install_downloads_a_verified_release_into_the_bench(self) -> None:
		destination = self.root / oasdiff.BENCH_TOOLS_FOLDER
		console = mock.MagicMock()

		with (
			mock.patch.object(oasdiff, "release_target", return_value="linux_amd64"),
			self.pin(),
			mock.patch.object(oasdiff, "_download", return_value=self.payload) as download,
		):
			installed = oasdiff.install(destination, console)

		self.assertEqual(installed, destination / oasdiff.BINARY_NAME)
		self.assertEqual(installed.read_bytes(), b"#!/bin/sh\nexit 0\n")
		self.assertTrue(os.access(installed, os.X_OK))
		download.assert_called_once_with(
			"https://github.com/oasdiff/oasdiff/releases/download/v1.45.0/oasdiff_1.45.0_linux_amd64.tar.gz"
		)
		self.assertEqual(console.info.call_args.args[0], f"Installing oasdiff 1.45.0 into {destination}")
		console.detail.assert_called_once_with(f"Installed {installed}")

	def test_install_defaults_to_the_bench_tools_folder(self) -> None:
		bench = self.root / "frappe-bench"
		with (
			mock.patch.object(oasdiff, "release_target", return_value="linux_amd64"),
			self.pin(),
			mock.patch.object(oasdiff, "_download", return_value=self.payload),
			mock.patch.object(frappe.utils, "get_bench_path", return_value=str(bench)),
		):
			installed = oasdiff.install()

		self.assertEqual(installed, bench / oasdiff.BENCH_TOOLS_FOLDER / oasdiff.BINARY_NAME)

	def test_a_checksum_mismatch_is_reported(self) -> None:
		with (
			mock.patch.object(oasdiff, "release_target", return_value="linux_amd64"),
			self.pin(checksums={"linux_amd64": "0" * 64}),
			mock.patch.object(oasdiff, "_download", return_value=self.payload),
		):
			with self.assertRaises(ContractError) as raised:
				oasdiff.install(self.root)

		self.assertIn("does not match the checksum", str(raised.exception))
		self.assertFalse((self.root / oasdiff.BINARY_NAME).exists())

	def test_a_platform_without_a_checksum_is_reported(self) -> None:
		with (
			mock.patch.object(oasdiff, "release_target", return_value="linux_amd64"),
			self.pin(checksums={}),
			mock.patch.object(oasdiff, "_download") as download,
		):
			with self.assertRaises(ContractError) as raised:
				oasdiff.install(self.root)

		self.assertIn("pins no checksum", str(raised.exception))
		download.assert_not_called()

	def test_a_download_failure_is_reported(self) -> None:
		with mock.patch.object(oasdiff, "urlopen", side_effect=OSError("no network")):
			with self.assertRaises(ContractError) as raised:
				oasdiff._download("https://example.com/oasdiff.tar.gz")

		self.assertIn("no network", str(raised.exception))

	def test_a_download_returns_the_release_bytes(self) -> None:
		response = mock.MagicMock()
		response.__enter__.return_value.read.return_value = b"release"

		with mock.patch.object(oasdiff, "urlopen", return_value=response) as urlopen:
			self.assertEqual(oasdiff._download("https://example.com/oasdiff.tar.gz"), b"release")

		urlopen.assert_called_once_with(
			"https://example.com/oasdiff.tar.gz", timeout=oasdiff.DOWNLOAD_TIMEOUT
		)

	def test_an_unreadable_release_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			oasdiff._write_binary(b"not a tarball", self.root / oasdiff.BINARY_NAME)

		self.assertIn("cannot be read", str(raised.exception))

	def test_a_release_without_the_binary_is_reported(self) -> None:
		with self.assertRaises(ContractError) as raised:
			oasdiff._write_binary(release_archive("README.md"), self.root / oasdiff.BINARY_NAME)

		self.assertIn("does not contain", str(raised.exception))

	def test_an_install_that_cannot_write_is_reported(self) -> None:
		destination = self.root / oasdiff.BINARY_NAME
		with mock.patch.object(oasdiff.os, "replace", side_effect=OSError("denied")):
			with self.assertRaises(ContractError) as raised:
				oasdiff._write_binary(self.payload, destination)

		self.assertIn("Cannot install oasdiff", str(raised.exception))
		self.assertEqual(list(self.root.glob(f".{oasdiff.BINARY_NAME}-*")), [])

	def test_each_supported_platform_maps_to_a_release(self) -> None:
		for system, machine, expected in [
			("Linux", "x86_64", "linux_amd64"),
			("Linux", "aarch64", "linux_arm64"),
			("Darwin", "x86_64", "darwin_all"),
			("Darwin", "arm64", "darwin_all"),
			("Windows", "AMD64", "windows_amd64"),
			("Windows", "arm64", "windows_arm64"),
		]:
			with (
				mock.patch.object(oasdiff.platform, "system", return_value=system),
				mock.patch.object(oasdiff.platform, "machine", return_value=machine),
			):
				self.assertEqual(oasdiff.release_target(), expected)

	def test_an_unsupported_platform_is_reported(self) -> None:
		with (
			mock.patch.object(oasdiff.platform, "system", return_value="SunOS"),
			mock.patch.object(oasdiff.platform, "machine", return_value="sparc"),
		):
			with self.assertRaises(ContractError) as raised:
				oasdiff.release_target()

		self.assertIn("No oasdiff release", str(raised.exception))

	def write_project(self, text: str) -> Path:
		project = self.root / "project"
		project.mkdir(exist_ok=True)
		(project / oasdiff.PROJECT_FILE).write_text(text, encoding="utf-8")
		return project

	def test_the_release_is_read_from_pyproject(self) -> None:
		project = self.write_project(
			'[tool.frappe-api-contract]\noasdiff-version = "9.9.9"\n'
			'\n[tool.frappe-api-contract.oasdiff-checksums]\nlinux_amd64 = "abc"\n'
		)
		with mock.patch.object(oasdiff, "project_root", return_value=project):
			self.assertEqual(oasdiff.release(), Release("9.9.9", {"linux_amd64": "abc"}))

	def test_a_missing_pyproject_uses_the_builtin_pin(self) -> None:
		project = self.root / "empty"
		project.mkdir()
		with mock.patch.object(oasdiff, "project_root", return_value=project):
			self.assertEqual(
				oasdiff.release(), Release(oasdiff.DEFAULT_VERSION, dict(oasdiff.DEFAULT_CHECKSUMS))
			)

	def test_a_pyproject_without_the_section_uses_the_builtin_pin(self) -> None:
		project = self.write_project('[project]\nname = "frappe_api_contract"\n')
		with mock.patch.object(oasdiff, "project_root", return_value=project):
			self.assertEqual(
				oasdiff.release(), Release(oasdiff.DEFAULT_VERSION, dict(oasdiff.DEFAULT_CHECKSUMS))
			)

	def test_an_invalid_pyproject_uses_the_builtin_pin(self) -> None:
		project = self.write_project("this is not toml =")
		with mock.patch.object(oasdiff, "project_root", return_value=project):
			self.assertEqual(
				oasdiff.release(), Release(oasdiff.DEFAULT_VERSION, dict(oasdiff.DEFAULT_CHECKSUMS))
			)

	def test_the_project_pyproject_pins_the_release_the_app_installs(self) -> None:
		self.assertEqual(oasdiff.release(), Release(oasdiff.DEFAULT_VERSION, dict(oasdiff.DEFAULT_CHECKSUMS)))


class DeclarationTest(unittest.TestCase):
	def test_pyproject_declares_oasdiff_as_an_external_dependency(self) -> None:
		project = tomllib.loads(
			(Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8")
		)
		section = project["tool"]["frappe-api-contract"]

		self.assertIn("oasdiff", section)
		self.assertIn(oasdiff.VERSION_KEY, section)
		self.assertIn(oasdiff.CHECKSUMS_KEY, section)
		self.assertNotIn("oasdiff", project["project"]["dependencies"])


class ReportTest(unittest.TestCase):
	def setUp(self) -> None:
		self._temporary = tempfile.TemporaryDirectory(prefix="fac-oasdiff-report-")
		self.root = Path(self._temporary.name)
		self.base = self.root / "base.json"
		self.base.write_text("{}", encoding="utf-8")
		self.current = self.root / "current.json"
		self.current.write_text("{}", encoding="utf-8")
		self.addCleanup(self._temporary.cleanup)

	def script(self, body: str) -> Path:
		binary = self.root / "oasdiff"
		binary.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
		binary.chmod(0o755)
		return binary

	def test_a_report_is_returned_without_failing_on_the_changes(self) -> None:
		binary = self.script("echo '[]'")

		output = report("changelog", self.base, self.current, "json", str(binary))

		self.assertEqual(output, "[]\n")

	def test_findings_do_not_make_the_report_fail(self) -> None:
		binary = self.script("echo 'ERR endpoint-removed'")

		self.assertIn("endpoint-removed", report("breaking", self.base, self.current, "json", str(binary)))

	def test_no_fail_on_flag_is_passed(self) -> None:
		record = self.root / "arguments.txt"
		binary = self.script(f'printf "%s\\n" "$@" > "{record}"')

		report("changelog", self.base, self.current, "markdown", str(binary))

		arguments = record.read_text(encoding="utf-8").splitlines()
		self.assertEqual(arguments[0], "changelog")
		self.assertIn("--format", arguments)
		self.assertEqual(arguments[arguments.index("--format") + 1], "markdown")
		self.assertNotIn("--fail-on", arguments)
		self.assertNotIn("--fail-on-diff", arguments)

	def test_a_non_zero_exit_is_an_operational_error(self) -> None:
		binary = self.script("echo 'invalid spec' >&2; exit 1")

		with self.assertRaises(ContractError) as raised:
			report("diff", self.base, self.current, "html", str(binary))

		message = str(raised.exception)
		self.assertIn("exit code 1", message)
		self.assertIn("invalid spec", message)

	def test_a_failure_without_output_is_reported(self) -> None:
		binary = self.script("exit 4")

		with self.assertRaises(ContractError) as raised:
			report("changelog", self.base, self.current, "json", str(binary))

		self.assertIn("failed with exit code 4.", str(raised.exception))

	def test_a_failing_invocation_is_reported(self) -> None:
		binary = self.script("exit 0")

		with mock.patch.object(oasdiff.subprocess, "run", side_effect=OSError("boom")):
			with self.assertRaises(ContractError) as raised:
				report("changelog", self.base, self.current, "json", str(binary))

		self.assertIn("Failed to run", str(raised.exception))

	def test_an_unsupported_report_is_rejected(self) -> None:
		with self.assertRaises(ContractError) as raised:
			report("validate", self.base, self.current, "json")

		self.assertIn("Unsupported oasdiff report", str(raised.exception))

	def test_an_unsupported_format_is_rejected(self) -> None:
		with self.assertRaises(ContractError) as raised:
			report("changelog", self.base, self.current, "xml")

		self.assertIn("Unsupported oasdiff report format", str(raised.exception))


if __name__ == "__main__":
	unittest.main()
