from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from frappe_api_contract.exceptions import ContractError

INSTALL_HINT = (
	"oasdiff was not found. Install it with `go install github.com/oasdiff/oasdiff@latest`, "
	"download a release from https://github.com/oasdiff/oasdiff/releases, or run it with "
	"`docker run --rm -t -v $(pwd):/specs tufin/oasdiff`, then make sure it is on PATH."
)


def run_breaking_change_check(baseline: Path, revision: Path, fail_on: str = "ERR") -> tuple[bool, str]:
	"""Compare a committed baseline with a freshly generated specification.

	Returns ``(has_breaking_changes, report)``.
	"""
	binary = shutil.which("oasdiff")
	if not binary:
		raise ContractError(INSTALL_HINT)

	command = [binary, "breaking", str(baseline), str(revision), "--fail-on", fail_on]
	try:
		result = subprocess.run(command, capture_output=True, text=True, check=False)
	except OSError as exc:
		raise ContractError(f"Failed to run oasdiff: {exc}") from exc

	report = f"{result.stdout}{result.stderr}".strip()
	if result.returncode == 0:
		return False, report
	if result.returncode == 1:
		return True, report

	raise ContractError(f"oasdiff failed with exit code {result.returncode}: {report}")
