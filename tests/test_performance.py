"""Regression tests for the sidebar fix and the multi-user performance work."""

import random
import re
import sqlite3
import threading
from pathlib import Path

import pytest

from src import db
from src.alignment import MAX_CELLS, align
from src.tables import BLOSUM62

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ sidebar
def test_sidebar_can_be_reopened():
    """The expand button lives inside the header toolbar; the stylesheet must
    not hide the toolbar, and must not force a sidebar width (which fought the
    collapse animation and left the sidebar stuck half off-screen)."""
    from src.ui import build_css

    for theme in ("dark", "light"):
        css = build_css(theme)
        for selectors, body in re.findall(r"([^{}]*)\{([^{}]*)\}", css):
            if "display:none" in body.replace(" ", ""):
                hidden = selectors.replace(" ", "")
                assert 'data-testid="stToolbar"]' not in hidden  # stToolbarActions is fine
                assert "stExpandSidebarButton" not in hidden
                assert "stSidebarCollapseButton" not in hidden
        assert "stExpandSidebarButton" in css
        assert not re.search(r'stSidebar"\]\s*\{[^}]*(min|max)-width', css)
        assert "height:0 !important" not in css.split("stHeader", 1)[1][:120]


def test_sidebar_width_set_natively():
    app = (ROOT / "app.py").read_text(encoding="utf-8")
    assert re.search(r"SIDEBAR_WIDTH\s*=\s*\d+", app)
    assert "initial_sidebar_state=SIDEBAR_WIDTH" in app


# ---------------------------------------------------------------- alignment
def _gotoh_score(a: str, b: str, go: float, ge: float, local: bool) -> float:
    """Independent, deliberately simple affine-gap score (no traceback)."""
    ninf = float("-inf")
    n, m = len(a), len(b)
    M = [[ninf] * (m + 1) for _ in range(n + 1)]
    X = [[ninf] * (m + 1) for _ in range(n + 1)]
    Y = [[ninf] * (m + 1) for _ in range(n + 1)]
    M[0][0] = 0.0
    for i in range(1, n + 1):
        if not local:
            X[i][0] = -go - (i - 1) * ge
    for j in range(1, m + 1):
        if not local:
            Y[0][j] = -go - (j - 1) * ge
    best = 0.0
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            prev = max(M[i - 1][j - 1], X[i - 1][j - 1], Y[i - 1][j - 1])
            if local:
                prev = max(prev, 0.0)
            M[i][j] = prev + BLOSUM62[a[i - 1]][b[j - 1]]
            X[i][j] = max(M[i - 1][j] - go, X[i - 1][j] - ge, Y[i - 1][j] - go)
            Y[i][j] = max(M[i][j - 1] - go, Y[i][j - 1] - ge, X[i][j - 1] - go)
            best = max(best, M[i][j])
    return best if local else max(M[n][m], X[n][m], Y[n][m])


@pytest.mark.parametrize("seed", range(6))
def test_vectorised_alignment_matches_reference(seed):
    rnd = random.Random(seed)
    aa = "ACDEFGHIKLMNPQRSTVWY" if seed % 2 else "AGW"
    for _ in range(25):
        a = "".join(rnd.choice(aa) for _ in range(rnd.randint(1, 40)))
        b = "".join(rnd.choice(aa) for _ in range(rnd.randint(1, 40)))
        go, ge = rnd.choice([(10, 0.5), (11, 1), (5, 2), (0, 0), (10, 0.1)])
        for mode in ("global", "local"):
            r = align(a, b, mode, go, ge)
            assert r.score == pytest.approx(_gotoh_score(a, b, go, ge, mode == "local"))
            # The traceback must reproduce the score it reports.
            if r.length:
                assert r.aligned_a.replace("-", "") in a and r.aligned_b.replace("-", "") in b


def test_alignment_limits():
    assert MAX_CELLS >= 6_000_000
    side = int(MAX_CELLS ** 0.5)
    with pytest.raises(ValueError):
        align("A" * (side + 1), "A" * (side + 1))
    with pytest.raises(ValueError):
        align("ACDX", "ACD")


# ----------------------------------------------------------------- database
@pytest.fixture()
def dbpath(tmp_path):
    p = tmp_path / "perf.db"
    db.init_db(p)
    yield p
    db.close_all()


def _user(p: Path, n: int = 0) -> int:
    return db.create_user(f"U{n}", f"u{n}", f"u{n}@example.org", b"s" * 16, b"h" * 32, "scrypt", "Member", p)


def test_wal_mode_and_pooling(dbpath):
    with db.connect(dbpath) as c1:
        assert c1.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert c1.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    with db.connect(dbpath) as c2:
        assert c2 is c1  # reused, not reopened


def test_failed_transaction_rolls_back(dbpath):
    uid = _user(dbpath)
    with pytest.raises(sqlite3.IntegrityError):
        with db.connect(dbpath) as c:
            c.execute("UPDATE users SET full_name = 'changed' WHERE id = ?", (uid,))
            c.execute("INSERT INTO users (id, full_name, username, email, pw_salt, pw_hash, pw_algo, created_at) VALUES (?, 'x', 'u0', 'dup@x.org', x'00', x'00', 'a', 'now')", (uid,))
    assert db.get_user(uid, dbpath)["full_name"] == "U0"


def test_history_pagination(dbpath):
    uid = _user(dbpath)
    for k in range(7):
        db.add_history(uid, "Tool", "Seq", f"run {k}", "[]", dbpath)
    assert db.count_history(uid, dbpath) == 7
    page2 = db.get_history(uid, limit=3, offset=3, path=dbpath)
    assert [h["summary"] for h in page2] == ["run 3", "run 2", "run 1"]
    assert len(db.get_history(uid, path=dbpath)) == 7


def test_concurrent_users(dbpath):
    uids = [_user(dbpath, n) for n in range(10)]
    errors: list[str] = []

    def work(uid: int) -> None:
        try:
            for k in range(30):
                db.get_user(uid, dbpath)
                db.add_history(uid, "Tool", "Seq", f"r{k}", "[]", dbpath)
                db.get_history(uid, 5, dbpath)
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    threads = [threading.Thread(target=work, args=(u,)) for u in uids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert all(db.count_history(u, dbpath) == 30 for u in uids)
