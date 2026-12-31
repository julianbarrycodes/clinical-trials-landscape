"""
Rebuild trials.db from the ClinicalTrials.gov API: fetch -> clean -> check -> store.

Run:  python update_data.py
Also runs once a month on GitHub (.github/workflows/update-data.yml).
"""
import os
import sqlite3
import time
from datetime import datetime, timezone

import pandas as pd
import requests

API_URL = "https://clinicaltrials.gov/api/v2/studies"
DB_PATH = "trials.db"
CONDITIONS = ["diabetes", "obesity", "alzheimer", "breast cancer"]
PAGE_SIZE = 1000  # API maximum
FIELDS = ("NCTId,BriefTitle,OverallStatus,Phase,StudyType,EnrollmentCount,"
          "LeadSponsorName,LeadSponsorClass,StartDate,LocationCountry")

PHASES = {
    "EARLY_PHASE1": "Early Phase 1",
    "PHASE1": "Phase 1",
    "PHASE1, PHASE2": "Phase 1/2",
    "PHASE2": "Phase 2",
    "PHASE2, PHASE3": "Phase 2/3",
    "PHASE3": "Phase 3",
    "PHASE4": "Phase 4",
    "NA": "Not applicable",
}


# ---------------- Fetch ----------------
def get_page(params, attempts=4):
    """Call the API, waiting and retrying if it is briefly unavailable."""
    for attempt in range(attempts):
        try:
            response = requests.get(API_URL, params=params, timeout=60)
            response.raise_for_status()
            return response.json()
        except requests.RequestException:
            if attempt == attempts - 1:
                raise
            time.sleep(2 ** attempt * 2)


def parse_study(study, condition):
    ps = study.get("protocolSection", {})
    design = ps.get("designModule", {})
    status = ps.get("statusModule", {})
    sponsor = ps.get("sponsorCollaboratorsModule", {}).get("leadSponsor", {})
    locations = ps.get("contactsLocationsModule", {}).get("locations", [])
    return {
        "condition_query": condition,
        "nct_id": ps.get("identificationModule", {}).get("nctId"),
        "title": ps.get("identificationModule", {}).get("briefTitle"),
        "status": status.get("overallStatus"),
        "phases": ", ".join(design.get("phases", [])),
        "study_type": design.get("studyType"),
        "enrollment": design.get("enrollmentInfo", {}).get("count"),
        "sponsor": sponsor.get("name"),
        "sponsor_type": sponsor.get("class"),
        "start_date": status.get("startDateStruct", {}).get("date"),
        "countries": ", ".join(sorted({l["country"] for l in locations if l.get("country")})) or None,
    }


def fetch_condition(condition):
    """Fetch every trial that matches the condition, page by page."""
    rows, token, total = [], None, None
    while True:
        params = {"query.cond": condition, "pageSize": PAGE_SIZE, "fields": FIELDS, "countTotal": "true"}
        if token:
            params["pageToken"] = token
        data = get_page(params)
        total = data.get("totalCount", total)
        rows.extend(parse_study(s, condition) for s in data.get("studies", []))
        print(f"{condition}: {len(rows)} of {total}")
        token = data.get("nextPageToken")
        if not token:
            break
        time.sleep(0.3)  # be polite to the API
    if total is not None and len(rows) < total * 0.99:
        raise RuntimeError(f"{condition}: got {len(rows)} trials, expected {total}")
    return rows


# ---------------- Clean ----------------
def clean_phase(phases, study_type):
    """'Not applicable' = the trial has no phase by design. 'Not specified' = it is really missing."""
    if phases in PHASES:
        return PHASES[phases]
    if not phases and study_type in ("OBSERVATIONAL", "EXPANDED_ACCESS"):
        return "Not applicable"
    return "Not specified"


def clean(rows):
    df = pd.DataFrame(rows).drop_duplicates(["nct_id", "condition_query"])
    dates = pd.to_datetime(df["start_date"], errors="coerce", format="mixed")
    df["start_year"] = dates.dt.year
    df["phase_clean"] = [clean_phase(p, s) for p, s in zip(df["phases"], df["study_type"])]
    df["enrollment"] = pd.to_numeric(df["enrollment"], errors="coerce")
    df["sponsor_type"] = df["sponsor_type"].fillna("UNKNOWN").str.upper()
    trials = df.drop_duplicates("nct_id")[
        ["nct_id", "title", "status", "phase_clean", "study_type", "enrollment",
         "sponsor", "sponsor_type", "start_date", "start_year", "countries"]]
    return trials, df[["nct_id", "condition_query"]]


# ---------------- Check ----------------
def quality_report(trials, links):
    checks = []

    def log(check, value, note=""):
        checks.append({"check": check, "value": str(value), "note": note})

    dates = pd.to_datetime(trials["start_date"], errors="coerce", format="mixed")
    p99 = trials["enrollment"].quantile(0.99)
    log("Unique trials", len(trials))
    log("Trials matching more than one condition", int((links["nct_id"].value_counts() > 1).sum()),
        "counted once in overall totals")
    log("Phase missing %", round((trials["phase_clean"] == "Not specified").mean() * 100, 1),
        "should have a phase, but none is given")
    log("Phase not applicable %", round((trials["phase_clean"] == "Not applicable").mean() * 100, 1),
        "no phase by design, e.g. devices, behavioural or observational studies")
    for column in ["enrollment", "start_date", "countries", "sponsor"]:
        log(f"Missing % - {column}", round(trials[column].isna().mean() * 100, 1))
    log("Unparseable start dates", int((trials["start_date"].notna() & dates.isna()).sum()))
    log("Start dates > 2 years in future",
        int((dates > pd.Timestamp.today() + pd.DateOffset(years=2)).sum()), "check these manually")
    log("Negative enrollment values", int((trials["enrollment"] < 0).sum()))
    log("Enrollment outliers (> 99th percentile)", int((trials["enrollment"] > p99).sum()),
        f"threshold = {p99:.0f}")
    return pd.DataFrame(checks)


# ---------------- Store ----------------
def store(trials, links, quality, db_path=DB_PATH):
    """Build a new file first, so a failed run never damages the existing database."""
    temp_path = db_path + ".new"
    if os.path.exists(temp_path):
        os.remove(temp_path)
    updated = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    conn = sqlite3.connect(temp_path)
    trials.to_sql("trials", conn, index=False)
    links.to_sql("trial_conditions", conn, index=False)
    quality.to_sql("data_quality", conn, index=False)
    pd.DataFrame([{"key": "updated_on", "value": updated}]).to_sql("metadata", conn, index=False)
    conn.execute("CREATE INDEX idx_tc_nct ON trial_conditions(nct_id)")
    conn.execute("CREATE INDEX idx_trials_nct ON trials(nct_id)")
    conn.commit()
    conn.close()
    os.replace(temp_path, db_path)


def main():
    rows = [row for condition in CONDITIONS for row in fetch_condition(condition)]
    trials, links = clean(rows)
    quality = quality_report(trials, links)
    store(trials, links, quality)
    print(quality.to_string(index=False))
    print(f"\nSaved {len(trials)} trials to {DB_PATH}")


if __name__ == "__main__":
    main()
