# ProteinScope

A Streamlit protein analysis platform with authentication, seven analysis modules
and full source traceability.

## What changed in this version

**Sidebar bug fixed.** Closing the side menu made it disappear for good. The
stylesheet hid Streamlit's header toolbar (`stToolbar`), which is where the
"expand sidebar" button lives, and it forced the sidebar to 384 px with
`min-width`/`max-width`, which fought Streamlit's collapse animation and left
the menu stuck half off-screen. The width is now set natively with
`st.set_page_config(initial_sidebar_state=384)`, only the deploy button, main
menu and status widget are hidden, and both the collapse (`<<`) and expand
(`>>`) buttons are always visible. On phones the menu now starts closed and
opens from the `>>` button. `tests/test_performance.py` guards against the bug
returning.

**Faster for each user and for many users at once.**

| Change | Where | Effect (measured) |
| --- | --- | --- |
| Alignment DP vectorised with NumPy; only 1-byte traceback matrices kept | `src/alignment.py` | 2,400 x 2,400 alignment: 2.5 s / 694 MB to 0.27 s / 53 MB; identical results to the old code on 1,200 random cases |
| Built Plotly figures cached process-wide by inputs + theme | `src/viz.py` | Physicochemical page rerun 60 ms to 15 ms; residue profiles 43 ms to 16 ms |
| Shared, bounded caches for properties, titration, Chou-Fasman, alignment | `src/compute.py` | Same protein viewed by many users is computed once |
| Fragments (`@st.fragment`) for the helical wheel, 3D viewer, STRING section and sign-up form | views | Only that section reruns: changing the helical wheel sends 12 KB instead of 36 KB; the 3D viewer is no longer re-sent when STRING changes |
| SQLite in WAL mode, pooled connections, schema created once per process, busy timeout | `src/db.py` | DB work for 60 concurrent users 6.9 s to 4.0 s; writers wait up to 15 s for each other instead of erroring |
| Signed-in user cached in the session (re-read every 60 s or after a change); password hash no longer kept in session | `src/state.py` | One less DB query per click |
| Keep-alive HTTP sessions; caches of external data capped (`max_entries`) | `src/structure_api.py` | Large PDB/AlphaFold files from many users cannot exhaust memory |
| Stylesheet, icons and helix built once per theme; count-up script only re-sent when metrics change; helix rungs no longer animate forever | `src/ui.py` | Less work per rerun and in the browser |
| Analysis history paginated (50 per page) | `views/account.py` | Account page no longer slows down as history grows |
| `st.components.v1.html` (deprecated) replaced by `st.iframe` | 3D viewer | Ready for the next Streamlit release |

End-to-end, 12 simultaneous browser users (log in, load a protein, open
four modules, align two 1,000-residue sequences) on one 4-core machine: server
CPU 27.2 s to 19.7 s, median click 2.2 s to 1.6 s, slowest click 6.9 s to
4.4 s, median alignment 4.0 s to 1.9 s, no errors in either version. (The
browsers ran on the same machine as the server, so absolute times are
pessimistic.)

## Folder structure

```
protein_analyzer/
  app.py                       entry point: environment setup, login gate, sidebar, routing
  requirements.txt
  .streamlit/config.toml       theme (same palette as src/ui.py)
  src/
    __init__.py
    auth.py                    salted scrypt / PBKDF2 hashing, sign-up, lockout, password change
    db.py                      SQLite (WAL, pooled connections): users, workspace, analysis_history
    state.py                   session state, cached user, inactivity timeout, history recording
    compute.py                 shared, bounded caches around the scientific functions
    ui.py                      CSS design system, layout components, helix, render_sources()
    viz.py                     shared Plotly theme and chart builders (figures cached per inputs + theme)
    sequence.py                FASTA parsing, validation, translation, ProtParam properties, scales
    prediction.py              Chou-Fasman secondary structure estimate
    alignment.py               Needleman-Wunsch / Smith-Waterman, affine gaps, BLOSUM62 (NumPy)
    mutation.py                point-mutation parsing and effects
    structure_api.py           UniProt, RCSB PDB, AlphaFold DB, STRING (timeouts, retries, cache)
    structure_viz.py           PDB parsing, phi/psi, 3Dmol.js viewer
    provenance.py              SourceRecord, ID validation, URL builders, host allowlist, export headers
    references.py              REFERENCES (citations, DOI and PubMed links)
    tables.py                  BLOSUM62 and DIWV tables
  views/
    login.py  dashboard.py  sequence_input.py  physicochemical.py  residue_profiles.py
    secondary_structure.py  pairwise_alignment.py  mutation_analysis.py
    structure_interactions.py  account.py
  tests/
    test_sequence.py  test_prediction.py  test_alignment.py  test_mutation.py
    test_provenance.py  test_structure.py  test_auth_db.py  test_performance.py
    backbone.py  (synthetic backbone builder)   verify_links.py  (manual DOI check)
```

## Windows PowerShell

```powershell
cd protein_analyzer
py -3.14 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

```powershell
python -m pytest -q
```

```powershell
.\run_local.ps1
```

This opens ProteinScope at **http://localhost:8517**. It uses its own port so
it does not clash with other Streamlit apps on the same computer (they default
to 8501 and would otherwise also share browser storage with this app). To use
another port: `.\run_local.ps1 -Port 8600`, or
`streamlit run app.py --server.port 8600`. In VS Code, the "Run ProteinScope
(Streamlit)" launch configuration uses the same port.

**VS Code says "Default interpreter path ... .venv ... could not be resolved"?**
The `.venv` folder has not been created in this folder yet. Run the virtual
environment commands above in this folder, then press `Ctrl+Shift+P`, choose
**Python: Select Interpreter** and pick the `.venv` entry.

If script execution is blocked when activating the virtual environment, run
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

The first account created becomes Admin; later accounts are Members.

## Theme

The look follows the reference screenshots: deep navy surfaces with a teal
accent in dark mode, white cards with a navy primary in light mode. All colours
are defined once in `PALETTES` in `src/ui.py` (which drives the CSS, Plotly
charts and the DNA helix) and mirrored in `.streamlit/config.toml`. To use the
burgundy palette from the original brief, change `primary`, `accent`,
`helix_a` and the background values in both places.

## Running for many users

* Production: add `fileWatcherType = "none"` under `[server]` in
  `.streamlit/config.toml` (watching source files costs CPU and is only
  needed while developing).
* One Streamlit process runs Python code for all its users, so CPU-heavy work
  from one user slows the others. For more users than one machine can serve,
  run several copies of the app behind a load balancer with sticky sessions
  (each browser session must stay on the same copy) and switch the database to
  Postgres (below), because a SQLite file cannot be shared between machines.
* `PROTEINSCOPE_DB_POOL` (default 8) sets how many idle SQLite connections
  are kept per process.

## Storage on Streamlit Community Cloud

SQLite is stored in `data/proteinscope.db` on the container's local disk.
Streamlit Community Cloud containers are ephemeral: whenever the app restarts,
redeploys or sleeps, the file is lost and **all accounts and history reset**.
Use a hosted Postgres database for persistence.

### Switching to Postgres (Supabase or any Postgres)

1. Create a project at Supabase (or another Postgres host). Copy the connection
   string from Project Settings, Database, Connection string, URI (use the
   pooled "Transaction" connection on port 6543 for Streamlit Cloud).
2. Add `psycopg[binary]==3.2.*` to `requirements.txt`.
3. Locally, create `.streamlit/secrets.toml` (it is git-ignored):

   ```toml
   [postgres]
   url = "postgresql://postgres.xxxx:PASSWORD@aws-0-region.pooler.supabase.com:6543/postgres"
   ```

   On Streamlit Cloud, paste the same block into App settings, Secrets.
4. Create the tables once (Supabase SQL editor):

   ```sql
   CREATE TABLE users (
     id BIGSERIAL PRIMARY KEY, full_name TEXT NOT NULL,
     username TEXT NOT NULL UNIQUE, email TEXT NOT NULL UNIQUE,
     pw_salt BYTEA NOT NULL, pw_hash BYTEA NOT NULL, pw_algo TEXT NOT NULL,
     role TEXT NOT NULL DEFAULT 'Member', created_at TEXT NOT NULL,
     failed_attempts INTEGER NOT NULL DEFAULT 0, locked_until DOUBLE PRECISION NOT NULL DEFAULT 0);
   CREATE UNIQUE INDEX users_username_ci ON users (lower(username));
   CREATE UNIQUE INDEX users_email_ci ON users (lower(email));
   CREATE TABLE workspace (user_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
     payload TEXT NOT NULL, updated_at TEXT NOT NULL);
   CREATE TABLE analysis_history (id BIGSERIAL PRIMARY KEY,
     user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
     tool TEXT NOT NULL, sequence_name TEXT NOT NULL, summary TEXT NOT NULL DEFAULT '',
     source_urls TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL);
   ```

5. In `src/db.py`, make `connect()` use Postgres when the secret exists (keep
   the pooled SQLite body for local use; the `PRAGMA` lines in `_open()` are
   SQLite-only):

   ```python
   import streamlit as st

   def _pg_url() -> str | None:
       try:
           return st.secrets["postgres"]["url"]
       except (KeyError, FileNotFoundError):
           return None

   @contextmanager
   def connect(path=None):
       url = _pg_url()
       if url and path is None:
           import psycopg
           from psycopg.rows import dict_row
           with psycopg.connect(url, row_factory=dict_row) as conn:
               yield _PgAdapter(conn)
           return
       ...  # existing SQLite body

   class _PgAdapter:
       """Translate '?' placeholders to '%s' so the existing queries run unchanged."""
       def __init__(self, conn): self.conn = conn
       def execute(self, sql, params=()):
           sql = sql.replace("?", "%s").replace("COLLATE NOCASE", "")
           sql = sql.replace("username = %s OR email = %s", "lower(username) = lower(%s) OR lower(email) = lower(%s)")
           cur = self.conn.cursor(); cur.execute(sql, params); return cur
       def executescript(self, _): pass          # schema is created in step 4
       def commit(self): self.conn.commit()
   ```

   For inserts, Postgres does not provide `lastrowid`; change `create_user` to
   append `RETURNING id` and read `cur.fetchone()["id"]`. Change
   `init_db()` to skip the SQLite `PRAGMA` migration when using Postgres.
   Every query in `db.py` already uses bound parameters, so no other change is
   needed.
6. Redeploy. Accounts and history now survive restarts.

## How to test

* `python -m pytest -q` runs 126 tests: ProtParam values for the haemoglobin
  alpha sample (MW +/- 0.5 Da, pI +/- 0.05, GRAVY +/- 0.002, instability and
  aliphatic index +/- 0.05, extinction coefficients exact), Chou-Fasman
  behaviour, alignment scores, mutation parsing, phi/psi recovery from a
  synthetic backbone, hashing, lockout, history, URL builders, ID rejection,
  the host allowlist and reference completeness. `test_performance.py` adds
  the sidebar regression check, a comparison of the vectorised alignment with
  an independent reference implementation, WAL/pooling, rollback, history
  pagination and concurrent database use.
* In the app: sign up, load an example on Sequence Input, then open each
  module. Each run adds an entry to Account, Analysis history, with links.

## Known limitations

* Session state lives in the browser tab: refreshing the page or opening a
  URL directly starts a new session and asks for sign-in again. After signing
  in you are taken to the page whose address you opened.
* Streamlit text inputs commit on Enter or when the field loses focus, so the
  password-strength meter and inline validation update at that point rather
  than on every keystroke.
* Chou-Fasman and the hydropathy transmembrane heuristic are estimates.
* Alignment is limited to 12 million matrix cells (about 3,460 x 3,460
  residues), which needs about 36 MB of memory per running alignment.
* PDB-format files only: entries published solely as mmCIF are reported, not
  converted. The 3Dmol.js library loads from the jsDelivr CDN in the browser.
* Values from the instability-index and BLOSUM62 tables were taken from
  published sources; physicochemical outputs match Biopython's ProtParam
  implementation exactly for the three example proteins.

## Links and DOIs not verified at build time

The build environment had no access to doi.org, PubMed, UniProt, RCSB,
AlphaFold DB or STRING, so no link was resolved live and every entry in
`REFERENCES` is marked `verified: False` (the app labels these "link not yet
verified"). The identifiers are the published ones. Run
`python -m tests.verify_links` once with internet access and set
`verified=True` for each entry that resolves. Two entries deserve a check:

* `gasteiger2005` (book chapter DOI `10.1385/1-59259-890-0:571`, contains a colon).
* `chou_fasman1978` (book series DOI `10.1002/9780470122921.ch2`).

The live API calls (UniProt FASTA, RCSB entry and file, AlphaFold prediction
API, STRING network API) were tested only against mocked responses.
