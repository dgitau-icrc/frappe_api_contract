from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import frappe.utils

from frappe_api_contract.exceptions import ContractError

BINARY_NAME = "oasdiff"
BINARY_ENV_VAR = "OASDIFF_BIN"
BENCH_TOOLS_FOLDER = ".tools"


def install_hint() -> str:
	tools = bench_tools() / BINARY_NAME
	return (
		"oasdiff was not found. Install it and try again:\n"
		f"  - put the release binary at {tools} (inside the bench, so the dev container\n"
		f"    and the host both see it): `install -m 0755 oasdiff {bench_tools()}`\n"
		"  - `go install github.com/oasdiff/oasdiff@latest` (into $(go env GOPATH)/bin)\n"
		"  - or unpack a release from https://github.com/oasdiff/oasdiff/releases and put it on PATH\n"
		f"  - or reuse an existing binary: `--oasdiff /path/to/oasdiff` or {BINARY_ENV_VAR}=/path/to/oasdiff\n"
		"  - or run it from your container runtime: "
		'`podman run --rm -t -v "$(pwd)":/specs tufin/oasdiff ...`'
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

	raise ContractError(install_hint())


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
