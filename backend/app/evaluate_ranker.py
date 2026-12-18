"""Compare configured model ranking and local rules on synthetic incident labels."""
import argparse
import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

from .agent import fallback_hypotheses
from .llm import _connection, rank_hypotheses
from .config import get_settings
from .triage import CHECKS, build_triage


@dataclass(frozen=True)
class Scenario:
    service: str
    symptoms: str
    expected: str
    case_id: str = ""
    label_basis: str = ""


SCENARIOS = (
    Scenario("checkout", "All database connections are busy and pool acquisition times out.", "db_pool_exhaustion"),
    Scenario("checkout", "Database pool has spare capacity; Redis evictions spike as memory fills.", "redis_memory_pressure"),
    Scenario("catalog", "Redis memory is near its limit and cache eviction is accelerating.", "redis_memory_pressure"),
    Scenario("catalog", "Cache latency is stable. DB pool has no free connections and clients wait for checkout.", "db_pool_exhaustion"),
    Scenario("account", "Database and Redis are healthy. Users see failures only when an upstream identity API returns errors.", "service_dependency_failure"),
    Scenario("upload", "Container memory grows until the runtime terminates workers. Dependency latency is normal.", "resource_exhaustion"),
    Scenario("inventory", "Error rate rises immediately after deploying a malformed configuration value and recovers on rollback.", "configuration_error"),
    Scenario("billing", "Checkout timeouts coincide with workers staying saturated while the DB pool and cache remain healthy.", "worker_saturation"),
)


def scores(rows: list[tuple[str, list[str]]]) -> dict:
    return {
        "answered": sum(bool(causes) for _, causes in rows),
        "top_1": sum(expected in causes[:1] for expected, causes in rows),
        "top_3": sum(expected in causes[:3] for expected, causes in rows),
    }


async def evaluate(scenarios=SCENARIOS, *, detailed: bool = False) -> dict:
    local, model = [], []
    shortlist = {"local": [], "combined": []}
    matched_check = {"local": 0, "combined": 0}
    settings = get_settings()
    connection = _connection(settings)
    cases = []
    started = perf_counter()
    for case in scenarios:
        baseline = fallback_hypotheses(case.service, case.symptoms)
        local_causes = [candidate["cause"] for candidate in baseline]
        local.append((case.expected, local_causes))
        model_causes = None
        latency = None
        ranked = None
        if connection:
            requested = perf_counter()
            ranked = await rank_hypotheses(case.service, case.symptoms, "")
            latency = round(perf_counter() - requested, 2)
            model_causes = [candidate["cause"] for candidate in ranked or []]
            model.append((case.expected, model_causes))
        if detailed:
            summaries = {}
            modes = {"local": []}
            if connection:
                modes["combined"] = ranked or []
            for name, primary in modes.items():
                triage = build_triage(primary, baseline, case.symptoms)
                causes = [item["cause"] for item in triage["shortlist"]]
                signals = triage["next_check"]["distinguishes"]
                matches = (case.expected in CHECKS and len(signals) >= 2
                           and any(item["cause"] == case.expected for item in signals))
                matched_check[name] += matches
                shortlist[name].append((case.expected, causes))
                summaries[name] = {"shortlist": causes, "matching_check": matches}
            cases.append({
                "id": case.case_id, "expected": case.expected, "local": local_causes,
                "model": model_causes, "model_seconds": latency, "triage": summaries,
            })
    report = {
        "synthetic_cases": len(scenarios),
        "local": scores(local),
        "model": scores(model) if connection else None,
        "elapsed_seconds": round(perf_counter() - started, 2),
    }
    if detailed:
        report.update(
            provider=settings.llm_provider, model_id=connection[1] if connection else None, cases=cases,
            triage={
                mode: {
                    **scores(rows),
                    "in_shortlist": sum(expected in causes for expected, causes in rows),
                    "matching_check": matched_check[mode],
                }
                for mode, rows in shortlist.items() if rows
            },
        )
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, help="Labeled JSON case set; sends only service and symptoms to the model")
    args = parser.parse_args()
    cases = tuple(Scenario(**item) for item in json.loads(args.cases.read_text(encoding="utf-8"))) if args.cases else SCENARIOS
    print(json.dumps(asyncio.run(evaluate(cases, detailed=bool(args.cases))), indent=2))
