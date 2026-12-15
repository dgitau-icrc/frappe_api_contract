from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import frappe.utils

from frappe_api_contract.exceptions import ContractError

BINARY_NAME = "oasdiff"
BINARY_ENV_VAR = "OASDIFF_BIN"
BENCH_TOOLS_FOLDER = ".tools"
VERSION_FLAG = "--version"
RELEASES_URL = "https://github.com/oasdiff/oasdiff/releases"


@dataclass(frozen=True)
class Executable:
	"""A working oasdiff binary, with the version it reports."""

	path: Path
	version: str


def install_hint() -> str:
	"""What to do about a missing or unusable binary; the app never installs it."""
	tools = bench_tools() / BINARY_NAME
	return (
		"oasdiff is an external CLI that this app does not install; install it and try again:\n"
		f"  - put the release binary at {tools} (inside the bench, so the dev container\n"
		f"    and the host both see it): `install -m 0755 oasdiff {bench_tools()}`\n"
		"  - `go install github.com/oasdiff/oasdiff@latest` (into $(go env GOPATH)/bin)\n"
		f"  - or unpack a release from {RELEASES_URL} and put it on PATH\n"
		f"  - or reuse an existing binary: `--oasdiff /path/to/oasdiff` or {BINARY_ENV_VAR}=/path/to/oasdiff\n"
		"  - or run it from your container runtime: "
		'`podman run --rm -t -v "$(pwd)":/specs tufin/oasdiff ...`\n'
		f"  - check the installation with `{BINARY_NAME} {VERSION_FLAG}`"
	)


def find_binary(explicit: str | None = None) -> Path:
	"""Resolve oasdiff from --oasdiff, the environment, PATH, or the usual install locations."""
	if explicit:
		return _existing(Path(explicit).expanduser(), "(--oasdiff)")

	if configured := os.environ.get(BINARY_ENV_VAR):
		return _existing(Path(configured).expanduser(), f"({BINARY_ENV_VAR})")

	if found := shutil.which(BINARY_NAME):
		return Path(found)

	for candidate in common_locations():
		if candidate.is_file() and os.access(candidate, os.X_OK):
			return candidate

	raise ContractError(f"oasdiff was not found.\n{install_hint()}")


def verify(binary: str | None = None) -> Executable:
	"""Locate oasdiff and prove it runs, before a comparison depends on it.

	Called by compare-api-contract only: nothing runs it on install, migrate or a request.
	"""
	executable = find_binary(binary)
	try:
		result = subprocess.run([str(executable), VERSION_FLAG], capture_output=True, text=True, check=False)
	except OSError as exc:
		raise ContractError(
			f"oasdiff was found at {executable} but cannot be run: {exc}\n{install_hint()}"
		) from exc

	version = (result.stdout or result.stderr).strip()
	if result.returncode != 0:
		report = f": {version}" if version else "."
		raise ContractError(
			f"oasdiff at {executable} is not usable: `{VERSION_FLAG}` exited with "
			f"{result.returncode}{report}\n{install_hint()}"
		)

	return Executable(path=executable, version=version or "unknown version")


def bench_tools() -> Path:
	"""``<bench>/.tools``: a per-bench folder that containers mounting the bench can reach."""
	return Path(frappe.utils.get_bench_path()) / BENCH_TOOLS_FOLDER


def common_locations() -> list[Path]:
	"""Install targets that are not always on PATH: the bench, Go's bin, ~/.local/bin."""
	locations: list[Path] = []
	if gobin := os.environ.get("GOBIN"):
		locations.append(Path(gobin) / BINARY_NAME)

	bench = Path(frappe.utils.get_bench_path())
	locations += [bench / BENCH_TOOLS_FOLDER / BINARY_NAME, bench / "env" / "bin" / BINARY_NAME]

	home = Path.home()
	locations += [
		home / "go" / "bin" / BINARY_NAME,
		home / ".local" / "bin" / BINARY_NAME,
		Path("/usr/local/bin") / BINARY_NAME,
		Path("/usr/bin") / BINARY_NAME,
	]
	return locations


def run_breaking_change_check(
	baseline: Path, revision: Path, fail_on: str = "ERR", binary: str | None = None
) -> tuple[bool, str]:
	"""Compare the baseline specification of a revision with the current one.

	Returns ``(has_breaking_changes, report)``.
	"""
	executable = find_binary(binary)
	command = [str(executable), "breaking", str(baseline), str(revision), "--fail-on", fail_on]

	try:
		result = subprocess.run(command, capture_output=True, text=True, check=False)
	except OSError as exc:
		raise ContractError(f"Failed to run {executable}: {exc}") from exc

	report = f"{result.stdout}{result.stderr}".strip()
	if result.returncode == 0:
		return False, report
	if result.returncode == 1:
		return True, report

	raise ContractError(f"oasdiff failed with exit code {result.returncode}: {report}")


def _existing(path: Path, source: str) -> Path:
	if not path.is_file():
		raise ContractError(f"oasdiff was not found at {path} {source}.")
	return path
