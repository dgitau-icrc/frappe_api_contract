"""OpenAPI documents committed by the applications installed on the site."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import frappe

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils.paths import DEFAULT_OPENAPI_OUTPUT, OPENAPI_FILENAME


@dataclass(frozen=True)
class PublishedSpec:
	app: str
	title: str
	version: str
	endpoints: int
	path: Path


def spec_path(app: str) -> Path:
	"""The default location of an application's generated specification."""
	return Path(frappe.get_app_path(app)).parent / DEFAULT_OPENAPI_OUTPUT / OPENAPI_FILENAME


def scan_specs() -> tuple[list[PublishedSpec], list[str]]:
	"""Collect the specifications of the installed applications, and any that cannot be read."""
	specs: list[PublishedSpec] = []
	problems: list[str] = []

	for app in sorted(frappe.get_installed_apps()):
		path = spec_path(app)
		if not path.is_file():
			continue
		try:
			document = json.loads(path.read_text(encoding="utf-8"))
		except (OSError, ValueError) as exc:
			problems.append(f"{path}: {exc}")
			continue

		info = document.get("info") or {}
		specs.append(
			PublishedSpec(
				app=app,
				title=str(info.get("title") or app),
				version=str(info.get("version") or ""),
				endpoints=len(document.get("paths") or {}),
				path=path,
			)
		)

	return specs, problems


def read_spec(spec: PublishedSpec) -> dict:
	try:
		return json.loads(spec.path.read_text(encoding="utf-8"))
	except (OSError, ValueError) as exc:
		raise ContractError(f"Cannot read {spec.path}: {exc}") from exc
