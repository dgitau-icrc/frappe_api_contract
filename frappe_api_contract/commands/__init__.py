from frappe_api_contract.commands.compare import compare_api_contract
from frappe_api_contract.commands.generate import generate_api_contract

commands = [
	generate_api_contract,
	compare_api_contract,
]
