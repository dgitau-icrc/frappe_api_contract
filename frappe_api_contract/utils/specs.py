"""API contracts published for this site: ``sites/<site>/openapi/<app>.json``."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import frappe

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils.paths import resolve_site_spec_file


@dataclass(frozen=True)
class PublishedSpec:
	app: str
	title: str
	version: str
	endpoints: int
	path: Path


def site_folder() -> Path:
	"""The folder that holds the contracts published for this site."""
	return Path(frappe.get_site_path("openapi"))


def spec_path(app: str) -> Path:
	return resolve_site_spec_file(app)


def scan_specs() -> tuple[list[PublishedSpec], list[str]]:
	"""Collect this site's published specifications, and any that cannot be read."""
	specs: list[PublishedSpec] = []
	problems: list[str] = []
	installed = set(frappe.get_installed_apps())
	folder = site_folder()

	if not folder.is_dir():
		return specs, problems

	for path in sorted(folder.glob("*.json")):
		app = path.stem
		if app not in installed:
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
