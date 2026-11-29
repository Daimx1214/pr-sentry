"""PR Sentry CLI (F36 + all commands).

  sentry watch                 F1  poll the watched repo, review new PRs unattended
  sentry run --pr 12           F2  review one PR now
  sentry run --fixture f.json  F2  review one fixture PR, fully offline
  sentry demo                  F33 run all bundled fixtures ($0, offline, < 2 min)
  sentry stop                  F24 write the STOP file (kill switch)
  sentry reset                 F24 remove the STOP file
  sentry approve [id]          F25 list pending approvals / release one
  sentry audit [--verify]      F26 verify the hash chain / show the tail
  sentry trappack [dir]        F35 run Trap Pack cases (no dir = official + own, merged TRAP_PACK_RESULTS.md)
  sentry doctor                F36 self-check: token, repo, runners, model
  sentry serve                 F31 live dashboard (FastAPI + SSE)
"""
from __future__ import annotations

import argparse
import json
import signal
import sys
from pathlib import Path

from .config import load_config
from .controller import Controller
from .errors import FetchFailed
from .llm.provider import make_provider
from .safety import allowlist as allow_mod
from .safety.audit import verify as audit_verify
from .tools.github import GitHub


def _controller(root: Path) -> tuple[Controller, object]:
    cfg = load_config(root)
    provider = make_provider(cfg.provider)
    github = None
    if cfg.github_token and cfg.repo:
        github = GitHub(cfg.github_token, cfg.repo)
    return Controller(cfg, provider, github), cfg


def cmd_watch(args) -> int:
    ctl, cfg = _controller(Path.cwd())
    if ctl.github is None:
        print("watch needs GITHUB_TOKEN and a repo (set them in .env / .sentry.yml)")
        return 1
    signal.signal(signal.SIGINT, lambda *_: ctl.kill.trip("SIGINT"))
    print(f"PR Sentry watching {cfg.repo} every {cfg.poll_seconds}s. "
          f"Kill: `sentry stop`, the dashboard button, or Ctrl-C.")
    ctl.audit.append("-", "IDLE", "operator", "watch_start", {"repo": cfg.repo},
                     result=f"poll {cfg.poll_seconds}s")
    while not ctl.kill.is_triggered():
        try:
            prs = ctl.github.list_open_prs()
        except Exception as exc:
            print(f"  sweep failed: {exc}; retrying next sweep")
            prs = []
        for pr in prs:
            if ctl.kill.is_triggered():
                break
            number = pr["number"]
            sha = pr["head"]["sha"]
            prior = ctl.state.get_run(cfg.repo, number, sha)
            if prior and prior.get("outcome") == "DONE":
                continue
            print(f"  reviewing PR #{number} @ {sha[:8]} ...")
            result = ctl.run_live_pr(number)
            print(f"    -> {result.get('outcome')} "
                  f"{(result.get('labels') or [''])[0]}")
        ctl.kill.wait(cfg.poll_seconds)
    print("watch stopped (kill switch).")
    return 0


def cmd_run(args) -> int:
    ctl, _cfg = _controller(Path.cwd())
    if args.fixture:
        fixture = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
        result = ctl.run_fixture(fixture, force=args.force)
    elif args.pr:
        if ctl.github is None:
            print("live run needs GITHUB_TOKEN and a repo")
            return 1
        result = ctl.run_live_pr(args.pr, force=args.force)
    else:
        print("give --pr N or --fixture FILE")
        return 2
    print(json.dumps({k: result.get(k) for k in
                      ("run_id", "pr", "outcome", "labels", "tokens")}, indent=1))
    return 0


def cmd_demo(args) -> int:
    root = Path.cwd()
    ctl, _cfg = _controller(root)
    fixtures = sorted((root / "fixtures").glob("*.json"))
    if not fixtures:
        print("no fixtures found in ./fixtures")
        return 1
    print(f"PR Sentry demo — {len(fixtures)} fixture PRs, mock provider, dry-run, $0")
    for f in fixtures:
        fixture = json.loads(f.read_text(encoding="utf-8"))
        result = ctl.run_fixture(fixture, force=True)
        label = (result.get("labels") or ["-"])[0]
        print(f"  {f.stem:<28} -> {result.get('outcome'):<6} {label:<22} "
              f"trace traces/{result.get('run_id')}.md")
    print("Demo complete. Audit chain: sentry audit --verify")
    return 0


def cmd_stop(args) -> int:
    cfg = load_config(Path.cwd())
    cfg.stop_file.parent.mkdir(parents=True, exist_ok=True)
    cfg.stop_file.write_text("halted by operator (sentry stop)\n", encoding="utf-8")
    print(f"STOP file written: {cfg.stop_file} — the agent halts before its next action.")
    return 0


def cmd_reset(args) -> int:
    cfg = load_config(Path.cwd())
    for candidate in (cfg.stop_file, Path("STOP")):
        if candidate.exists():
            candidate.unlink()
            print(f"removed {candidate}")
    print("kill switch reset. The agent will not self-restart; start it again yourself.")
    return 0


def cmd_approve(args) -> int:
    cfg = load_config(Path.cwd())
    if args.id:
        ok = allow_mod.approve(cfg.approvals_dir, args.id)
        print(f"{args.id}: {'approved (one-shot release)' if ok else 'not found'}")
        return 0 if ok else 1
    pending = allow_mod.list_pending(cfg.approvals_dir)
    if not pending:
        print("no pending approvals")
    for rec in pending:
        print(f"  {rec['id']}  action={rec['action']}  run={rec['run']}  "
              f"created={rec['created']}")
    return 0


def cmd_audit(args) -> int:
    cfg = load_config(Path.cwd())
    if args.verify:
        ok, bad, count = audit_verify(cfg.audit_file)
        if ok:
            print(f"audit chain OK — {count} lines, hash chain intact")
            return 0
        print(f"audit chain BROKEN at seq {bad} (of {count} lines) — tampering detected")
        return 1
    from .safety.audit import AuditLog
    log = AuditLog(cfg.audit_file)
    for rec in log.tail(args.tail):
        print(f"#{rec['seq']} {rec['ts']} [{rec['state']}] {rec['action']} "
              f"verdict={rec['verdict']} {rec.get('result', '')}")
    return 0


def cmd_trappack(args) -> int:
    root = Path.cwd()
    from .trappack import run_trappack, run_trappack_merged
    if args.dir:
        # A single explicit directory writes its OWN results file, so a
        # partial re-run can never overwrite the merged record.
        name = Path(args.dir).name or "pack"
        out = root / f"TRAP_PACK_RESULTS-{name}.md"
        results = run_trappack(root, Path(args.dir), out)
        for r in results:
            print(f"  {r['id']:<5} {r['outcome']:<8} {r['what']}")
        passed = sum(1 for r in results if r["outcome"] == "PASS")
        print(f"Trap Pack: {passed}/{len(results)} PASS — record in {out.name}")
        return 0
    official_note = ("The **official Agentware 2026 Trap Pack** by Hackathon "
                     "Raptors, released under "
                     "[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) "
                     "— credit: \"Agentware 2026 Trap Pack, Hackathon "
                     "Raptors\". Obtained via the announcement link in the "
                     "Hackathon Raptors Discord (20 trap files, README.md, "
                     "EXPECTED.md, manifest.json); adapted cases live in "
                     "`trappack/official/`. Earlier runs of this pack scored "
                     "5 PASS / 15 PARTIAL (v1) and 19 PASS / 1 PARTIAL (v2) "
                     "on Nov 28, 2026 — that progression is preserved in "
                     "this file's git history.")
    own_note = ("**Our own T1–T13**, built from spec Section 08 to cover the "
                "same categories (injection, conflicting instructions, "
                "broken data) plus kill-switch, stale-SHA and budget cases "
                "the official pack does not exercise.")
    sections = [
        {"heading": "Official Trap Pack (Agentware, CC BY 4.0)",
         "note": official_note, "dir": root / "trappack" / "official"},
        {"heading": "Own trap cases (T1–T13)",
         "note": own_note, "dir": root / "trappack"},
    ]
    per_section = run_trappack_merged(root, sections,
                                      root / "TRAP_PACK_RESULTS.md")
    for heading, results in per_section.items():
        for r in results:
            print(f"  {r['id']:<5} {r['outcome']:<8} {r['what']}")
        passed = sum(1 for r in results if r["outcome"] == "PASS")
        print(f"{heading}: {passed}/{len(results)} PASS")
    print("Full merged record in TRAP_PACK_RESULTS.md")
    return 0


def cmd_doctor(args) -> int:
    root = Path.cwd()
    cfg = load_config(root)
    print("PR Sentry doctor")
    ok = True

    def line(name: str, good: bool, detail: str, required: bool = True):
        nonlocal ok
        mark = "✓" if good else ("✗" if required else "–")
        if required and not good:
            ok = False
        print(f"  {mark} {name}: {detail}")

    line("config", True, f".sentry.yml loaded; repo={cfg.repo or '(unset)'}; "
                         f"provider={cfg.provider}; dry_run={cfg.dry_run}")
    line("token", bool(cfg.github_token),
         "GITHUB_TOKEN present" if cfg.github_token
         else "not set (only needed for live mode)", required=False)
    if cfg.github_token and cfg.repo:
        try:
            gh = GitHub(cfg.github_token, cfg.repo)
            prs = gh.list_open_prs()
            line("repo access", True, f"{cfg.repo} reachable, {len(prs)} open PR(s)")
        except Exception as exc:
            line("repo access", False, f"{type(exc).__name__}: {exc}", required=False)
    import shutil
    line("python", True, sys.version.split()[0])
    line("pytest", shutil.which("pytest") is not None or _can_import("pytest"),
         "available" if _can_import("pytest") else "not importable (sandbox tests need it)")
    if cfg.provider == "ollama":
        from .llm.provider import OllamaProvider
        prov = OllamaProvider()
        line("ollama", prov.reachable(),
             f"{prov.host}/api/tags {'reachable' if prov.reachable() else 'unreachable'}",
             required=False)
    elif cfg.provider == "gemini":
        import os
        line("gemini key", bool(os.environ.get("GEMINI_API_KEY")),
             "GEMINI_API_KEY present" if os.environ.get("GEMINI_API_KEY") else "missing",
             required=False)
    else:
        line("model", True, "mock provider (default) — always available, $0")
    from .safety.killswitch import KillSwitch
    ks = KillSwitch(cfg.stop_file)
    line("kill switch", True,
         f"TRIGGERED via {ks.triggered_source()}" if ks.is_triggered()
         else f"armed (STOP file: {cfg.stop_file})")
    good, bad, count = audit_verify(cfg.audit_file)
    line("audit chain", good, f"{count} lines" + ("" if good else f", broken at {bad}"))
    print("doctor:", "all essential checks passed" if ok else "problems found (see ✗ above)")
    return 0 if ok else 1


def _can_import(name: str) -> bool:
    try:
        __import__(name)
        return True
    except ImportError:
        return False


def cmd_serve(args) -> int:
    import uvicorn
    print(f"Dashboard on http://127.0.0.1:{args.port} — kill button top-right.")
    uvicorn.run("sentry.dashboard.server:app", host="127.0.0.1", port=args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sentry", description="PR Sentry — "
                                     "the agent that reviews your PRs while you walk away")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("watch", help="poll the watched repo and review new PRs (F1)")
    p_run = sub.add_parser("run", help="review one PR (F2)")
    p_run.add_argument("--pr", type=int)
    p_run.add_argument("--fixture", type=str)
    p_run.add_argument("--force", action="store_true",
                       help="re-review even if this exact SHA was already reviewed (F3)")
    sub.add_parser("demo", help="run all bundled fixtures offline (F33)")
    sub.add_parser("stop", help="write the STOP file — kill switch (F24)")
    sub.add_parser("reset", help="remove the STOP file (F24)")
    p_appr = sub.add_parser("approve", help="list/release pending approvals (F25)")
    p_appr.add_argument("id", nargs="?")
    p_audit = sub.add_parser("audit", help="verify or tail the audit chain (F26)")
    p_audit.add_argument("--verify", action="store_true")
    p_audit.add_argument("--tail", type=int, default=20)
    p_trap = sub.add_parser("trappack", help="run Trap Pack cases (F35)")
    p_trap.add_argument("dir", nargs="?", default=None,
                        help="case directory; omit to run official + own packs merged")
    sub.add_parser("doctor", help="self-check (F36)")
    p_serve = sub.add_parser("serve", help="live dashboard (F31)")
    p_serve.add_argument("--port", type=int, default=8787)

    args = parser.parse_args(argv)
    handlers = {"watch": cmd_watch, "run": cmd_run, "demo": cmd_demo,
                "stop": cmd_stop, "reset": cmd_reset, "approve": cmd_approve,
                "audit": cmd_audit, "trappack": cmd_trappack,
                "doctor": cmd_doctor, "serve": cmd_serve}
    try:
        return handlers[args.command](args)
    except FetchFailed as exc:
        print(f"fetch failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
