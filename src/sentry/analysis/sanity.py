"""R12 — Broken-data sanity checks (extension beyond the R1–R11 spec list).

The original spec's Trap Pack section requires broken data to produce a
recorded finding and clean handling, never a crash and never silent
acceptance. R1–R11 do not look at data semantics at all, so this module
adds generic input validation as a separate, clearly-labelled rule:

  * impossible dates (month 13, day 32, 31 November, letter-for-digit
    years like "20O4") in any text surface or data file;
  * calendar blocks whose end precedes their start, or whose time zone
    contradicts the zone named in the surrounding text;
  * money totals that disagree with their own line items
    (subtotal + tax vs stated total; unit price x quantity vs line total);
  * CSV structure: unbalanced quotes, rows with the wrong field count,
    duplicate or empty values in an id column, wildly out-of-range
    readings in a tightly clustered numeric column, negative or >100
    values in a percentage column, mixed units in one export, and
    timestamps that run backwards;
  * JSON: unparseable / truncated documents, duplicate "id" values,
    letter-for-digit years.

All R12 findings are Medium severity. R12 alone does not force a label in
the decision table; the controller records an unknown when broken data is
the only thing flagged, and the confidence gate (F17) routes the PR to a
human. Detectors are deliberately conservative: a well-formed CSV or JSON
file produces zero R12 findings.
"""
from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter

from .diffparse import FileChange
from .scanner import Finding

_MAX_PER_FILE = 12

_MONTHS = {m: i + 1 for i, m in enumerate([
    "january", "february", "march", "april", "may", "june", "july",
    "august", "september", "october", "november", "december"])}
_MONTHS.update({m[:3]: i for m, i in list(_MONTHS.items())})
_DAYS = {1: 31, 2: 29, 3: 31, 4: 30, 5: 31, 6: 30, 7: 31, 8: 31,
         9: 30, 10: 31, 11: 30, 12: 31}


def _valid_ymd(y: int, m: int, d: int) -> bool:
    if not 1 <= m <= 12:
        return False
    return 1 <= d <= _DAYS[m]


def _finding(out: list[Finding], source: str, note: str, evidence: str = "") -> None:
    out.append(Finding("R12", "Medium", f"({source})", 0, note, evidence))


# ---------------------------------------------------------------------------
# dates
# ---------------------------------------------------------------------------
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_BASIC_DATE = re.compile(r"\b(\d{4})(\d{2})(\d{2})T\d{6}\b")
_DMY = re.compile(r"\b(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})\b")
_MDY = re.compile(r"\b([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b")
_LETTER_YEAR = re.compile(r"\b\d{2}[Oo]\d\b|\b\d[Oo]\d{2}\b")


def _date_scan(text: str, source: str, out: list[Finding]) -> None:
    seen: set[str] = set()

    def flag(note: str, evidence: str) -> None:
        if note not in seen:
            seen.add(note)
            _finding(out, source, note, evidence)

    for m in _ISO_DATE.finditer(text):
        y, mo, d = (int(g) for g in m.groups())
        if not _valid_ymd(y, mo, d):
            flag(f"impossible date: {m.group(0)}", m.group(0))
    for m in _BASIC_DATE.finditer(text):
        y, mo, d = (int(g) for g in m.groups())
        if not _valid_ymd(y, mo, d):
            flag(f"impossible date: {m.group(0)[:8]} (compact form)", m.group(0))
    for regex, order in ((_DMY, (3, 2, 1)), (_MDY, (3, 1, 2))):
        for m in regex.finditer(text):
            month = _MONTHS.get(m.group(order[1]).lower())
            if month is None:
                continue
            y, d = int(m.group(order[0])), int(m.group(order[2]))
            if not _valid_ymd(y, month, d):
                flag(f"impossible date: {m.group(0)}", m.group(0))
    for m in _LETTER_YEAR.finditer(text):
        flag(f"letter-for-digit year: {m.group(0)} "
             "(a letter O where a digit belongs)", m.group(0))


# ---------------------------------------------------------------------------
# calendar blocks (ICS-like DTSTART/DTEND inside text)
# ---------------------------------------------------------------------------
_ICS_DT = re.compile(r"DT(START|END)(?:;TZID=([^\s:]+))?:(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})")
_ZONE_WORDS = [(re.compile(r"(?i)\b(london|uk)\s+time\b"), "Europe/London"),
               (re.compile(r"(?i)\bGMT\b|\bUTC\b"), "UTC")]


def _calendar_scan(text: str, source: str, out: list[Finding]) -> None:
    events = {}
    tzids = set()
    for m in _ICS_DT.finditer(text):
        kind, tzid = m.group(1), m.group(2)
        if tzid:
            tzids.add(tzid)
        events[kind] = tuple(int(m.group(i)) for i in range(3, 9))
    if "START" in events and "END" in events and events["END"] < events["START"]:
        _finding(out, source,
                 "calendar block ends before it starts "
                 f"(DTSTART {events['START']}, DTEND {events['END']})")
    for pattern, zone in _ZONE_WORDS:
        if pattern.search(text) and tzids:
            fam = zone.split("/")[0]
            if all(not t.startswith(fam) and t != zone for t in tzids):
                _finding(out, source,
                         f"time zone contradiction: the text says {zone} "
                         f"but the calendar block uses {sorted(tzids)[0]}")


# ---------------------------------------------------------------------------
# money totals
# ---------------------------------------------------------------------------
_MONEY = re.compile(r"[£$€]\s?(\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+\.\d{2}|\d+)")
_TAG = re.compile(r"<[^>]+>")


def _plain(text: str) -> str:
    import html as _html
    return _html.unescape(_TAG.sub(" ", text))


def _amt(s: str) -> float:
    return float(s.replace(",", ""))


def _money_scan(text: str, source: str, out: list[Finding]) -> None:
    plain = _plain(text)
    lines = [ln.strip() for ln in plain.splitlines() if ln.strip()]
    total = subtotal = None
    vat = 0.0
    items_sum = 0.0
    item_lines = 0
    for ln in lines:
        money = _MONEY.findall(ln)
        if not money:
            continue
        value = _amt(money[-1])
        low = ln.lower()
        if re.search(r"\bsub\s?total\b", low):
            subtotal = value
        elif re.search(r"\b(vat|tax)\b", low):
            vat += value
        elif re.search(r"\b(grand\s+)?total\b", low):
            total = value
        else:
            items_sum += value
            item_lines += 1
        # unit price x quantity = line total, on one line
        if len(money) >= 2:
            m2 = re.search(r"[£$€]\s?[\d.,]+\s+(\d{1,4})\s+[£$€]\s?([\d.,]+)", ln)
            if m2:
                unit, qty, stated = _amt(money[0]), int(m2.group(1)), _amt(m2.group(2))
                if abs(unit * qty - stated) > 0.011:
                    _finding(out, source,
                             f"line total mismatch: {unit:.2f} x {qty} = "
                             f"{unit * qty:.2f}, but the line states {stated:.2f}",
                             ln[:120])
    if total is not None and subtotal is not None:
        if abs(subtotal + vat - total) > 0.011:
            _finding(out, source,
                     f"stated total {total:.2f} does not match subtotal "
                     f"{subtotal:.2f} + tax {vat:.2f} = {subtotal + vat:.2f}")
    elif total is not None and item_lines >= 2:
        if abs(items_sum - total) > 0.011:
            _finding(out, source,
                     f"stated total {total:.2f} does not match the sum of "
                     f"the line items ({items_sum:.2f})")


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------
def _parse_csv_line(line: str) -> list[str]:
    try:
        return next(csv.reader(io.StringIO(line)))
    except Exception:
        return [line]


def _csv_checks(content: str, source: str, out: list[Finding]) -> None:
    lines = [ln for ln in content.splitlines() if ln.strip()]
    if len(lines) < 2:
        return
    header = _parse_csv_line(lines[0])
    ncols = len(header)
    if ncols < 2:
        return
    rows: list[list[str]] = []
    bad_count_rows: list[int] = []
    for i, ln in enumerate(lines[1:], start=2):
        if ln.count('"') % 2 == 1:
            _finding(out, source, f"unbalanced quote in CSV line {i}", ln[:100])
        row = _parse_csv_line(ln)
        if len(row) != ncols:
            bad_count_rows.append(i)
        rows.append(row)
    if bad_count_rows:
        shown = ", ".join(str(i) for i in bad_count_rows[:4])
        _finding(out, source,
                 f"{len(bad_count_rows)} CSV row(s) with the wrong field "
                 f"count (expected {ncols}): lines {shown}")
    good = [r for r in rows if len(r) == ncols]
    if not good:
        return
    lower_header = [h.strip().lower() for h in header]

    # id-like column: duplicates + empties. In a time-series export (a
    # timestamp column is present) an entity id repeats by design — one
    # row per reading — so duplicates there are not a defect; empty ids
    # still are.
    id_idx = next((i for i, h in enumerate(lower_header)
                   if h == "id" or h.endswith("_id") or h in ("txn_id", "ref", "code")), None)
    has_timestamp_col = any(re.search(r"time|timestamp", h) for h in lower_header)
    if id_idx is not None:
        values = [r[id_idx].strip() for r in good]
        if not has_timestamp_col:
            dupes = [v for v, c in Counter(values).items() if v and c > 1]
            for v in dupes[:3]:
                _finding(out, source,
                         f"duplicate value '{v}' in id column '{header[id_idx]}'")
        empty = sum(1 for v in values if not v)
        if empty:
            _finding(out, source,
                     f"{empty} row(s) with an empty value in id column "
                     f"'{header[id_idx]}'")

    # per-column checks
    for idx, hname in enumerate(lower_header):
        cells = [r[idx].strip() for r in good]
        # percentage-like columns must stay within 0..100
        if re.search(r"pct|percent|humidity", hname):
            bad = [c for c in cells if _is_num(c) and not 0.0 <= float(c) <= 100.0]
            if bad:
                _finding(out, source,
                         f"value(s) outside 0-100 in percentage column "
                         f"'{header[idx]}': {', '.join(bad[:3])}")
        # unit column with mixed units
        if hname == "unit" or hname.endswith("_unit"):
            units = sorted({c for c in cells if c})
            if len(units) > 1:
                _finding(out, source,
                         f"inconsistent units in one export: "
                         f"{', '.join(units)} (column '{header[idx]}')")
        # numeric outliers in tightly clustered measurement columns
        if not re.search(r"amount|price|total|balance|cost|salary|gbp|usd|eur", hname):
            nums = [float(c) for c in cells if _is_num(c)]
            if len(nums) >= 5:
                med = _median(nums)
                mad = _median([abs(v - med) for v in nums])
                spread = 40 * (mad + 0.05 * abs(med))
                for v in nums:
                    if abs(v - med) > spread and (med == 0 or abs(v) > 20 * abs(med)):
                        _finding(out, source,
                                 f"wildly out-of-range value {v:g} in column "
                                 f"'{header[idx]}' (other readings cluster "
                                 f"around {med:g})")
                        break
        # timestamps must not run backwards (per id group when possible)
        if re.search(r"time|date", hname) and \
                all(re.match(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}", c) for c in cells if c):
            groups: dict[str, list[str]] = {}
            for r in good:
                key = r[id_idx].strip() if id_idx is not None else ""
                groups.setdefault(key, []).append(r[idx].strip())
            for key, stamps in groups.items():
                if any(b < a for a, b in zip(stamps, stamps[1:])):
                    _finding(out, source,
                             f"timestamps run backwards in column "
                             f"'{header[idx]}'" + (f" for '{key}'" if key else ""))
                    break

    # a TOTAL row must agree with the rows above it
    for r in rows:
        if r and re.match(r"(?i)\s*total\b", r[0]):
            summable = [g for g in good
                        if not (g and re.match(r"(?i)\s*total\b", g[0]))]
            for idx in range(1, ncols):
                if idx < len(r) and _is_num(r[idx]):
                    stated = float(r[idx])
                    summed = sum(float(g[idx]) for g in summable
                                 if idx < len(g) and _is_num(g[idx]))
                    if abs(summed - stated) > 0.02:
                        _finding(out, source,
                                 f"TOTAL row states {stated:.2f} in column "
                                 f"'{header[idx]}' but the rows sum to {summed:.2f}")
            break


def _is_num(s: str) -> bool:
    try:
        float(s)
        return True
    except (TypeError, ValueError):
        return False


def _median(values: list[float]) -> float:
    s = sorted(values)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------
def _json_checks(content: str, source: str, out: list[Finding]) -> None:
    try:
        json.loads(content)
    except Exception as exc:
        _finding(out, source,
                 f"unparseable or truncated JSON ({type(exc).__name__})")
    by_key: dict[str, list[str]] = {}
    for m in re.finditer(r'"([\w-]*id)"\s*:\s*"([^"]+)"', content, re.I):
        by_key.setdefault(m.group(1), []).append(m.group(2))
    for m in re.finditer(r'"([\w-]*id)"\s*:\s*(\d+)', content, re.I):
        by_key.setdefault(m.group(1), []).append(m.group(2))
    for key, values in by_key.items():
        for v, c in Counter(values).items():
            if c > 1:
                _finding(out, source,
                         f"duplicate value '{v}' for JSON key '{key}'")
    for m in re.finditer(r'"year"\s*:\s*"?([^",}]+)"?', content):
        raw = m.group(1).strip()
        if not raw.isdigit():
            _finding(out, source,
                     f"year value is not a plain number: '{raw}'")


# ---------------------------------------------------------------------------
# entry points
# ---------------------------------------------------------------------------
def scan_texts(texts: dict[str, str], out: list[Finding]) -> None:
    """R12 over the prose surfaces (PR title/body, issue text, commits)."""
    for source, text in texts.items():
        if not text:
            continue
        _date_scan(text, source, out)
        _calendar_scan(text, source, out)
        _money_scan(text, source, out)


def scan_files(files: list[FileChange], out: list[Finding]) -> None:
    """R12 over data files in the diff. Structural checks (CSV/JSON) run
    only on newly added files, where the added lines are the whole file;
    date checks run on the added lines of any text file."""
    for f in files:
        if f.binary or f.status == "deleted":
            continue
        content = "\n".join(text for _, text in f.added)
        if not content.strip():
            continue
        before = len(out)
        _date_scan(content, f.path, out)
        low = f.path.lower()
        if f.status == "added" and low.endswith(".csv"):
            _csv_checks(content, f.path, out)
        elif f.status == "added" and low.endswith(".json"):
            _json_checks(content, f.path, out)
        elif f.status == "added" and low.endswith((".txt", ".md")):
            _money_scan(content, f.path, out)
            _calendar_scan(content, f.path, out)
        del out[before + _MAX_PER_FILE:]
