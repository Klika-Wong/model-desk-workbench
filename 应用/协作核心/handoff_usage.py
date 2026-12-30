"""Import scoped Handoff Ledger JSON snapshots without accessing the producer database."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re

from call_ledger import CallLedger, encoded
from usage_import import require_input, require_project

TOKEN_FIELDS = ("input_tokens", "output_tokens", "total_tokens")
PROVIDER_FIELDS = TOKEN_FIELDS + ("cache_read_tokens", "cache_write_tokens", "non_cached_input_tokens",
                                  "reasoning_tokens", "complete_dispatches", "unknown_input_dispatches",
                                  "unknown_output_dispatches")
ESTIMATE_FIELDS = TOKEN_FIELDS + ("estimated_only_dispatches", "unknown_output_dispatches")


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value):
        raise ValueError("expected scoped run, actor or phase identifier")
    return value


def counter(value, *, required=False):
    if value is None and not required:
        return None
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("expected a nonnegative counter")
    return value


def aggregate(row):
    if not isinstance(row, dict):
        raise ValueError("invalid aggregate")
    dispatches = counter(row.get("dispatches"), required=True)

    def meters(key, fields):
        values = row.get(key)
        if not isinstance(values, dict) or type(values.get("partial")) is not bool:
            raise ValueError("invalid coverage")
        return dict({field: counter(values.get(field)) for field in fields}, partial=values["partial"])

    provider = meters("provider_reported", PROVIDER_FIELDS)
    estimates = meters("local_estimates", ESTIMATE_FIELDS)
    if not dispatches:
        quality = "unknown"
    elif not provider["partial"] and provider["total_tokens"] is not None:
        quality = "provider"
    elif not estimates["partial"] and estimates["total_tokens"] is not None:
        quality = "estimated"
    elif any(estimates[k] is not None for k in TOKEN_FIELDS):
        quality = "partial_estimate"
    else:
        quality = "unknown"
    return dict(dispatches=dispatches, quality=quality, provider_reported=provider,
                local_estimates=estimates, billed=None,
                budget_charged_tokens=counter(row.get("budget_charged_tokens")),
                budget_reserved_tokens=counter(row.get("budget_reserved_tokens")))


def usage_rows(report, revision):
    scope = report.get("scope")
    if not isinstance(scope, dict) or scope.get("topic") is not None:
        raise ValueError("use a complete --approval or --run export without --topic")
    run = identifier(scope.get("run") or scope.get("approval"))
    team = report.get("team", {})
    if not isinstance(team, dict) or team.get("run", run) != run or scope.get("approval") not in (None, run):
        raise ValueError("mismatched scope")
    if revision is None:
        revision = team.get("revision")
    revision = counter(revision, required=True)  # v0.5.0 usage carries no revision
    if team.get("revision", revision) != revision:
        raise ValueError("mismatched revision")
    totals = aggregate(report.get("task_totals"))
    peers = report.get("peers")
    if not isinstance(peers, dict):
        raise ValueError("missing peers")
    peer_rows = {identifier(name): aggregate(data) for name, data in peers.items()}
    if sum(row["dispatches"] for row in peer_rows.values()) != totals["dispatches"]:
        raise ValueError("dispatch count mismatch")
    for section in ("provider_reported", "local_estimates"):
        for key in TOKEN_FIELDS:
            counts = [row[section][key] for row in peer_rows.values() if row[section][key] is not None]
            if peer_rows and (sum(counts) if counts else None) != totals[section][key] and (
                    section != "local_estimates" or key != "total_tokens" or not totals[section]["partial"]):
                raise ValueError("task and peer meters disagree")
    # Empty agent denotes the task rollup. Never sum it with its constituent peers.
    return run, [(revision, "", totals)] + [(revision, name, row) for name, row in peer_rows.items()]


def turn_rows(report):
    run = identifier(report.get("run"))
    if not isinstance(report.get("turns"), list) or type(report.get("manual")) is not bool:
        raise ValueError("invalid team export")
    entries = []
    for turn in report["turns"]:
        if not isinstance(turn, dict) or turn.get("status") not in ("running", "uncertain", "staged", "done"):
            raise ValueError("invalid team turn")
        data = dict(manual=report["manual"], phase=identifier(turn.get("phase")), status=turn["status"],
                    chars=counter(turn.get("chars")))
        entries.append((counter(turn.get("revision"), required=True), identifier(turn.get("actor")), data))
    return run, entries


def ingest(ledger, report, *, revision=None):
    if not isinstance(report, dict) or ("turns" in report) == ("task_totals" in report):
        raise ValueError("expected one usage or team-status object")
    if "turns" in report:
        kind = "turn"
        run, rows = turn_rows(report)
    else:
        kind = "usage"
        run, rows = usage_rows(report, revision)
    added = updated = 0
    with ledger.exchange.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if kind == "usage":
            previous = {row[0] for row in db.execute(
                "SELECT agent FROM handoff_receipts WHERE kind='usage' AND run=? AND revision=?",
                (run, rows[0][0]))}
            if previous and previous != {agent for _, agent, _ in rows}:
                raise ValueError("conflicting peer set for usage revision")
        for rev, agent, data in rows:
            key = (kind, run, rev, agent)
            old = db.execute("""SELECT payload FROM handoff_receipts
                WHERE kind=? AND run=? AND revision=? AND agent=?""", key).fetchone()
            payload = encoded(data)
            if old is None:
                db.execute("INSERT INTO handoff_receipts VALUES(?,?,?,?,?)", (*key, payload))
                added += 1
            elif old[0] != payload:
                before = json.loads(old[0])
                transitions = {"running": ("staged", "done", "uncertain"), "staged": ("done",)}
                if (kind != "turn" or data["status"] not in transitions.get(before["status"], ())
                        or dict(before, status=data["status"]) != data):
                    raise ValueError("conflicting receipt revision")
                db.execute("""UPDATE handoff_receipts SET payload=?
                    WHERE kind=? AND run=? AND revision=? AND agent=?""", (payload, *key))
                updated += 1
    return dict(run=run, added=added, updated=updated)


def read_export(path):
    file = Path(require_input(path))
    if file.suffix.lower() != ".json" or ".handoff-ledger" in [part.casefold() for part in file.parts]:
        raise ValueError("provide an exported JSON file outside the producer ledger")
    return json.loads(file.read_text(encoding="utf-8-sig"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="absolute Workbench project directory")
    parser.add_argument("--export", required=True, help="hl usage --approval ID or hl team-status --run ID JSON")
    parser.add_argument("--revision", type=int, help="required for usage exports without team.revision")
    args = parser.parse_args()
    try:
        report = read_export(args.export)
        project = Path(require_project(args.project))
        if ".handoff-ledger" in [part.casefold() for part in project.parts]:
            raise ValueError("choose the Workbench project, not a producer ledger")
        ledger = CallLedger(project)
        result = ledger.import_handoff(report, revision=args.revision)
        print(encoded(dict(result, receipts=ledger.handoff_receipts(result["run"]))))
    except (OSError, ValueError, RecursionError):
        parser.error("check the scoped JSON export, project path, revision and existing receipts")


if __name__ == "__main__":
    main()
