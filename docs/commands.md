# Command reference

`frappe_api_contract` adds two bench commands:

| Command                 | Purpose                                                            |
| ----------------------- | ------------------------------------------------------------------ |
| `generate-api-contract` | Discover APIs, build the OpenAPI document, write the declarations. |
| `compare-api-contract`  | Fail on a breaking change against a git revision, using `oasdiff`. |

Both accept `--verbose` to print discovery and generation diagnostics. Neither ever
installs packages globally, edits another project's manifest, commits anything or writes
into the application repository except the outputs you ask for.

- [generate-api-contract](#generate-api-contract)
- [compare-api-contract](#compare-api-contract)

## generate-api-contract

```bash
bench --site dev.localhost generate-api-contract --app ucm --api-folder ucm/api
bench generate-api-contract --app ucm --api-folder ucm/api --spec-file openapi.json
bench generate-api-contract --app ucm --scope app --spec-file build/openapi.json
```

```text
Usage: bench generate-api-contract [OPTIONS]

  Generate an OpenAPI specification for a Frappe application and TypeScript
  declarations.

  The site is optional: with --site the specification is published to the site
  for /swagger, without it only the files you ask for are written.
```

### Options

| Option                    | Default        | Description |
| ------------------------- | -------------- | ----------- |
| `--app`                   | — (required)   | Installed Frappe application to document. |
| `--scope [api\|app]`        | `api`          | `api` documents `--api-folder` only. `app` documents every whitelisted method of the application: every module-level function and, optionally, the DocType controller methods. |
| `--api-folder`            | `<package>/api` | Directory scanned for API modules, from the app root. With `--scope app` it is **not** scanned: it only bounds which modules get TypeScript declarations. |
| `--include-doctype-methods` / `--exclude-doctype-methods` | included | With `--scope app`, document the whitelisted methods of DocType controllers too. They appear in the JSON only, never as TypeScript. |
| `--frontend-folder`       | `<app>/frontend` | Folder that receives the TypeScript declarations, from the app root, or an absolute path. |
| `--frontend-output`       | `src/types/api` | Folder, relative to the frontend folder, that receives one `.ts` file per API module. |
| `--skip-frontend-types`   | off            | Do not write the TypeScript declarations, even when a frontend folder exists. |
| `--spec-file`             | —              | Also write the OpenAPI JSON document to this file, from the app root, or an absolute path. Must end in `.json`. |
| `--check`                 | off            | Run the whole pipeline without writing anything and report whether the committed declarations are up to date. |
| `--verbose`               | off            | Print discovery and generation diagnostics. |

### What gets written

| Output                             | Written when                                                |
| ---------------------------------- | ----------------------------------------------------------- |
| `sites/<site>/openapi/<app>.json`  | `--site` is passed and the site folder can be resolved. It is what `/swagger` serves. |
| `--spec-file`                      | Always requested, with or without a site. `--check` never writes it. |
| `frontend/src/types/api/**/*.ts`   | A frontend folder is resolved, an API folder exists and `--skip-frontend-types` is not passed. `--check` compares instead of writing. |

When none of them applies the command stops with:

> Nothing to write. Pass --site to publish the specification for /swagger, --spec-file to
> write it to a file, or point --frontend-folder at a frontend to generate the TypeScript
> declarations.

### Path resolution

Every relative path is read from the **application root**, `apps/<app>/`, never from the
bench. Absolute paths are used as they are.

For `--app ucm` (root `apps/ucm/`):

| You pass                            | Resolved to                        |
| ----------------------------------- | ---------------------------------- |
| `--api-folder ucm/api`              | `apps/ucm/ucm/api`                 |
| `--api-folder` (omitted)            | `ucm/api` if `apps/ucm/ucm/api` exists |
| `--spec-file openapi.json`          | `apps/ucm/openapi.json`            |
| `--spec-file build/contract.json`   | `apps/ucm/build/contract.json`     |
| `--frontend-folder prot`            | `apps/ucm/prot`                    |
| `--frontend-folder /home/me/web`    | `/home/me/web` (outside the app)   |
| `--frontend-output src/client/api`  | `<frontend>/src/client/api`        |

A path inside the app is therefore passed from its base: `prot`, `frontend`, `ucm/api`.
Never `apps/ucm/prot` or `apps/ucm/ucm/api`, which would be read as `apps/ucm/apps/ucm/...`.

Constraints:

- The API folder has to stay inside the app's Python package, because that is what makes
  the dotted import paths resolvable. With `--scope app` no API folder is needed at all.
- `--frontend-output` is a folder, not a `.ts` file, and cannot escape the frontend folder.
- `--spec-file` must be a `.json` file and cannot be an existing directory.
- The app has to be importable or present at `<bench>/apps/<app>/<app>`; a site is not
  required for that.

### Prompts and CI

When `--app` (or `--api-folder` with `--scope api`) is omitted in an interactive terminal,
the command asks for it, suggesting `<package>/api` for the API folder. In CI, where stdin
is not a terminal, a missing required option is a usage error.

### Exit codes

| Code | Meaning                                                                    |
| ---- | -------------------------------------------------------------------------- |
| `0`  | Success, or check mode found nothing to change.                             |
| `1`  | Check mode failed (declarations missing or outdated) or a breaking change was detected. |
| `2`  | Invalid input, unknown app, discovery, generation, validation or write failure. |


### Examples

Document the API folder and publish it to the site; write the declarations into a frontend
that lives next to the backend:

```bash
bench --site dev.localhost generate-api-contract \
  --app ucm \
  --api-folder ucm/api \
  --frontend-folder prot
```

Document **every** whitelisted method of the app, DocType controller methods included, and
keep the JSON as a build artifact without touching any site:

```bash
bench generate-api-contract \
  --app ucm \
  --scope app \
  --spec-file build/ucm-openapi.json \
  --skip-frontend-types
```

Only refresh the frontend declarations, without a site and without a JSON file:

```bash
bench generate-api-contract --app ucm --api-folder ucm/api --frontend-folder prot
```

Validate the committed declarations in CI (no site, no database writes):

```bash
bench generate-api-contract --app ucm --api-folder ucm/api --check
```

## compare-api-contract

Compares the contract of a git revision with the working tree using `oasdiff`, without
touching the working tree. The site is optional: the comparison reads code and git history,
never the database, so `bench compare-api-contract …` works without `--site`.

```bash
bench --site dev.localhost compare-api-contract \
  --app ucm \
  --api-folder ucm/api \
  --revision HEAD \
  --fail-on ERR
```

| Option         | Default | Description |
| -------------- | ------- | ----------- |
| `--app`        | —       | Installed Frappe application to document. |
| `--api-folder` | —       | Directory scanned for API modules, from the app root. |
| `--revision`   | `HEAD`  | Git revision (commit, branch or tag) that provides the baseline. |
| `--fail-on`    | `ERR`   | `ERR` or `WARN`. |
| `--oasdiff`    | —       | Path to the oasdiff binary. Defaults to `$OASDIFF_BIN`, then `PATH`, then the usual install locations. |
| `--verbose`    | off     | Print discovery and generation diagnostics. |

The baseline is not a committed file: the command exports the application from git at
`--revision` into a temporary directory, generates the specification of the API folder
there, generates the specification of the working tree, and runs
`oasdiff breaking <baseline> <current> --fail-on <ERR|WARN>`. The temporary directory is
always removed, so the working tree and the repository are never modified.

The binary is looked up in this order: `--oasdiff PATH`, `$OASDIFF_BIN`, `PATH`, then the
usual install locations (`$GOBIN`, `<bench>/.tools`, `<bench>/env/bin`, `~/go/bin`,
`~/.local/bin`, `/usr/local/bin`, `/usr/bin`). A missing binary is reported before discovery
runs:

```bash
# inside the dev container: <bench>/.tools is the same folder on the host and in the container
mkdir -p ~/frappe-bench/.tools
curl -sSfL https://github.com/oasdiff/oasdiff/releases/download/v1.43.0/oasdiff_1.43.0_linux_amd64.tar.gz \
  | tar -xz -C /tmp oasdiff
install -m 0755 /tmp/oasdiff ~/frappe-bench/.tools/

# or point at an existing binary
bench compare-api-contract --app ucm --api-folder ucm/api --oasdiff /opt/tools/oasdiff
```

`<bench>/.tools` is the recommended place in a container: the bench directory is mounted
into the container, so one binary serves the host and every container, and no `PATH` change
is needed.

Exit codes follow `generate-api-contract`: `0` no breaking change, `1` breaking change,
`2` invalid input or a missing binary.

