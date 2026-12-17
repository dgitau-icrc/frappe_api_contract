"""Generate the contract of an earlier git revision, for oasdiff comparisons."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from frappe_api_contract.generator.pipeline import Specification, build_specification
from frappe_api_contract.utils.console import Console
from frappe_api_contract.utils.git import export_revision
from frappe_api_contract.utils.paths import AppPaths


def build_revision_specification(
	repository: Path, app: AppPaths, api_folder: Path, commit: str, console: Console
) -> Specification | None:
	"""Build the specification of ``api_folder`` as it was at ``commit``.

	The application is exported from git into a temporary folder and imported from there,
	so the working tree is never modified and nothing is committed. No specification is
	read from git: this is what the code at that revision generates.

	Returns None when the API folder did not exist at that revision, which means every
	endpoint of the API is new.
	"""
	relative_root = _relative_root(repository, app.root)
	relative_api = api_folder.relative_to(app.root)
	console.detail(f"Generating the baseline from {repository} at {commit[:12]}")

	with TemporaryDirectory(prefix="frappe-api-contract-baseline-") as directory:
		staging = Path(directory)
		export_revision(repository, commit, relative_root, staging)
		baseline_root = staging if relative_root.as_posix() == "." else staging / relative_root
		baseline_api = baseline_root / relative_api
		if not baseline_api.is_dir():
			console.warn(
				f"The API folder {relative_api.as_posix()} does not exist at '{commit[:12]}'; "
				"the baseline is empty and its new endpoints are informational."
			)
			return None

		with _imports_from(baseline_root, app.name):
			return build_specification(app.name, baseline_api, console, label_folder=api_folder)


def _relative_root(repository: Path, app_root: Path) -> Path:
	"""Where the application lives inside the repository.

	The repository is the app's own checkout in the usual case, so the root is ``.``.
	"""
	try:
		return app_root.relative_to(repository)
	except ValueError:
		return Path(".")


@contextmanager
def _imports_from(root: Path, app: str) -> Iterator[None]:
	"""Import the application's modules from ``root`` for the duration of the block."""
	_forget_modules(app)
	sys.path.insert(0, str(root))
	try:
		yield
	finally:
		if str(root) in sys.path:
			sys.path.remove(str(root))
		_forget_modules(app)


def _forget_modules(app: str) -> None:
	for name in [name for name in sys.modules if name == app or name.startswith(f"{app}.")]:
		del sys.modules[name]
