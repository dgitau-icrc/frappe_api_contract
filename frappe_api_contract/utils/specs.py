"""API contracts published for this site: ``sites/<site>/openapi/<app>.json``."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import frappe

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils.paths import resolve_site_spec_file

HTTP_METHOD_ORDER = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")


@dataclass(frozen=True)
class PublishedSpec:
	app: str
	title: str
	version: str
	endpoints: int
	path: Path


@dataclass(frozen=True)
class Operation:
	"""One documented request: a method on a path, in the tag Swagger UI groups it under."""

	method: str
	path: str
	operation_id: str
	summary: str
	tag: str


@dataclass(frozen=True)
class OperationGroup:
	tag: str
	operations: tuple[Operation, ...]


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


def operations(document: dict) -> list[Operation]:
	"""Every documented request of a specification, sorted by tag, path and method."""
	found: list[Operation] = []

	for path, item in (document.get("paths") or {}).items():
		if not isinstance(item, dict):
			continue
		for method, operation in item.items():
			method = str(method).lower()
			if method.upper() not in HTTP_METHOD_ORDER:
				continue
			operation = operation if isinstance(operation, dict) else {}
			tags = operation.get("tags") or []
			found.append(
				Operation(
					method=method.upper(),
					path=str(path),
					operation_id=str(operation.get("operationId") or ""),
					summary=str(operation.get("summary") or ""),
					tag=str(tags[0]) if tags else "default",
				)
			)

	return sorted(
		found,
		key=lambda item: (
			item.tag.lower(),
			item.path,
			HTTP_METHOD_ORDER.index(item.method),
		),
	)


def operation_groups(document: dict) -> list[OperationGroup]:
	"""The documented requests grouped by tag: the sidebar of the /swagger page."""
	grouped: dict[str, list[Operation]] = {}
	for operation in operations(document):
		grouped.setdefault(operation.tag, []).append(operation)

	return [
		OperationGroup(tag=tag, operations=tuple(items))
		for tag, items in sorted(grouped.items(), key=lambda pair: pair[0].lower())
	]


def method_counts(document: dict) -> dict[str, int]:
	"""How many requests each HTTP method has, in the usual method order."""
	counts: dict[str, int] = {}
	for operation in operations(document):
		counts[operation.method] = counts.get(operation.method, 0) + 1

	return {method: counts[method] for method in HTTP_METHOD_ORDER if method in counts}


def controller_methods(document: dict) -> list[dict]:
	"""The DocType controller methods a document exposes through run_doc_method."""
	for item in (document.get("paths") or {}).values():
		operation = (item or {}).get("post") if isinstance(item, dict) else None
		if isinstance(operation, dict) and operation.get("x-frappe-doctype-methods"):
			return list(operation["x-frappe-doctype-methods"])
	return []
