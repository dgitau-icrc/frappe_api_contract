<!-- markdownlint-disable MD013 -->

# Validating contracts in CI

Two checks, run on every pull request:

| Question | Command |
| -------- | ------- |
| Did the API break? Are the committed declarations current? | `compare-api-contract --frontend-folder …` |
| Does the frontend still compile? | the frontend's own `tsc --noEmit` |

`compare-api-contract` needs no site and no database: it reads the code and git history,
writes only to temporary directories, and fails (exit `1`) on a breaking change or stale
declarations. `generate-api-contract --check` is the declarations-only equivalent. Neither
command needs the app installed on a site.

`oasdiff` needs no step: when the command cannot find it, it installs the release pinned in the
app's `pyproject.toml` into `<bench>/.tools` and verifies the download against the pinned
checksums. A job that must not reach GitHub installs the binary itself and points at it:

```yaml
- name: Install oasdiff
  run: |
    curl -sSfL https://raw.githubusercontent.com/oasdiff/oasdiff/main/install.sh \
      | sh -s -- -b /usr/local/bin v1.45.0
    oasdiff --version

- name: No breaking change, declarations current
  env:
    OASDIFF_BIN: /usr/local/bin/oasdiff
    OASDIFF_AUTO_INSTALL: "0"
  run: bench compare-api-contract --app ucm --api-folder ucm/api --revision origin/${{ github.base_ref }}
```

Outside `PATH`, pass `--oasdiff /path/to/oasdiff` or set `OASDIFF_BIN`; the command also
checks `$GOBIN`, `<bench>/.tools`, `~/go/bin` and `~/.local/bin`. It runs `oasdiff --version`
before comparing, so a broken binary fails the step with install guidance instead of a diff.
Set `OASDIFF_AUTO_INSTALL=0` when the job must not download anything.

The baseline defaults to the branch the checkout tracks, which on a pull request is the pull
request's own head, so name the target branch explicitly (`--revision origin/<base>`).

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

      # oasdiff needs no step: it is installed into <bench>/.tools on first use
      - name: No breaking change, declarations current
        working-directory: ~/frappe-bench
        run: |
          bench compare-api-contract \
            --app ${{ env.APP }} \
            --api-folder ${{ env.API_FOLDER }} \
            --frontend-folder ${{ env.FRONTEND_FOLDER }} \
            --revision origin/${{ github.base_ref }} \
            --fail-on ERR

      - name: Frontend type check
        working-directory: ../ucm_frontend
        run: pnpm exec tsc --noEmit
```

Notes:

- `--api-folder` is relative to the backend app root (`apps/ucm/`), so `ucm/api`. The
  frontend folder is absolute because it lives outside that app.
- The frontend dependencies are installed before the check: the declarations are regenerated
  with the frontend's own prettier and compared, so the result matches its hooks exactly.
- `--revision origin/<base>` needs a full checkout (`fetch-depth: 0`); fetch the target
  branch first if the clone is shallow. The baseline is always the git revision, never an
  artifact produced earlier in the job.
- `frappe_api_contract` is not installed on the site: the commands read the app from the bench
  and need neither the site nor its database. Install it on a site only to serve `/swagger`.
- `oasdiff` is installed into `<bench>/.tools` and checksum-verified on the first
  `compare-api-contract`; a job without network access installs it itself and sets
  `OASDIFF_BIN`, with `OASDIFF_AUTO_INSTALL=0` to be explicit.
- CI never regenerates and commits: when the contract changes, a developer regenerates,
  commits the declarations and says so in the pull request.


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

      - name: No breaking change, declarations current
        run: |
          podman run --rm --network host -v "$PWD:/workspace:z" \
            -w /workspace/development/frappe-bench frappe-devcontainer \
            bench compare-api-contract \
              --app ucm \
              --api-folder ucm/api \
              --frontend-folder frontend \
              --fail-on ERR
```

Inside the container the app root is `apps/ucm/`, so `ucm/api` and `frontend` resolve there
without long paths. `create-site.sh` installs the apps listed in `development/apps.json`.

## Rules

- CI validates, never regenerates: no `generate-api-contract` without `--check`, no commits,
  no pushes.
- Compare against a git revision, never against an artifact from the same job.
- A failing `--fail-on ERR` is a real break. If it is intentional, regenerate, commit the
  declarations and explain it in the pull request (`oasdiff` supports `--err-ignore` for an
  accepted change).
