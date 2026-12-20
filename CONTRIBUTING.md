# Contributing

Thanks for your interest in fireplan!

## Before you start

- Read [`docs/spec.md`](docs/spec.md) and the [decision log](docs/decisions.md). Larger changes
  should start as an issue or a short ADR in `docs/adr/`.
- Development setup: [`docs/development.md`](docs/development.md).

## Contributor licence agreement

fireplan is licensed under **AGPL-3.0-only**. To keep the option of offering the project under
additional licences in the future, contributions are accepted under a contributor licence agreement
(CLA). It confirms that you have the right to contribute your code and grants the maintainers
permission to relicense it. You keep the copyright. The CLA process (e.g. CLA Assistant) will be set
up before external contributions are accepted. Until then, please open an issue before sending a pull
request.

## Pull requests

- Keep CI green: formatting, lint, types, tests, migrations check, API client freshness, web build.
- Add tests. Planner and engine changes need golden or property tests.
- Never include real financial data, broker exports or personal details in code, fixtures or issues.

## Financial and tax rules

Tax thresholds and allowances are **data** (versioned assumption sets), not code. When rules change,
cite the source (legislation, GOV.UK or HMRC guidance) in the pull request.
