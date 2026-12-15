"""Render www/swagger.html with an empty context and syntax-check its inline script.

The template is a page for a site, so a bench is not needed to check that its
Jinja renders and that the JavaScript the page carries still parses. Run from
the repository root, with Node on PATH:

    python .github/scripts/check-swagger-page.py
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from jinja2 import ChainableUndefined, Environment

SOURCE = Path("frappe_api_contract/www/swagger.html")
INLINE_SCRIPT = re.compile(r"<script>\s*(.*?)</script>", re.DOTALL)


def main() -> int:
	if not SOURCE.is_file():
		print(f"{SOURCE} not found: run this from the repository root", file=sys.stderr)
		return 1

	environment = Environment(autoescape=False, undefined=ChainableUndefined)
	rendered = environment.from_string(SOURCE.read_text("utf-8")).render()
	matched = INLINE_SCRIPT.search(rendered)
	if not matched:
		print("no inline script found in the page", file=sys.stderr)
		return 1

	handle, name = tempfile.mkstemp(suffix=".js")
	path = Path(name)

	try:
		with os.fdopen(handle, "w", encoding="utf-8") as script:
			script.write(matched.group(1))
		result = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, check=False)
	except OSError as exc:
		print(f"cannot run node: {exc}", file=sys.stderr)
		return 1
	finally:
		path.unlink(missing_ok=True)

	if result.returncode != 0:
		print(f"inline script does not parse:\n{result.stderr}", file=sys.stderr)
		return result.returncode

	print("swagger page: rendered, inline script parses")
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
