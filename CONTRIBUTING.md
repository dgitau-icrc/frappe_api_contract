<!-- markdownlint-disable MD013 -->

# Contributing

Thanks for helping. This app is a developer tool: two bench commands and a read-only
`/swagger` page. Changes must keep it dependency-free on the Python side and must never write
into an application repository unless the user asked for it.

## Local setup

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app https://github.com/icrc/frappe_api_contract --branch develop
bench install-app frappe_api_contract
cd apps/frappe_api_contract && yarn install
```

Python 3.14 (the bench env), Node and yarn are all you need.

## Try a change

```bash
bench --site dev.localhost generate-api-contract \
  --app <app> --api-folder <package>/api --frontend-folder <frontend>
bench --site dev.localhost compare-api-contract \
  --app <app> --api-folder <package>/api --frontend-folder <frontend> --revision HEAD
```

`/swagger` shows the published contract. After editing the page, run
`yarn build:swagger` if you want the bundled assets instead of the CDN.

## Tests

```bash
bench --site test_site run-tests --app frappe_api_contract
python -m unittest discover -s frappe_api_contract/tests -t .   # standalone
```

The suite is database-free: `tests/support.py` installs a small `frappe` stub when the
framework is not importable. New behaviour needs a test; keep new fixtures in
`tests/support.py` (for example `ApiPackage(..., extra={...})` for DocType controllers).

## Linting and formatting

```bash
ruff check .
ruff format --check .
pre-commit run --files <changed files>
```

The repository's pre-commit hooks are the required check: Ruff for Python, prettier and ESLint
for JavaScript. Fix issues in your change; do not edit the configuration to silence them.

## Change checklist

- Regenerate what your change affects and commit the result:
  `generate-api-contract ... --frontend-folder <frontend>`.
- Prove the committed declarations are current: the same command with `--check`, or
  `compare-api-contract --frontend-folder <frontend> --revision HEAD`.
- Keep the OpenAPI output deterministic: no timestamps, absolute paths or runtime ids.
- Update the docs when a command, option, output or page behaviour changes.
- Do not introduce Python dependencies; the app uses the framework and the standard library.

## Commits

Conventional Commits, lowercase, no scope:

```text
feat: add example values to request bodies

- Derive request examples from defaults and annotations
- Document controller method arguments
```

Do not commit generated site files (`sites/<site>/openapi`) and do not commit Swagger UI build
output (`public/dist`).

## Documentation map

| Document | Purpose |
| -------- | ------- |
| [README.md](README.md) | Overview, installation, generation, comparison, tests. |
| [docs/commands.md](docs/commands.md) | Command reference and exit codes. |
| [docs/generation.md](docs/generation.md) | Discovery, OpenAPI shape, annotations, TypeScript. |
| [docs/swagger.md](docs/swagger.md) | The `/swagger` page. |
| [docs/ci.md](docs/ci.md) | Validation workflows. |

## Reporting

- Bugs and feature requests: open a GitHub issue ([SUPPORT.md](SUPPORT.md)).
- Vulnerabilities: follow [SECURITY.md](SECURITY.md), not a public issue.
