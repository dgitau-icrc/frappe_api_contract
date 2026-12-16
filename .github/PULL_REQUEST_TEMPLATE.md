## What and why

<!-- What this changes, and the reason. Link the issue or decision. -->

## How it was tested

<!-- Commands run, and what was checked by hand. -->

- [ ] `bench --site test_site run-tests --app frappe_api_contract --coverage`
- [ ] `coverage run -m unittest discover -s frappe_api_contract/tests -t .`
- [ ] The generated contract checked with `generate-api-contract … --check`
- [ ] The advisory API change report reviewed, when the API changed
- [ ] `/swagger` checked in a browser, when the page changed

## Checklist

- [ ] Commit messages follow Conventional Commits
- [ ] `pre-commit run --all-files` passes
- [ ] Tests added or updated, and they pass
- [ ] The OpenAPI output stays deterministic: no timestamps, absolute paths or runtime ids
- [ ] The docs are updated for a command, option, output or page change
- [ ] No Python dependency was added: the app uses the framework and the standard library
- [ ] No real API contract, personal data, credentials or secrets
- [ ] Generated site files (`sites/<site>/openapi`) and Swagger UI build output (`public/dist`) are not committed
