from __future__ import annotations

import ast
import importlib
import inspect
import json
import typing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils.console import Console

DEFAULT_HTTP_METHODS = ("GET", "POST", "PUT", "DELETE")
OPENAPI_HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
SKIPPED_PARAMETER_NAMES = {"self", "cls"}
SKIPPED_DIRECTORIES = {
	"__pycache__",
	"node_modules",
	"tests",
	"patches",
	"public",
	"templates",
	"translations",
	".git",
	".tox",
	".venv",
}
SKIPPED_FILE_PREFIXES = ("test_",)
DOCTYPE_DIRECTORY = "doctype"


@dataclass(frozen=True)
class Parameter:
	name: str
	annotation: Any
	required: bool
	default: Any = inspect.Parameter.empty


@dataclass(frozen=True)
class ApiEndpoint:
	"""A whitelisted function discovered inside the configured API folder."""

	module: str
	function: str
	http_methods: tuple[str, ...]
	allow_guest: bool
	summary: str
	description: str
	parameters: tuple[Parameter, ...]
	return_annotation: Any

	@property
	def dotted_path(self) -> str:
		return f"{self.module}.{self.function}"


@dataclass(frozen=True)
class ControllerMethod:
	"""A whitelisted DocType controller method, run through ``run_doc_method``."""

	doctype: str
	module: str
	method: str
	http_methods: tuple[str, ...]
	allow_guest: bool
	summary: str
	description: str
	parameters: tuple[Parameter, ...]
	return_annotation: Any

	@property
	def dotted_path(self) -> str:
		return f"{self.module}.{self.method}"


@dataclass(frozen=True)
class DiscoveryResult:
	endpoints: tuple[ApiEndpoint, ...]
	controller_methods: tuple[ControllerMethod, ...]


@dataclass(frozen=True)
class _Candidate:
	name: str
	http_methods: tuple[str, ...]
	allow_guest: bool


@dataclass(frozen=True)
class _ClassCandidate:
	name: str
	doctype: str
	methods: tuple[_Candidate, ...]


@dataclass(frozen=True)
class _ModuleCandidates:
	path: Path
	functions: tuple[_Candidate, ...] = ()
	classes: tuple[_ClassCandidate, ...] = ()


def discover(
	scan_folder: Path,
	app: str,
	console: Console,
	*,
	include_controller_methods: bool = False,
) -> DiscoveryResult:
	"""Discover whitelisted methods in ``scan_folder`` and nowhere else.

	Module-level functions become real endpoints. With ``include_controller_methods`` the
	whitelisted methods of DocType controllers are collected too: they have no URL of their
	own, Frappe runs them through ``run_doc_method``.
	"""
	candidates = _scan_folder(scan_folder, app, console)
	endpoints: list[ApiEndpoint] = []
	controller_methods: list[ControllerMethod] = []
	seen: dict[str, Path] = {}

	for module_name, module_candidates in candidates.items():
		path = module_candidates.path
		if module_candidates.functions:
			for endpoint in _resolve_module(module_name, path, module_candidates.functions, console):
				if endpoint.dotted_path in seen:
					raise ContractError(
						f"Duplicate API '{endpoint.dotted_path}' found in {seen[endpoint.dotted_path]} "
						f"and {path}. Keep one import path per API."
					)
				seen[endpoint.dotted_path] = path
				endpoints.append(endpoint)

		if include_controller_methods and module_candidates.classes:
			controller_methods.extend(
				_resolve_controller_methods(module_name, path, module_candidates.classes, console)
			)

	if not endpoints and not controller_methods:
		raise ContractError(
			f"No whitelisted APIs found in {scan_folder}. Decorate the functions to document "
			"with @frappe.whitelist() and pass the directory that contains them."
		)

	return DiscoveryResult(
		endpoints=tuple(sorted(endpoints, key=lambda endpoint: endpoint.dotted_path)),
		controller_methods=tuple(
			sorted(controller_methods, key=lambda method: (method.doctype, method.method))
		),
	)


def discover_endpoints(
	api_folder: Path, app: str, console: Console, *, include_controller_methods: bool = False
) -> list[ApiEndpoint]:
	"""The module-level endpoints of ``api_folder``; kept for callers that only need them."""
	return list(
		discover(api_folder, app, console, include_controller_methods=include_controller_methods).endpoints
	)


def _scan_folder(folder: Path, app: str, console: Console) -> dict[str, _ModuleCandidates]:
	prefix = api_module_prefix(folder, app)
	found: dict[str, _ModuleCandidates] = {}

	for path in sorted(folder.rglob("*.py")):
		if _skip_file(folder, path):
			continue

		resolved = path.resolve()
		if not resolved.is_relative_to(folder):
			raise ContractError(
				f"Refusing to scan {resolved}: it resolves outside the scanned folder {folder}"
			)

		module_name = _module_name(prefix, folder, path)
		if module_name in found:
			raise ContractError(
				f"Both {found[module_name].path} and {path} map to module '{module_name}'. "
				"Remove the duplicate module file."
			)

		candidates = _whitelisted_candidates(path, console)
		if not candidates.functions and not candidates.classes:
			console.detail(f"No whitelisted functions in {path}")
			continue

		found[module_name] = candidates

	return found


def _skip_file(folder: Path, path: Path) -> bool:
	"""Skip generated, vendored and test modules: they are never part of the contract."""
	if not path.is_file():
		return True
	if path.name.startswith(SKIPPED_FILE_PREFIXES):
		return True
	return any(part in SKIPPED_DIRECTORIES for part in path.relative_to(folder).parts[:-1])


def api_module_prefix(api_folder: Path, app: str) -> str:
	"""The dotted module the API folder itself maps to, e.g. ``ucm.api``."""
	parts: list[str] = []
	current = api_folder
	while (current / "__init__.py").is_file() and current.parent != current:
		parts.insert(0, current.name)
		current = current.parent

	if not parts:
		raise ContractError(
			f"API folder {api_folder} is not an importable Python package. "
			"Add __init__.py files from the folder up to the application package root."
		)

	if parts[0] != app:
		raise ContractError(
			f"API folder {api_folder} resolves to module '{'.'.join(parts)}', which is not inside "
			f"the '{app}' package. Point --api-folder inside apps/{app}/{app}."
		)

	return ".".join(parts)


def _module_name(prefix: str, api_folder: Path, path: Path) -> str:
	relative = path.relative_to(api_folder)
	parts = list(relative.parts)
	parts[-1] = path.stem
	if parts[-1] == "__init__":
		parts.pop()
	if not parts:
		return prefix
	return ".".join([prefix, *parts])


def _whitelisted_candidates(path: Path, console: Console) -> _ModuleCandidates:
	"""Whitelisted module-level functions, and the methods of DocType controllers."""
	try:
		tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
	except (SyntaxError, UnicodeDecodeError) as exc:
		raise ContractError(f"Cannot parse {path}: {exc}") from exc

	frappe_aliases, whitelist_aliases = _whitelist_imports(tree)
	functions: list[_Candidate] = []
	classes: list[_ClassCandidate] = []

	for node in tree.body:
		if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
			candidate = _candidate(node, path, frappe_aliases, whitelist_aliases, console)
			if candidate:
				functions.append(candidate)
		elif isinstance(node, ast.ClassDef):
			classes.extend(_class_candidates(node, path, frappe_aliases, whitelist_aliases, console) or [])

	return _ModuleCandidates(path=path, functions=tuple(functions), classes=tuple(classes))


def _candidate(
	node: ast.FunctionDef | ast.AsyncFunctionDef,
	path: Path,
	frappe_aliases: set[str],
	whitelist_aliases: set[str],
	console: Console,
) -> _Candidate | None:
	for decorator in node.decorator_list:
		if _is_whitelist_decorator(decorator, frappe_aliases, whitelist_aliases):
			methods, allow_guest = _decorator_options(decorator, path, node.name, console)
			return _Candidate(node.name, methods, allow_guest)
	return None


def _class_candidates(
	node: ast.ClassDef,
	path: Path,
	frappe_aliases: set[str],
	whitelist_aliases: set[str],
	console: Console,
) -> list[_ClassCandidate]:
	"""A DocType controller's whitelisted methods, if this module is a controller."""
	methods = tuple(
		candidate
		for child in node.body
		if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
		if (candidate := _candidate(child, path, frappe_aliases, whitelist_aliases, console))
	)
	if not methods:
		return []

	doctype = _doctype_name(path)
	if doctype is None:
		console.detail(
			f"{path}: whitelisted methods of class '{node.name}' are not documented; "
			"only DocType controller methods are reachable through run_doc_method"
		)
		return []

	return [_ClassCandidate(node.name, doctype, methods)]


def _doctype_name(path: Path) -> str | None:
	"""The DocType a controller module belongs to, e.g. ``.../doctype/task/task.py``."""
	folder = path.parent
	if folder.parent.name != DOCTYPE_DIRECTORY or path.stem != folder.name:
		return None

	meta = folder / f"{folder.name}.json"
	try:
		name = json.loads(meta.read_text(encoding="utf-8")).get("name")
	except OSError, ValueError:
		name = None

	return str(name) if name else folder.name.replace("_", " ").title()


def _whitelist_imports(tree: ast.Module) -> tuple[set[str], set[str]]:
	"""Collect local names bound to ``frappe`` and to ``frappe.whitelist``."""
	frappe_aliases = {"frappe"}
	whitelist_aliases = set()

	for node in ast.walk(tree):
		if isinstance(node, ast.Import):
			for alias in node.names:
				if alias.name == "frappe":
					frappe_aliases.add(alias.asname or alias.name)
		elif isinstance(node, ast.ImportFrom) and node.module == "frappe":
			for alias in node.names:
				if alias.name == "whitelist":
					whitelist_aliases.add(alias.asname or alias.name)

	return frappe_aliases, whitelist_aliases


def _is_whitelist_decorator(
	decorator: ast.expr, frappe_aliases: set[str], whitelist_aliases: set[str]
) -> bool:
	target = decorator.func if isinstance(decorator, ast.Call) else decorator

	if isinstance(target, ast.Attribute):
		return (
			target.attr == "whitelist"
			and isinstance(target.value, ast.Name)
			and target.value.id in frappe_aliases
		)

	return isinstance(target, ast.Name) and target.id in whitelist_aliases


def _decorator_options(
	decorator: ast.expr, path: Path, function: str, console: Console
) -> tuple[tuple[str, ...], bool]:
	"""Read ``methods=`` and ``allow_guest=`` from a whitelist decorator."""
	if not isinstance(decorator, ast.Call):
		return DEFAULT_HTTP_METHODS, False

	methods = DEFAULT_HTTP_METHODS
	allow_guest = False

	for keyword in decorator.keywords:
		if keyword.arg == "methods":
			declared = _http_methods(keyword.value)
			if declared:
				methods = declared
			else:
				console.detail(
					f"{path}:{function}: methods= is not a literal, assuming {DEFAULT_HTTP_METHODS}"
				)
		elif keyword.arg == "allow_guest":
			allow_guest = isinstance(keyword.value, ast.Constant) and keyword.value.value is True

	return methods, allow_guest


def _http_methods(node: ast.expr) -> tuple[str, ...]:
	if isinstance(node, ast.Constant) and isinstance(node.value, str):
		values = [node.value]
	elif isinstance(node, (ast.List, ast.Tuple, ast.Set)):
		values = [
			item.value for item in node.elts if isinstance(item, ast.Constant) and isinstance(item.value, str)
		]
	else:
		return ()

	methods = []
	for value in values:
		method = value.upper()
		if method in OPENAPI_HTTP_METHODS and method not in methods:
			methods.append(method)
	return tuple(methods)


def _resolve_module(
	module_name: str, path: Path, candidates: tuple[_Candidate, ...], console: Console
) -> list[ApiEndpoint]:
	"""Import a module and turn its whitelisted candidates into endpoints."""
	module = _import_module(module_name, path)
	endpoints = []

	for candidate in candidates:
		function = _registered_function(module, candidate, module_name, path, console)
		if function is None:
			continue
		described = _describe(function, candidate, console)
		endpoints.append(
			ApiEndpoint(
				module=module_name,
				function=candidate.name,
				http_methods=described["http_methods"],
				allow_guest=described["allow_guest"],
				summary=described["summary"],
				description=described["description"],
				parameters=described["parameters"],
				return_annotation=described["return_annotation"],
			)
		)

	return endpoints


def _resolve_controller_methods(
	module_name: str, path: Path, classes: tuple[_ClassCandidate, ...], console: Console
) -> list[ControllerMethod]:
	"""Import a DocType controller and describe each whitelisted method it exposes."""
	module = _import_module(module_name, path)
	controller_methods = []

	for class_candidate in classes:
		controller = getattr(module, class_candidate.name, None)
		if controller is None:
			raise ContractError(
				f"'{module_name}.{class_candidate.name}' is not defined after importing {path}"
			)

		for candidate in class_candidate.methods:
			function = _registered_function(
				controller, candidate, f"{module_name}.{class_candidate.name}", path, console
			)
			if function is None:
				continue
			described = _describe(function, candidate, console)
			controller_methods.append(
				ControllerMethod(
					doctype=class_candidate.doctype,
					module=module_name,
					method=candidate.name,
					http_methods=described["http_methods"],
					allow_guest=described["allow_guest"],
					summary=described["summary"],
					description=described["description"],
					parameters=described["parameters"],
					return_annotation=described["return_annotation"],
				)
			)

	return controller_methods


def _import_module(module_name: str, path: Path) -> Any:
	try:
		return importlib.import_module(module_name)
	except Exception as exc:
		raise ContractError(
			f"Failed to import API module '{module_name}' ({path}): {type(exc).__name__}: {exc}"
		) from exc


def _registered_function(
	namespace: Any, candidate: _Candidate, label: str, path: Path, console: Console
) -> Any | None:
	"""The attribute named by the candidate, when Frappe registered it as whitelisted."""
	import frappe

	function = getattr(namespace, candidate.name, None)
	if function is None:
		raise ContractError(f"'{label}.{candidate.name}' is not defined after importing {path}")

	if function not in frappe.whitelisted:
		console.detail(f"Skipping {label}.{candidate.name}: not registered by frappe.whitelist")
		return None

	return function


def _describe(function: Any, candidate: _Candidate, console: Console) -> dict[str, Any]:
	"""The framework metadata and signature of a whitelisted callable."""
	import frappe

	target = inspect.unwrap(function)
	hints = _type_hints(target, console)
	declared = frappe.allowed_http_methods_for_whitelisted_func.get(function) or candidate.http_methods
	if isinstance(declared, str):
		declared = [declared]

	return {
		"http_methods": tuple(
			method.upper()
			for method in declared
			if isinstance(method, str) and method.upper() in OPENAPI_HTTP_METHODS
		),
		"allow_guest": function in frappe.guest_methods,
		"summary": _summary(target),
		"description": inspect.cleandoc(target.__doc__ or ""),
		"parameters": _parameters(target, hints, console),
		"return_annotation": hints.get("return", inspect.Parameter.empty),
	}


def _type_hints(function: Any, console: Console) -> dict[str, Any]:
	try:
		return typing.get_type_hints(function, include_extras=True)
	except Exception as exc:
		console.warn(
			f"Could not resolve annotations of '{function.__module__}.{function.__qualname__}' ({exc}); "
			"they are documented as open objects."
		)
		return dict(getattr(function, "__annotations__", {}))


def _parameters(function: Any, hints: dict[str, Any], console: Console) -> tuple[Parameter, ...]:
	signature = inspect.signature(function)
	parameters = []

	for parameter in signature.parameters.values():
		if parameter.name in SKIPPED_PARAMETER_NAMES:
			continue
		if parameter.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
			console.warn(
				f"'{function.__module__}.{function.__qualname__}' accepts *{parameter.name}; "
				"variadic arguments are not part of the documented contract."
			)
			continue

		annotation = hints.get(parameter.name, parameter.annotation)
		parameters.append(
			Parameter(
				name=parameter.name,
				annotation=annotation,
				required=parameter.default is inspect.Parameter.empty,
				default=parameter.default,
			)
		)

	return tuple(parameters)


def _summary(function: Any) -> str:
	doc = inspect.cleandoc(function.__doc__ or "")
	if doc:
		return doc.splitlines()[0].strip()
	return function.__name__.replace("_", " ").capitalize()
