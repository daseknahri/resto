#!/usr/bin/env python3
"""Sequential backend recount runner — one command, one stamp.

Replaces the per-lane folklore (.ps1 chain + hand-tuned pg + env
remembered from the last round) with a repo tool:

    python scripts/recount/recount.py [--expect-passed 11140]
    [--expect-skipped N]  # optional, once a stamp baseline exists

What it does, in order:
  1. Refuses to run beside another recount (global lock file with a
     live-pid check; stale locks are taken over). Parallel recounts
     are a proven false-red factory in this repo.
  2. Refuses a dirty worktree and refuses backend/.env (the eye
     stack's env must never leak into a recount; run from a clean
     worktree). Overrides exist for deliberate exceptions.
  3. Starts a throwaway tuned Postgres (docker, fsync off), one
     database per chunk, random password generated per run and
     never printed. Container removed afterwards unless --keep-pg.
  4. Runs backend/tests/test_*.py sequentially in contiguous
     alphabetical chunks (default 4), wallet 4x false, DJANGO_DEBUG
     on (see env.example), one chunk at a time, single owner.
  5. Classifies failures against known-failures.txt and prints one
     stamp in lane-record format, also written as .md + .json.

Exit codes: 0 = no new failures (and --expect-passed matched if
given), 1 = new failures / expectation mismatch, 2 = precondition
refusal, 3 = another recount holds the lock.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime

WALLET_KEYS = (
    "SHARED_WALLET_ENABLED",
    "WALLET_P2P_ENABLED",
    "WALLET_PARTNER_P2P_ENABLED",
    "WALLET_REAL_MONEY_ENABLED",
)

# Keys the runner sets for every chunk. env.example mirrors this list;
# a proof test keeps the two in sync.
ENV_TEMPLATE_KEYS = (
    "DATABASE_URL",
    "DJANGO_SECRET_KEY",
    "DJANGO_DEBUG",
    "PYTEST_REQUIRE_DB",
) + WALLET_KEYS

# Inherited keys scrubbed so a developer shell cannot drift the stamp.
SCRUB_KEYS = ("REDIS_URL",)


class RecountError(Exception):
    pass


class LockHeld(RecountError):
    pass


def chunk_files(files, n):
    """Split sorted files into n contiguous balanced chunks."""
    if n < 1:
        raise RecountError("chunks must be >= 1")
    base, extra = divmod(len(files), n)
    chunks, start = [], 0
    for i in range(n):
        size = base + (1 if i < extra else 0)
        chunks.append(list(files[start : start + size]))
        start += size
    return chunks


_SUMMARY_KEYS = {
    "passed": "passed",
    "failed": "failed",
    "error": "errors",
    "errors": "errors",
    "skipped": "skipped",
    "xfailed": "xfailed",
    "xpassed": "xpassed",
    "deselected": "deselected",
}


def parse_summary(text):
    """Parse a pytest -q -rf log tail into counts + failed node ids."""
    import re

    failed_ids = []
    for line in text.splitlines():
        if line.startswith("FAILED "):
            node = line[len("FAILED ") :].split(" - ")[0].strip()
            if node:
                failed_ids.append(node)
    summary = None
    for line in reversed(text.splitlines()):
        if re.search(r"\d+ (passed|failed|error)", line) and " in " in line:
            summary = line
            break
    if summary is None:
        raise RecountError("no pytest summary line found in chunk log")
    counts = {v: 0 for v in _SUMMARY_KEYS.values()}
    counts["subtests_passed"] = 0
    for num, label in re.findall(r"(\d+) ([a-z ]+?)(?=,| in )", summary):
        label = label.strip()
        if label == "subtests passed":
            counts["subtests_passed"] = int(num)
        elif label in _SUMMARY_KEYS:
            counts[_SUMMARY_KEYS[label]] = int(num)
    counts["failed_ids"] = failed_ids
    counts["summary_line"] = summary.strip()
    return counts


def load_known_failures(path):
    patterns = []
    if not path or not os.path.exists(path):
        return patterns
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.split("#", 1)[0].strip()
            if line:
                patterns.append(line)
    return patterns


def classify(failed_ids, known_patterns):
    known, new = [], []
    for node in failed_ids:
        if any(p == node or p in node for p in known_patterns):
            known.append(node)
        else:
            new.append(node)
    return known, new


def pid_alive(pid):
    if pid <= 0:
        return False
    if os.name == "nt":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            check=False,
            text=True,
        )
        return str(pid) in out.stdout
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError, OSError):
        return False
    return True


def default_lock_path():
    return os.environ.get(
        "KEPOLI_RECOUNT_LOCK",
        os.path.join(tempfile.gettempdir(), "kepoli-recount.lock"),
    )


def acquire_lock(path):
    """Create the lock or raise LockHeld if a live recount holds it."""
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                with open(path) as fh:
                    holder = int(fh.read().strip() or "0")
            except (OSError, ValueError):
                holder = 0
            if holder and holder != os.getpid() and pid_alive(holder):
                raise LockHeld(
                    f"another recount holds {path} (pid {holder}); "
                    "never run two recounts in parallel"
                )
            if holder == os.getpid():
                raise LockHeld(f"recount lock already held by this process ({path})")
            try:
                os.remove(path)  # stale lock: holder is gone
            except OSError:
                pass
            continue
        with os.fdopen(fd, "w") as fh:
            fh.write(str(os.getpid()))
        return
    raise LockHeld(f"could not acquire recount lock {path}")


def release_lock(path):
    try:
        with open(path) as fh:
            mine = fh.read().strip() == str(os.getpid())
        if mine:
            os.remove(path)
    except OSError:
        pass


def build_env(database_url, secret_key, base=None):
    env = dict(os.environ if base is None else base)
    for key in SCRUB_KEYS:
        env.pop(key, None)
    env.update(
        DATABASE_URL=database_url,
        DJANGO_SECRET_KEY=secret_key,
        DJANGO_DEBUG="True",
        PYTEST_REQUIRE_DB="1",
    )
    for key in WALLET_KEYS:
        env[key] = "false"
    return env


def format_stamp(
    *,
    head,
    branch,
    chunk_passed,
    passed,
    failed,
    skipped=0,
    xfailed=0,
    xpassed=0,
    deselected=0,
    known,
    new,
    files,
    port,
    started,
    finished,
    duration_s,
):
    per_chunk = "/".join(str(c) for c in chunk_passed)
    return "\n".join(
        [
            (
                f"BE sequential recount **{passed:,} passed / {failed} failed** "
                f"({per_chunk}) skipped {skipped} xfailed {xfailed} "
                f"xpassed {xpassed} deselected {deselected}"
            ),
            (
                f"head {head} branch {branch} chunks {len(chunk_passed)} "
                f"files {files} known-failures {known} new-failures {new}"
            ),
            "wallet 4x False (" + "/".join(WALLET_KEYS) + "=false)",
            (
                "env DJANGO_DEBUG=True PYTEST_REQUIRE_DB=1 pg throwaway tuned "
                "(fsync=off synchronous_commit=off full_page_writes=off) "
                f"port {port}"
            ),
            f"started {started} finished {finished} duration {duration_s}s",
        ]
    )


def _run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, check=False, **kw)


def git(repo, *args):
    out = _run(["git", "-C", repo, *args])
    return out.stdout.strip()


def collect_test_files(repo):
    tests_dir = os.path.join(repo, "backend", "tests")
    names = sorted(
        n
        for n in os.listdir(tests_dir)
        if n.startswith("test_") and n.endswith(".py")
    )
    return [f"tests/{n}" for n in names]


def start_pg(container, port, password):
    existing = _run(["docker", "ps", "-a", "--format", "{{.Names}}"])
    if container in existing.stdout.split():
        raise RecountError(
            f"container {container} already exists (another recount or a "
            "kept pg); remove it first: docker rm -f -v " + container
        )
    out = _run(
        [
            "docker", "run", "-d", "--name", container,
            "-e", "POSTGRES_USER=kepoli_recount",
            "-e", f"POSTGRES_PASSWORD={password}",
            "-e", "POSTGRES_DB=kepoli_recount",
            "-p", f"127.0.0.1:{port}:5432",
            "postgres:16-alpine",
            "-c", "fsync=off",
            "-c", "synchronous_commit=off",
            "-c", "full_page_writes=off",
        ]
    )
    if out.returncode != 0:
        raise RecountError(f"docker run failed: {out.stderr.strip()}")
    # pg_isready alone is not enough: during initdb a temporary server
    # answers, then restarts and drops connections. Require a real
    # SELECT 1 through psql before declaring readiness.
    for _ in range(90):
        ready = _run(
            ["docker", "exec", container, "psql", "-U", "kepoli_recount",
             "-d", "postgres", "-tAc", "SELECT 1"]
        )
        if ready.returncode == 0 and ready.stdout.strip() == "1":
            return
        time.sleep(1)
    raise RecountError("throwaway pg did not become ready in 90s")


def create_chunk_dbs(container, chunks, attempts=30):
    for i in range(1, chunks + 1):
        db = f"kep_recount_chunk{i}"
        out = None
        for _ in range(attempts):
            out = _run(
                [
                    "docker", "exec", container, "psql", "-U", "kepoli_recount",
                    "-d", "postgres", "-c", f"CREATE DATABASE {db}",
                ]
            )
            if out.returncode == 0:
                break
            time.sleep(1)  # initdb restart window: connection dropped
        if out is None or out.returncode != 0:
            detail = out.stderr.strip() if out else "no attempt"
            raise RecountError(f"create {db} failed: {detail}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=None, help="repo root (default: two levels up)")
    ap.add_argument("--chunks", type=int, default=4)
    ap.add_argument("--port", type=int, default=5437)
    ap.add_argument("--container", default="kepoli-recount-pg")
    ap.add_argument("--python", default=sys.executable)
    ap.add_argument("--known-failures", default=None)
    ap.add_argument("--expect-passed", type=int, default=None)
    ap.add_argument("--expect-skipped", type=int, default=None,
                    help="fail if total skipped != N (baseline drift)")
    ap.add_argument("--state-dir", default=None)
    ap.add_argument("--resume", action="store_true",
                    help="skip chunks already done in the state dir")
    ap.add_argument("--keep-pg", action="store_true")
    ap.add_argument("--allow-dirty", action="store_true")
    ap.add_argument("--allow-dotenv", action="store_true")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the plan and exit; takes no lock, runs nothing")
    args = ap.parse_args(argv)

    repo = args.repo or os.path.abspath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
    )
    known_path = args.known_failures or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "known-failures.txt"
    )
    head = git(repo, "rev-parse", "HEAD")
    branch = git(repo, "branch", "--show-current") or "(detached)"
    dirty = git(repo, "status", "--porcelain")
    files = collect_test_files(repo)
    chunks = chunk_files(files, args.chunks)
    lock_path = default_lock_path()

    if args.dry_run:
        print(f"repo {repo}")
        print(f"head {head} branch {branch} dirty {len(dirty.splitlines()) if dirty else 0}")
        print(f"backend/.env present {os.path.exists(os.path.join(repo, 'backend', '.env'))}")
        print(f"lock {lock_path} held {os.path.exists(lock_path)}")
        for i, chunk in enumerate(chunks, 1):
            print(f"chunk{i} files={len(chunk)} "
                  f"first={chunk[0] if chunk else '-'} last={chunk[-1] if chunk else '-'}")
        print("env keys " + " ".join(ENV_TEMPLATE_KEYS) + " (values redacted)")
        print(f"pg throwaway tuned container {args.container} port {args.port}")
        return 0

    if dirty and not args.allow_dirty:
        print("REFUSED: worktree dirty; recount stamps a clean head "
              "(--allow-dirty to override)", file=sys.stderr)
        return 2
    if os.path.exists(os.path.join(repo, "backend", ".env")) and not args.allow_dotenv:
        print("REFUSED: backend/.env present; never recount against the eye "
              "env — use a clean worktree (--allow-dotenv to override)",
              file=sys.stderr)
        return 2

    try:
        acquire_lock(lock_path)
    except LockHeld as exc:
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 3

    started_dt = datetime.now(UTC)
    state_dir = args.state_dir or os.path.join(
        tempfile.gettempdir(), f"kepoli-recount-{head[:12]}"
    )
    os.makedirs(state_dir, exist_ok=True)
    password = secrets.token_urlsafe(24)
    secret_key = secrets.token_urlsafe(32)
    results = []
    try:
        start_pg(args.container, args.port, password)
        create_chunk_dbs(args.container, args.chunks)
        for i, chunk in enumerate(chunks, 1):
            if not chunk:
                results.append({"passed": 0, "failed": 0, "errors": 0,
                                "skipped": 0, "xfailed": 0, "xpassed": 0,
                                "deselected": 0, "subtests_passed": 0,
                                "failed_ids": [], "summary_line": "empty chunk"})
                continue
            digest = hashlib.sha256(
                (head + "\n" + "\n".join(chunk)).encode()
            ).hexdigest()
            done_path = os.path.join(state_dir, f"chunk{i}.json")
            if args.resume and os.path.exists(done_path):
                with open(done_path) as fh:
                    saved = json.load(fh)
                if saved.get("digest") == digest:
                    print(f"chunk{i} resume-skip {saved['summary_line']}", flush=True)
                    results.append(saved)
                    continue
            db_url = (
                f"postgres://kepoli_recount:{password}"
                f"@127.0.0.1:{args.port}/kep_recount_chunk{i}"
            )
            env = build_env(db_url, secret_key)
            log_path = os.path.join(state_dir, f"chunk{i}.log")
            print(f"chunk{i} launch files={len(chunk)} "
                  f"{datetime.now(UTC).isoformat()}", flush=True)
            with open(log_path, "w", encoding="utf-8") as log:
                proc = subprocess.run(
                    [args.python, "-u", "-m", "pytest", "-q",
                     "-p", "no:cacheprovider", "-rf", "-rs",
                     "--basetemp", os.path.join(state_dir, f"basetemp{i}"),
                     *chunk],
                    cwd=os.path.join(repo, "backend"),
                    env=env, stdout=log, stderr=subprocess.STDOUT, check=False,
                )
            with open(log_path, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            result = parse_summary(text)
            result.update(digest=digest, exit=proc.returncode, chunk=i)
            with open(done_path, "w") as fh:
                json.dump(result, fh, indent=1)
            print(f"chunk{i} done exit={proc.returncode} "
                  f"{result['summary_line']}", flush=True)
            results.append(result)
    finally:
        if not args.keep_pg:
            _run(["docker", "rm", "-f", "-v", args.container])
        release_lock(lock_path)

    finished_dt = datetime.now(UTC)
    passed = sum(r["passed"] for r in results)
    failed = sum(r["failed"] for r in results)
    errors = sum(r["errors"] for r in results)
    skipped = sum(r.get("skipped", 0) for r in results)
    xfailed = sum(r.get("xfailed", 0) for r in results)
    xpassed = sum(r.get("xpassed", 0) for r in results)
    deselected = sum(r.get("deselected", 0) for r in results)
    failed_ids = [n for r in results for n in r["failed_ids"]]
    known, new = classify(failed_ids, load_known_failures(known_path))
    stamp = format_stamp(
        head=head, branch=branch,
        chunk_passed=[r["passed"] for r in results],
        passed=passed, failed=failed, skipped=skipped, xfailed=xfailed,
        xpassed=xpassed, deselected=deselected,
        known=len(known), new=len(new) + errors,
        files=len(files), port=args.port,
        started=started_dt.isoformat(), finished=finished_dt.isoformat(),
        duration_s=int((finished_dt - started_dt).total_seconds()),
    )
    print(stamp)
    if known:
        print("known failures:\n  " + "\n  ".join(known))
    if new:
        print("NEW failures (rerun alone before calling red):\n  "
              + "\n  ".join(new))
    with open(os.path.join(state_dir, "stamp.md"), "w", encoding="utf-8") as fh:
        fh.write(stamp + "\n")
    with open(os.path.join(state_dir, "stamp.json"), "w") as fh:
        json.dump(
            {"head": head, "branch": branch, "passed": passed,
             "failed": failed, "errors": errors, "skipped": skipped,
             "xfailed": xfailed, "xpassed": xpassed,
             "deselected": deselected, "known": known, "new": new,
             "chunks": results, "stamp": stamp},
            fh, indent=1,
        )
    print(f"state {state_dir}")
    if new or errors:
        return 1
    if args.expect_passed is not None and passed != args.expect_passed:
        print(f"EXPECTATION MISMATCH: passed {passed} != {args.expect_passed}",
              file=sys.stderr)
        return 1
    if args.expect_skipped is not None and skipped != args.expect_skipped:
        print(f"EXPECTATION MISMATCH: skipped {skipped} != {args.expect_skipped}",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RecountError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
