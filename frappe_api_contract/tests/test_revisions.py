from __future__ import annotations

import unittest
from pathlib import Path

from frappe_api_contract.generator.revisions import _relative_root
from frappe_api_contract.tests.support import install_frappe_stub

install_frappe_stub()


class RelativeRootTest(unittest.TestCase):
	def test_an_application_inside_the_repository_keeps_its_relative_path(self) -> None:
		self.assertEqual(_relative_root(Path("/bench"), Path("/bench/apps/ucm")), Path("apps/ucm"))
		self.assertEqual(_relative_root(Path("/app"), Path("/app")), Path("."))

	def test_a_repository_outside_the_application_is_its_own_root(self) -> None:
		"""CI points --repository at the checkout while the app is imported from the bench."""
		self.assertEqual(_relative_root(Path("/checkout"), Path("/bench/apps/ucm")), Path("."))


if __name__ == "__main__":
	unittest.main()
