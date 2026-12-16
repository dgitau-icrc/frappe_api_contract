"""The oasdiff CLI: where it is, that it runs, and how to get it on the bench."""

from __future__ import annotations

import hashlib
import io
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path
from urllib.request import urlopen

import frappe.utils

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils.console import Console

BINARY_NAME = "oasdiff"
BINARY_ENV_VAR = "OASDIFF_BIN"
BENCH_TOOLS_FOLDER = ".tools"
VERSION_FLAG = "--version"
AUTO_INSTALL_ENV_VAR = "OASDIFF_AUTO_INSTALL"
PROJECT_FILE = "pyproject.toml"
CONFIG_SECTION = ("tool", "frappe-api-contract")
VERSION_KEY = "oasdiff-version"
CHECKSUMS_KEY = "oasdiff-checksums"
RELEASES_URL = "https://github.com/oasdiff/oasdiff/releases"
RELEASE_BASE_URL = f"{RELEASES_URL}/download"
DOWNLOAD_TIMEOUT = 60

# Fallbacks for a checkout or wheel without the pyproject.toml section: the same release it pins.
DEFAULT_VERSION = "1.45.0"
DEFAULT_CHECKSUMS = {
	"darwin_all": "9a3051adbe02293c482a56e52a4ff07b28cc4d7073a8ca25e2141205321b0962",
	"linux_amd64": "faf630348c2618d855cefa27ecb3b35dd72e3cc4b8d938b9bc3a6cc2689c7d38",
	"linux_arm64": "9bbc15588478aedc5d3741b03700d2b681fa7d204b0bdd6d51cbecc99d0c83ed",
	"windows_amd64": "886eb29a7599ea03c111c34093c47aca42566977acf88e6161515884f95b6e47",
	"windows_arm64": "d71a8923d696c091773a0fc75dc1d39c6ceb7c89121e12331c05512cf920269d",
}

TARGETS = {
	("linux", "x86_64"): "linux_amd64",
	("linux", "amd64"): "linux_amd64",
	("linux", "aarch64"): "linux_arm64",
	("linux", "arm64"): "linux_arm64",
	("darwin", "x86_64"): "darwin_all",
	("darwin", "arm64"): "darwin_all",
	("windows", "amd64"): "windows_amd64",
	("windows", "x86_64"): "windows_amd64",
	("windows", "arm64"): "windows_arm64",
	("windows", "aarch64"): "windows_arm64",
}


@dataclass(frozen=True)
class Executable:
	"""A working oasdiff binary, with the version it reports."""

	path: Path
	version: str


@dataclass(frozen=True)
class Release:
	"""The release the app installs when oasdiff is missing, with its published checksums."""

	version: str
	checksums: dict[str, str]


def install_hint() -> str:
	"""What to do when oasdiff is unavailable or the automatic install is impossible."""
	tools = bench_tools() / BINARY_NAME
	return (
		"oasdiff is not available. It is a Go CLI, so bench does not install it with the app:\n"
		f"  - put the release binary at {tools} (inside the bench, so the dev container\n"
		f"    and the host both see it): `install -m 0755 oasdiff {bench_tools()}`\n"
		"  - `go install github.com/oasdiff/oasdiff@latest` (into $(go env GOPATH)/bin)\n"
		f"  - or unpack a release from {RELEASES_URL} and put it on PATH\n"
		f"  - or reuse an existing binary: `--oasdiff /path/to/oasdiff` or {BINARY_ENV_VAR}=/path/to/oasdiff\n"
		f"  - or disable the automatic install with {AUTO_INSTALL_ENV_VAR}=0\n"
		"  - or run it from your container runtime: "
		'`podman run --rm -t -v "$(pwd)":/specs tufin/oasdiff ...`\n'
		f"  - check the installation with `{BINARY_NAME} {VERSION_FLAG}`"
	)


def find_binary(explicit: str | None = None, console: Console | None = None) -> Path:
	"""Resolve oasdiff from --oasdiff, the environment, PATH, or the usual install locations.

	When it is nowhere to be found the pinned release is installed into the bench, so a bench
	that carries this app needs no manual step.
	"""
	if explicit:
		return _existing(Path(explicit).expanduser(), "(--oasdiff)")

	if configured := os.environ.get(BINARY_ENV_VAR):
		return _existing(Path(configured).expanduser(), f"({BINARY_ENV_VAR})")

	if found := shutil.which(BINARY_NAME):
		return Path(found)

	for candidate in common_locations():
		if candidate.is_file() and os.access(candidate, os.X_OK):
			return candidate

	if auto_install_enabled():
		try:
			return install(console=console)
		except ContractError as exc:
			raise ContractError(f"{exc}\n{install_hint()}") from exc

	raise ContractError(f"oasdiff was not found.\n{install_hint()}")


def verify(binary: str | None = None, console: Console | None = None) -> Executable:
	"""Locate oasdiff and prove it runs, before a comparison depends on it.

	Called by compare-api-contract only: nothing runs it on install, migrate or a request.
	"""
	executable = find_binary(binary, console=console)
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


def project_root() -> Path:
	"""This application's root: where pyproject.toml pins the installed release."""
	return Path(__file__).resolve().parents[2]


def release() -> Release:
	"""The release pyproject.toml pins, with the built-in pin when the section cannot be read."""
	try:
		config = tomllib.loads((project_root() / PROJECT_FILE).read_text(encoding="utf-8"))
		section = config
		for key in CONFIG_SECTION:
			section = section[key]
		return Release(
			version=str(section[VERSION_KEY]),
			checksums={str(name): str(value) for name, value in section[CHECKSUMS_KEY].items()},
		)
	except OSError, ValueError, KeyError, TypeError, AttributeError:
		return Release(version=DEFAULT_VERSION, checksums=dict(DEFAULT_CHECKSUMS))


def auto_install_enabled() -> bool:
	"""Whether a missing binary is installed; ``OASDIFF_AUTO_INSTALL=0`` turns it off."""
	return os.environ.get(AUTO_INSTALL_ENV_VAR, "").strip().lower() not in {"0", "false", "no", "off"}


def release_target() -> str:
	"""The name of this platform's release asset, for example ``linux_amd64``."""
	system = platform.system().lower()
	machine = platform.machine().lower()
	if target := TARGETS.get((system, machine)):
		return target

	raise ContractError(
		f"No oasdiff release for {system or 'this system'}/{machine or 'this machine'}. "
		f"Install the binary yourself and pass --oasdiff or set {BINARY_ENV_VAR}."
	)


def install(folder: Path | None = None, console: Console | None = None) -> Path:
	"""Download the pinned oasdiff release into the bench and return the installed binary."""
	target = release_target()
	metadata = release()
	asset = f"{BINARY_NAME}_{metadata.version}_{target}.tar.gz"
	expected = metadata.checksums.get(target)
	if not expected:
		raise ContractError(
			f"pyproject.toml pins no checksum for {target}, so oasdiff {metadata.version} "
			f"cannot be verified. Pass --oasdiff or set {BINARY_ENV_VAR}."
		)

	destination = (folder or bench_tools()) / BINARY_NAME
	if console:
		console.info(f"Installing oasdiff {metadata.version} into {destination.parent}")

	url = f"{RELEASE_BASE_URL}/v{metadata.version}/{asset}"
	payload = _download(url)
	actual = hashlib.sha256(payload).hexdigest()
	if actual != expected:
		raise ContractError(
			f"{url} does not match the checksum pyproject.toml pins for {target}: "
			f"{actual} instead of {expected}."
		)

	installed = _write_binary(payload, destination)
	if console:
		console.detail(f"Installed {installed}")
	return installed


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


REPORT_COMMANDS = ("changelog", "breaking", "diff")
REPORT_FORMATS = ("html", "json", "markdown")


def report(command: str, base: Path, current: Path, format: str, binary: str | None = None) -> str:
	"""Run one oasdiff report and return it.

	No ``--fail-on`` is passed, so detected API changes never make oasdiff exit with a
	failure: its reports are advisory. A non-zero exit is therefore an operational error,
	such as an unreadable specification or a rejected option, and is reported as one.
	"""
	if command not in REPORT_COMMANDS:  # pragma: no cover - guarded by the caller
		raise ContractError(f"Unsupported oasdiff report: {command}.")
	if format not in REPORT_FORMATS:  # pragma: no cover - guarded by the caller
		raise ContractError(f"Unsupported oasdiff report format: {format}.")

	return run([command, str(base), str(current), "--format", format], binary)


def run(command: list[str], binary: str | None = None) -> str:
	"""Run oasdiff and return its output; a non-zero exit is an operational error."""
	executable = find_binary(binary)
	try:
		result = subprocess.run([str(executable), *command], capture_output=True, text=True, check=False)
	except OSError as exc:
		raise ContractError(f"Failed to run {executable}: {exc}") from exc

	if result.returncode != 0:
		message = (result.stderr or result.stdout).strip()
		reason = f": {message}" if message else "."
		raise ContractError(
			f"oasdiff {' '.join(command[:2])} failed with exit code {result.returncode}{reason}"
		)

	return result.stdout


def _download(url: str) -> bytes:
	"""Fetch a release asset; the caller checks it against the pinned checksum."""
	try:
		with urlopen(url, timeout=DOWNLOAD_TIMEOUT) as response:
			return response.read()
	except OSError as exc:
		raise ContractError(f"Cannot download {url}: {exc}") from exc


def _write_binary(payload: bytes, destination: Path) -> Path:
	"""Extract the oasdiff binary from a release tarball into ``destination``, ready to run."""
	name = f"{BINARY_NAME}.exe" if platform.system().lower() == "windows" else BINARY_NAME
	try:
		with tarfile.open(fileobj=io.BytesIO(payload)) as archive:
			member = next(
				(item for item in archive.getmembers() if Path(item.name).name == name and item.isfile()),
				None,
			)
			extracted = archive.extractfile(member) if member else None
			data = extracted.read() if extracted else b""
	except tarfile.TarError as exc:
		raise ContractError(f"The downloaded oasdiff release cannot be read: {exc}") from exc

	if not data:
		raise ContractError(f"The downloaded oasdiff release does not contain {name}.")

	temporary: Path | None = None
	try:
		destination.parent.mkdir(parents=True, exist_ok=True)
		with tempfile.NamedTemporaryFile(
			dir=destination.parent, prefix=f".{BINARY_NAME}-", delete=False
		) as handle:
			handle.write(data)
			temporary = Path(handle.name)
		temporary.chmod(0o755)
		os.replace(temporary, destination)
	except OSError as exc:
		if temporary is not None:
			temporary.unlink(missing_ok=True)
		raise ContractError(f"Cannot install oasdiff into {destination}: {exc}") from exc

	return destination


def _existing(path: Path, source: str) -> Path:
	if not path.is_file():
		raise ContractError(f"oasdiff was not found at {path} {source}.")
	return path
