# Contributing to Huvo

## Local Setup

1. Copy `.env.example` to `.env` (and `simulator/.env.example` to `simulator/.env` if running the simulator).
2. Install dependencies in `.venv` (`uv sync` or `pip install -r requirements.txt -r simulator/requirements.txt`).
3. Never commit `.env` or real secrets.

## Required Checks Before Opening a PR

Run both verification scripts after your final edit:

```bash
./scripts/verify.sh
./simulator/scripts/verify.sh
```

- `./scripts/verify.sh` checks `ruff`, `mypy`, `vulture`, `pytest`, 80% branch coverage, Playwright + `axe-core`, and frontend secret leaks.
- `./simulator/scripts/verify.sh` checks `ruff`, `mypy`, and `pytest` for `simulator/`.

## Commit Convention

Use [Conventional Commits](https://www.conventionalcommits.org/):

- `feat:` new feature or endpoint
- `fix:` bug fix or security hardening
- `docs:` documentation updates
- `test:` test additions or fixes
- `chore:` tooling, CI, or dependency updates
