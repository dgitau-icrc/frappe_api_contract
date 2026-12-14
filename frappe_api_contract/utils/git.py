"""Read-only access to the git history that provides the comparison baseline."""

from __future__ import annotations

import io
import shutil
import subprocess
import tarfile
from pathlib import Path

from frappe_api_contract.exceptions import ContractError

BINARY_NAME = "git"


def find_binary() -> str:
	"""Locate git; the comparison baseline is read from history, so it is required."""
	if found := shutil.which(BINARY_NAME):
		return found

	raise ContractError(
		"git was not found on PATH. compare-api-contract reads its baseline from git history."
	)


def repository_root(folder: Path) -> Path:
	"""The root of the git repository that contains ``folder``."""
	result = _run([find_binary(), "-C", str(folder), "rev-parse", "--show-toplevel"])
	if result.returncode != 0:
		raise ContractError(
			f"{folder} is not inside a git repository. compare-api-contract reads the baseline "
			"from git history, so run it against a git checkout of the application."
		)

	return Path(result.stdout.strip()).resolve()


def resolve_revision(repository: Path, revision: str) -> str:
	"""The commit ``revision`` points at, or a ContractError when it cannot be resolved."""
	result = _run(
		[
			find_binary(),
			"-C",
			str(repository),
			"rev-parse",
			"--verify",
			"--quiet",
			"--end-of-options",
			f"{revision}^{{commit}}",
		]
	)
	commit = result.stdout.strip()
	if result.returncode != 0 or not commit:
		raise ContractError(
			f"Git revision '{revision}' was not found in {repository}. "
			"Pass a commit, branch or tag with --revision."
		)

	return commit


def export_revision(repository: Path, commit: str, relative_path: Path, destination: Path) -> None:
	"""Write ``relative_path`` as it was at ``commit`` into ``destination``."""
	result = subprocess.run(
		[
			find_binary(),
			"-C",
			str(repository),
			"archive",
			"--format=tar",
			commit,
			"--",
			relative_path.as_posix(),
		],
		capture_output=True,
		check=False,
	)
	if result.returncode != 0:
		message = result.stderr.decode("utf-8", "replace").strip()
		raise ContractError(
			f"Cannot export {relative_path.as_posix()} at {commit} from {repository}: {message}"
		)

	destination.mkdir(parents=True, exist_ok=True)
	with tarfile.open(fileobj=io.BytesIO(result.stdout)) as archive:
		try:
			archive.extractall(destination, filter="data")
		except TypeError:  # Python without TarFile.extraction filters
			archive.extractall(destination)
		except tarfile.TarError as exc:
			raise ContractError(f"Cannot unpack {relative_path.as_posix()} at {commit}: {exc}") from exc


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
	try:
		return subprocess.run(command, capture_output=True, text=True, check=False)
	except OSError as exc:
		raise ContractError(f"Failed to run {command[0]}: {exc}") from exc
