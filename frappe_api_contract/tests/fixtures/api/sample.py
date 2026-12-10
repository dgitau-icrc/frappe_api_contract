"""Sample API used by the CI smoke test of the generate-api-contract command."""

from __future__ import annotations

from typing import Literal, TypedDict

import frappe


class Item(TypedDict):
	"""A stored item."""

	name: str
	quantity: int


@frappe.whitelist()
def list_items(limit: int = 20, status: Literal["open", "closed"] = "open") -> list[Item]:
	"""List items."""
	return []


@frappe.whitelist(methods=["POST"], allow_guest=True)
def create_item(name: str, quantity: int = 1) -> Item:
	"""Create an item."""
	return {"name": name, "quantity": quantity}
