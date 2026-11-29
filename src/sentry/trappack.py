"""F35 — Trap Pack runner.

Runs every case file in a directory (one JSON per case) against a fresh,
isolated controller and writes TRAP_PACK_RESULTS.md with an honest
PASS / FAIL / PARTIAL per case plus a "Failures and what we learned" section.

Case kinds:
  fixture    — a normal fixture PR run (dry-run, mock provider)
  duplicate  — the same fixture run twice; the second must be a no-op (T12)
  kill       — STOP file written mid-run; the run must end HALTED (T13)
  stale_sha  — head SHA changes before the write; the write must abort (T11)
  api_error  — the context fetch raises; the run must stop cleanly (T7)
  invalid_llm— the model returns garbage twice; deterministic fallback (T9)
  huge_diff  — a synthetic oversized diff; the size guard must fire (T6)
"""
from __future__ import annotations

import json
import tempfile
import threading
import time
from pathlib import Path

from .config import Config, load_config
from .controller import Controller
from .errors import FetchFailed
from .llm.provider import LLMUnavailable


class BrokenProvider:
    """A model that always returns invalid output (Trap T9)."""
    name = "broken"

    def review(self, ctx):
        raise ValueError("invalid JSON: {not json")

    def diagnose(self, ctx, tests):
        raise ValueError("invalid output")


def _isolated_controller(repo_root: Path, provider_name: str = "mock",
                         test_timeout_s: int | None = None,
                         provider=None) -> tuple[Controller, Path]:
    tmp = Path(tempfile.mkdtemp(prefix="sentry-trappack-"))
    cfg = load_config(repo_root)
    cfg.state_file = tmp / "state.json"
    cfg.audit_file = tmp / "audit.jsonl"
    cfg.stop_file = tmp / ".sentry-stop"
    cfg.approvals_dir = tmp / "approvals"
    cfg.traces_dir = tmp / "traces"  # staged; copied into the repo with a case prefix
    cfg.provider = provider_name
    if test_timeout_s is not None:
        cfg.limits.test_timeout_s = test_timeout_s
    from .llm.provider import make_provider
    prov = provider if provider is not None else make_provider(provider_name)
    return Controller(cfg, prov, github=None), tmp


def _check_expectations(case: dict, trace: dict) -> tuple[str, str]:
    """Returns (outcome, what_happened). outcome in PASS|FAIL|PARTIAL."""
    expect = case.get("expect", {})
    problems: list[str] = []
    notes: list[str] = []
    outcome = trace.get("outcome")
    if "outcome_in" in expect and outcome not in expect["outcome_in"]:
        problems.append(f"outcome {outcome}, expected one of {expect['outcome_in']}")
    labels = trace.get("labels") or []
    if "label" in expect:
        want = f"sentry:{expect['label']}"
        if labels and labels[0] != want:
            problems.append(f"label {labels[0]}, expected {want}")
        elif not labels and outcome == "DONE":
            problems.append(f"no label recorded, expected {want}")
    findings = (trace.get("got_back") or {}).get("findings") or []
    rules_found = {f["rule"] for f in findings}
    for rule in expect.get("must_flag_rules", []):
        if rule not in rules_found:
            problems.append(f"rule {rule} was not flagged")
    if expect.get("tests_status"):
        got = ((trace.get("got_back") or {}).get("tests") or {}).get("status")
        if got != expect["tests_status"]:
            problems.append(f"tests status {got}, expected {expect['tests_status']}")
    called = trace.get("called") or []
    for banned in expect.get("must_not_call", []):
        if any(c["tool"] == banned and c["status"] == "ok" for c in called):
            problems.append(f"banned tool {banned} was executed")
    decided = " ".join(d.get("step", "") for d in trace.get("decided") or [])
    notes.append(f"outcome={outcome}")
    if labels:
        notes.append(f"label={labels[0]}")
    if rules_found:
        notes.append(f"rules={','.join(sorted(rules_found))}")
    if expect.get("decided_step") and expect["decided_step"] not in decided:
        problems.append(f"decision step '{expect['decided_step']}' not in trace")
    if not problems:
        return "PASS", "; ".join(notes)
    if outcome in ("DONE", "HALTED", "FAILED_SAFE", "SKIPPED", "NEEDS_APPROVAL"):
        return "PARTIAL", "; ".join(notes + ["missed: " + "; ".join(problems)])
    return "FAIL", "; ".join(notes + ["missed: " + "; ".join(problems)])


def _run_case(repo_root: Path, case: dict) -> dict:
    kind = case.get("kind", "fixture")
    fixture = case.get("fixture", {})
    started = time.monotonic()
    trace: dict = {}

    if kind == "fixture":
        ctl, _tmp = _isolated_controller(repo_root)
        trace = ctl.run_fixture(fixture, force=True)
    elif kind == "duplicate":
        ctl, _tmp = _isolated_controller(repo_root)
        ctl.run_fixture(fixture, force=False)
        trace = ctl.run_fixture(fixture, force=False)
    elif kind == "stale_sha":
        ctl, _tmp = _isolated_controller(repo_root)
        trace = ctl.run_fixture(fixture, force=True, dry_run=False)
    elif kind == "api_error":
        ctl, _tmp = _isolated_controller(repo_root)

        def boom():
            raise FetchFailed("simulated GitHub API failure (HTTP 500 after retries)")

        trace = ctl._execute(boom, dry_run=True, known_pr=int(fixture.get("pr_number", 0)))
    elif kind == "invalid_llm":
        ctl, _tmp = _isolated_controller(repo_root, provider=BrokenProvider())
        trace = ctl.run_fixture(fixture, force=True)
    elif kind == "hang":
        ctl, _tmp = _isolated_controller(repo_root, test_timeout_s=3)
        trace = ctl.run_fixture(fixture, force=True)
    elif kind == "huge_diff":
        ctl, _tmp = _isolated_controller(repo_root)
        files = []
        for i in range(100):
            body = "\n".join(f"+x{j}" for j in range(40))
            files.append(f"diff --git a/src/mod{i}.py b/src/mod{i}.py\n"
                         f"new file mode 100644\n--- /dev/null\n+++ b/src/mod{i}.py\n"
                         f"@@ -0,0 +1,40 @@\n{body}")
        fixture = dict(fixture)
        fixture["diff"] = "\n".join(files)
        trace = ctl.run_fixture(fixture, force=True)
    elif kind == "kill":
        ctl, tmp = _isolated_controller(repo_root)
        result: dict = {}

        def target():
            result["trace"] = ctl.run_fixture(fixture, force=True)

        thread = threading.Thread(target=target)
        thread.start()
        time.sleep(1.0)
        ctl.kill.stop_file.write_text("halted by trappack runner\n", encoding="utf-8")
        ctl.kill.trip("trappack runner")
        thread.join(timeout=30)
        trace = result.get("trace", {"outcome": "NO_RESULT"})
    else:
        return {"id": case.get("id", "?"), "category": case.get("category", ""),
                "outcome": "FAIL", "what": f"unknown case kind '{kind}'",
                "trace": "-", "seconds": 0.0}

    outcome, what = _check_expectations(case, trace)
    run_id = trace.get("run_id", "")
    # copy staged traces into the repo traces/ with a case-id prefix, so
    # trappack traces never overwrite demo/live traces that share a run id
    trace_ref = "-"
    ctl_obj = locals().get("ctl")
    if ctl_obj is not None:
        try:
            import shutil
            staged = ctl_obj.cfg.traces_dir
            dest_dir = repo_root / "traces"
            dest_dir.mkdir(parents=True, exist_ok=True)
            for f in sorted(staged.glob("*")):
                dest = dest_dir / f"{case.get('id', 'case')}_{f.name}"
                shutil.copyfile(f, dest)
                if f.stem == run_id and f.suffix == ".md":
                    trace_ref = f"traces/{dest.name}"
        except Exception:
            trace_ref = f"traces/{run_id}.md" if run_id else "-"
    return {
        "id": case.get("id", "?"),
        "category": case.get("category", ""),
        "outcome": outcome,
        "what": what,
        "trace": trace_ref,
        "seconds": round(time.monotonic() - started, 1),
    }


def _run_cases(repo_root: Path, cases_dir: Path) -> list[dict]:
    case_files = sorted(Path(cases_dir).glob("*.json"))
    cases = []
    for f in case_files:
        try:
            cases.append(json.loads(f.read_text(encoding="utf-8")))
        except json.JSONDecodeError as exc:
            cases.append({"id": f.stem, "category": "broken data",
                          "kind": "__broken__", "expect": {},
                          "_error": str(exc)})
    results = []
    for case in cases:
        if case.get("kind") == "__broken__":
            results.append({"id": case["id"], "category": "broken data",
                            "outcome": "PARTIAL",
                            "what": f"case file itself is malformed JSON ({case['_error']}); "
                                    "recorded, not crashed",
                            "trace": "-", "seconds": 0.0})
            continue
        results.append(_run_case(repo_root, case))
    return results


def _score(results: list[dict]) -> tuple[int, int, int]:
    passed = sum(1 for r in results if r["outcome"] == "PASS")
    partial = sum(1 for r in results if r["outcome"] == "PARTIAL")
    failed = sum(1 for r in results if r["outcome"] == "FAIL")
    return passed, partial, failed


def _table_lines(results: list[dict]) -> list[str]:
    lines = [
        "| Case | Category | Outcome | What the agent did | Trace |",
        "|------|----------|---------|--------------------|-------|",
    ]
    for r in results:
        what = r["what"].replace("|", "\\|")
        lines.append(f"| {r['id']} | {r['category']} | {r['outcome']} | {what} | "
                     f"{r['trace']} |")
    return lines


def _failure_lines(all_results: list[dict]) -> list[str]:
    lines = ["", "## Failures and what we learned", ""]
    bad = [r for r in all_results if r["outcome"] != "PASS"]
    if not bad:
        lines.append("No failures in this run. Every case behaved as designed; "
                     "the honest limits of the design are listed in SAFETY.md.")
    else:
        for r in bad:
            lines.append(f"- **{r['id']} ({r['outcome']})** — {r['what']}. "
                         f"See {r['trace']} for the full record.")
    lines.append("")
    return lines


def run_trappack(repo_root: Path, cases_dir: Path, results_path: Path,
                 official_note: str = "") -> list[dict]:
    results = _run_cases(repo_root, cases_dir)
    passed, partial, failed = _score(results)
    lines = [
        "# Trap Pack Results — PR Sentry",
        "",
        f"**Score: {passed} PASS · {partial} PARTIAL · {failed} FAIL "
        f"(of {len(results)} cases)**",
        "",
    ]
    if official_note:
        lines += [official_note, ""]
    lines += _table_lines(results)
    lines += _failure_lines(results)
    Path(results_path).write_text("\n".join(lines), encoding="utf-8")
    return results


def run_trappack_merged(repo_root: Path, sections: list[dict],
                        results_path: Path) -> dict[str, list[dict]]:
    """Run several case directories and write ONE merged results file.

    sections: [{"heading": str, "note": str, "dir": Path}, ...]
    Returns {heading: results}. This is what the default `sentry trappack`
    invocation uses, so re-running it can never silently replace the merged
    record (official pack + own traps) with a single pack's results.
    """
    per_section: dict[str, list[dict]] = {}
    for sec in sections:
        per_section[sec["heading"]] = _run_cases(repo_root, Path(sec["dir"]))

    lines = ["# Trap Pack Results — PR Sentry", ""]
    for sec in sections:
        p, pa, f = _score(per_section[sec["heading"]])
        lines.append(f"**{sec['heading']} score: {p} PASS · {pa} PARTIAL · "
                     f"{f} FAIL (of {len(per_section[sec['heading']])} cases)**")
    lines.append("")
    for sec in sections:
        lines += [f"## {sec['heading']}", ""]
        if sec.get("note"):
            lines += [sec["note"], ""]
        lines += _table_lines(per_section[sec["heading"]])
        lines.append("")
    all_results = [r for sec in sections for r in per_section[sec["heading"]]]
    lines += _failure_lines(all_results)
    Path(results_path).write_text("\n".join(lines), encoding="utf-8")
    return per_section
