import sqlite3

import update_data as u


def study(nct, phases=None, study_type="INTERVENTIONAL", date="2025-03"):
    design = {"studyType": study_type, "enrollmentInfo": {"count": 100}}
    if phases is not None:
        design["phases"] = phases
    return {"protocolSection": {
        "identificationModule": {"nctId": nct, "briefTitle": "T"},
        "statusModule": {"overallStatus": "RECRUITING", "startDateStruct": {"date": date}},
        "designModule": design,
        "sponsorCollaboratorsModule": {"leadSponsor": {"name": "S", "class": "INDUSTRY"}},
        "contactsLocationsModule": {"locations": [{"country": "Switzerland"}, {"country": "France"}]}}}


def test_phase_na_is_not_missing():
    assert u.clean_phase("NA", "INTERVENTIONAL") == "Not applicable"
    assert u.clean_phase("", "OBSERVATIONAL") == "Not applicable"
    assert u.clean_phase("", "INTERVENTIONAL") == "Not specified"
    assert u.clean_phase("PHASE1, PHASE2", "INTERVENTIONAL") == "Phase 1/2"


def test_full_run_follows_all_pages_and_counts_trials_once(monkeypatch, tmp_path):
    pages = {None: {"studies": [study("A", ["PHASE3"]), study("B", ["NA"])], "totalCount": 3, "nextPageToken": "p2"},
             "p2": {"studies": [study("C", date="2025-03-10")]}}
    monkeypatch.setattr(u, "get_page", lambda params: pages[params.get("pageToken")])
    monkeypatch.setattr(u.time, "sleep", lambda s: None)
    rows = u.fetch_condition("diabetes") + u.fetch_condition("obesity")
    trials, links = u.clean(rows)
    db = str(tmp_path / "t.db")
    u.store(trials, links, u.quality_report(trials, links), db)
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM trials").fetchone()[0] == 3
    assert conn.execute("SELECT COUNT(*) FROM trial_conditions").fetchone()[0] == 6
    assert conn.execute("SELECT phase_clean FROM trials WHERE nct_id='B'").fetchone()[0] == "Not applicable"
    assert conn.execute("SELECT start_year FROM trials WHERE nct_id='C'").fetchone()[0] == 2025
    assert conn.execute("SELECT value FROM metadata WHERE key='updated_on'").fetchone()
