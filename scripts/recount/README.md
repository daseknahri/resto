# Backend recount runner

One command on a clean worktree → one sequential stamp. This replaces
the per-lane `.ps1` chain + hand-tuned pg + remembered env that every
round used to rebuild in `D:\Temp`.

## Run

```powershell
# Windows (laptop): uses the resto venv python if present
powershell -ExecutionPolicy Bypass -File .\infra\recount.ps1 -ExpectPassed 11116
```

```bash
# Any shell with the backend venv active / docker available
python scripts/recount/recount.py --expect-passed 11116
bash ./infra/recount.sh --expect-passed 11116
```

Requires Python >= 3.11 and docker. Useful flags: `--dry-run` (plan only, no lock, runs nothing),
`--chunks 4`, `--port 5437`, `--resume` (skip chunks already done for
this exact head + file list), `--keep-pg`, `--known-failures <path>`.
Exit codes: 0 green, 1 new failures / expectation mismatch,
2 precondition refusal, 3 another recount holds the lock.

## Rules the runner enforces

- **Never two recounts in parallel.** A global lock
  (`%TEMP%\kepoli-recount.lock`, override `KEPOLI_RECOUNT_LOCK`) with
  a live-pid check; a second runner refuses with exit 3. Parallel
  recounts are this repo's proven false-red factory. Targeted test
  lanes beside a recount are still lane discipline — the lock only
  stops recount-vs-recount.
- **Clean worktree only**, and **no `backend/.env`** — the eye
  stack's env must never leak into a stamp. Run from a fresh
  worktree off the head being stamped. `--allow-dirty` /
  `--allow-dotenv` exist for deliberate exceptions and say so in
  the lane record when used.
- **Throwaway tuned pg**: docker `postgres:16-alpine`,
  `fsync=off synchronous_commit=off full_page_writes=off`, bound to
  `127.0.0.1:5437`, one database per chunk, random password per run
  (never printed), container + volume removed afterwards.
- **Sequential chunks**: `backend/tests/test_*.py` sorted,
  contiguous balanced chunks (default 4), one at a time,
  single owner. Chunk boundaries are deterministic for a given
  file list; the stamp total is what lanes compare.
- **Env template** (`env.example`, kept in sync by a proof test):
  `DJANGO_DEBUG=True`, `PYTEST_REQUIRE_DB=1`, wallet 4x `false`
  (shared / P2P / partner P2P / real-money). Wallet stays OFF in
  every stamp until licence + owner go.
- **Classification**: failures matching `known-failures.txt` are
  "known"; anything else is NEW. A NEW failure gets a rerun-alone
  before it is called red (parallel-load flakes). Empty
  known-failures is the healthy state.

## Stamp

Printed and written to the state dir
(`%TEMP%\kepoli-recount-<head12>\stamp.md` + `stamp.json`, chunk
logs beside them):

```
BE sequential recount **11,116 passed / 0 failed / 0 skipped** (3650/1836/1531/4098)
head <full sha> branch <branch> chunks 4 files 1029 known-failures 0 new-failures 0
wallet 4x False (SHARED_WALLET_ENABLED/WALLET_P2P_ENABLED/WALLET_PARTNER_P2P_ENABLED/WALLET_REAL_MONEY_ENABLED=false)
env DJANGO_DEBUG=True PYTEST_REQUIRE_DB=1 pg throwaway tuned (...) port 5437
started ... finished ... duration ...s
```

Paste the stamp into the lane record verbatim. `--expect-passed`
makes a baseline drift fail loudly instead of being eyeballed.
Chunk logs carry `-rs` skip reasons. One known wall-clock skip:
`test_delivery_wave_dd.py::test_shift_reminder_dedupes` skips
"near midnight" when chunk 1 reaches it at/after 20:00
Africa/Casablanca (shift end = now+4h wraps) — an evening recount
therefore stamps baseline-1 passed / +1 skipped, 0 failed
(proven 1 Jan 2027: 11,115/0/1 vs 11,116/0/0 before 20:00).
Run before 20:00 local for the exact baseline, or classify the
skip from the chunk log.

## Proof tests

```bash
python -m pytest scripts/recount/test_recount.py
```

Chunking, summary parsing, known/new classification, lock
refusal + stale takeover, env template sync, stamp format.
Deliberately outside `backend/tests` so the tooling track does not
change the stamp it reproduces.
