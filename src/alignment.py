"""Pairwise alignment with affine gaps and BLOSUM62.

Global: Needleman-Wunsch (REFERENCES key "needleman_wunsch1970").
Local: Smith-Waterman (key "smith_waterman1981").
Affine gap recurrences follow Gotoh (key "gotoh1982"); scores use BLOSUM62
(key "blosum62"). A gap of length L costs open + (L - 1) * extend.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from src.tables import AA_ORDER, BLOSUM62

NEG_INF = float("-inf")
# The DP fill is vectorised with NumPy and only the three traceback matrices
# (one byte per cell each) are kept in memory, so 12 million cells need about
# 36 MB instead of the ~700 MB the pure-Python version used for 6 million.
MAX_CELLS = 12_000_000

_INDEX = {aa: k for k, aa in enumerate(AA_ORDER)}
_MATRIX = np.array([[BLOSUM62[a][b] for b in AA_ORDER] for a in AA_ORDER], dtype=np.float64)


@dataclass
class AlignmentResult:
    """Outcome of a pairwise alignment."""

    mode: str
    score: float
    aligned_a: str
    aligned_b: str
    markers: str
    start_a: int
    end_a: int
    start_b: int
    end_b: int
    length: int
    identities: int
    similarities: int
    gaps: int

    @property
    def identity_pct(self) -> float:
        """Identity as a percentage of alignment length."""
        return 100 * self.identities / self.length if self.length else 0.0

    @property
    def similarity_pct(self) -> float:
        """Similarity (positive BLOSUM62 scores) as a percentage of alignment length."""
        return 100 * self.similarities / self.length if self.length else 0.0

    @property
    def gap_pct(self) -> float:
        """Gaps as a percentage of alignment length."""
        return 100 * self.gaps / self.length if self.length else 0.0


def substitution_score(a: str, b: str) -> int:
    """BLOSUM62 score for a residue pair (blosum62)."""
    return BLOSUM62[a][b]


def _pick3(c0: np.ndarray, c1: np.ndarray, c2: np.ndarray, t1: int, t2: int) -> tuple[np.ndarray, np.ndarray]:
    """Element-wise max of three candidates with fixed tie preference c0 > c1 > c2.

    Returns the values and the traceback codes (0, ``t1`` or ``t2``).
    """
    first = (c0 >= c1) & (c0 >= c2)
    second = ~first & (c1 >= c2)
    val = np.where(first, c0, np.where(second, c1, c2))
    code = np.where(first, 0, np.where(second, t1, t2)).astype(np.uint8)
    return val, code


def align(a: str, b: str, mode: str = "global", gap_open: float = 10.0, gap_extend: float = 0.5) -> AlignmentResult:
    """Align two protein sequences.

    ``mode`` is "global" (needleman_wunsch1970) or "local"
    (smith_waterman1981); affine gaps as in gotoh1982, BLOSUM62 scoring.
    """
    if mode not in ("global", "local"):
        raise ValueError("mode must be 'global' or 'local'")
    if not a or not b:
        raise ValueError("Both sequences must be non-empty.")
    if gap_open < 0 or gap_extend < 0:
        raise ValueError("Gap penalties must be non-negative.")
    if len(a) * len(b) > MAX_CELLS:
        raise ValueError(
            f"The alignment matrix would have {len(a) * len(b):,} cells; the limit is {MAX_CELLS:,}."
        )
    try:
        ia = np.fromiter((_INDEX[c] for c in a), dtype=np.intp, count=len(a))
        ib = np.fromiter((_INDEX[c] for c in b), dtype=np.intp, count=len(b))
    except KeyError as exc:
        raise ValueError(f"Residue {exc.args[0]!r} is not one of the 20 standard amino acids.") from None

    local = mode == "local"
    n, m = len(a), len(b)
    go, ge = float(gap_open), float(gap_extend)
    cols = np.arange(m + 1, dtype=np.float64)

    # M: match/mismatch, X: gap in b (consume a), Y: gap in a (consume b).
    # Only the previous score row is kept; traceback: 0 = from M, 1 = from X,
    # 2 = from Y, 3 = stop (local).
    TM = np.zeros((n + 1, m + 1), dtype=np.uint8)
    TX = np.zeros((n + 1, m + 1), dtype=np.uint8)
    TY = np.zeros((n + 1, m + 1), dtype=np.uint8)

    Mp = np.full(m + 1, NEG_INF)
    Xp = np.full(m + 1, NEG_INF)
    Yp = np.full(m + 1, NEG_INF)
    Mp[0] = 0.0
    if not local:
        Yp[1:] = -go - (cols[1:] - 1) * ge
        TY[0, 2:] = 2

    best, bi, bj = 0.0, 0, 0
    Mi = np.empty(m + 1)
    Xi = np.empty(m + 1)
    Yi = np.empty(m + 1)
    for i in range(1, n + 1):
        sub = _MATRIX[ia[i - 1], ib]

        # M (diagonal move)
        v, t = _pick3(Mp[:-1], Xp[:-1], Yp[:-1], 1, 2)
        if local:
            stop = v < 0
            v = np.where(stop, 0.0, v)
            t[stop] = 3
        Mi[0] = NEG_INF
        Mi[1:] = v + sub
        TM[i, 1:] = t

        # X (gap in b, vertical move) depends only on the previous row
        Xi[0] = NEG_INF if local else -go - (i - 1) * ge
        if not local and i > 1:
            TX[i, 0] = 1
        Xi[1:], TX[i, 1:] = _pick3(Mp[1:] - go, Xp[1:] - ge, Yp[1:] - go, 1, 2)

        # Y (gap in a, horizontal move): Y[j] = max(open[j-1], Y[j-1] - ge), a
        # running maximum that NumPy evaluates without a Python loop.
        opening = np.maximum(Mi[:-1], Xi[:-1]) - go
        Yi[0] = NEG_INF
        Yi[1:] = np.maximum.accumulate(opening + cols[:-1] * ge) - cols[:-1] * ge
        o, e, xo = Mi[:-1] - go, Yi[:-1] - ge, Xi[:-1] - go
        from_m = (o >= e) & (o >= xo)
        from_y = ~from_m & (e >= xo)
        TY[i, 1:] = np.where(from_m, 0, np.where(from_y, 2, 1))

        if local:
            k = int(np.argmax(Mi[1:]))
            if Mi[k + 1] > best:
                best, bi, bj = float(Mi[k + 1]), i, k + 1
        Mp, Mi = Mi, Mp
        Xp, Xi = Xi, Xp
        Yp, Yi = Yi, Yp

    if local:
        i, j, state, score = bi, bj, 0, best
        if best <= 0:
            return AlignmentResult(mode, 0.0, "", "", "", 0, 0, 0, 0, 0, 0, 0, 0)
    else:
        i, j = n, m
        cands = [(float(Mp[m]), 0), (float(Xp[m]), 1), (float(Yp[m]), 2)]
        score, state = max(cands, key=lambda c: c[0])

    end_a, end_b = i, j
    ra: list[str] = []
    rb: list[str] = []
    while i > 0 or j > 0:
        if state == 0:
            if i == 0 or j == 0:
                break
            t = int(TM[i, j])
            ra.append(a[i - 1])
            rb.append(b[j - 1])
            i -= 1
            j -= 1
            if t == 3:
                break
            state = t
            if local and i == 0 and j == 0:
                break
        elif state == 1:
            t = int(TX[i, j])
            ra.append(a[i - 1])
            rb.append("-")
            i -= 1
            state = t
        else:
            t = int(TY[i, j])
            ra.append("-")
            rb.append(b[j - 1])
            j -= 1
            state = t
        if local and state == 0 and (i == 0 or j == 0):
            break
    aa, bb = "".join(reversed(ra)), "".join(reversed(rb))
    start_a, start_b = i + 1, j + 1
    markers, ident, sim, gaps = [], 0, 0, 0
    for x, y in zip(aa, bb):
        if x == "-" or y == "-":
            markers.append(" ")
            gaps += 1
        elif x == y:
            markers.append("|")
            ident += 1
            sim += 1
        elif BLOSUM62[x][y] > 0:
            markers.append(":")
            sim += 1
        elif BLOSUM62[x][y] == 0:
            markers.append(".")
        else:
            markers.append(" ")
    return AlignmentResult(
        mode=mode,
        score=float(score),
        aligned_a=aa,
        aligned_b=bb,
        markers="".join(markers),
        start_a=start_a,
        end_a=end_a,
        start_b=start_b,
        end_b=end_b,
        length=len(aa),
        identities=ident,
        similarities=sim,
        gaps=gaps,
    )


def format_alignment(res: AlignmentResult, name_a: str = "Query", name_b: str = "Subject", width: int = 60) -> str:
    """Render an alignment in blocks with position numbers and match markers."""
    la, lb = name_a[:14], name_b[:14]
    pad = max(len(la), len(lb), 5)
    out: list[str] = []
    ia, ib = res.start_a, res.start_b
    for k in range(0, res.length, width):
        sa, sb, sm = res.aligned_a[k : k + width], res.aligned_b[k : k + width], res.markers[k : k + width]
        na = len(sa) - sa.count("-")
        nb = len(sb) - sb.count("-")
        out.append(f"{la:<{pad}} {ia:>6} {sa} {ia + na - 1 if na else ia - 1}")
        out.append(f"{'':<{pad}} {'':>6} {sm}")
        out.append(f"{lb:<{pad}} {ib:>6} {sb} {ib + nb - 1 if nb else ib - 1}")
        out.append("")
        ia += na
        ib += nb
    return "\n".join(out)


def alignment_report(res: AlignmentResult, name_a: str, name_b: str, gap_open: float, gap_extend: float) -> str:
    """Plain-text summary plus formatted alignment."""
    algo = "Needleman-Wunsch (global)" if res.mode == "global" else "Smith-Waterman (local)"
    lines = [
        f"Algorithm: {algo}",
        "Matrix: BLOSUM62",
        f"Gap open: {gap_open}  Gap extend: {gap_extend}",
        f"Sequence A: {name_a}",
        f"Sequence B: {name_b}",
        f"Length: {res.length}",
        f"Identity: {res.identities}/{res.length} ({res.identity_pct:.1f}%)",
        f"Similarity: {res.similarities}/{res.length} ({res.similarity_pct:.1f}%)",
        f"Gaps: {res.gaps}/{res.length} ({res.gap_pct:.1f}%)",
        f"Score: {res.score:.1f}",
        "",
        format_alignment(res, name_a, name_b),
    ]
    return "\n".join(lines)
