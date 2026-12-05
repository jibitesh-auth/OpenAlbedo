# Contributing to OpenAlbedo

Thank you for your interest in OpenAlbedo. This guide covers local setup, testing, and contribution expectations.

## Development Setup

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
pip install -e ".[dev]"
```

## Running Tests

```bash
python -m pytest -v tests/
```

All tests must pass before submitting a pull request. New features should include tests in `tests/`.

## Code Style

- Follow existing module layout under `openalbedo/`.
- Keep functions small and pure where possible; add NaN/Inf guards for numeric inputs.
- Use parameterized SQL queries; never interpolate user input into SQL.
- Do not commit large data files (parquet, db, pmtiles) — see `.gitignore`.

## Security

- Never log or commit secrets (`OPENALBEDO_ADMIN_KEY`, `HF_TOKEN`).
- Respect RBAC and jurisdiction scoping in new endpoints.
- Add audit logging for privileged actions.

## Pull Requests

- Open an issue first for large changes.
- Include a clear description and test evidence.
- Keep PRs focused; separate refactors from features.
