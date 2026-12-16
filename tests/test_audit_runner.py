"""Tests for 20-Question Automated Compliance Benchmark."""

from backend.audit_runner import AuditRunner
from backend.truth_store import TruthStore


def test_audit_runner_20_questions(tmp_path):
    db_file = tmp_path / "facts_audit.db"
    store = TruthStore(db_path=db_file)
    store.seed_all_fixtures()

    runner = AuditRunner(store)
    res = runner.run_benchmark("PRJ-GGM-79")

    assert res["total_tests"] == 20
    assert res["total_count"] == 20
    assert res["passed"] == 20
    assert res["passed_count"] == 20
    assert res["failed"] == 0
    assert res["compliance_percentage"] == 100.0
    assert res["score"] == "20 / 20"
    # Execution time must be < 50ms
    assert res["duration_ms"] < 50.0
    assert res["execution_time_ms"] < 50.0

    # Verify plain-English fields exist on every check
    for t in res["tests"]:
        assert t["title"]
        assert t["what_tested"]
        assert t["expected"]
        assert t["actual"]
        assert t["why_it_matters"]
        assert t["passed"] is True

    # Verify that all 20 questions are covered
    q_ids = [t["id"] for t in res["tests"]]
    expected_ids = [f"Q{i:02d}" for i in range(1, 21)]
    assert q_ids == expected_ids

    # Verify specific assertions
    tests_by_id = {t["id"]: t for t in res["tests"]}
    assert "1180" in tests_by_id["Q01"]["emitted_response"]
    assert "56.8%" in tests_by_id["Q02"]["emitted_response"]
    assert "1,96,77,550" in tests_by_id["Q05"]["emitted_response"]
    assert "8600" in tests_by_id["Q09"]["emitted_response"].replace(",", "")
    assert "100% sold out" in tests_by_id["Q10"]["emitted_response"].lower()
    assert (
        "Not Saleable (RERA)" in tests_by_id["Q14"]["emitted_response"]
        or "not saleable" in tests_by_id["Q14"]["emitted_response"].lower()
    )
    assert "2028-12-31" in tests_by_id["Q17"]["emitted_response"]
    assert "GGM/79/2024/01" in tests_by_id["Q19"]["emitted_response"]
