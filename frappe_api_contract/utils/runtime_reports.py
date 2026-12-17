"""Reports for the runtime contract tests that Schemathesis runs.

The result is built from Schemathesis' own JSON report, so the counts and the contract
violations come from the tool rather than from parsing its terminal output. The reports
never contain the authentication header: the caller redacts the captured texts first.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from pathlib import Path

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils.schemathesis import REDACTED, redact

SAFETY_NOTICE = (
	"Schemathesis sends generated requests, including requests that create, modify or delete "
	"records. Run it only against a disposable test site, never against production."
)
REPRODUCTION_NOTICE = (
	"The authentication header is intentionally not shown. Pass it again with --auth-header "
	"when reproducing the run."
)
GENERATED_SPEC_NOTICE = (
	"The generated specification is a temporary copy: write it once with "
	"`bench generate-api-contract --app <app> --spec-file openapi.json` to replay the command as printed."
)


@dataclass(frozen=True)
class Violation:
	"""One kind of contract violation Schemathesis reported, with the operations it hit."""

	type: str
	title: str
	severity: str
	count: int
	operations: tuple[str, ...]

	@property
	def endpoints(self) -> str:
		return ", ".join(f"`{operation}`" for operation in self.operations) or "unknown operation"


@dataclass(frozen=True)
class RuntimeResult:
	"""What was tested, where, and what the run found."""

	target_url: str
	app: str
	api_folder: str
	specification: str
	spec_origin: str
	operations: int
	passed: int
	failed: int
	site: str = ""
	auth_mode: str = ""
	user: str = ""
	violations: tuple[Violation, ...] = ()
	errors: tuple[str, ...] = ()
	duration: float = 0.0
	exit_code: int = 0
	timestamp: str = ""
	schemathesis_version: str = ""
	seed: str = ""
	command: str = ""

	@property
	def ok(self) -> bool:
		return self.exit_code == 0 and not self.violations and not self.errors

	@property
	def failed_endpoints(self) -> tuple[str, ...]:
		return tuple(
			sorted({operation for violation in self.violations for operation in violation.operations})
		)

	@property
	def outcome(self) -> str:
		if self.ok:
			return "Passed"
		if self.errors:
			return f"Execution error — {_plural(len(self.errors), 'error')}"
		return (
			f"Failed — {_plural(self.failed, 'failed check')} across "
			f"{_plural(len(self.failed_endpoints), 'operation')}"
		)

	def sanitized(self, secrets: str | tuple[str, ...] | None) -> RuntimeResult:
		"""The same result with the credentials replaced everywhere."""
		if not secrets:
			return self
		values = (secrets,) if isinstance(secrets, str) else tuple(secrets)

		def clean(text: str) -> str:
			return redact(text, values)

		return replace(
			self,
			violations=tuple(
				replace(
					violation,
					title=clean(violation.title),
					operations=tuple(clean(operation) for operation in violation.operations),
				)
				for violation in self.violations
			),
			errors=tuple(clean(error) for error in self.errors),
			command=clean(self.command),
			specification=clean(self.specification),
		)


def violations(document: dict) -> tuple[Violation, ...]:
	"""The contract violations of a Schemathesis report, most frequent first."""
	found: list[Violation] = []
	for entry in document.get("failures") or []:
		if not isinstance(entry, dict):
			continue
		found.append(
			Violation(
				type=str(entry.get("type") or "failure"),
				title=str(entry.get("title") or ""),
				severity=str(entry.get("severity") or ""),
				count=_count(entry.get("count"), default=1),
				operations=tuple(str(item) for item in entry.get("operations") or [] if str(item).strip()),
			)
		)

	return tuple(sorted(found, key=lambda item: (-item.count, item.type)))


def errors(document: dict) -> tuple[str, ...]:
	"""The execution errors of a Schemathesis report, which are not contract violations."""
	found: list[str] = []
	for entry in document.get("errors") or []:
		if isinstance(entry, dict):
			text = entry.get("title") or entry.get("message") or entry.get("type") or json.dumps(entry)
		else:
			text = entry
		if str(text).strip():
			found.append(str(text))

	return tuple(found)


def counts(document: dict, fallback_operations: int = 0) -> tuple[int, int, int]:
	"""Operations tested, operations that passed and failed checks, from a report."""
	operations = document.get("operations")
	operations = operations if isinstance(operations, dict) else {}
	tested = _count(operations.get("tested"), default=0) or _count(
		operations.get("selected"), default=fallback_operations
	)
	found = violations(document)
	failed_endpoints = {operation for violation in found for operation in violation.operations}
	failed = sum(violation.count for violation in found) + len(errors(document))
	return tested, max(tested - len(failed_endpoints), 0), failed


def read(path: Path) -> dict:
	"""Read Schemathesis' JSON report, which the caller asked it to write."""
	try:
		document = json.loads(Path(path).read_text(encoding="utf-8"))
	except (OSError, ValueError) as exc:
		raise ContractError(f"Cannot read the Schemathesis report {path}: {exc}") from exc
	if not isinstance(document, dict):
		raise ContractError(f"The Schemathesis report {path} is not a JSON object.")

	return document


def _count(value, default: int) -> int:
	try:
		return int(value)
	except TypeError, ValueError:
		return default


def _plural(count: int, word: str) -> str:
	return f"{count} {word}" if count == 1 else f"{count} {word}s"


def plural(count: int, word: str) -> str:
	return _plural(count, word)


def render_markdown(result: RuntimeResult) -> str:
	"""The Markdown report: what was tested, what passed, what failed and how to reproduce."""
	lines = [
		"# API Runtime Contract Test",
		"",
		f"**Target:** `{result.target_url}`",
		f"**Site:** `{result.site}`" if result.site else "**Site:** —",
		_authentication_line(result),
		f"**Application:** `{result.app}`" if result.app else "**Application:** —",
		f"**API folder:** `{result.api_folder}`" if result.api_folder else "**API folder:** —",
		_specification_line(result),
		f"**Schemathesis:** {result.schemathesis_version or 'unknown version'}",
		f"**Started:** {result.timestamp}",
		f"**Duration:** {result.duration:.1f} s",
		f"**Result:** {result.outcome}",
		"",
		f"**Operations tested:** {result.operations}",
		f"**Checks:** {result.passed} passed, {result.failed} failed",
		"",
		f"> {SAFETY_NOTICE}",
		"",
	]

	lines += _violations_section(result)
	lines += _endpoints_section(result)

	if result.errors:
		lines += ["## Execution errors", ""]
		lines += [f"- {error}" for error in result.errors]
		lines.append("")

	lines += _reproduction_section(result)
	lines.append(_footer(result))
	return "\n".join(lines)


def _authentication_line(result: RuntimeResult) -> str:
	if not result.auth_mode:
		return "**Authentication:** —"
	if result.user:
		return f"**Authentication:** `{result.auth_mode}` as `{result.user}`"
	return f"**Authentication:** `{result.auth_mode}`"


def _specification_line(result: RuntimeResult) -> str:
	if result.spec_origin == "generated":
		return "**Specification:** generated from the application code (`--app`)"
	return f"**Specification:** `{result.specification}` (provided with `--spec-file`)"


def _violations_section(result: RuntimeResult) -> list[str]:
	if not result.violations:
		return ["## Contract violations", "", "No contract violation reported.", ""]

	lines = ["## Contract violations", ""]
	for violation in result.violations:
		severity = f" ({violation.severity})" if violation.severity else ""
		lines.append(
			f"- **{violation.type}**{severity} — {_plural(violation.count, 'failed check')} — "
			f"{violation.title or 'no description'}"
		)
		lines.append(f"  \n  Operations: {violation.endpoints}")
	lines.append("")
	return lines


def _endpoints_section(result: RuntimeResult) -> list[str]:
	if not result.failed_endpoints:
		return []
	return ["## Failed endpoints", "", *[f"- `{endpoint}`" for endpoint in result.failed_endpoints], ""]


def _reproduction_section(result: RuntimeResult) -> list[str]:
	if result.ok:
		return []

	lines = ["## Reproduction", ""]
	if result.seed:
		lines.append(f"**Seed:** {result.seed}")
		lines.append("")
	if result.command:
		lines += ["```bash", result.command, "```", ""]
	if result.spec_origin == "generated":
		lines += [f"> {GENERATED_SPEC_NOTICE}", ""]
	lines += [f"> {REPRODUCTION_NOTICE}", ""]
	return lines


def _footer(result: RuntimeResult) -> str:
	target = result.target_url
	return (
		f"---\n\n{result.app or 'contract'} · {target} · {result.timestamp} · "
		"runtime contract violations fail test-api-contract."
	)


def as_document(result: RuntimeResult) -> dict:
	"""The machine-readable report: the same facts as the Markdown one."""
	return {
		"target_url": result.target_url,
		"site": result.site or None,
		"authentication": {"mode": result.auth_mode or None, "user": result.user or None},
		"app": result.app,
		"api_folder": result.api_folder,
		"specification": {"path": result.specification or None, "origin": result.spec_origin},
		"schemathesis": {
			"version": result.schemathesis_version,
			"seed": result.seed,
			"command": result.command,
		},
		"result": {"outcome": result.outcome, "ok": result.ok, "exit_code": result.exit_code},
		"operations": {"tested": result.operations, "passed": result.passed, "failed": result.failed},
		"violations": [
			{
				"type": violation.type,
				"title": violation.title,
				"severity": violation.severity,
				"count": violation.count,
				"operations": list(violation.operations),
			}
			for violation in result.violations
		],
		"failed_endpoints": list(result.failed_endpoints),
		"errors": list(result.errors),
		"duration_seconds": round(result.duration, 3),
		"timestamp": result.timestamp,
	}


def write_markdown(path: Path, result: RuntimeResult) -> Path:
	"""Write the Markdown report at ``path``, creating its folder."""
	try:
		Path(path).parent.mkdir(parents=True, exist_ok=True)
		Path(path).write_text(render_markdown(result), encoding="utf-8")
	except OSError as exc:
		raise ContractError(f"Cannot write the runtime contract report to {path}: {exc}") from exc

	return path


def write_json(path: Path, result: RuntimeResult) -> Path:
	"""Write the machine-readable report at ``path``, creating its folder."""
	try:
		Path(path).parent.mkdir(parents=True, exist_ok=True)
		Path(path).write_text(
			json.dumps(as_document(result), indent=2, sort_keys=True) + "\n", encoding="utf-8"
		)
	except OSError as exc:
		raise ContractError(f"Cannot write the runtime contract JSON report to {path}: {exc}") from exc

	return path


def write_summary(target: Path, result: RuntimeResult) -> None:
	"""Append the Markdown report to ``target``, as GitHub Actions expects."""
	try:
		Path(target).parent.mkdir(parents=True, exist_ok=True)
		with Path(target).open("a", encoding="utf-8") as handle:
			handle.write(render_markdown(result).rstrip() + "\n\n")
	except OSError as exc:
		raise ContractError(f"Cannot write the runtime contract summary to {target}: {exc}") from exc
