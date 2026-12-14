"""Generate the contract of an earlier git revision, for oasdiff comparisons."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.pipeline import Specification, build_specification
from frappe_api_contract.utils.console import Console
from frappe_api_contract.utils.git import export_revision, repository_root, resolve_revision
from frappe_api_contract.utils.paths import AppPaths


def build_revision_specification(
	app: AppPaths, api_folder: Path, revision: str, console: Console
) -> Specification:
	"""Build the specification of ``api_folder`` as it was at ``revision``.

	The application is exported from git into a temporary folder and imported from there,
	so the working tree is never modified and nothing is committed.
	"""
	repository = repository_root(app.root)
	commit = resolve_revision(repository, revision)
	relative_root = app.root.relative_to(repository)
	relative_api = api_folder.relative_to(app.root)
	console.detail(f"Reading the baseline from {repository} at {revision} ({commit})")

	with TemporaryDirectory(prefix="frappe-api-contract-baseline-") as directory:
		staging = Path(directory)
		export_revision(repository, commit, relative_root, staging)
		baseline_root = staging if relative_root.as_posix() == "." else staging / relative_root
		baseline_api = baseline_root / relative_api
		if not baseline_api.is_dir():
			raise ContractError(
				f"The API folder {relative_api.as_posix()} does not exist at '{revision}'. "
				"Pass an --api-folder that exists in both revisions."
			)

		with _imports_from(baseline_root, app.name):
			return build_specification(app.name, baseline_api, console, label_folder=api_folder)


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
