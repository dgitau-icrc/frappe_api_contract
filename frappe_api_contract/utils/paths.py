from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import frappe
import frappe.utils

from frappe_api_contract.exceptions import ContractError

DEFAULT_FRONTEND_FOLDER = "frontend"
DEFAULT_FRONTEND_OUTPUT = Path("src/types/api")


@dataclass(frozen=True)
class AppPaths:
	"""Resolved locations of a bench application."""

	name: str
	package: Path
	root: Path


def bench_path() -> Path:
	return Path(frappe.utils.get_bench_path()).resolve()


def resolve_input_path(value: str, base: Path) -> Path:
	"""Absolute paths are used as they are, relative paths are taken from ``base``."""
	path = Path(value).expanduser()
	return (path if path.is_absolute() else base / path).resolve()


def resolve_app(app: str) -> AppPaths:
	available = _available_apps()
	if available and app not in available:
		raise ContractError(
			f"Unknown application '{app}'. Applications available here: {', '.join(available)}."
		)

	package = _app_package(app)
	if package is None:
		raise ContractError(
			f"Application '{app}' cannot be imported and {bench_path() / 'apps' / app / app} "
			"does not exist. Run the command from a bench that has the application installed."
		)

	return AppPaths(name=app, package=package, root=package.parent)


def _app_package(app: str) -> Path | None:
	"""The app's Python package: importable in a bench, else found next to the bench."""
	try:
		return Path(frappe.get_app_path(app)).resolve()
	except Exception:
		candidate = (bench_path() / "apps" / app / app).resolve()
		return candidate if candidate.is_dir() else None


def _available_apps() -> list[str]:
	"""Applications installed on the site, every app on the bench, or the apps folder.

	Without a site ``frappe.get_installed_apps`` cannot answer, so the list comes from
	``sites/apps.txt`` instead: a site is not needed to read the code a bench carries.
	"""
	for resolver in (
		lambda: frappe.get_installed_apps(),
		lambda: frappe.get_all_apps(with_internal_apps=False, sites_path=str(bench_path() / "sites")),
	):
		try:
			apps = resolver()
		except Exception:
			continue
		if apps:
			return list(apps)

	folder = bench_path() / "apps"
	if not folder.is_dir():
		return []
	return sorted(path.name for path in folder.iterdir() if (path / path.name).is_dir())


def resolve_api_folder(value: str, app: AppPaths) -> Path:
	folder = resolve_input_path(value, app.root)
	if not folder.exists():
		raise ContractError(f"API folder does not exist: {folder}")
	if not folder.is_dir():
		raise ContractError(f"API folder is not a directory: {folder}")
	if not os.access(folder, os.R_OK | os.X_OK):
		raise ContractError(f"API folder is not readable: {folder}")
	if not folder.is_relative_to(app.package):
		raise ContractError(
			f"API folder {folder} is outside the Python package of '{app.name}' ({app.package}). "
			f"Point --api-folder at a directory inside it, for example {app.package.name}/api."
		)
	if not any(path.is_file() for path in folder.rglob("*.py")):
		raise ContractError(f"No Python modules found in API folder: {folder}")

	return folder


def resolve_frontend_folder(value: str | None, app: AppPaths) -> Path | None:
	"""Resolve the frontend folder: ``<app root>/frontend`` by default, or any absolute path."""
	if not value:
		default = app.root / DEFAULT_FRONTEND_FOLDER
		return default if default.is_dir() else None

	folder = resolve_input_path(value, app.root)
	if not folder.is_dir():
		raise ContractError(f"Frontend folder does not exist or is not a directory: {folder}")
	if not os.access(folder, os.R_OK | os.X_OK):
		raise ContractError(f"Frontend folder is not readable: {folder}")

	return folder


def resolve_site_spec_file(app: str) -> Path:
	"""Where the contract is published for this site: ``sites/<site>/openapi/<app>.json``."""
	return Path(frappe.get_site_path("openapi")) / f"{app}.json"


def resolve_spec_file(value: str, app: AppPaths) -> Path:
	"""Resolve --spec-file to the JSON file that receives the OpenAPI document."""
	path = resolve_input_path(value, app.root)
	if path.suffix.lower() != ".json":
		raise ContractError(
			f"--spec-file must be a .json file: {path}. "
			"Pass a file such as openapi.json; see --frontend-output for the declarations."
		)
	if path.is_dir():
		raise ContractError(f"--spec-file must be a file, not a directory: {path}")

	return path


def resolve_frontend_output(frontend: Path, value: str | None) -> Path:
	"""Resolve --frontend-output to the folder that receives one declaration file per API module."""
	if not value:
		return (frontend / DEFAULT_FRONTEND_OUTPUT).resolve()

	candidate = Path(value)
	if candidate.is_absolute():
		raise ContractError("--frontend-output must be relative to the frontend folder.")
	if candidate.suffix == ".ts":
		raise ContractError(
			"--frontend-output is a folder: frappe_api_contract writes one .ts file per API module. "
			f"Pass a directory such as {DEFAULT_FRONTEND_OUTPUT.as_posix()} instead of {value}."
		)

	target = (frontend / candidate).resolve()
	if not target.is_relative_to(frontend):
		raise ContractError(f"--frontend-output escapes the frontend folder: {value}")

	return target
