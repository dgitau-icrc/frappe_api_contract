"""The Schemathesis CLI: where it is, that it runs, and how to invoke it safely.

Schemathesis is an external development tool, not a Frappe dependency: bench never installs
it with the app, and nothing here runs on install, migrate or a request. The command reuses
an existing installation, or runs the tool through ``uvx`` when ``uv`` is available.

Arguments are built as a list and handed to :func:`subprocess.run` without a shell, so no
option value is ever interpreted by one. Authentication headers are never printed: the
caller redacts them with :func:`redact` before logging or reporting anything.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path

import frappe.utils

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils.console import Console

BINARY_NAME = "schemathesis"
BINARY_ENV_VAR = "SCHEMATHESIS_BIN"
UVX_BINARY = "uvx"
UVX_PACKAGE = "schemathesis"
VERSION_FLAG = "--version"
VERIFY_TIMEOUT = 120
BENCH_TOOLS_FOLDER = ".tools"
REDACTED = "<redacted>"
DOCUMENTATION_URL = "https://schemathesis.readthedocs.io/en/stable/"
REPORT_FORMAT = "json"
CONFIG_FILENAME = "schemathesis.toml"
CONFIG_HEADER_ENV_PREFIX = "SCHEMATHESIS_HEADER_"
CONFIG_PERMISSIONS = 0o600

# Frappe answers a failed validation with 417 (`frappe.throw`), which is a legitimate
# rejection of a well-formed request. Without this, a perfectly healthy Frappe endpoint is
# reported as "schema-valid request rejected". 404 comes from DoesNotExistError, 409 from a
# duplicate name, 415 from an unsupported media type and 400 from a missing CSRF token.
POSITIVE_ACCEPTANCE_STATUSES = (
	"2xx",
	"3xx",
	"400",
	"401",
	"403",
	"404",
	"409",
	"415",
	"417",
	"429",
	"5xx",
)
# Frappe hands query and form values to a method as strings and its handlers normalise them
# (`cint`, `sbool`), so a typed parameter really does accept `keep_order=0.5`. Requiring a
# rejection for every schema-invalid value would flag healthy Frappe endpoints, so that check
# is off by default; --test-invalid-input turns it back on for endpoints that validate their
# own input.
NEGATIVE_REJECTION_STATUSES = (
	"400",
	"401",
	"403",
	"404",
	"405",
	"406",
	"409",
	"415",
	"417",
	"422",
	"428",
	"429",
	"5xx",
)


@dataclass(frozen=True)
class Executable:
	"""How to launch Schemathesis: a path, plus the arguments that precede ``run``."""

	path: Path
	prefix: tuple[str, ...] = ()
	version: str = ""

	@property
	def arguments(self) -> list[str]:
		return [str(self.path), *self.prefix]

	@property
	def label(self) -> str:
		return " ".join([self.path.name, *self.prefix])


def install_hint() -> str:
	"""What to do when Schemathesis is unavailable."""
	return (
		"Schemathesis is not available. It is a Python CLI, so bench does not install it with "
		"the app:\n"
		"  - run it through uv: `uvx schemathesis run ...` (install uv from "
		"https://docs.astral.sh/uv/)\n"
		"  - install it in the bench environment: `<bench>/env/bin/pip install schemathesis`\n"
		"  - or install it with pipx: `pipx install schemathesis`\n"
		"  - or reuse an existing executable: `--schemathesis /path/to/schemathesis` or "
		f"{BINARY_ENV_VAR}=/path/to/schemathesis\n"
		f"  - check the installation with `{BINARY_NAME} {VERSION_FLAG}`\n"
		f"  - documentation: {DOCUMENTATION_URL}"
	)


def find(explicit: str | None = None) -> Executable:
	"""Resolve Schemathesis from --schemathesis, the environment, PATH, the bench, or uvx.

	Nothing is installed: a missing tool is an error that lists the installation options.
	"""
	if explicit:
		return Executable(_existing(Path(explicit).expanduser(), "(--schemathesis)"))

	if configured := os.environ.get(BINARY_ENV_VAR):
		return Executable(_existing(Path(configured).expanduser(), f"({BINARY_ENV_VAR})"))

	if found := shutil.which(BINARY_NAME):
		return Executable(Path(found))

	for candidate in common_locations():
		if candidate.is_file() and os.access(candidate, os.X_OK):
			return Executable(candidate)

	if uvx := shutil.which(UVX_BINARY):
		return Executable(Path(uvx), prefix=(UVX_PACKAGE,))

	raise ContractError(f"Schemathesis was not found.\n{install_hint()}")


def verify(binary: str | None = None) -> Executable:
	"""Locate Schemathesis and prove it runs, before any request depends on it.

	Called by test-api-contract only; nothing checks the tool on install, migrate or a request.
	"""
	executable = find(binary)
	arguments = [*executable.arguments, VERSION_FLAG]
	try:
		result = subprocess.run(
			arguments, capture_output=True, text=True, check=False, timeout=VERIFY_TIMEOUT
		)
	except OSError as exc:
		raise ContractError(
			f"Schemathesis was found at {executable.path} but cannot be run: {exc}\n{install_hint()}"
		) from exc
	except subprocess.TimeoutExpired as exc:
		raise ContractError(
			f"`{executable.label} {VERSION_FLAG}` did not answer within {VERIFY_TIMEOUT}s.\n{install_hint()}"
		) from exc

	output = (result.stdout or result.stderr).strip()
	if result.returncode != 0:
		report = f": {output}" if output else "."
		raise ContractError(
			f"Schemathesis at {executable.path} is not usable: `{VERSION_FLAG}` exited with "
			f"{result.returncode}{report}\n{install_hint()}"
		)

	return replace(executable, version=first_line(output) or "unknown version")


def first_line(text: str) -> str:
	return next((line.strip() for line in text.splitlines() if line.strip()), "")


def test_arguments(
	executable: Executable,
	*,
	specification: Path,
	url: str,
	report_file: Path,
	config_file: Path | None = None,
	max_examples: int | None = None,
	workers: int | None = None,
	exclude_paths: tuple[str, ...] = (),
	seed: int | None = None,
) -> list[str]:
	"""The Schemathesis invocation: a list, never a shell string.

	Headers are not passed here: they travel through the temporary configuration file, whose
	values come from the child environment, so no credential is visible in the process list.
	``--url`` overrides the servers of the specification, and ``--output-sanitize`` asks
	Schemathesis to obscure sensitive values in its own output.
	"""
	arguments = [*executable.arguments]
	if config_file is not None:
		arguments += ["--config-file", str(config_file)]
	arguments += [
		"run",
		str(specification),
		"--url",
		url,
		"--no-color",
		"--output-sanitize",
		"true",
		"--report",
		REPORT_FORMAT,
		"--report-json-path",
		str(report_file),
	]

	if max_examples is not None:
		arguments += ["--max-examples", str(max_examples)]
	if workers is not None:
		arguments += ["--workers", str(workers)]
	if seed is not None:
		arguments += ["--seed", str(seed)]
	for path in exclude_paths:
		arguments += ["--exclude-path", path]

	return arguments


def write_config(
	directory: Path, headers: dict[str, str], *, negative_checks: bool = False
) -> tuple[Path, dict[str, str]]:
	"""Write the temporary Schemathesis configuration of this run.

	The file always carries the Frappe-aware check settings and, when there are headers, a
	``[headers]`` table whose values are ``${NAME}`` placeholders Schemathesis resolves from
	its own environment. Headers therefore never appear in the command line or on disk. The
	file is readable by its owner only, and the caller removes its directory after the run.
	"""
	lines = [
		"# Generated by frappe_api_contract for one run; removed when the run ends.",
		"# Header values come from the environment, never from this file.",
		"",
		"[checks.positive_data_acceptance]",
		f"expected-statuses = [{_statuses(POSITIVE_ACCEPTANCE_STATUSES)}]",
		"",
		"[checks.negative_data_rejection]",
		f"enabled = {str(negative_checks).lower()}",
		f"expected-statuses = [{_statuses(NEGATIVE_REJECTION_STATUSES)}]",
	]
	environment: dict[str, str] = {}

	if headers:
		lines += ["", "[headers]"]
		for index, (name, value) in enumerate(headers.items()):
			variable = f"{CONFIG_HEADER_ENV_PREFIX}{index}"
			environment[variable] = value
			lines.append(f'{json.dumps(name)} = "${{{variable}}}"')

	path = Path(directory) / CONFIG_FILENAME
	_write_private(path, "\n".join(lines) + "\n")
	return path, environment


def _statuses(values: tuple[str, ...]) -> str:
	"""A TOML array of HTTP status codes, quoted so `2xx` stays a string."""
	return ", ".join(json.dumps(value) for value in values)


def run(
	arguments: list[str], directory: Path | None = None, environment: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
	"""Run Schemathesis and capture its output; the exit code is interpreted by the caller.

	``directory`` is the tool's working directory: the example database and the crash files
	it writes stay in the temporary folder rather than in the checkout. ``environment`` adds
	the variables the configuration file interpolates.
	"""
	try:
		return subprocess.run(
			arguments,
			capture_output=True,
			text=True,
			errors="replace",
			check=False,
			cwd=str(directory) if directory is not None else None,
			env={**os.environ, **environment} if environment else None,
		)
	except OSError as exc:
		raise ContractError(f"Failed to run Schemathesis ({arguments[0]}): {exc}") from exc


def redact(text: str, secrets: tuple[str, ...] | frozenset[str] = ()) -> str:
	"""The text with every credential replaced, longest first so overlaps stay intact."""
	for secret in sorted(secrets, key=len, reverse=True):
		if secret:
			text = text.replace(secret, REDACTED)

	return text


def redact_arguments(arguments: list[str], secrets: tuple[str, ...] | frozenset[str] = ()) -> list[str]:
	"""The same arguments with the credentials replaced, for logs and reports."""
	return [redact(argument, secrets) for argument in arguments]


def display(arguments: list[str]) -> str:
	"""A copy-pasteable command line, for the console and the reports."""
	return shlex.join(arguments)


def report_file(directory: Path) -> Path:
	"""Where Schemathesis writes its machine-readable report for this run."""
	return Path(directory) / "schemathesis-report.json"


def common_locations() -> list[Path]:
	"""Install targets that are not always on PATH: the bench environment, ~/.local/bin."""
	bench = Path(frappe.utils.get_bench_path())
	home = Path.home()
	return [
		bench / BENCH_TOOLS_FOLDER / BINARY_NAME,
		bench / "env" / "bin" / BINARY_NAME,
		home / ".local" / "bin" / BINARY_NAME,
		Path("/usr/local/bin") / BINARY_NAME,
		Path("/usr/bin") / BINARY_NAME,
	]


def announce(executable: Executable, console: Console) -> None:
	console.detail(f"Using {executable.label} ({executable.version})")


def _write_private(path: Path, text: str) -> None:
	"""Create a file readable by its owner only, before writing a credential reference into it."""
	try:
		descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, CONFIG_PERMISSIONS)
		with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
			handle.write(text)
		os.chmod(path, CONFIG_PERMISSIONS)
	except OSError as exc:
		raise ContractError(f"Cannot write the Schemathesis configuration to {path}: {exc}") from exc


def _existing(path: Path, source: str) -> Path:
	if not path.is_file():
		raise ContractError(f"Schemathesis was not found at {path} {source}.\n{install_hint()}")
	return path
