from __future__ import annotations

import ast
import importlib
import inspect
import typing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils.console import Console

DEFAULT_HTTP_METHODS = ("GET", "POST", "PUT", "DELETE")
OPENAPI_HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
SKIPPED_PARAMETER_NAMES = {"self", "cls"}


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
class _Candidate:
	name: str
	http_methods: tuple[str, ...]
	allow_guest: bool


def discover_endpoints(api_folder: Path, app: str, console: Console) -> list[ApiEndpoint]:
	"""Discover whitelisted functions in ``api_folder`` and nowhere else."""
	candidates = _scan_folder(api_folder, app, console)
	endpoints: list[ApiEndpoint] = []
	seen: dict[str, Path] = {}

	for module_name, (path, functions) in candidates.items():
		for endpoint in _resolve_module(module_name, path, functions, console):
			if endpoint.dotted_path in seen:
				raise ContractError(
					f"Duplicate API '{endpoint.dotted_path}' found in {seen[endpoint.dotted_path]} "
					f"and {path}. Keep one import path per API."
				)
			seen[endpoint.dotted_path] = path
			endpoints.append(endpoint)

	if not endpoints:
		raise ContractError(
			f"No whitelisted APIs found in {api_folder}. Decorate the functions to document "
			"with @frappe.whitelist() and pass the directory that contains them."
		)

	return sorted(endpoints, key=lambda endpoint: endpoint.dotted_path)


def _scan_folder(api_folder: Path, app: str, console: Console) -> dict[str, tuple[Path, list[_Candidate]]]:
	prefix = api_module_prefix(api_folder, app)
	found: dict[str, tuple[Path, list[_Candidate]]] = {}

	for path in sorted(api_folder.rglob("*.py")):
		if "__pycache__" in path.parts or not path.is_file():
			continue

		resolved = path.resolve()
		if not resolved.is_relative_to(api_folder):
			raise ContractError(
				f"Refusing to scan {resolved}: it resolves outside the API folder {api_folder}"
			)

		module_name = _module_name(prefix, api_folder, path)
		if module_name in found:
			raise ContractError(
				f"Both {found[module_name][0]} and {path} map to module '{module_name}'. "
				"Remove the duplicate module file."
			)

		functions = _whitelisted_functions(path, console)
		if not functions:
			console.detail(f"No whitelisted functions in {path}")
			continue

		found[module_name] = (path, functions)

	return found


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


def _whitelisted_functions(path: Path, console: Console) -> list[_Candidate]:
	try:
		tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
	except (SyntaxError, UnicodeDecodeError) as exc:
		raise ContractError(f"Cannot parse {path}: {exc}") from exc

	frappe_aliases, whitelist_aliases = _whitelist_imports(tree)
	candidates = []

	for node in tree.body:
		if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
			continue
		for decorator in node.decorator_list:
			if _is_whitelist_decorator(decorator, frappe_aliases, whitelist_aliases):
				methods, allow_guest = _decorator_options(decorator, path, node.name, console)
				candidates.append(_Candidate(node.name, methods, allow_guest))
				break

	return candidates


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
	module_name: str, path: Path, candidates: list[_Candidate], console: Console
) -> list[ApiEndpoint]:
	"""Import a module and turn its whitelisted candidates into endpoints."""
	import frappe

	try:
		module = importlib.import_module(module_name)
	except Exception as exc:
		raise ContractError(
			f"Failed to import API module '{module_name}' ({path}): {type(exc).__name__}: {exc}"
		) from exc

	endpoints = []
	for candidate in candidates:
		function = getattr(module, candidate.name, None)
		if function is None:
			raise ContractError(f"'{module_name}.{candidate.name}' is not defined after importing {path}")

		if function not in frappe.whitelisted:
			console.detail(f"Skipping {module_name}.{candidate.name}: not registered by frappe.whitelist")
			continue

		target = inspect.unwrap(function)
		hints = _type_hints(target, console)
		declared = frappe.allowed_http_methods_for_whitelisted_func.get(function) or candidate.http_methods
		if isinstance(declared, str):
			declared = [declared]
		methods = tuple(method.upper() for method in declared if method.upper() in OPENAPI_HTTP_METHODS)
		endpoints.append(
			ApiEndpoint(
				module=module_name,
				function=candidate.name,
				http_methods=methods,
				allow_guest=function in frappe.guest_methods,
				summary=_summary(target),
				description=inspect.cleandoc(target.__doc__ or ""),
				parameters=_parameters(target, hints, console),
				return_annotation=hints.get("return", inspect.Parameter.empty),
			)
		)

	return endpoints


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
