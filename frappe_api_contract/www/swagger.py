"""Serve the API contracts published for this site as Swagger UI on /swagger."""

from __future__ import annotations

import json
from pathlib import Path

import frappe
import frappe.utils

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils.specs import (
	controller_methods,
	method_counts,
	operation_groups,
	operations,
	read_spec,
	scan_specs,
)

no_cache = 1
sitemap = 0

LOCAL_ASSETS = "/assets/frappe_api_contract/dist/swagger-ui"
CDN_ASSETS = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5"


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/swagger"
		raise frappe.Redirect

	specs, problems = scan_specs()
	selected_app = frappe.form_dict.get("app") or (specs[0].app if specs else None)
	selected = next((spec for spec in specs if spec.app == selected_app), None)

	document = None
	if selected:
		try:
			document = read_spec(selected)
		except ContractError as exc:
			problems.append(str(exc))

	found = operations(document) if document else []

	context.no_cache = 1
	context.sitemap = 0
	context.title = "API contracts"
	context.specs = specs
	context.selected = selected
	context.problems = problems
	context.document_json = json.dumps(document or {}).replace("<", "\\u003c")
	context.swagger_assets = swagger_assets()
	context.operation_groups = operation_groups(document) if document else []
	context.operation_count = len(found)
	context.method_counts = method_counts(document) if document else {}
	context.controller_method_count = len(controller_methods(document)) if document else 0
	context.csrf_token = csrf_token()
	return context


def csrf_token() -> str:
	"""The session token Swagger UI has to send back for Try it out to work."""
	try:
		from frappe import sessions

		return sessions.get_csrf_token()
	except Exception:
		return ""


def swagger_assets() -> dict:
	"""Use the bundled Swagger UI when this app's assets are served, else the pinned CDN copy."""
	bundle = bundle_dir()
	served = Path(frappe.utils.get_bench_path()) / "sites" / "assets" / "frappe_api_contract"

	if (
		served.exists()
		and (bundle / "swagger-ui-bundle.js").is_file()
		and (bundle / "swagger-ui.css").is_file()
	):
		return {"bundle": f"{LOCAL_ASSETS}/swagger-ui-bundle.js", "css": f"{LOCAL_ASSETS}/swagger-ui.css"}

	return {"bundle": f"{CDN_ASSETS}/swagger-ui-bundle.js", "css": f"{CDN_ASSETS}/swagger-ui.css"}


def bundle_dir() -> Path:
	"""The bundled Swagger UI files, produced by `yarn build:swagger`."""
	return Path(__file__).resolve().parents[1] / "public" / "dist" / "swagger-ui"
