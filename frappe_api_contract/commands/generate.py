from __future__ import annotations

import os
import sys
from pathlib import Path

import click
import frappe
from frappe.commands import pass_context
from frappe.utils.bench_helper import CliCtxObj

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.generator.pipeline import ContractRequest, run
from frappe_api_contract.utils.console import Console
from frappe_api_contract.utils.paths import (
	DEFAULT_FRONTEND_FOLDER,
	AppPaths,
	bench_path,
	resolve_api_folder,
	resolve_app,
	resolve_frontend_folder,
	resolve_frontend_output,
	resolve_site_spec_file,
	resolve_spec_file,
)


class CommandError(click.ClickException):
	"""A failure raised by the generator, reported with exit code 2."""

	exit_code = 2


@click.command("generate-api-contract")
@click.option("--app", help="Backend Frappe application to document.")
@click.option(
	"--scope",
	type=click.Choice(["api", "app"], case_sensitive=False),
	default="api",
	show_default=True,
	help="What to document: 'api' only the API folder, 'app' every whitelisted method of the application.",
)
@click.option(
	"--api-folder",
	help="Directory scanned for whitelisted API functions, from the app root. "
	"With --scope app it only bounds the TypeScript declarations.",
)
@click.option(
	"--include-doctype-methods/--exclude-doctype-methods",
	default=True,
	show_default=True,
	help="With --scope app, document whitelisted DocType controller methods too. "
	"They are documented in the JSON only, never as TypeScript.",
)
@click.option(
	"--frontend-folder",
	help="Folder that receives the TypeScript declarations, from the app root. Defaults to <app>/frontend.",
)
@click.option(
	"--frontend-output",
	help="Folder, relative to the frontend folder, that receives one .ts file per API module. "
	"Defaults to src/types/api.",
)
@click.option(
	"--skip-frontend-types",
	is_flag=True,
	help="Do not write the TypeScript declarations, even when a frontend folder exists.",
)
@click.option(
	"--spec-file",
	help="Also write the OpenAPI JSON document to this file, from the app root. "
	"Useful without --site, where nothing is published.",
)
@click.option(
	"--check",
	is_flag=True,
	help="Report whether the committed TypeScript declarations are up to date without writing files.",
)
@click.option("--verbose", is_flag=True, help="Print discovery and generation diagnostics.")
@pass_context
def generate_api_contract(
	context: CliCtxObj,
	app: str | None = None,
	scope: str = "api",
	api_folder: str | None = None,
	include_doctype_methods: bool = True,
	frontend_folder: str | None = None,
	frontend_output: str | None = None,
	skip_frontend_types: bool = False,
	spec_file: str | None = None,
	check: bool = False,
	verbose: bool = False,
) -> None:
	"""Generate an OpenAPI specification for a Frappe application and TypeScript declarations.

	The site is optional: with ``--site`` the specification is published to the site for
	/swagger, without it only the files you ask for are written.
	"""
	console = Console(verbose or context.verbose)
	site = context.sites[0] if context.sites else None
	initialized = False

	if site:
		frappe.init(site=site)
		initialized = True

	try:
		if site:
			connect_site(console)
		else:
			console.detail(
				"No site selected: nothing is published for /swagger. "
				"Pass --site <site> to publish, or --spec-file to write the JSON."
			)

		request = _build_request(
			app=app,
			scope=scope,
			api_folder=api_folder,
			include_doctype_methods=include_doctype_methods,
			frontend_folder=frontend_folder,
			frontend_output=frontend_output,
			skip_frontend_types=skip_frontend_types,
			spec_file=spec_file,
			check=check,
			console=console,
			site=site,
		)
		code = run(request)
	except ContractError as exc:
		raise CommandError(str(exc)) from exc
	finally:
		if initialized:
			frappe.destroy()

	raise click.exceptions.Exit(code)


def connect_site(console: Console) -> None:
	"""Connect when a database is reachable; importing pure API modules does not need one."""
	try:
		frappe.connect()
	except Exception as exc:
		console.detail(f"Continuing without a database connection ({type(exc).__name__})")


def _build_request(
	*,
	app: str | None,
	scope: str,
	api_folder: str | None,
	include_doctype_methods: bool,
	frontend_folder: str | None,
	frontend_output: str | None,
	skip_frontend_types: bool,
	spec_file: str | None,
	check: bool,
	console: Console,
	site: str | None,
) -> ContractRequest:
	app_paths = resolve_app(require_option(app, "Backend Frappe application (--app)", "--app"))
	scan_folder, types_folder = _folders(app_paths, scope, api_folder, console)
	frontend = _frontend(app_paths, frontend_folder, skip_frontend_types, types_folder, console)

	return ContractRequest(
		app=app_paths.name,
		api_folder=types_folder,
		scan_folder=scan_folder,
		site_spec_file=_site_spec_file(app_paths, console) if site else None,
		spec_file=resolve_spec_file(spec_file, app_paths) if spec_file else None,
		frontend=frontend,
		typescript_folder=resolve_frontend_output(frontend, frontend_output) if frontend else None,
		include_doctype_methods=include_doctype_methods and scope == "app",
		check=check,
		console=console,
	)


def _folders(app: AppPaths, scope: str, api_folder: str | None, console: Console) -> tuple[Path, Path | None]:
	"""The folder discovery scans, and the folder the declarations mirror."""
	if scope == "app":
		console.detail(f"Scanning every whitelisted method of {app.name} in {_display(app.package)}")
		candidate = api_folder or default_api_folder(app)
		return app.package, resolve_api_folder(candidate, app) if candidate else None

	scanned = resolve_api_folder(
		require_option(
			api_folder, "API folder (--api-folder)", "--api-folder", default=default_api_folder(app)
		),
		app,
	)
	return scanned, scanned


def _frontend(
	app: AppPaths,
	frontend_folder: str | None,
	skip_frontend_types: bool,
	types_folder: Path | None,
	console: Console,
) -> Path | None:
	"""The folder that receives the declarations, unless nothing should be written."""
	if skip_frontend_types:
		console.detail("Skipping the TypeScript declarations (--skip-frontend-types)")
		return None

	frontend = resolve_frontend_folder(frontend_folder, app)
	if frontend is None:
		console.detail(
			f"No frontend folder at {app.root / DEFAULT_FRONTEND_FOLDER}; "
			"the TypeScript declarations are skipped."
		)
		return None
	if types_folder is None:
		console.detail(
			"No API folder to mirror; the TypeScript declarations are skipped. "
			"Pass --api-folder or create <app>/api."
		)
		return None

	return frontend


def _site_spec_file(app: AppPaths, console: Console) -> Path | None:
	"""Where the contract is published for /swagger; publishing is skipped when this cannot be resolved."""
	try:
		return resolve_site_spec_file(app.name)
	except Exception as exc:
		console.warn(
			f"Cannot locate the site folder ({type(exc).__name__}: {exc}); "
			"the contract will not be published for /swagger."
		)
		return None


def default_api_folder(app: AppPaths) -> str | None:
	candidate = app.package / "api"
	return f"{app.package.name}/api" if candidate.is_dir() else None


def _display(path: Path) -> str:
	try:
		return path.relative_to(bench_path()).as_posix()
	except ValueError:
		return str(path)


def require_option(value: str | None, label: str, option: str, default: str | None = None) -> str:
	"""Use the option value, else ask for it when a developer is at a terminal."""
	if value:
		return value

	if sys.stdin.isatty() and not os.environ.get("CI"):
		return click.prompt(label, default=default) if default else click.prompt(label)

	raise click.UsageError(f"Missing required option {option}. Pass it on the command line.")
