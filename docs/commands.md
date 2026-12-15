<!-- markdownlint-disable MD013 -->

# Command reference

| Command | Purpose |
| ------- | ------- |
| `generate-api-contract` | Build the contract, write the JSON and the TypeScript declarations. |
| `compare-api-contract` | Fail on a breaking change against a git revision, and on stale declarations. |

Both accept `--verbose`. `--site` is a bench option, not a command option; both commands work
without one. Every relative path is read from the app root, `apps/<app>/`, never from the
bench. Neither command needs the app installed on a site: installing it only adds the
`/swagger` page (see [swagger.md](swagger.md)).

## generate-api-contract

```bash
bench --site dev.localhost generate-api-contract --app ucm --api-folder ucm/api --frontend-folder prot
bench generate-api-contract --app ucm --api-folder ucm/api --spec-file openapi.json
bench generate-api-contract --app ucm --spec-file build/openapi.json
```

| Option | Default | Meaning |
| ------ | ------- | ------- |
| `--app` | **required** | Installed application to document. Prompted at a terminal, a usage error in CI. |
| `--api-folder` | — | Scan only this folder. Omit it to document every whitelisted method of the application, DocType controller methods included. |
| `--frontend-folder` | — | Write the declarations here. Omit it and no declarations are generated. |
| `--frontend-output` | `src/types/api` | Folder inside the frontend that receives one `.ts` per module. Needs `--frontend-folder`. |
| `--spec-file` | — | Write the JSON to this `.json` file. |
| `--check` | off | Report whether the committed declarations are current; writes nothing, including no JSON. |
| `--verbose` | off | Print discovery and generation diagnostics. |

### Where the output goes

| Output | Written when |
| ------ | ------------ |
| `sites/<site>/openapi/<app>.json` | `bench --site` is used; this is what `/swagger` serves. |
| `--spec-file` | Always when passed. `--check` never writes it. |
| `<frontend>/src/types/api/**/*.ts` | `--frontend-folder` is passed. `--check` compares instead. |

One output is required when generating: `bench --site`, `--spec-file` or `--frontend-folder`
(any combination). Without any of them the command stops before doing any work:

> `Nothing to generate. Pass --site <site>, --spec-file <path>, or --frontend-folder <path>.`

`--check` is the exception because it writes nothing and needs no output.

### Paths

| You pass | Resolved to (`--app ucm`) |
| -------- | ------------------------- |
| `--api-folder ucm/api` | `apps/ucm/ucm/api` |
| `--api-folder` (omitted) | the whole `apps/ucm/ucm/` package |
| `--spec-file build/contract.json` | `apps/ucm/build/contract.json` |
| `--frontend-folder prot` | `apps/ucm/prot` |
| `--frontend-folder /home/me/web` | `/home/me/web` |
| `--frontend-output src/client/api` | `<frontend>/src/client/api` |

Paths inside the app are passed from its base (`prot`, `ucm/api`), never prefixed with it.
The API folder must stay inside the app's Python package. `--spec-file` must be a `.json`
file, and `--frontend-output` cannot escape the frontend folder.

### Examples

```bash
# API package, published for /swagger, declarations in a sibling frontend.
bench --site dev.localhost generate-api-contract \
  --app ucm --api-folder ucm/api --frontend-folder prot

# Whole application, DocType methods included, JSON as a build artifact (no site).
bench generate-api-contract --app ucm --spec-file build/ucm-openapi.json

# Declarations and JSON, no site.
bench generate-api-contract \
  --app ucm --frontend-folder prot --spec-file build/ucm-openapi.json

# CI: the committed declarations must match the code (no site, no output destination).
bench generate-api-contract \
  --app ucm --api-folder ucm/api --frontend-folder prot --check
```

`--check` prints a `[PASS]`/`[FAIL]` line per step and exits `1` when the declarations are
missing or outdated, with the changed and stale files under `--verbose`.


## compare-api-contract

```bash
bench compare-api-contract --app ucm --api-folder ucm/api
bench compare-api-contract \
  --app ucm --api-folder ucm/api --frontend-folder prot
bench compare-api-contract --app ucm --api-folder ucm/api --revision upstream/develop
```

It answers two questions without writing anything:

1. **Did the API break?** It exports the app from git at `--revision` into a temporary
   directory, generates the contract there and for the working tree, and runs
   `oasdiff breaking <baseline> <current> --fail-on <ERR|WARN>`. Removed endpoints, removed
   or newly required parameters, removed response properties and incompatible type changes
   fail the run.
2. **Are the committed declarations current?** With `--frontend-folder`, the declarations
   are regenerated from the current code into a temporary directory and compared with the
   committed ones. Missing, changed or stale files fail the run. This is the same check as
   `generate-api-contract --check`, and it uses the frontend's own prettier.

| Option | Default | Meaning |
| ------ | ------- | ------- |
| `--app` | **required** | Installed application to compare. |
| `--api-folder` | required (prompted) | Folder that defines the API contract, from the app root. |
| `--revision` | the tracked branch | Commit, branch or tag that provides the baseline. Defaults to the branch the checkout tracks, on whichever remote it tracks (for example `upstream/develop`, never a hard-coded `origin/develop`), then to the current branch of the first remote, then `HEAD`. Must exist locally: `git fetch` it in CI. |
| `--fail-on` | `ERR` | oasdiff level that fails the run: `ERR` (definite breaks) or `WARN` (also unconfirmed breaks). |
| `--frontend-folder` | — | Validate this frontend's committed declarations too. |
| `--frontend-output` | `src/types/api` | Folder inside the frontend. Needs `--frontend-folder`. |
| `--oasdiff` | — | Path to the binary; defaults to `$OASDIFF_BIN`, then `PATH`, then the usual install locations. Verified with `--version` before the comparison runs. |
| `--verbose` | off | Print diagnostics, changed/stale files and the first diff. |

`--fail-on` is oasdiff's option, passed unchanged. `ERR` is a definite breaking change and the
default; `WARN` is one oasdiff cannot confirm from the specification alone. `oasdiff breaking`
reports those two levels, so they are the only accepted values. With `ERR`, a report of only
`WARN` changes is printed but the exit code stays `0`; `WARN` makes it exit `1`. An `ERR` change
exits `1` even when `--fail-on` is omitted. Any other value is a usage error (exit `2`).

Example output:

```text
ERR new-required-request-parameter status /api/method/ucm.api.items.list_items
Breaking API changes detected against 'upstream/develop' (oasdiff --fail-on ERR).
[PASS] TypeScript declarations are up to date: apps/ucm/prot/src/types/api (14 file(s))
```

Nothing is written into the repository or the working tree. The baseline is always a git
revision, never an artifact produced earlier in the same run.

### Getting oasdiff

`oasdiff` is an external CLI, not a Python package, so bench cannot install it with the app's
Python requirements. Nothing to do: the first `compare-api-contract` that cannot find it
downloads the release pinned in `pyproject.toml` (`oasdiff-version` plus `oasdiff-checksums`),
verifies the sha256 and installs it into `<bench>/.tools`, then runs `oasdiff --version` to
prove the binary works before comparing. The bench folder is mounted by the dev container, so
the host and every container share the same binary.

```bash
# reuse a binary that is already installed
bench compare-api-contract --app ucm --api-folder ucm/api --oasdiff /opt/tools/oasdiff

# air-gapped bench: install it yourself and forbid the download
OASDIFF_AUTO_INSTALL=0 bench compare-api-contract --app ucm --api-folder ucm/api
```

The lookup order is `--oasdiff PATH`, `$OASDIFF_BIN`, `PATH`, then `$GOBIN`,
`<bench>/.tools`, `<bench>/env/bin`, `~/go/bin`, `~/.local/bin`, `/usr/local/bin` and
`/usr/bin`; only when all of them miss does it download. When the download is impossible (no
network, unsupported platform, read-only bench) the command stops with the manual
alternatives: `go install github.com/oasdiff/oasdiff@latest`, a release from
[oasdiff releases](https://github.com/oasdiff/oasdiff/releases) unpacked onto `PATH` or into
`<bench>/.tools`, the container image, or `--oasdiff` / `$OASDIFF_BIN`. Nothing checks the
dependency on install, migrate or a request.

CI can let the command install it (the default) or install it explicitly and point at it:

```yaml
- name: Install oasdiff
  run: |
    curl -sSfL https://raw.githubusercontent.com/oasdiff/oasdiff/main/install.sh \
      | sh -s -- -b /usr/local/bin v1.45.0
    oasdiff --version
```

## Exit codes

| Code | Meaning |
| ---- | ------- |
| `0` | Success; no breaking change; declarations current. |
| `1` | Breaking change, or declarations missing/outdated (`--check` and `compare-api-contract`). |
| `2` | Invalid input, unknown app, missing option, discovery/generation/validation/write failure, or no oasdiff binary. |
