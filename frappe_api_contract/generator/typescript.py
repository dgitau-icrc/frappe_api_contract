from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from frappe_api_contract.exceptions import ContractError
from frappe_api_contract.utils.console import Console

LOCKFILES = (
	("pnpm-lock.yaml", "pnpm"),
	("bun.lock", "bun"),
	("bun.lockb", "bun"),
	("yarn.lock", "yarn"),
	("package-lock.json", "npm"),
	("npm-shrinkwrap.json", "npm"),
)

INSTALL_COMMANDS = {
	"npm": "npm install --save-dev openapi-typescript",
	"pnpm": "pnpm add --save-dev openapi-typescript",
	"yarn": "yarn add --dev openapi-typescript",
	"bun": "bun add --dev openapi-typescript",
}


@dataclass(frozen=True)
class FrontendProject:
	root: Path
	package_manager: str


def detect_frontend(root: Path) -> FrontendProject:
	for filename, package_manager in LOCKFILES:
		if (root / filename).is_file():
			return FrontendProject(root=root, package_manager=package_manager)
	return FrontendProject(root=root, package_manager="npm")


def generate_declarations(
	project: FrontendProject, spec_file: Path, output_file: Path, console: Console
) -> None:
	"""Run the frontend project's openapi-typescript against ``spec_file``."""
	command = [*_cli_command(project), str(spec_file), "--output", str(output_file)]
	console.detail(f"Running {' '.join(command)} in {project.root}")
	output_file.parent.mkdir(parents=True, exist_ok=True)

	try:
		result = subprocess.run(command, cwd=project.root, capture_output=True, text=True, check=False)
	except OSError as exc:
		raise ContractError(f"Failed to run openapi-typescript: {exc}") from exc

	if result.returncode != 0:
		report = (result.stderr or result.stdout).strip()
		raise ContractError(f"openapi-typescript failed with exit code {result.returncode}:\n{report}")
	if not output_file.is_file():
		raise ContractError(f"openapi-typescript did not write {output_file}")

	for line in (result.stdout or "").strip().splitlines():
		console.detail(line)


def _cli_command(project: FrontendProject) -> list[str]:
	for directory in (project.root, *project.root.parents):
		binary = directory / "node_modules" / ".bin" / "openapi-typescript"
		if binary.is_file():
			return [str(binary)]

		script = directory / "node_modules" / "openapi-typescript" / "bin" / "cli.js"
		if script.is_file():
			node = shutil.which("node")
			if not node:
				raise ContractError("Node.js ('node') was not found in PATH; openapi-typescript requires it.")
			return [node, str(script)]

	install = INSTALL_COMMANDS[project.package_manager]
	raise ContractError(
		f"openapi-typescript is not installed in {project.root} or its workspaces.\n"
		f"Install it in the frontend project with: {install}"
	)
