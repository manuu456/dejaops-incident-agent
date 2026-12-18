"""Replay synthetic read-only observations against the default local shortlist."""

import json
from pathlib import Path

from .agent import fallback_hypotheses
from .triage import build_triage


def reprioritize(causes: list[str], findings: dict) -> list[str]:
    """Promote supported causes, retain uncertainty, and exclude weakened causes."""
    return [
        cause
        for status in ("supports", "unknown")
        for cause in causes
        if findings.get(cause, {}).get("status", "unknown") == status
    ]


def replay(cases: list[dict], observations: dict, follow_up_observations: dict | None = None) -> list[dict]:
    rows = []
    for case in cases:
        case_id = case["case_id"]
        triage = build_triage(
            [], fallback_hypotheses(case["service"], case["symptoms"]), case["symptoms"]
        )
        before = [item["cause"] for item in triage["shortlist"]]
        suggested = {item["cause"] for item in triage["next_check"]["distinguishes"]}
        findings = {cause: finding for cause, finding in observations[case_id].items() if cause in suggested}
        after_first_round = reprioritize(before, findings)
        follow_up = None
        after = after_first_round
        if before and all(findings.get(cause, {}).get("status") == "weakens" for cause in before):
            check = triage["follow_up_check"]
            expanded = [item["cause"] for item in check["distinguishes"]]
            observed = (follow_up_observations or {}).get(case_id, {})
            second_findings = {cause: observed[cause] for cause in expanded if cause in observed}
            after = reprioritize(expanded, second_findings)
            follow_up = {"check": check, "findings": second_findings}
        rows.append({
            "id": case_id, "expected": case["expected"], "before": before,
            "after_first_round": after_first_round, "after": after, "findings": findings,
            "follow_up": follow_up,
        })
    return rows


if __name__ == "__main__":
    fixtures = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
    cases = json.loads((fixtures / "incident_ranking_early_outage.json").read_text(encoding="utf-8"))
    findings = json.loads((fixtures / "incident_ranking_early_outage_findings.json").read_text(encoding="utf-8"))
    follow_up_findings = json.loads((fixtures / "incident_ranking_early_outage_follow_up.json").read_text(encoding="utf-8"))
    print(json.dumps(replay(cases, findings, follow_up_findings), indent=2))
