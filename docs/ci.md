<!-- markdownlint-disable MD013 -->

# Validating contracts in CI

Two checks, with different jobs:

| Question                                | Command                                                            | Fails CI?                                                           |
| --------------------------------------- | ------------------------------------------------------------------ | ------------------------------------------------------------------- |
| Are the committed declarations current? | `generate-api-contract … --check`                                  | **Yes**, exit `1`: this is the synchronization gate.                |
| Which warnings does the API raise?      | `compare-api-contract` (through `scripts/compare-api-contract.sh`) | **No**: warnings are advisory. A failed comparison still exits `2`. |

The baseline is generated from the code at the pull request's target branch: the command
exports the application at `--revision` into a temporary directory, generates its contract
there, and compares it with the contract generated from the working tree. Nothing is read
from a committed JSON, so there is no baseline file to keep in sync.

`compare-api-contract` needs no site and no database: it reads the code and git history and
writes reports only when `--report` or `--report-dir` asks for them. Only errors and
warnings are reported (a rename counts as one warning), and oasdiff is never given
`--fail-on`, so `ERR` and `WARN` changes never fail the step. A succeeded comparison is not
proof of backward compatibility; it says what changed.

`oasdiff` needs no step: when the command cannot find it, it installs the release pinned in
the app's `pyproject.toml` into `<bench>/.tools` and verifies the download against the pinned
checksums. A job that must not reach GitHub installs the binary itself and points at it:

```yaml
- name: Install oasdiff
  run: |
    curl -sSfL https://raw.githubusercontent.com/oasdiff/oasdiff/main/install.sh \
      | sh -s -- -b /usr/local/bin v1.45.0
    oasdiff --version
```

Outside `PATH`, pass `--oasdiff /path/to/oasdiff` or set `OASDIFF_BIN`; the command also
checks `$GOBIN`, `<bench>/.tools`, `~/go/bin` and `~/.local/bin`. It runs `oasdiff --version`
before comparing, so a broken binary fails the step instead of producing a report.
`OASDIFF_AUTO_INSTALL=0` forbids the download.

The baseline defaults to the branch the checkout tracks, which on a pull request is the pull
request's own head, so name the target branch explicitly. A missing `origin/<base>` is
fetched by the command itself; `fetch-depth: 0` keeps the history available.

## What the run publishes

- The report file of the run, only when there are warnings and the step asks for it with
  `--report` (one `<run>.md` per run under `api-contract/reports`) or `--report-dir DIR`.
  Nothing is written otherwise.
- `$GITHUB_STEP_SUMMARY`: base revision, result, the warning counts and the warnings,
  written by the comparison.
- The `api-contract-report` artifact: every run's Markdown report under
  `api-contract/reports`. It is uploaded even when a later step fails, as long as a report
  was generated.

The report files are ordinary files inside the checkout, so a project may commit them; CI
never does. No pull request comment is posted: the summary and the artifact are the initial
implementation, and the report files are plain enough for a later comment integration.

## Pull-request workflow

Save as `.github/workflows/api-contract.yml` in the backend repository and set the `env`
values.

```yaml
name: API contract

on:
  pull_request:

concurrency:
  group: api-contract-${{ github.event.number }}
  cancel-in-progress: true

permissions:
  contents: read

env:
  APP: ucm
  API_FOLDER: ucm/api
  FRONTEND_FOLDER: /home/runner/work/ucm_frontend
  SITE: contract.localhost

jobs:
  contract:
    runs-on: ubuntu-latest
    services:
      mariadb:
        image: mariadb:11.8
        env:
          MYSQL_ROOT_PASSWORD: root
        ports:
          - 3306:3306
        options: >-
          --health-cmd="mariadb-admin ping" --health-interval=5s
          --health-timeout=2s --health-retries=3

    steps:
      - uses: actions/checkout@v6
        with:
          path: apps/${{ env.APP }}
          fetch-depth: 0

      - uses: actions/checkout@v6
        with:
          repository: your-org/ucm_frontend
          path: ../ucm_frontend
          token: ${{ secrets.FRONTEND_REPO_TOKEN }}

      - uses: actions/setup-python@v6
        with:
          python-version: "3.14"

      - uses: actions/setup-node@v6
        with:
          node-version: 24

      - name: Install bench
        working-directory: ~
        run: |
          pip install frappe-bench
          bench init --skip-redis-config-generation --skip-assets \
            --python "$(which python)" ~/frappe-bench
          bench get-app frappe https://github.com/frappe/frappe --branch version-16
          bench get-app ${{ env.APP }} "$GITHUB_WORKSPACE/apps/${{ env.APP }}"
          bench get-app frappe_api_contract https://github.com/icrc/frappe_api_contract

      - name: Create site
        working-directory: ~/frappe-bench
        run: |
          bench new-site --db-root-password root --admin-password admin \
            --mariadb-user-host-login-scope=% ${{ env.SITE }}
          bench --site ${{ env.SITE }} install-app ${{ env.APP }}

      - name: Install contract tooling
        working-directory: ~/frappe-bench/apps/frappe_api_contract
        run: yarn install --frozen-lockfile

      - name: Install frontend dependencies
        working-directory: ../ucm_frontend
        run: pnpm install --frozen-lockfile

      # The gate: the committed declarations must be what the code produces.
      - name: Declarations are current
        working-directory: ~/frappe-bench
        run: |
          bench generate-api-contract \
            --app ${{ env.APP }} \
            --api-folder ${{ env.API_FOLDER }} \
            --frontend-folder ${{ env.FRONTEND_FOLDER }} \
            --check

      # Advisory: report what changed. Findings never fail this step.
      - name: Compare the API contract
        working-directory: ~/frappe-bench
        env:
          API_CONTRACT_APP: ${{ env.APP }}
          API_CONTRACT_API_FOLDER: ${{ env.API_FOLDER }}
          API_CONTRACT_REPOSITORY: ${{ github.workspace }}/apps/${{ env.APP }}
          API_CONTRACT_REVISION: origin/${{ github.base_ref }}
        # --report saves into api-contract/reports inside the checkout; the reports are
        # committable files, and CI uploads rather than commits them.
        run: apps/frappe_api_contract/scripts/compare-api-contract.sh --report

      - name: Upload the API contract report
        if: always() && hashFiles('api-contract/reports/**') != ''
        uses: actions/upload-artifact@v6
        with:
          name: api-contract-report
          path: api-contract/reports
          retention-days: 14
          if-no-files-found: ignore

      - name: Frontend type check
        working-directory: ../ucm_frontend
        run: pnpm exec tsc --noEmit
```

Notes:

- `--api-folder` is relative to the backend app root (`apps/ucm/`), so `ucm/api`. The
  frontend folder is absolute because it lives outside that app.
- `API_CONTRACT_REPOSITORY` is the pull request checkout: it holds the history the baseline
  is exported from. Without it the bench copy of the app is used, which may not have the
  target branch.
- The comparison never fails on findings; the `--check` step above is the gate. An
  unavailable revision, a code base that cannot be generated or a failed report exits `2`
  and does fail the step.
- `frappe_api_contract` is not installed on the site: the commands read the app from the bench
  and need neither the site nor its database. Install it on a site only to serve `/swagger`.
- CI never commits: the baseline is generated in a temporary directory, and when the contract
  changes a developer regenerates the declarations and says so in the pull request.

## Integration workflow

Same checks inside the project's own development container and a disposable site. Nothing is
Docker-specific: the image runs under Podman or Docker, and the scripts derive their paths
from their own location.

```yaml
name: API contract (integration)

on:
  pull_request:

jobs:
  integration:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v6
        with:
          fetch-depth: 0

      - name: Build the development image
        run: |
          .devcontainer/init-env.sh
          podman build -t frappe-devcontainer -f .devcontainer/Dockerfile .

      - name: Install bench and the apps from apps.json
        run: |
          podman run --rm -v "$PWD:/workspace:z" -w /workspace/development \
            frappe-devcontainer ./install-bench.sh
          podman run --rm -v "$PWD:/workspace:z" -w /workspace/development \
            frappe-devcontainer ./get-apps.sh

      - name: Create a disposable site
        run: |
          podman run --rm --network host -v "$PWD:/workspace:z" \
            -w /workspace/development frappe-devcontainer ./create-site.sh

      - name: Declarations are current
        run: |
          podman run --rm --network host -v "$PWD:/workspace:z" \
            -w /workspace/development/frappe-bench frappe-devcontainer \
            bench generate-api-contract \
              --app ucm --api-folder ucm/api \
              --frontend-folder frontend --check

      - name: Compare the API contract
        run: |
          podman run --rm --network host -v "$PWD:/workspace:z" \
            -w /workspace/development/frappe-bench \
            -e API_CONTRACT_REVISION="origin/${{ github.base_ref }}" \
            -e API_CONTRACT_REPORT_DIR=/workspace/development/api-contract/reports \
            frappe-devcontainer \
            apps/frappe_api_contract/scripts/compare-api-contract.sh \
              --app ucm --api-folder ucm/api --frontend-folder frontend

      - name: Upload the API contract report
        if: always() && hashFiles('development/api-contract/reports/**') != ''
        uses: actions/upload-artifact@v6
        with:
          name: api-contract-report
          path: development/api-contract/reports
          retention-days: 14
          if-no-files-found: ignore
```

Inside the container the app root is `apps/ucm/`, so `ucm/api` and `frontend` resolve there
without long paths. `create-site.sh` installs the apps listed in `development/apps.json`.

The reference workflow of this repository, `.github/workflows/ci.yml`, runs the same script
against the fixture API: `--check` first, then the advisory comparison, the summary and the
`api-contract-report` artifact.

## Rules

- `generate-api-contract --check` is the synchronization gate: it fails the run when the
  committed declarations are out of date.
- The oasdiff comparison is advisory. Never add `--fail-on`, `--fail-on-diff` or a wrapper
  that turns a finding into a non-zero exit.
- Reports are saved only when `--report` or `--report-dir` is passed and there are warnings.
  `--report` creates one `<run>.md` per run under `api-contract/reports`; the file is an
  ordinary file inside the application's repository, so a project may commit it. CI uploads
  the directory as an artifact and never commits.
- Compare against the contract generated from the code at a git revision, never against an
  artifact from the same job.
- Genuine failures are not hidden: an unavailable revision, a code base that cannot be
  generated, a missing oasdiff or a report that cannot be written fails the step.
- CI never commits: no commits, no pushes, no branches checked out; the baseline lives in a
  temporary directory.
- To accept a reported change, update the declarations in the same pull request and explain
  the change to reviewers. Exclusions belong in oasdiff's own configuration
  (`--err-ignore`), never in a failing threshold.
