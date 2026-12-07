# Contributing to NetRescue

## Branches
- `main` is always working. Never push to it directly.
- One branch per member (week 2):
  `feat/controller-v2` (Simrah), `feat/routing-v2` (Zainab), `feat/monitoring-v2` (M3),
  `feat/dashboard-v2` (M4), `feat/experiments-v2` (M5).
- Work only inside your own folders. If you need a change somewhere else, ask the owner.

## Daily workflow
1. `git checkout main` then `git pull`
2. `git checkout feat/<your-area>-v2` then `git merge main` (to stay up to date)
3. Make small changes and commit often.
4. `git push`
5. Open a pull request into `main`.

## Pull requests
- Every change goes through a pull request.
- Simrah or Zainab reviews and merges.
- Keep pull requests small and describe what was tested.
- `make test` must pass (CI runs it on every pull request); do not merge code that breaks `make topo`.
- Write tests for pure-Python logic so it can be tested without Mininet.

## Commit messages
Short and clear, for example:
- `Add ping probe parser`
- `Fix utilization calculation`

## Shared rules
- Code against `docs/api_contract.md` and `data/mock_metrics.json`.
- Mininet runs on one VM by one person at a time. Run `sudo mn -c` before and after every session.
- Do not commit large capture files, virtual environments, `__pycache__` or `.pytest_cache`.
- Daily check-in at 09:00 (10 minutes) and a 17:30 status message: what was done, what is next, what is blocked.
- Feature freeze: Friday 11 December 2026, 18:00. After that only bug fixes (tag `v1-freeze`).
- Review turnaround: aim to review a pull request within 3 hours.