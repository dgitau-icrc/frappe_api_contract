<!-- markdownlint-disable MD013 -->

# Support

## Where to ask

- **Bug or feature request:** open a GitHub issue on this repository.
- **Question about usage:** open an issue with the `question` label.
- **Security problem:** follow [SECURITY.md](SECURITY.md) instead of opening an issue.

## Before opening an issue

1. Read [README.md](README.md) and the relevant reference:
   [commands](docs/commands.md), [generation](docs/generation.md),
   [`/swagger`](docs/swagger.md), [CI](docs/ci.md).
2. Re-run the command with `--verbose`; the diagnostics usually name the module or parameter.
3. Check that the app is installed on the bench and that Frappe is importable.

## What to include

- Frappe and `frappe_api_contract` versions (`bench version`).
- The exact command, including every option.
- The output with `--verbose`, and the exception if there is one.
- The API module or DocType method involved (a minimal snippet is ideal).
- For `/swagger`: the browser console output and whether the contract appears in
  `sites/<site>/openapi/<app>.json`.
