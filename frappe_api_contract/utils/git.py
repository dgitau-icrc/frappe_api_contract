"""Read-only access to the git history that provides the comparison baseline."""

from __future__ import annotations

import io
import shutil
import subprocess
import tarfile
from pathlib import Path

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils.console import Console

BINARY_NAME = "git"
DEFAULT_REMOTE = "origin"
DEFAULT_REVISION = "HEAD"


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


def resolve_revision(repository: Path, revision: str, console: Console | None = None) -> str:
	"""The commit ``revision`` points at, or a ContractError when it cannot be resolved.

	A ``remote/branch`` that is missing locally is fetched first, so a pull request can
	compare against the branch it targets without a separate fetch step.
	"""
	if commit := _commit(repository, revision):
		return commit
	if fetch_reference(repository, revision, console) and (commit := _commit(repository, revision)):
		return commit

	raise ContractError(
		f"Git revision '{revision}' was not found in {repository}. "
		"Pass a commit, branch or tag with --revision."
	)


def fetch_reference(repository: Path, revision: str, console: Console | None = None) -> bool:
	"""Fetch ``remote/branch`` when that remote-tracking ref is missing locally."""
	remote, _, branch = revision.partition("/")
	if not branch or remote not in remotes(repository):
		return False

	if console:
		console.detail(f"'{revision}' is not available locally; fetching {branch} from {remote}")
	result = _run(
		[
			find_binary(),
			"-C",
			str(repository),
			"fetch",
			"--quiet",
			"--no-tags",
			remote,
			f"refs/heads/{branch}:refs/remotes/{remote}/{branch}",
		]
	)
	return result.returncode == 0


def current_branch(repository: Path) -> str | None:
	"""The checked out branch, or None on a detached HEAD."""
	result = _run([find_binary(), "-C", str(repository), "symbolic-ref", "--quiet", "--short", "HEAD"])
	branch = result.stdout.strip()
	return branch if result.returncode == 0 and branch else None


def tracked_branch(repository: Path) -> str | None:
	"""The remote branch this checkout tracks, as ``git status`` reports it: ``upstream/develop``."""
	result = _run(
		[
			find_binary(),
			"-C",
			str(repository),
			"rev-parse",
			"--abbrev-ref",
			"--symbolic-full-name",
			"@{upstream}",
		]
	)
	tracked = result.stdout.strip()
	return tracked if result.returncode == 0 and tracked else None


def remotes(repository: Path) -> list[str]:
	"""The configured remotes, the conventional default (``origin``) first."""
	result = _run([find_binary(), "-C", str(repository), "remote"])
	if result.returncode != 0:
		return []

	names = [line.strip() for line in result.stdout.splitlines() if line.strip()]
	return sorted(names, key=lambda name: name != DEFAULT_REMOTE)


def default_revision(repository: Path) -> str:
	"""The baseline compare-api-contract uses when ``--revision`` is omitted.

	The branch the checkout tracks on whichever remote it tracks (``upstream``,
	``origin``, ...), never a hard-coded ``origin/develop``. Without a tracked
	branch the current branch is tried on the configured remotes, first or
	default first, and ``HEAD`` is the last resort.
	"""
	if tracked := tracked_branch(repository):
		return tracked

	branch = current_branch(repository)
	for remote in remotes(repository) if branch else []:
		candidate = f"{remote}/{branch}"
		if _commit(repository, candidate):
			return candidate

	return DEFAULT_REVISION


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


def _commit(repository: Path, revision: str) -> str | None:
	"""The commit sha ``revision`` names, or None when this repository has no such revision."""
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
	return commit if result.returncode == 0 and commit else None


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
	try:
		return subprocess.run(command, capture_output=True, text=True, check=False)
	except OSError as exc:
		raise ContractError(f"Failed to run {command[0]}: {exc}") from exc
