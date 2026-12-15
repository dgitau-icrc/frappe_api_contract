# Contract validation in CI

Two levels, deliberately separate:

- **Pull request validation** runs on every PR. It proves the committed TypeScript
  declarations match the code, fails on a breaking API change against the target branch,
  and type-checks the frontend. It never regenerates and commits files: a developer
  regenerates and commits the declarations when the backend API changes.
- **Integration validation** runs the same checks in an isolated, disposable bench built
  from the project's own container setup. It needs no production data or credentials.

Both use the commands documented in [commands.md](commands.md):

| Step               | Command                                   |
| ------------------ | ----------------------------------------- |
| artifacts current? | `generate-api-contract ... --check`       |
| breaking change?   | `compare-api-contract --fail-on ERR`      |
| frontend compiles? | the frontend project's own `tsc --noEmit` |

Both commands accept but do not require `--site`: `--check` compares the committed
declarations and `compare-api-contract` reads code and git history, so a job that only
validates never has to create a site. Create one when the job also needs to install the app
and run migrations.

Install `oasdiff` once per job:

```yaml
- name: Install oasdiff
  run: |
    curl -sSfL https://raw.githubusercontent.com/oasdiff/oasdiff/main/install.sh \
      | sh -s -- -b /usr/local/bin v1.11.7
    oasdiff --version
```

When the binary lives outside `PATH`, pass it explicitly with `--oasdiff /path/to/oasdiff`
or set `OASDIFF_BIN`; the command also checks `<bench>/.tools`, `~/go/bin` and `~/.local/bin`.

## 1. Pull request validation

Save as `.github/workflows/api-contract.yml` in the backend application repository and
adjust the four `env` values.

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
          bench --site ${{ env.SITE }} install-app frappe_api_contract
          bench --site ${{ env.SITE }} install-app ${{ env.APP }}

      - name: Install contract tooling
        working-directory: ~/frappe-bench/apps/frappe_api_contract
        run: yarn install --frozen-lockfile

      - name: Install oasdiff
        run: |
          curl -sSfL https://raw.githubusercontent.com/oasdiff/oasdiff/main/install.sh \
            | sh -s -- -b /usr/local/bin v1.11.7

      - name: Install frontend dependencies
        working-directory: ../ucm_frontend
        run: pnpm install --frozen-lockfile

      - name: Generated artifacts are up to date
        working-directory: ~/frappe-bench
        run: |
          bench --site ${{ env.SITE }} generate-api-contract \
            --app ${{ env.APP }} \
            --api-folder ${{ env.API_FOLDER }} \
            --frontend-folder ${{ env.FRONTEND_FOLDER }} \
            --check

      - name: No breaking API changes
        working-directory: ~/frappe-bench
        run: |
          bench --site ${{ env.SITE }} compare-api-contract \
            --app ${{ env.APP }} \
            --api-folder ${{ env.API_FOLDER }} \
            --revision origin/${{ github.base_ref }} \
            --fail-on ERR

      - name: Frontend type check
        working-directory: ../ucm_frontend
        run: pnpm exec tsc --noEmit
```

Notes:

- `--api-folder` is relative to the backend app root (`apps/ucm/`), which is why it reads
  `ucm/api` and not `apps/ucm/ucm/api`. `--frontend-folder` is absolute because the
  frontend lives outside that app; an omitted `--frontend-folder` would use
  `apps/ucm/frontend`.
- `yarn install` in `apps/frappe_api_contract` installs the `openapi-typescript` the
  generator runs. The frontend dependencies are installed before the check because the
  declarations are formatted with the frontend's own prettier and its config: `--check`
  then reproduces exactly the files the frontend's hooks accept.
- The specification is published to the site, not committed; `--check` fails when the
  declarations in `src/types/api/` differ from what the current code produces: the "did
  you forget to regenerate?" guard.
- `compare-api-contract` generates both documents from git: the baseline from
  `<app>` at `--revision` (here the target branch, so the checkout needs full history) and
  the current one from the working tree. Nothing is committed and nothing is written into
  the repository; the two temporary JSON files live in a temporary directory that is
  removed afterwards.
- The TypeScript step is the behavioural check: a changed response property breaks `tsc`
  in the frontend, not only the diff.

## 2. Integration validation

Use the project's existing development container, its `development/` scripts and a
disposable site. Nothing here is Docker-specific: the same image runs under Podman or
Docker, and every script derives its paths from its own location.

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

      - name: Generate the contract in check mode
        run: |
          podman run --rm --network host -v "$PWD:/workspace:z" \
            -w /workspace/development/frappe-bench frappe-devcontainer \
            bench --site contract.localhost generate-api-contract \
              --app ucm \
              --api-folder ucm/api \
              --check

      - name: Detect breaking changes
        run: |
          podman run --rm --network host -v "$PWD:/workspace:z" \
            -w /workspace/development/frappe-bench frappe-devcontainer \
            bench --site contract.localhost compare-api-contract \
              --app ucm \
              --api-folder ucm/api \
              --fail-on ERR
```

Inside the container the app root is `/workspace/development/frappe-bench/apps/ucm`, so
`ucm/api` and the default `frontend/` folder resolve there without long paths.
`create-site.sh` installs the apps listed in `development/apps.json`, so the workflow never
needs a hand-maintained app list.

## Rules for both workflows

- Never run the generator without `--check` in CI: regeneration is a developer action.
- Never commit artifacts from CI, and never let CI push to the default branch.
- Compare against a git revision (`--revision`), never against an artifact produced earlier
  in the same job. The specification is never committed: only the declarations are.
- A failing `--fail-on ERR` is a real contract break. If it is intentional, regenerate,
  commit the new declarations and say so in the pull request. `oasdiff` supports
  `--err-ignore` when a specific, accepted change must be tolerated.
