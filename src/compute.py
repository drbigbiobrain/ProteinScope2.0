"""Cached computations shared by every user of the server.

Streamlit reruns a page from the top on every interaction. The functions here
wrap the pure scientific code in ``st.cache_data`` so repeated reruns, and
different users looking at the same protein (for example the built-in
examples), reuse one result instead of recomputing it. ``max_entries`` bounds
the memory each cache can use.
"""

from __future__ import annotations

import streamlit as st

from src.alignment import AlignmentResult, align
from src.prediction import predict_secondary_structure
from src.sequence import (
    calculate_sequence_properties,
    gravy,
    isoelectric_point,
    molecular_weight,
    titration_curve,
)
from src.structure_viz import bfactor_range, chain_summary, phi_psi


@st.cache_data(max_entries=512, show_spinner=False)
def headline(seq: str) -> tuple[float, float, float]:
    """Molecular weight, pI and GRAVY for the dashboard tiles."""
    if not seq:
        return 0.0, 0.0, 0.0
    return molecular_weight(seq), isoelectric_point(seq), gravy(seq)


@st.cache_data(max_entries=512, show_spinner=False)
def properties(seq: str, ph: float) -> dict:
    """All ProtParam-style properties at one pH."""
    return calculate_sequence_properties(seq, ph)


@st.cache_data(max_entries=256, show_spinner=False)
def titration(seq: str) -> tuple[list[float], list[float]]:
    """Net charge from pH 0 to 14."""
    return titration_curve(seq)


@st.cache_data(max_entries=128, show_spinner=False)
def secondary_structure(seq: str) -> dict:
    """Chou-Fasman estimate."""
    return predict_secondary_structure(seq)


@st.cache_data(max_entries=64, show_spinner=False)
def pairwise(a: str, b: str, mode: str, gap_open: float, gap_extend: float) -> AlignmentResult:
    """Pairwise alignment (identical requests are served from the cache)."""
    return align(a, b, mode, gap_open, gap_extend)


def structure_summary(pdb_text: str) -> dict:
    """Torsion angles, chains and B-factor range, computed once when a
    structure is retrieved and stored with it, so reruns never re-parse the
    coordinate file."""
    return {"angles": phi_psi(pdb_text), "chains": chain_summary(pdb_text), "brange": bfactor_range(pdb_text)}
