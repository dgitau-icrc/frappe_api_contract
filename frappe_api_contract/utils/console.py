from __future__ import annotations


class Console:
	"""Stdout reporter; details are printed only when verbose output is requested."""

	def __init__(self, verbose: bool = False) -> None:
		self.verbose = verbose

	def info(self, message: str) -> None:
		print(message)

	def detail(self, message: str) -> None:
		if self.verbose:
			print(f"  {message}")

	def warn(self, message: str) -> None:
		print(f"[WARN] {message}")
