from backend.app.triage import build_triage
from backend.app.replay_triage import replay, reprioritize


def candidates(*causes):
    return [{"cause": cause} for cause in causes]


def test_replay_promotes_support_and_retains_unknown_in_original_order():
    findings = {"b": {"status": "weakens"}, "d": {"status": "supports"}, "e": {"status": "supports"}}
    assert reprioritize(["a", "b", "c", "d"], findings) == ["d", "a", "c"]


def test_replay_cannot_add_the_eventual_cause_from_an_unsuggested_check():
    result, = replay([{"case_id": "example", "service": "quotes", "symptoms": "Writes are slow",
                       "expected": "db_pool_exhaustion"}],
                     {"example": {"db_pool_exhaustion": {"status": "supports"}}})
    assert not result["findings"]
    assert result["before"] == result["after"]
    assert result["follow_up"] is None


def test_follow_up_reaches_pool_without_reading_expected_label():
    case = {"case_id": "quote", "service": "quotes", "symptoms": "Writes are slow",
            "expected": "worker_saturation"}
    first = {"quote": {cause: {"status": "weakens"} for cause in
                      ("service_dependency_failure", "resource_exhaustion", "configuration_error")}}
    second = {"quote": {"db_pool_exhaustion": {"status": "supports"},
                        "resource_exhaustion": {"status": "supports"}}}
    result, = replay([case], first, second)
    assert result["after_first_round"] == []
    assert result["after"][0] == "db_pool_exhaustion"
    assert "resource_exhaustion" not in result["follow_up"]["findings"]

    del first["quote"]["configuration_error"]
    incomplete, = replay([case], first, second)
    assert incomplete["follow_up"] is None
    assert incomplete["after"] == ["configuration_error"]


def test_shortlist_preserves_primary_and_adds_distinct_fallback_cause():
    primary = candidates("redis_memory_pressure", "db_pool_exhaustion", "redis_memory_pressure")
    fallback = candidates("db_pool_exhaustion", "worker_saturation", "configuration_error", "resource_exhaustion")

    triage = build_triage(primary, fallback, "Requests are intermittent and detailed telemetry is unavailable.")

    causes = [item["cause"] for item in triage["shortlist"]]
    assert causes[:2] == ["redis_memory_pressure", "db_pool_exhaustion"]
    assert len(causes) == len(set(causes)) <= 4
    assert set(causes) & {"worker_saturation", "configuration_error", "resource_exhaustion"}


def test_next_check_distinguishes_candidates_without_claiming_observations():
    triage = build_triage(
        candidates("worker_saturation", "redis_memory_pressure"),
        candidates("worker_saturation", "redis_memory_pressure"),
        "Report queue is growing. An unverified note reports 94531 occupied slots.",
    )

    check = triage["next_check"]
    signals = {item["cause"]: item["signal"] for item in check["distinguishes"]}
    assert check["title"].strip()
    assert check["instructions"].strip()
    assert "worker_saturation" in signals
    assert "redis_memory_pressure" in signals
    assert signals["worker_saturation"] != signals["redis_memory_pressure"]
    assert "94531" not in repr(triage)
    assert set(check).isdisjoint({"result", "condition_met", "observed_at", "verified"})


def test_absence_of_rollout_does_not_promote_configuration_over_upload_failure():
    triage = build_triage([], candidates("service_dependency_failure", "resource_exhaustion", "configuration_error"),
                          "A large upload fails. No recent rollout is visible.")
    assert triage["shortlist"][0]["cause"] == "resource_exhaustion"


def test_cold_start_uses_intake_clue_when_model_returns_no_candidates():
    triage = build_triage(
        [],
        candidates("service_dependency_failure", "resource_exhaustion", "configuration_error"),
        "Job backlog is rising; dependency metrics are still unavailable.",
    )

    assert triage["shortlist"][0]["cause"] == "worker_saturation"
    assert any(item["cause"] == "worker_saturation" and "slot" in item["signal"]
               for item in triage["next_check"]["distinguishes"])
