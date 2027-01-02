"""
Clinical Trials Landscape dashboard (Streamlit)

Run locally:
    pip install -r requirements.txt
    streamlit run app.py

Expects trials.db (built by update_data.py) in the same folder.
"""

import sqlite3
import pandas as pd
import plotly.express as px
import streamlit as st

import agent
import ask

st.set_page_config(page_title="Clinical Trials Landscape", layout="wide")


@st.cache_data
def load_data():
    conn = sqlite3.connect("trials.db")
    trials = pd.read_sql("""
        SELECT t.*, c.condition_query
        FROM trials t
        JOIN trial_conditions c ON t.nct_id = c.nct_id
    """, conn)
    quality = pd.read_sql("SELECT * FROM data_quality", conn)
    try:
        updated_on = conn.execute("SELECT value FROM metadata WHERE key = 'updated_on'").fetchone()[0]
    except sqlite3.OperationalError:  # database built before update_data.py existed
        updated_on = None
    conn.close()
    return trials, quality, updated_on


df, quality, updated_on = load_data()

# ---------------- Sidebar filters ----------------
st.sidebar.header("Filters")

conditions = sorted(df["condition_query"].unique())
sel_conditions = st.sidebar.multiselect("Condition", conditions, default=conditions)

phases = sorted(df["phase_clean"].dropna().unique())
sel_phases = st.sidebar.multiselect("Phase", phases, default=phases)

sponsor_types = sorted(df["sponsor_type"].dropna().unique())
sel_sponsors = st.sidebar.multiselect("Sponsor type", sponsor_types, default=sponsor_types)

years = df["start_year"].dropna()
min_year, max_year = int(years.min()), int(years.max())
sel_years = st.sidebar.slider("Start year", min_year, max_year, (max(min_year, 2010), max_year))

f = df[
    df["condition_query"].isin(sel_conditions)
    & df["phase_clean"].isin(sel_phases)
    & df["sponsor_type"].isin(sel_sponsors)
    & df["start_year"].between(*sel_years)
]

# ---------------- Header & KPIs ----------------
st.title("Clinical Trials Landscape")
st.caption("Source: ClinicalTrials.gov API v2"
           + (f" · Data updated on {updated_on}" if updated_on else "")
           + " · Built with Python, SQLite and Streamlit")

k1, k2, k3, k4 = st.columns(4)
k1.metric("Trials", f"{f['nct_id'].nunique():,}")
k2.metric("Recruiting", f"{(f.drop_duplicates('nct_id')['status'] == 'RECRUITING').sum():,}")
k3.metric("Industry-sponsored", f"{(f.drop_duplicates('nct_id')['sponsor_type'] == 'INDUSTRY').mean():.0%}")
k4.metric("Median enrollment", f"{f.drop_duplicates('nct_id')['enrollment'].median():.0f}")

tab_overview, tab_ask, tab_report, tab_sponsors, tab_quality, tab_data = st.tabs(
    ["Overview", "Ask the data", "AI report", "Sponsors", "Data quality", "Data"]
)

# ---------------- Overview ----------------
with tab_overview:
    by_year = f.groupby(["start_year", "condition_query"])["nct_id"].nunique().reset_index(name="trials")
    st.plotly_chart(
        px.line(by_year, x="start_year", y="trials", color="condition_query",
                title="New trials per year", markers=True),
        width="stretch",
    )

    c1, c2 = st.columns(2)
    by_phase = f.groupby(["phase_clean", "condition_query"])["nct_id"].nunique().reset_index(name="trials")
    c1.plotly_chart(
        px.bar(by_phase, x="phase_clean", y="trials", color="condition_query",
               barmode="group", title="Trials by phase"),
        width="stretch",
    )
    by_status = f.drop_duplicates("nct_id")["status"].str.replace("_", " ").str.capitalize().value_counts()
    small = by_status < 0.02 * by_status.sum()  # group statuses under 2%
    if small.sum() > 1:
        by_status = pd.concat([by_status[~small], pd.Series({"Other": by_status[small].sum()})])
    by_status = by_status.rename_axis("status").reset_index(name="trials")
    c2.plotly_chart(
        px.bar(by_status, x="trials", y="status", orientation="h", title="Trial status", text_auto=",")
          .update_yaxes(autorange="reversed", title=None),
        width="stretch",
    )

# ---------------- Ask the data ----------------
MAX_QUESTIONS = 15  # per visitor session, to limit API cost


def get_api_key():
    try:
        return st.secrets.get("ANTHROPIC_API_KEY")
    except Exception:  # no secrets file
        return None


@st.cache_data(show_spinner=False, max_entries=200)
def question_to_sql(question):
    import anthropic
    return ask.generate_sql(question, anthropic.Anthropic(api_key=get_api_key()))


with tab_ask:
    st.subheader("Ask a question in plain English")
    st.caption("AI writes the SQL query, which you can check under the answer. "
               "It searches the whole database and ignores the filters on the left.")
    if not get_api_key():
        st.info("This feature needs an API key. Add ANTHROPIC_API_KEY to the Streamlit secrets.")
    else:
        example = st.selectbox("Try an example", [""] + ask.EXAMPLES)
        with st.form("ask_form"):
            question = st.text_input("Your question", value=example, max_chars=300)
            submitted = st.form_submit_button("Ask")
        if submitted and question.strip():
            used = st.session_state.get("questions_used", 0)
            if used >= MAX_QUESTIONS:
                st.warning("You have reached the question limit for this visit.")
            else:
                st.session_state["questions_used"] = used + 1
                sql = None
                try:
                    with st.spinner("Thinking..."):
                        sql = question_to_sql(question.strip())
                    if sql is None:
                        st.warning("This data can't answer that question. Try one about trials, "
                                   "phases, sponsors, countries or start years.")
                    else:
                        result = ask.run_sql(sql)
                        if result.empty:
                            st.info("No matching trials found.")
                        elif result.shape == (1, 1):
                            value = result.iat[0, 0]
                            st.metric(result.columns[0],
                                      f"{value:,}" if isinstance(value, (int, float)) else str(value))
                        else:
                            st.dataframe(result, width="stretch")
                            if len(result) == ask.MAX_ROWS:
                                st.caption(f"Showing the first {ask.MAX_ROWS} rows.")
                except Exception:
                    st.error("That didn't work. Try asking in a different way.")
                if sql:
                    with st.expander("See the SQL query", expanded=True):
                        st.code(sql, language="sql")

# ---------------- AI report ----------------
MAX_REPORTS = 3  # per visitor session, to limit API cost

with tab_report:
    st.subheader("Landscape report")
    st.caption("An AI agent chooses its own queries, reads the results and writes a short report. "
               "It can make mistakes, so every query is listed below the report.")
    if not get_api_key():
        st.info("This feature needs an API key. Add ANTHROPIC_API_KEY to the Streamlit secrets.")
    else:
        topic_example = st.selectbox("Try an example", [""] + agent.EXAMPLES, key="report_example")
        with st.form("report_form"):
            topic = st.text_input("Topic", value=topic_example, max_chars=300)
            start = st.form_submit_button("Write report")
        if start and topic.strip():
            if st.session_state.get("reports_used", 0) >= MAX_REPORTS:
                st.warning("You have reached the report limit for this visit.")
            else:
                st.session_state["reports_used"] = st.session_state.get("reports_used", 0) + 1
                st.session_state.pop("report", None)
                try:
                    import anthropic
                    with st.status("The agent is working...", expanded=True) as box:
                        report, steps = agent.write_report(
                            topic.strip(), anthropic.Anthropic(api_key=get_api_key()),
                            on_step=lambda s: box.write(("Fixing: " if s["failed"] else "") + s["purpose"]))
                        box.update(label=f"Done in {len(steps)} queries", state="complete", expanded=False)
                    st.session_state["report"] = (report, steps)
                except Exception:
                    st.error("The report didn't work this time. Please try again.")
        if "report" in st.session_state:
            report, steps = st.session_state["report"]
            st.markdown(report)
            with st.expander(f"See the {len(steps)} queries behind this report"):
                for step in steps:
                    st.markdown(f"**{step['purpose']}**" + (" (failed, then corrected)" if step["failed"] else ""))
                    st.code(step["sql"], language="sql")
                    
# ---------------- Sponsors ----------------
with tab_sponsors:
    top = (f.drop_duplicates("nct_id")
             .query("sponsor_type == 'INDUSTRY'")["sponsor"]
             .value_counts().head(15).reset_index())
    top.columns = ["sponsor", "trials"]
    st.plotly_chart(
        px.bar(top, x="trials", y="sponsor", orientation="h", title="Top 15 industry sponsors")
          .update_yaxes(autorange="reversed"),
        width="stretch",
    )

# ---------------- Data quality ----------------
with tab_quality:
    st.subheader("Data quality checks")
    st.write("Checks run during cleaning: completeness, uniqueness, validity and consistency.")
    st.dataframe(quality, width="stretch")

# ---------------- Raw data ----------------
with tab_data:
    st.dataframe(
        f[["nct_id", "title", "condition_query", "phase_clean", "status",
           "sponsor", "sponsor_type", "start_year", "enrollment"]],
        width="stretch",
    )
    st.download_button("Download filtered data (CSV)", f.to_csv(index=False), "trials_filtered.csv")
