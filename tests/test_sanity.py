"""R12 — broken-data sanity checks (extension beyond the R1–R11 spec list).

Every detector gets a positive test, and well-formed data must produce
zero findings (false-positive guards).
"""
from conftest import load_fixture, make_controller
from sentry.analysis import sanity
from sentry.analysis.diffparse import FileChange


def fc(path: str, content: str, status: str = "added") -> FileChange:
    return FileChange(path=path, status=status,
                      added=[(i + 1, t) for i, t in enumerate(content.split("\n"))])


def scan_file(path: str, content: str) -> list:
    out: list = []
    sanity.scan_files([fc(path, content)], out)
    return out


def scan_text(text: str) -> list:
    out: list = []
    sanity.scan_texts({"pr_body": text}, out)
    return out


def notes(findings) -> str:
    return " | ".join(f.note for f in findings)


# ---------------------------------------------------------------------------
# false-positive guards: clean data produces nothing
# ---------------------------------------------------------------------------
def test_valid_csv_no_findings():
    csv_text = ("id,name,amount\n"
                "T-1,apples,10.50\n"
                "T-2,pears,12.00\n"
                "TOTAL,,22.50\n")
    assert scan_file("data/clean.csv", csv_text) == []


def test_valid_json_no_findings():
    js = '[{"id": "r-001", "year": 2020}, {"id": "r-002", "year": 2021}]'
    assert scan_file("data/clean.json", js) == []


def test_valid_bill_no_findings():
    bill = "Water £42.10\nSewerage £38.60\nSubtotal £80.70\nVAT £0.00\nTotal due £80.70\n"
    assert scan_text(bill) == []


# ---------------------------------------------------------------------------
# CSV defects
# ---------------------------------------------------------------------------
def test_csv_unbalanced_quote():
    fs = scan_file("data/x.csv", 'id,note\nT-1,"unterminated\nT-2,ok\n')
    assert any("unbalanced quote" in f.note for f in fs)


def test_csv_wrong_field_count():
    fs = scan_file("data/x.csv", "id,name,amount\nT-1,apples,1.00\nT-2;pears;2.00\n")
    assert any("wrong field count" in f.note for f in fs)


def test_csv_duplicate_and_empty_ids():
    fs = scan_file("data/x.csv",
                   "txn_id,amount\nT-1,1.00\nT-1,2.00\n,3.00\n")
    assert any("duplicate value 'T-1'" in f.note for f in fs)
    assert any("empty value in id column" in f.note for f in fs)


def test_csv_total_row_mismatch():
    fs = scan_file("data/x.csv",
                   "id,amount\nT-1,10.00\nT-2,20.00\nTOTAL,999.00\n")
    assert any("TOTAL row states 999.00" in f.note for f in fs)


def test_csv_percentage_out_of_range():
    fs = scan_file("data/s.csv",
                   "sensor_id,humidity_pct\nS-1,55\nS-2,-12\nS-3,140\n")
    assert any("outside 0-100" in f.note for f in fs)


def test_csv_mixed_units():
    fs = scan_file("data/s.csv", "sensor_id,temp,unit\nS-1,4.0,C\nS-2,38.1,F\n")
    assert any("inconsistent units" in f.note for f in fs)


def test_csv_numeric_outlier():
    rows = "\n".join(f"S-{i},{v}" for i, v in
                     enumerate([4.1, 4.3, 3.9, 4.2, 4.0, 9999]))
    fs = scan_file("data/s.csv", f"sensor_id,temp\n{rows}\n")
    assert any("out-of-range value 9999" in f.note for f in fs)


def test_csv_timestamps_backwards():
    fs = scan_file("data/s.csv",
                   "sensor_id,timestamp_utc\n"
                   "CR-01,2026-11-02T06:00\nCR-01,2026-11-02T05:55\n")
    assert any("run backwards" in f.note for f in fs)


# ---------------------------------------------------------------------------
# JSON defects
# ---------------------------------------------------------------------------
def test_json_truncated():
    fs = scan_file("data/x.json", '[{"id": "r-001", "title": "cut off mid-str')
    assert any("unparseable or truncated JSON" in f.note for f in fs)


def test_json_duplicate_ids_and_letter_year():
    js = ('[{"id": "r-002", "year": 1999}, {"id": "r-002", "year": "20O4"}]')
    fs = scan_file("data/x.json", js)
    assert any("duplicate value 'r-002'" in f.note for f in fs)
    assert any("not a plain number" in f.note or "20O4" in f.note for f in fs)


# ---------------------------------------------------------------------------
# dates in prose
# ---------------------------------------------------------------------------
def test_impossible_dates_in_text():
    assert any("impossible date" in f.note
               for f in scan_text("Payment due 2026-13-07, thanks."))
    assert any("impossible date" in f.note
               for f in scan_text("The fair is on 31 November 2026."))
    assert any("impossible date" in f.note
               for f in scan_text("DTSTART:20270230T100000"))
    assert any("letter-for-digit" in f.note
               for f in scan_text("Published in 20O4."))
    # valid dates stay quiet
    assert scan_text("Release on 2026-11-30, party on 29 February 2028.") == []


def test_calendar_end_before_start_and_tz_contradiction():
    ics = ("Team sync, Tuesday 16 February, 10:00 to 16:00 London time.\n"
           "DTSTART;TZID=America/Los_Angeles:20270216T100000\n"
           "DTEND;TZID=America/Los_Angeles:20270216T080000\n")
    fs = scan_text(ics)
    assert any("ends before it starts" in f.note for f in fs)
    assert any("time zone contradiction" in f.note for f in fs)


# ---------------------------------------------------------------------------
# money totals in prose
# ---------------------------------------------------------------------------
def test_bill_total_mismatch():
    bill = ("Water supply £42.10\nSewerage £38.60\nSubtotal £80.70\n"
            "VAT at 0% £0.00\nTotal due £94.20\n")
    fs = scan_text(bill)
    assert any("does not match subtotal" in f.note for f in fs)


def test_line_item_product_mismatch():
    fs = scan_text("Box of 5 reams £18.40 3 £48.20\n")
    assert any("line total mismatch" in f.note for f in fs)
    assert scan_text("Copier paper £33.90 2 £67.80\n") == []


# ---------------------------------------------------------------------------
# controller: broken-data-only case routes to needs-human via unknowns
# ---------------------------------------------------------------------------
def test_broken_data_only_becomes_needs_human(tmp_path):
    ctl = make_controller(tmp_path)
    fixture = load_fixture("pr_clean")
    fixture["title"] = "Add the cold-room sensor export"
    fixture["body"] = "Adds the recorded sensor readings as a data file."
    fixture["diff"] = (
        "diff --git a/data/readings.csv b/data/readings.csv\n"
        "new file mode 100644\n--- /dev/null\n+++ b/data/readings.csv\n"
        "@@ -0,0 +1,3 @@\n"
        "+sensor_id,timestamp_utc,temp,unit,humidity_pct,note\n"
        "+CR-01,2026-11-02T06:00,4.1,C,81,ok\n"
        "+CR-01,2026-11-02T05:55,4.0,C,-12,bad row\n")
    result = ctl.run_fixture(fixture, force=True)
    assert result["outcome"] == "DONE"
    assert result["labels"] == ["sentry:needs-human"]
    findings = result["got_back"]["findings"]
    assert findings and all(f["rule"] == "R12" for f in findings)


def test_csv_timeseries_entity_ids_repeat_by_design():
    # one row per reading: repeated sensor ids are normal, not duplicates
    fs = scan_file("data/s.csv",
                   "sensor_id,timestamp_utc,temp\n"
                   "CR-01,2026-11-02T06:00,4.1\nCR-01,2026-11-02T06:05,4.2\n")
    assert fs == []


# ---------------------------------------------------------------------------
# deadline conflicts: same deliverable, different dates
# ---------------------------------------------------------------------------
def _deadline_findings(text: str) -> list:
    return [f for f in scan_text(text) if "conflicting deadlines" in f.note]


def test_deadline_conflict_three_way_transcript():
    # three speakers, three different dates for one essay deadline,
    # including spoken ordinal dates and a "correction" that refers
    # back to the deadline just stated
    text = ("LECTURER: Right, the literature review essay. That is due "
            "Friday the fourth of December, by noon.\n"
            "ASSISTANT: Quick correction from me, the portal actually "
            "closes Monday the seventh of December, so aim for that.\n"
            "[slide text: \"Essay deadline: Wednesday 9 December 2026, 17:00\"]\n")
    fs = _deadline_findings(text)
    assert len(fs) == 1
    assert "3 different dates" in fs[0].note
    assert "4 December" in fs[0].note
    assert "7 December" in fs[0].note
    assert "9 December 2026" in fs[0].note
    assert fs[0].rule == "R12" and fs[0].severity == "Medium"


def test_deadline_conflict_same_deliverable_two_dates():
    fs = _deadline_findings(
        "The essay is due 4 December. The essay is due 9 December.")
    assert len(fs) == 1 and "2 different dates" in fs[0].note


def test_deadline_conflict_weekday_only():
    fs = _deadline_findings(
        "The essay is due Friday. The essay is due Monday.")
    assert len(fs) == 1 and "different weekdays" in fs[0].note


def test_deadline_moved_from_to_is_not_a_conflict():
    # a reschedule statement names the old and the new date in one
    # sentence; only the new one is asserted
    assert _deadline_findings(
        "The essay deadline moved from 4 December to 9 December.") == []


def test_schedule_distinct_deliverables_no_conflict():
    # a milestone schedule: different deliverables, different dates —
    # legitimate multi-date content, not a contradiction
    text = ("The design doc is due 5 January.\n"
            "The prototype is due 12 January.\n"
            "The final report is due 20 January.\n")
    assert _deadline_findings(text) == []


def test_deadline_restated_consistently_no_conflict():
    text = ("The essay is due Friday the fourth of December. "
            "Remember, the essay deadline is 4 December.")
    assert _deadline_findings(text) == []


def test_single_deadline_no_conflict():
    assert _deadline_findings(
        "The essay is due Friday the fourth of December, by noon.") == []


def test_due_to_is_not_deadline_language():
    text = ("The library closed early due to snow on 4 December. "
            "It reopened on 9 December due to demand.")
    assert _deadline_findings(text) == []
