"""Proof tests for the sequential BE recount runner (next147-C).

Standalone: run with `python -m pytest scripts/recount/test_recount.py`.
Deliberately outside backend/tests so the BE recount stamp itself is
unchanged by this tooling track.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import recount


def test_chunk_files_balanced_contiguous_cover_all():
    files = [f"tests/test_{i:04d}.py" for i in range(1029)]
    chunks = recount.chunk_files(files, 4)
    assert [len(c) for c in chunks] == [258, 257, 257, 257]
    assert [f for c in chunks for f in c] == files  # contiguous, no loss/dup


def test_chunk_files_more_chunks_than_files():
    assert recount.chunk_files(["a.py"], 4) == [["a.py"], [], [], []]


def test_parse_summary_green_with_subtests():
    text = (
        ".... [100%]\n"
        "3622 passed, 12 warnings, 3525 subtests passed in 1307.12s (0:21:47)\n"
    )
    s = recount.parse_summary(text)
    assert s["passed"] == 3622
    assert s["failed"] == 0
    assert s["errors"] == 0
    assert s["subtests_passed"] == 3525
    assert s["failed_ids"] == []


def test_parse_summary_failures_and_ids():
    text = (
        "FAILED tests/test_x.py::test_a - AssertionError\n"
        "FAILED tests/test_y.py::TestB::test_c - ValueError: boom\n"
        "2 failed, 10 passed, 1 skipped, 1 error in 3.5s\n"
    )
    s = recount.parse_summary(text)
    assert s["failed"] == 2
    assert s["passed"] == 10
    assert s["skipped"] == 1
    assert s["errors"] == 1
    assert s["failed_ids"] == [
        "tests/test_x.py::test_a",
        "tests/test_y.py::TestB::test_c",
    ]


def test_parse_summary_missing_raises():
    with pytest.raises(recount.RecountError):
        recount.parse_summary("no summary here\n")


def test_classify_known_vs_new():
    known, new = recount.classify(
        ["tests/test_x.py::test_a", "tests/test_y.py::test_b"],
        ["tests/test_x.py::test_a"],
    )
    assert known == ["tests/test_x.py::test_a"]
    assert new == ["tests/test_y.py::test_b"]


def test_load_known_failures_skips_comments(tmp_path):
    p = tmp_path / "known.txt"
    p.write_text("# comment\n\ntests/test_x.py::test_a  # trailing\n")
    assert recount.load_known_failures(str(p)) == ["tests/test_x.py::test_a"]


def test_lock_refuses_live_holder(tmp_path):
    lock = tmp_path / "recount.lock"
    recount.acquire_lock(str(lock))
    try:
        with pytest.raises(recount.LockHeld):
            recount.acquire_lock(str(lock))
    finally:
        recount.release_lock(str(lock))
    assert not lock.exists()


def test_lock_takes_over_stale(tmp_path):
    lock = tmp_path / "recount.lock"
    lock.write_text("999999999")  # pid that cannot be alive
    recount.acquire_lock(str(lock))
    try:
        assert lock.read_text().strip() == str(os.getpid())
    finally:
        recount.release_lock(str(lock))


def test_env_template_wallet_off_and_debug():
    env = recount.build_env("postgres://u:p@127.0.0.1:5437/db", "s3cret")
    assert env["SHARED_WALLET_ENABLED"] == "false"
    assert env["WALLET_P2P_ENABLED"] == "false"
    assert env["WALLET_PARTNER_P2P_ENABLED"] == "false"
    assert env["WALLET_REAL_MONEY_ENABLED"] == "false"
    assert env["DJANGO_DEBUG"] == "True"
    assert env["PYTEST_REQUIRE_DB"] == "1"
    assert env["DATABASE_URL"].endswith("/db")


def test_env_example_matches_template_keys():
    here = os.path.dirname(os.path.abspath(__file__))
    keys = []
    with open(os.path.join(here, "env.example")) as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                keys.append(line.split("=", 1)[0])
    assert sorted(keys) == sorted(recount.ENV_TEMPLATE_KEYS)


def test_stamp_format_lane_style():
    stamp = recount.format_stamp(
        head="2e89342c1e0ce3803fb7cf948212e36a6dae347d",
        branch="gap-hunt/kepoli-next147-c-20270101",
        chunk_passed=[3622, 1925, 1552, 4017],
        passed=11116,
        failed=0,
        skipped=412,
        xfailed=37,
        xpassed=3,
        deselected=5,
        known=0,
        new=0,
        files=1029,
        port=5437,
        started="2027-01-01T20:30:00+00:00",
        finished="2027-01-01T21:18:00+00:00",
        duration_s=2880,
    )
    assert "11,116 passed / 0 failed" in stamp
    assert "(3622/1925/1552/4017)" in stamp
    assert "wallet 4x False" in stamp
    assert "2e89342c" in stamp
    # Stamp honesty (next147 integrator): skip/xfail counts are in the
    # headline, never hidden inside per-chunk stamp.json detail.
    assert "skipped 412 xfailed 37 xpassed 3 deselected 5" in stamp


def test_parse_summary_skip_xfail_counts():
    s = recount.parse_summary(
        "10 passed, 4 skipped, 2 xfailed, 1 xpassed, 3 deselected in 1.0s\n"
    )
    assert (s["skipped"], s["xfailed"], s["xpassed"], s["deselected"]) == (4, 2, 1, 3)


def test_create_chunk_dbs_retries_initdb_restart(monkeypatch):
    calls = {"n": 0}

    class Out:
        def __init__(self, rc):
            self.returncode = rc
            self.stdout = ""
            self.stderr = "terminating connection" if rc else ""

    def flaky(cmd, **kw):
        calls["n"] += 1
        return Out(1 if calls["n"] <= 2 else 0)

    monkeypatch.setattr(recount, "_run", flaky)
    monkeypatch.setattr(recount.time, "sleep", lambda *_: None)
    recount.create_chunk_dbs("kepoli-recount-pg", 2)
    assert calls["n"] == 4  # 2 dropped + chunk1 + chunk2
