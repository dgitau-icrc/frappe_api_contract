from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils.console import Console

CLI_PATH = Path("node_modules") / ".bin" / "openapi-typescript"
SCRIPT_PATH = Path("node_modules") / "openapi-typescript" / "bin" / "cli.js"


def tool_root() -> Path:
	"""This application's own root: it owns the openapi-typescript installation."""
	return Path(__file__).resolve().parents[2]


def generate_declarations(spec_file: Path, output_file: Path, console: Console) -> None:
	"""Run this app's openapi-typescript against ``spec_file`` and write ``output_file``."""
	command = [*_cli_command(), str(spec_file), "--output", str(output_file)]
	console.detail(f"Running {' '.join(command)}")
	output_file.parent.mkdir(parents=True, exist_ok=True)

	try:
		result = subprocess.run(command, capture_output=True, text=True, check=False)
	except OSError as exc:
		raise ContractError(f"Failed to run openapi-typescript: {exc}") from exc

	if result.returncode != 0:
		report = (result.stderr or result.stdout).strip()
		raise ContractError(f"openapi-typescript failed with exit code {result.returncode}:\n{report}")
	if not output_file.is_file():
		raise ContractError(f"openapi-typescript did not write {output_file}")

	for line in (result.stdout or "").strip().splitlines():
		console.detail(line)


def _cli_command() -> list[str]:
	root = tool_root()
	binary = root / CLI_PATH
	if binary.is_file():
		return [str(binary)]

	script = root / SCRIPT_PATH
	if script.is_file():
		node = shutil.which("node")
		if not node:
			raise ContractError("Node.js ('node') was not found in PATH; openapi-typescript requires it.")
		return [node, str(script)]

	raise ContractError(
		f"openapi-typescript is not installed for frappe_api_contract.\nRun `yarn install` in {root}."
	)
