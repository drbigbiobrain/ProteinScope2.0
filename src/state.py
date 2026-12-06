"""Session state helpers: signed-in user, inactivity timeout, active
sequence and analysis history recording."""

from __future__ import annotations

import logging
import sqlite3
import time
from typing import Any

import streamlit as st

from src import auth, db
from src.provenance import SourceRecord, history_links

log = logging.getLogger("proteinscope")

# The signed-in user's row is cached in the session and re-read from the
# database at most this often (or immediately after a change), instead of on
# every widget interaction.
USER_REFRESH_SECONDS = 60


def init_state() -> None:
    """Initialise session keys once per browser session."""
    st.session_state.setdefault("user_id", None)
    st.session_state.setdefault("theme", "dark")
    st.session_state.setdefault("last_activity", time.time())
    st.session_state.setdefault("seq", None)
    st.session_state.setdefault("flash", None)


def enforce_timeout() -> None:
    """Sign out after 30 minutes without interaction."""
    now = time.time()
    if st.session_state.get("user_id") and now - st.session_state.get("last_activity", now) > auth.IDLE_SECONDS:
        logout("You were signed out after 30 minutes of inactivity.")
    st.session_state["last_activity"] = now


def touch() -> None:
    """Record activity from inside a fragment (fragments do not run app.py,
    so without this, working only inside one would count as idle time)."""
    st.session_state["last_activity"] = time.time()


def sign_in(user_id: int) -> None:
    """Mark the session as signed in and restore the stored workspace."""
    st.session_state.pop("_user", None)
    st.session_state["user_id"] = user_id
    st.session_state["last_activity"] = time.time()
    st.session_state["seq"] = db.load_workspace(user_id)


def logout(message: str | None = None) -> None:
    """Clear the session."""
    theme = st.session_state.get("theme", "dark")
    for k in list(st.session_state.keys()):
        del st.session_state[k]
    init_state()
    st.session_state["theme"] = theme
    if message:
        st.session_state["flash"] = message


def current_user() -> dict[str, Any] | None:
    """The signed-in user's record as a dict (cached per session).

    Password salt and hash are not kept in the session.
    """
    uid = st.session_state.get("user_id")
    if not uid:
        return None
    cached = st.session_state.get("_user")
    if cached and cached["id"] == uid and time.time() - cached["_loaded"] < USER_REFRESH_SECONDS:
        return cached
    row = db.get_user(uid)
    if row is None:
        logout("Your account is no longer available.")
        return None
    user = {k: row[k] for k in row.keys() if k not in ("pw_salt", "pw_hash")}
    user["_loaded"] = time.time()
    st.session_state["_user"] = user
    return user


def refresh_user() -> None:
    """Force the next current_user() call to re-read the database."""
    st.session_state.pop("_user", None)


# ------------------------------------------------------------------- sequence
def active_sequence() -> dict[str, Any] | None:
    """Active sequence payload: name, seq, accession, organism, source dict."""
    return st.session_state.get("seq")


def set_sequence(name: str, seq: str, source: SourceRecord, accession: str = "", organism: str = "", origin: str = "Pasted") -> None:
    """Load a sequence into the workspace and persist it for the user."""
    payload = {
        "name": name,
        "seq": seq,
        "accession": accession,
        "organism": organism,
        "origin": origin,
        "source": source.to_dict(),
    }
    st.session_state["seq"] = payload
    for k in ("align_result", "mut_result", "ss_result"):
        st.session_state.pop(k, None)
    uid = st.session_state.get("user_id")
    if uid:
        db.save_workspace(uid, payload)


def clear_sequence() -> None:
    """Remove the active sequence."""
    st.session_state["seq"] = None
    uid = st.session_state.get("user_id")
    if uid:
        db.save_workspace(uid, None)


def sequence_source() -> SourceRecord | None:
    """SourceRecord of the active sequence."""
    s = active_sequence()
    return SourceRecord.from_dict(s["source"]) if s and s.get("source") else None


def record(tool: str, summary: str, sources: list[SourceRecord], method_keys: list[str], sequence_name: str | None = None) -> None:
    """Save an analysis_history entry, de-duplicated within one session for
    identical consecutive runs."""
    uid = st.session_state.get("user_id")
    if not uid:
        return
    s = active_sequence()
    name = sequence_name or (s["name"] if s else "No sequence")
    sig = (tool, name, summary)
    if st.session_state.get("_last_record") == sig:
        return
    try:
        db.add_history(uid, tool, name, summary, history_links(sources, method_keys))
    except sqlite3.OperationalError:
        # Under very heavy load a history write may time out; the analysis
        # itself must still be shown, so log and carry on.
        log.warning("analysis history write skipped (database busy)", exc_info=True)
        return
    st.session_state["_last_record"] = sig
