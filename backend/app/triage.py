"""Read-only evidence to collect when available telemetry cannot confirm a cause."""

import re

CHECKS = {
    "db_pool_exhaustion": "Compare leased versus maximum connections, acquisition wait, and SQL execution time. Wait at acquisition while SQL stays fast would support pool pressure.",
    "redis_memory_pressure": "Compare Redis used memory to maxmemory, eviction rate, cache hit rate, and origin latency. Evictions near the ceiling preceding the hit-rate drop would support memory pressure.",
    "worker_saturation": "Compare occupied versus maximum worker slots, queue wait, and downstream duration. A growing queue at the slot limit while downstream times remain steady would support worker saturation.",
    "service_dependency_failure": "Compare upstream latency and errors on affected requests with a recent independent health probe and healthy requests. Agreement on the same failing upstream would support a dependency issue.",
    "resource_exhaustion": "Compare process and instance limits with usage on affected instances. For uploads or exports, inspect the temporary mount's free bytes and inodes and the write error; for restarts, check memory limits and termination reason.",
    "configuration_error": "Diff the effective endpoint, topic, flags, and routing for a failing versus healthy revision or segment. A difference that tracks the failures while the upstream stays healthy would support a configuration issue.",
    "origin_database_saturation": "Compare database execution latency, CPU, I/O, and locks with connection acquisition wait. Slow execution with normal acquisition would support database saturation.",
}

# Add possibilities suggested by intake language, without treating those clues as measurements.
INTAKE_CUES = (
    ("configuration_error", ("rollout", "deployment", "revision", "configuration")),
    ("resource_exhaustion", ("file creation", "upload", "uploads", "filesystem", "oom", "out of space")),
    ("worker_saturation", ("backlog", "queue age", "queue wait", "pending")),
    ("service_dependency_failure", ("upstream", "gateway error", "carrier outage", "provider status")),
    ("db_pool_exhaustion", ("connection acquisition", "acquire wait", "connection pool")),
    ("redis_memory_pressure", ("eviction", "evictions", "maxmemory", "lower hit rate", "hit rate is down")),
)


def build_triage(primary: list[dict], fallback: list[dict], symptoms: str) -> dict:
    text = symptoms.lower()
    suggested = [
        cause for cause, cues in INTAKE_CUES
        if any(
            not re.search(r"\b(?:no|without)\s+(?:(?:known|recent|visible|reported)\s+)?$", text[:match.start()])
            for cue in cues for match in re.finditer(rf"\b{re.escape(cue)}\b", text)
        )
    ]
    primary_causes = [item["cause"] for item in primary]
    fallback_causes = [item["cause"] for item in fallback]
    # Keep model order and reserve the fourth slot for an independent candidate.
    # Without a valid model answer, let intake clues prioritize the local shortlist.
    candidates = dict.fromkeys(primary_causes[:3] + suggested + fallback_causes)
    causes = list(candidates)[:4]
    comparisons = [
        {"cause": cause, "signal": CHECKS.get(
            cause, "Compare the failing request path with a similar healthy request. Identify the first span that slows or fails."
        )}
        for cause in causes
    ]
    return {
        "shortlist": [{"cause": cause} for cause in causes],
        "next_check": {
            "title": "Compare affected and healthy requests",
            "instructions": (
                "Use the same incident window and environment. Start with a representative failing or slow request "
                "and compare it with a healthy request, instance, or revision. Record the distinguishing signals below "
                "where telemetry exists. Keep missing measurements marked unknown."
            ),
            "distinguishes": comparisons,
        },
        "follow_up_check": build_follow_up_check(causes),
    }


def build_follow_up_check(first_round_causes: list[str]) -> dict:
    """Broaden to mechanisms that the first round did not cover."""
    remaining = [cause for cause in CHECKS if cause not in first_round_causes]
    return {
        "title": "Trace where the delay or error starts",
        "instructions": (
            "Use this round only if observations weaken every first-round cause. "
            "Compare an affected request or job with a healthy one in the same environment and time window. "
            "Inspect the remaining mechanisms below and keep unavailable observations unknown."
        ),
        "distinguishes": [{"cause": cause, "signal": CHECKS[cause]} for cause in remaining],
    }
