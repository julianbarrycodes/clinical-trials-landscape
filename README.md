# Clinical Trials Landscape

An interactive dashboard exploring clinical trial activity across therapeutic areas, built on public data from the [ClinicalTrials.gov API](https://clinicaltrials.gov/data-api/api).

**Live app:** https://clinical-trials-landscape-jb.streamlit.app

<img width="1488" height="805" alt="image" src="https://github.com/user-attachments/assets/a7ecfc1d-cc11-4374-b654-89a9f66a6e3d" />

## Why this project

Pharma strategy, R&D and data teams regularly need a quick view of the clinical trial landscape: who is running trials, in which phases, and how activity is changing over time. This project builds that view end to end, from raw API data to a filterable dashboard, with explicit data quality checks along the way.

### User stories

- *As a life sciences strategy consultant,* I want to see how many trials are active per condition and phase, so I can size a therapeutic area quickly.
- *As a business development analyst,* I want to see the most active industry sponsors, so I can identify competitors and potential partners.
- *As a data steward,* I want to see which data quality issues were found and fixed, so I can trust the numbers.

## What it does

| Step | Where | What happens |
|------|-------|--------------|
| 1. Fetch | `update_data.py` | Pulls every trial matching diabetes, obesity, Alzheimer's or breast cancer from the ClinicalTrials.gov API v2, following pagination and checking the total. |
| 2. Clean & check | `update_data.py` | Normalises phases and sponsor types, parses mixed date formats, and separates phases that are missing from those that don't apply. Produces a data quality report. |
| 3. Store | `update_data.py` | Builds a small SQLite database: a trials table, a trial-to-condition link table, the quality report and the update date. |
| 4. Visualise | `app.py` | Streamlit dashboard with filters, KPIs, trends, top sponsors, the data quality report and a downloadable table. |
| 5. Ask | `ask.py` | Turns a question in plain English into a SQL query with Claude, runs it read-only and shows the answer with the query. |

A GitHub Actions job (`.github/workflows/update-data.yml`) rebuilds the data once a month. `fetch.ipynb` is the original notebook version of steps 1 to 3.

## Tech stack

Python · pandas · requests · SQLite · Streamlit · Plotly · Claude API · GitHub Actions

## Run it locally

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

To rebuild the data, run `python update_data.py`. To run the tests: `pip install pytest`, then `python -m pytest`.

The "Ask the data" tab needs an API key in `.streamlit/secrets.toml` (never commit this file):

```toml
ANTHROPIC_API_KEY = "your-key"
```

## Notes and limitations

- Results reflect trials that match the API's condition search, so a trial can appear under more than one condition (handled via the link table).
- Data is refreshed monthly, not live. The app shows the date of the last update.
- The SQL in "Ask the data" is written by AI and can be wrong, so the query is always shown.
- Built with AI-assisted development; design decisions, data quality rules and testing by the author.

## Author

Julian Barry · Life sciences engineer (EPFL MSc) · [LinkedIn](https://www.linkedin.com/in/julian-barry/)
