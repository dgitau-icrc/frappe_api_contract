"""Short Markdown API warning reports built from oasdiff's structured output.

Only changes that matter to a consumer are reported, and all of them are warnings:
oasdiff's ``ERR`` and ``WARN`` levels, never the informational ``INFO`` ones. A renamed
field is one warning, not a removal plus an addition. The saved report is one Markdown
file; nothing here fails a command or a CI job.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from frappe_api_contract.exceptions import ContractError

ARTIFACT_NAME = "api-contract-report"
WARNING_SEVERITY = "WARN"
LEVELS = {3: "ERR", 2: "WARN", 1: "INFO"}
WARNING_LEVEL = 2

ADVISORY = (
	"These warnings are advisory and do not fail CI. A report without warnings is not proof "
	"that the API is backward compatible."
)
BREAKING_MEANING = "Breaking: a consumer that relies on the previous contract can fail."
POTENTIAL_MEANING = "Potentially breaking: a consumer may rely on the previous contract."
RENAME_COMMENT = "Renaming a field breaks consumers that still use the old name."

# Two names are close when a couple of characters differ, or when one continues the other
# (``image`` → ``imagesssk``). Shorter names only match by distance, so ``id`` and ``uid``
# stay apart.
RENAME_EDIT_DISTANCE = 2
RENAME_PREFIX_LENGTH = 4

# oasdiff checks that describe a removed or added field, paired into one rename when their
# names are close enough: one warning for a rename instead of a removal plus an addition.
RENAME_REMOVALS = {
	"request-property-removed": ("property", "request"),
	"request-parameter-removed": ("parameter", "request"),
	"response-optional-property-removed": ("property", "response"),
	"response-required-property-removed": ("property", "response"),
}
RENAME_ADDITIONS = {
	"new-optional-request-property": ("property", "request"),
	"new-required-request-property": ("property", "request"),
	"new-required-request-property-with-default": ("property", "request"),
	"new-optional-request-parameter": ("parameter", "request"),
	"new-required-request-parameter": ("parameter", "request"),
	"response-optional-property-added": ("property", "response"),
	"response-required-property-added": ("property", "response"),
}


@dataclass(frozen=True)
class Finding:
	"""One warning: a change a consumer of the API has to know about."""

	check: str
	text: str
	method: str
	path: str
	operation_id: str
	section: str
	breaking: bool = False
	comment: str = ""
	oasdiff_severity: str = WARNING_SEVERITY

	@property
	def endpoint(self) -> str:
		return " ".join(part for part in (self.method, self.path) if part)

	@property
	def kind(self) -> str:
		return "breaking" if self.breaking else "potential"

	@property
	def explanation(self) -> str:
		return self.comment or (BREAKING_MEANING if self.breaking else POTENTIAL_MEANING)


@dataclass(frozen=True)
class Comparison:
	"""What was compared, against what, and the warnings it produced."""

	app: str
	api_folder: str
	base_revision: str
	base_commit: str
	current_revision: str
	timestamp: str
	oasdiff_version: str
	findings: tuple[Finding, ...] = ()

	@property
	def warnings(self) -> int:
		return len(self.findings)

	@property
	def breaking(self) -> int:
		return sum(1 for finding in self.findings if finding.breaking)

	@property
	def potential(self) -> int:
		return self.warnings - self.breaking

	@property
	def counts(self) -> dict[str, int]:
		return {"warnings": self.warnings, "breaking": self.breaking, "potential": self.potential}

	@property
	def result(self) -> str:
		if not self.findings:
			return "Completed — no warnings"
		detail = f"{self.breaking} breaking, {self.potential} potential"
		return f"Completed — {_plural(self.warnings, 'warning')} ({detail})"


@dataclass
class _Change:
	"""A parsed oasdiff changelog entry, before renames are merged."""

	change_id: str
	text: str
	level: int
	path: str
	method: str
	operation_id: str
	section: str
	comment: str
	name: str
	kind: str
	scope: str
	renamed: bool = False


def timestamp() -> str:
	"""The comparison time, in UTC, for the report."""
	return datetime.now(UTC).isoformat(timespec="seconds")


def findings(changelog: str) -> tuple[Finding, ...]:
	"""Parse oasdiff's JSON changelog into warnings: ERR and WARN, renames merged."""
	try:
		changes = json.loads(changelog)
	except ValueError as exc:
		raise ContractError(f"oasdiff returned an unreadable changelog: {exc}") from exc
	if not isinstance(changes, list):
		raise ContractError("oasdiff returned an unexpected changelog: expected a list of changes.")

	parsed = [_change(entry) for entry in changes if isinstance(entry, dict)]
	return tuple(sorted((_finding(item) for item in _merge_renames(parsed)), key=_order))


def _change(entry: dict) -> _Change:
	change_id = str(entry.get("id") or "")
	kind, scope = RENAME_REMOVALS.get(change_id) or RENAME_ADDITIONS.get(change_id) or ("", "")
	text = str(entry.get("text") or "")
	return _Change(
		change_id=change_id,
		text=text,
		level=int(entry.get("level") or 0),
		path=str(entry.get("path") or ""),
		method=str(entry.get("operation") or "").upper(),
		operation_id=str(entry.get("operationId") or ""),
		section=str(entry.get("section") or ""),
		comment=str(entry.get("comment") or ""),
		name=_field_name(text, kind),
		kind=kind,
		scope=scope,
	)


def _merge_renames(changes: list[_Change]) -> list[_Change]:
	"""Turn a removed field and its added replacement into a single rename warning."""
	additions: dict[tuple[str, str, str, str], list[_Change]] = {}
	for change in changes:
		if change.kind and change.change_id in RENAME_ADDITIONS:
			additions.setdefault(_rename_key(change), []).append(change)

	# Pair first, then emit: oasdiff may list the addition before the removal it replaces.
	consumed: set[int] = set()
	renames: dict[int, _Change] = {}
	for change in changes:
		if change.kind and change.change_id in RENAME_REMOVALS:
			candidates = additions.get(_rename_key(change), [])
			chosen = _rename_candidate(change, candidates, consumed)
			if chosen is not None:
				group = _rename_group(chosen, candidates, consumed)
				consumed.update(id(item) for item in group)
				renames[id(change)] = _renamed(change, chosen, group)

	merged: list[_Change] = []
	for change in changes:
		if id(change) in renames:
			merged.append(renames[id(change)])
		elif id(change) not in consumed:
			merged.append(change)

	return [change for change in merged if change.renamed or change.level >= WARNING_LEVEL]


def _rename_key(change: _Change) -> tuple[str, str, str, str]:
	return (change.path, change.method, change.kind, change.scope)


def _rename_candidate(removal: _Change, additions: list[_Change], consumed: set[int]) -> _Change | None:
	candidates = [
		addition
		for addition in additions
		if id(addition) not in consumed and _similar(removal.name, addition.name)
	]
	return min(candidates, key=lambda item: _distance(removal.name, item.name), default=None)


def _rename_group(chosen: _Change, additions: list[_Change], consumed: set[int]) -> list[_Change]:
	"""The chosen addition plus any duplicate oasdiff reported for the same new name.

	A rename can be reported more than once (an optional and a required addition, for
	example, when ``additionalProperties: false`` makes one of them breaking). They are one
	change and must not leave a second warning behind.
	"""
	name = chosen.name.lower()
	return [
		addition for addition in additions if id(addition) not in consumed and addition.name.lower() == name
	]


def _renamed(removal: _Change, addition: _Change, group: list[_Change]) -> _Change:
	"""One rename warning, as severe as the most severe change it replaces."""
	level = max([WARNING_LEVEL, removal.level, *(item.level for item in group)])
	comment = RENAME_COMMENT
	extra = next((item.comment for item in group if item.comment), "")
	if extra:
		comment = f"{comment} {extra}"

	return _Change(
		change_id=f"renamed-{removal.scope}-{removal.kind}",
		text=(f"renamed the {removal.scope} {removal.kind} `{removal.name}` to `{addition.name}`"),
		level=level,
		path=removal.path,
		method=removal.method,
		operation_id=removal.operation_id,
		section=removal.section,
		comment=comment,
		name=addition.name,
		kind=removal.kind,
		scope=removal.scope,
		renamed=True,
	)


def _finding(change: _Change) -> Finding:
	return Finding(
		check=change.change_id,
		text=change.text,
		method=change.method,
		path=change.path,
		operation_id=change.operation_id,
		section=change.section,
		breaking=change.level > WARNING_LEVEL,
		comment=change.comment,
		oasdiff_severity=LEVELS.get(change.level, WARNING_SEVERITY),
	)


def _field_name(text: str, kind: str) -> str:
	"""The field name oasdiff quoted in the change, used only to recognise a rename."""
	tokens = re.findall(r"`([^`]+)`", text)
	if not tokens:
		return ""
	return tokens[-1] if kind == "parameter" else tokens[0]


def _similar(first: str, second: str) -> bool:
	"""Whether two field names describe the same renamed field."""
	first, second = first.lower(), second.lower()
	if first == second or min(len(first), len(second)) < 3:
		return False
	if _close_names(first, second):
		return True

	# The same field one level down keeps the path tokens; only the leaf changes. Comparing
	# tokens lets a short or heavily edited leaf still count (``image`` → ``imagesssk``).
	first_tokens, second_tokens = _tokens(first), _tokens(second)
	if len(first_tokens) != len(second_tokens) or len(first_tokens) < 2:
		return False
	differing = [
		(left, right) for left, right in zip(first_tokens, second_tokens, strict=True) if left != right
	]
	return len(differing) == 1 and _close_names(*differing[0])


def _close_names(first: str, second: str) -> bool:
	if 0 < _distance(first, second) <= RENAME_EDIT_DISTANCE:
		return True

	shorter, longer = sorted((first, second), key=len)
	if len(shorter) < RENAME_PREFIX_LENGTH or not longer.startswith(shorter):
		return False
	return len(longer) - len(shorter) <= max(RENAME_PREFIX_LENGTH, len(shorter))


def _tokens(name: str) -> list[str]:
	return [token for token in re.split(r"[^a-z0-9]+", name) if token]


def _distance(first: str, second: str) -> int:
	"""Levenshtein distance: how many characters a rename changes."""
	previous = list(range(len(second) + 1))
	for index, left in enumerate(first, start=1):
		current = [index]
		for offset, right in enumerate(second, start=1):
			current.append(
				min(
					previous[offset] + 1,
					current[offset - 1] + 1,
					previous[offset - 1] + (left != right),
				)
			)
		previous = current
	return previous[-1]


def _order(finding: Finding) -> tuple[int, str, str, str]:
	return (0 if finding.breaking else 1, finding.path, finding.method, finding.check)


def _plural(count: int, word: str) -> str:
	return f"{count} {word}" if count == 1 else f"{count} {word}s"


def render_markdown(comparison: Comparison) -> str:
	"""The short Markdown report: only warnings, also used for the GitHub job summary."""
	lines = [
		"# API Warnings",
		"",
		f"**Application:** `{comparison.app}`",
		(
			f"**Comparison:** `{comparison.base_revision}` ({_short(comparison.base_commit)})"
			f" → {comparison.current_revision}"
		),
		f"**API folder:** `{comparison.api_folder}`",
		f"**Compared at:** {comparison.timestamp}",
		f"**oasdiff:** {comparison.oasdiff_version}",
		f"**Result:** {comparison.result}",
		"",
		f"> {ADVISORY}",
		"",
	]

	if not comparison.findings:
		lines += ["No warnings reported.", ""]
	else:
		lines += [
			f"- **{finding.kind}** `{finding.endpoint}` — {finding.text}"
			+ (f"  \n  {finding.explanation}" if finding.comment else "")
			for finding in comparison.findings
		]
		lines.append("")

	lines.append(_footer(comparison))
	return "\n".join(lines)


def write_changelog(path: Path, comparison: Comparison) -> Path:
	"""Write the run's report: one Markdown file at ``path``."""
	try:
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_text(render_markdown(comparison), encoding="utf-8")
	except OSError as exc:
		raise ContractError(f"Cannot write the API changelog to {path}: {exc}") from exc

	return path


def write_summary(target: Path, comparison: Comparison) -> None:
	"""Append the Markdown report to ``target``, as GitHub Actions expects."""
	try:
		target.parent.mkdir(parents=True, exist_ok=True)
		with target.open("a", encoding="utf-8") as handle:
			handle.write(render_markdown(comparison).rstrip() + "\n\n")
	except OSError as exc:
		raise ContractError(f"Cannot write the API warning summary to {target}: {exc}") from exc


def _short(commit: str) -> str:
	return commit[:12]


def _footer_text(comparison: Comparison) -> str:
	return (
		f"{comparison.app} · base {_short(comparison.base_commit)} · {comparison.timestamp} · "
		f"advisory warnings, they do not block CI. Full report artifact: {ARTIFACT_NAME}."
	)


def _footer(comparison: Comparison) -> str:
	return f"---\n\n{_footer_text(comparison)}"
