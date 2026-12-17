<!-- markdownlint-disable MD013 -->

# Contributing

Thanks for helping. This app is a developer tool: three bench commands and a read-only
`/swagger` page. Changes must keep it dependency-free on the Python side and must never write
into an application repository unless the user asked for it.

## Local setup

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app https://github.com/icrc/frappe_api_contract --branch develop
cd apps/frappe_api_contract && yarn install
bench --site dev.localhost install-app frappe_api_contract   # only for /swagger
```

Python 3.14 (the bench env), Node and yarn are all you need. The app does not have to be
installed on a site for the commands; only the `/swagger` page needs it.

## Try a change

```bash
bench --site dev.localhost generate-api-contract \
  --app <app> --api-folder <package>/api --frontend-folder <frontend>
./scripts/compare-api-contract.sh --app <app> --api-folder <package>/api --report
bench --site dev.localhost test-api-contract \
  --app <app> --api-folder <package>/api --dry-run
```

`compare-api-contract` generates the contract from the code at `--revision` (the branch the
checkout tracks by default, `git status` names it) and lists the warnings against the working
tree. Its warnings are advisory: breaking changes are reported, never enforced, and
informational changes are not part of the short report; a renamed field is one warning, not a
removal plus an addition. `--report` saves a new `<run>.md` per run under
`api-contract/reports` in the app's repository (only when there are warnings); `--report-dir
DIR` writes `<run>.md` into that folder or at the exact `.md` path, and without either
nothing is written. Open the run's `.md` file.
The reports are ordinary files you can commit or ignore. The first run installs the pinned
`oasdiff` into `<bench>/.tools` (checksum verified) and checks it with `oasdiff --version`, so
nothing has to be installed by hand; an air-gapped bench installs it itself and sets
`OASDIFF_BIN` with `OASDIFF_AUTO_INSTALL=0`.

`/swagger` shows the published contract. After editing the page, run
`yarn build:swagger` if you want the bundled assets instead of the CDN.

## Tests

```bash
bench --site test_site run-tests --app frappe_api_contract --coverage
coverage run -m unittest discover -s frappe_api_contract/tests -t .   # standalone
coverage report                                                      # fails below 95%
```

The suite is database-free: `tests/support.py` installs a small `frappe` stub when the
framework is not importable, so the standalone run needs only `click` and `coverage`.
New behaviour needs a test; keep new fixtures in `tests/support.py` (for example
`ApiPackage(..., extra={...})` for DocType controllers). Coverage is reported for the
application code only: `tests/`, fixtures and `hooks.py` are omitted in `pyproject.toml`.

The `/swagger` page has a static check as well: it renders the template and parses the
inline script with Node, without a site or a browser.

```bash
pip install jinja2
python .github/scripts/check-swagger-page.py
```

## Continuous integration

| Workflow                            | What it runs                                                                                                                                                                                                                                                      |
| ----------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `.github/workflows/ci.yml`          | A bench with `test_site`: the full suite with coverage, then a fixture contract through `generate-api-contract` and `--check`, then the advisory `compare-api-contract` report (summary and `api-contract-report` artifact). Nightly against Frappe `version-16`. |
| `.github/workflows/unit.yml`        | The standalone suite with the coverage threshold, and the static `/swagger` page check. No services.                                                                                                                                                              |
| `.github/workflows/linter.yml`      | Commitlint, the pre-commit hooks, Frappe's Semgrep rules, `pip-audit` and `yarn audit`.                                                                                                                                                                           |
| `.github/workflows/betterleaks.yml` | Secret scan of the pull request's commits.                                                                                                                                                                                                                        |

Pushes run on `develop` (development) and `main` (stable); every pull request runs
regardless of its base branch. There are no version branches.

`ci.yml` compares the fixture contract in `frappe_api_contract/tests/fixtures/api` with the
contract generated from the code on the branch the run targets. There is no baseline file to
maintain: the comparison exports the app at that revision into a temporary directory and
generates its contract there.

The bench setup both bench jobs share is `.github/actions/setup-site/action.yml`.
Actions are pinned to commits; Dependabot moves the pins and the Node tooling.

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
  `generate-api-contract ... --frontend-folder <frontend>`. No OpenAPI baseline file is
  committed: the comparison generates the previous contract from the code at `--revision`.
- Prove the committed declarations are current: the same command with `--check`, or
  `compare-api-contract --frontend-folder <frontend>` (its default baseline is the branch the
  checkout tracks). This is the gate that fails CI.
- Review the advisory API warnings:
  `./scripts/compare-api-contract.sh --report`. Breaking changes are reported as warnings,
  not enforced: accept them deliberately, or fix them. Each run writes its own `<run>.md`
  under `api-contract/reports`; decide whether it belongs in the commit.
- Keep the OpenAPI output deterministic: no timestamps, absolute paths or runtime ids.
- Run the runtime tests against a disposable site before changing the generator:
  `bench --site dev.localhost test-api-contract --app <app> --api-folder <package>/api --dry-run`
  resolves the bench and port, validates the credentials and prints the command without
  sending a test request. Keep credentials in `FRAPPE_USERNAME`/`FRAPPE_PASSWORD` or
  `FRAPPE_API_KEY`/`FRAPPE_API_SECRET`, never on the command line. Schemathesis is never
  installed by bench: use an existing installation or `uvx`.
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

| Document                                 | Purpose                                                |
| ---------------------------------------- | ------------------------------------------------------ |
| [README.md](README.md)                   | Overview, installation, generation, comparison, tests.  |
| [docs/commands.md](docs/commands.md)     | Command reference and exit codes.                       |
| [docs/generation.md](docs/generation.md) | Discovery, OpenAPI shape, annotations, TypeScript.      |
| [docs/runtime.md](docs/runtime.md)       | Runtime contract testing with Schemathesis.             |
| [docs/swagger.md](docs/swagger.md)       | The `/swagger` page.                                    |
| [docs/ci.md](docs/ci.md)                 | Validation workflows.                                   |

## Reporting

- Bugs and feature requests: open a GitHub issue ([SUPPORT.md](SUPPORT.md)).
- Vulnerabilities: follow [SECURITY.md](SECURITY.md), not a public issue.
