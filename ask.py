"""
Ask the clinical trials database a question in plain English.

question -> Claude writes one SQL query -> we check it -> run it read-only -> show answer + SQL
"""
import re
import sqlite3
import time

import pandas as pd

DB_PATH = "trials.db"
MODEL = "claude-haiku-5-5"
MAX_ROWS = 200
MAX_SECONDS = 5
ALLOWED_TABLES = {"trials", "trial_conditions"}

EXAMPLES = [
    "How many phase 3 obesity trials started in 2025?",
    "Which 10 companies sponsor the most breast cancer trials?",
    "How many Alzheimer's trials are recruiting right now?",
    "How many diabetes trials started each year since 2015?",
    "What is the average enrollment by phase?",
]


def _values(conn, table, column):
    rows = conn.execute(
        f"SELECT DISTINCT {column} FROM {table} WHERE {column} IS NOT NULL ORDER BY 1"
    ).fetchall()
    return ", ".join(repr(r[0]) for r in rows)


def build_prompt(db_path=DB_PATH):
    """Describe the tables and the real values in them, so the model does not guess."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return f"""You turn questions about clinical trials into one SQLite SELECT query.

Table trials (one row per trial):
  nct_id TEXT, title TEXT, enrollment REAL, sponsor TEXT, start_date TEXT, start_year REAL
  countries TEXT (free text, may list several: use LIKE)
  status TEXT, one of: {_values(conn, 'trials', 'status')}
  phase_clean TEXT, one of: {_values(conn, 'trials', 'phase_clean')}
  study_type TEXT, one of: {_values(conn, 'trials', 'study_type')}
  sponsor_type TEXT, one of: {_values(conn, 'trials', 'sponsor_type')}

Table trial_conditions (a trial can have several conditions):
  nct_id TEXT, condition_query TEXT, one of: {_values(conn, 'trial_conditions', 'condition_query')}

Rules:
- Join on nct_id only when the question is about a condition. Count trials with COUNT(DISTINCT trials.nct_id).
- "Companies" or "industry" means sponsor_type = 'INDUSTRY'.
- Give result columns clear names. CAST start_year to INTEGER when you show it.
- The data covers only the conditions listed above.
- Reply with the SQL query only: no explanation, no markdown.
- If these tables cannot answer the question, reply exactly: CANNOT_ANSWER"""
    finally:
        conn.close()


def generate_sql(question, client, db_path=DB_PATH):
    reply = client.messages.create(
        model=MODEL,
        max_tokens=500,
        system=build_prompt(db_path),
        messages=[{"role": "user", "content": question[:300]}],
    )
    text = "".join(b.text for b in reply.content if b.type == "text").strip()
    text = re.sub(r"^```(?:sql)?\s*|\s*```$", "", text).strip()
    return None if text.startswith("CANNOT_ANSWER") else text.rstrip(";").strip()


def run_sql(sql, db_path=DB_PATH):
    """Run one SELECT, read-only, on the allowed tables, with row and time limits."""
    if not re.match(r"(?is)^\s*(select|with)\b", sql):
        raise ValueError("Only SELECT queries are allowed.")

    def authorize(action, arg1, arg2, dbname, source):
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE):
            return sqlite3.SQLITE_OK
        # SQLite reports reads of a CTE or subquery with an empty database name
        if action == sqlite3.SQLITE_READ and (arg1 in ALLOWED_TABLES or not dbname):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        conn.set_authorizer(authorize)
        deadline = time.monotonic() + MAX_SECONDS
        conn.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)
        cursor = conn.execute(sql)
        rows = cursor.fetchmany(MAX_ROWS)
        return pd.DataFrame(rows, columns=[c[0] for c in cursor.description])
    finally:
        conn.close()
