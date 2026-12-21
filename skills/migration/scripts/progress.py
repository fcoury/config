#!/usr/bin/env python3
"""Single-writer checkpoint log for a local migration. Never runs repository code."""

import argparse
from datetime import datetime, timezone
from graphlib import TopologicalSorter
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile


def require(ok, message):
    if not ok:
        raise ValueError(message)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def unit_list(value, units):
    return (
        isinstance(value, list)
        and all(text(u) and u in units for u in value)
        and len(set(value)) == len(value)
    )


def validate_plan(plan):
    require(
        isinstance(plan, dict) and text(plan.get("source")) and text(plan.get("target")),
        "Identify the pinned source and target",
    )
    units = plan.get("units")
    require(isinstance(units, dict) and units, "Supply a nonempty map of units to prerequisites")
    for name, deps in units.items():
        require(text(name) and unit_list(deps, units), f"Invalid dependencies for {name}")
    TopologicalSorter(units).prepare()  # Reject cycles before creating state.
    pilot = plan.get("pilot")
    require(pilot and unit_list(pilot, units), "Select distinct pilot units from the plan")
    for name in pilot:
        require(set(units[name]) <= set(pilot), f"Pilot omits prerequisites for {name}")


def initialize(root):
    plan = json.load(sys.stdin)
    validate_plan(plan)
    require(set(plan) == {"source", "target", "units", "pilot"}, "Unexpected plan fields")
    root.mkdir(parents=True, exist_ok=True)
    require(not any(root.iterdir()), f"Refusing to overwrite nonempty {root}")
    for name in ("PLAN", "PORTING", "PARITY", "FINDINGS"):
        (root / f"{name}.md").write_text(f"# {name.title()}\n", encoding="utf-8")
    (root / "DECISIONS.tsv").write_text(
        "unit\tsymbol\tsource_evidence\ttarget_rule\tstatus\n", encoding="utf-8"
    )
    (root / "scripts").mkdir()
    (root / "runs").mkdir()
    return dict(version=1, plan=plan, done=[], active=None, verified=None, history=[])


def load(path):
    state = json.loads(path.read_text(encoding="utf-8"))
    require(state["version"] == 1, "Unsupported checkpoint version")
    plan = state["plan"]
    validate_plan(plan)
    require(unit_list(state["done"], plan["units"]), "Invalid completed units")
    done = set(state["done"])
    for unit in done:
        require(set(plan["units"][unit]) <= done, f"Missing prerequisite for {unit}")
    require(not done or set(plan["pilot"]) <= done, "Incomplete pilot in checkpoint")
    require(
        not state["verified"] or len(done) == len(plan["units"]),
        "Verification requires all planned units",
    )
    active = state["active"]
    if active:
        phase, ready = eligible(state)
        selected = active["units"]
        require(
            active["id"] == len(state["history"]) + 1 and active["mode"] == phase,
            "Active run disagrees with checkpoint",
        )
        require(
            (
                selected == ready
                or (phase == "expand" and selected and selected == ready[: len(selected)])
            ),
            "Active units disagree with checkpoint",
        )
    return state


def save(path, state):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf-8") as out:
        json.dump(state, out, indent=2, ensure_ascii=False)
        out.write("\n")
    Path(out.name).replace(path)


def eligible(state):
    plan = state["plan"]
    done = set(state["done"])
    if not done:
        return "pilot", plan["pilot"]
    ready = [u for u, deps in plan["units"].items() if u not in done and set(deps) <= done]
    if ready:
        return "expand", ready
    return ("cutover" if state["verified"] else "verify"), []


def start(state, mode, limit, minutes):
    require(not state["active"], "Resume the active run first")
    phase, ready = eligible(state)
    if mode == "verify" and phase == "cutover":
        phase = "verify"  # Explicit full rerun supersedes previous verification.
    require(phase == mode, f"Next eligible mode is {phase}")
    require(
        limit is None or (mode == "expand" and limit > 0),
        "Use a positive --batch-size only with expand",
    )
    if mode == "expand":
        ready = ready[: limit or len(state["plan"]["pilot"])]
    require(minutes is None or minutes > 0, "Use a positive time limit in minutes")
    state["verified"] = None
    state["active"] = dict(
        id=len(state["history"]) + 1,
        mode=mode,
        units=ready,
        minutes=minutes,
        started=datetime.now(timezone.utc).isoformat(),
    )


def evidence(root, filename):
    path = (root / filename).resolve()
    relative = path.relative_to(root.resolve())
    require(path.is_file() and relative != Path("PROGRESS.json"), "Expected a saved report")
    content = path.read_bytes()
    require(content.strip(), "Empty report")
    return {"file": str(relative), "sha256": sha256(content).hexdigest()}


def finish(root, state, args):
    run = state["active"]
    require(run and run["id"] == args.run, "Run ID does not match the active run")
    require(text(args.candidate), "Identify the tested candidate")
    report = evidence(root, args.report)
    require(
        all(e.get("report", {}).get("file") != report["file"] for e in state["history"]),
        "Save a separate evidence file for each run",
    )
    state["history"].append(
        dict(
            **run,
            result=args.result,
            candidate=args.candidate,
            report=report,
            ended=datetime.now(timezone.utc).isoformat(),
        )
    )
    if args.result == "pass":
        state["done"].extend(run["units"])
        if run["mode"] == "verify":
            state["verified"] = args.candidate
    state["active"] = None


def invalidate(state, units, reason):
    plan = state["plan"]
    require(text(reason) and unit_list(units, plan["units"]), "Give a reason and known units")
    stale = set(units or plan["units"])
    if stale.intersection(plan["pilot"]):
        stale.update(plan["units"])
    for u in TopologicalSorter(plan["units"]).static_order():
        if stale.intersection(plan["units"][u]):
            stale.add(u)
    state["history"].append(
        dict(
            result="invalidate",
            reason=reason,
            units=sorted(stale),
            interrupted=state["active"],
            ended=datetime.now(timezone.utc).isoformat(),
        )
    )
    state["done"] = [u for u in state["done"] if u not in stale]
    state["active"] = state["verified"] = None


def changed_reports(root, state):
    # Only results that still support the current checkpoint can block progress.
    pending = set(state["done"])
    verification = state["verified"]
    changed = []
    for event in reversed(state["history"]):
        if event["result"] != "pass":
            continue
        if event["mode"] == "verify":
            if not verification:
                continue
            require(verification == event["candidate"], "Wrong verified candidate")
            verification = None
        elif pending.isdisjoint(event["units"]):
            continue
        pending.difference_update(event["units"])
        report = event["report"]
        try:
            if evidence(root, report["file"]) == report:
                continue
        except (OSError, ValueError):
            pass
        changed.append(report["file"])
    require(not pending and not verification, "Missing pass records")
    return changed


def status(root, state):
    phase, ready = eligible(state)
    last = state["history"][-1] if state["history"] else {}
    changed = changed_reports(root, state)
    action = "resume" if state["active"] else phase
    run = state["active"]
    remaining = None
    if run and run.get("minutes"):
        elapsed = datetime.now(timezone.utc) - datetime.fromisoformat(run["started"])
        remaining = max(0, int(run["minutes"] * 60 - elapsed.total_seconds()))
    return dict(
        next="restore-evidence" if changed else action,
        active=state["active"],
        remaining_seconds=remaining,
        completed=len(state["done"]),
        total=len(state["plan"]["units"]),
        eligible=[] if state["active"] or changed else ready,
        verified=None if changed else state["verified"],
        last_result=last.get("result"),
        changed_reports=changed,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=Path("migration"))
    cmd = parser.add_subparsers(dest="action", required=True)
    cmd.add_parser("init", help="Read a JSON plan from stdin")
    cmd.add_parser("status", help="Read the checkpoint without starting work")
    begin = cmd.add_parser("start")
    begin.add_argument("mode", choices=("pilot", "expand", "verify"))
    begin.add_argument("--batch-size", type=int)
    begin.add_argument("--minutes", type=int, help="Record the wall-clock budget for resume")
    end = cmd.add_parser("finish")
    end.add_argument("run", type=int)
    end.add_argument("result", choices=("pass", "revise", "stop"))
    end.add_argument("--candidate", required=True)
    end.add_argument("--report", required=True, help="Report path relative to the state directory")
    check = cmd.add_parser(
        "check-cutover", help="Check the current candidate without deploying it"
    )
    check.add_argument("--candidate", required=True)
    reset = cmd.add_parser(
        "invalidate", help="Reopen named units and dependents, or all if omitted"
    )
    reset.add_argument("units", nargs="*")
    reset.add_argument("--reason", required=True)
    args = parser.parse_args()
    path = args.dir / "PROGRESS.json"
    state = initialize(args.dir) if args.action == "init" else load(path)
    if args.action == "start":
        start(state, args.mode, args.batch_size, args.minutes)
    elif args.action == "finish":
        finish(args.dir, state, args)
    elif args.action == "invalidate":
        invalidate(state, args.units, args.reason)
    summary = status(args.dir, state)
    if args.action == "start" or (args.action == "finish" and args.result == "pass"):
        require(
            not summary["changed_reports"], "Restore changed evidence or invalidate affected units"
        )
    if args.action == "check-cutover":
        require(
            summary["next"] == "cutover" and summary["verified"] == args.candidate,
            "Full verification of this exact candidate is required",
        )
    elif args.action != "status":
        save(path, state)
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(f"migration: {exc}")
