"""An old stored report that still carries the removed price fields reads back fine."""

from app.core.report import Report, build_report


def test_an_old_report_with_price_fields_still_validates() -> None:
    report = build_report(
        audit_id="old-audit",
        site="http://example.test/",
        agent_version="sha256:old",
        status="completed",
        findings=[],
        pages_audited=1,
        duration_ms=100,
        measured_categories=set(),
        observations_by_tool={},
        pages=["/"],
    )
    payload = report.model_dump(mode="json")
    payload["summary"]["cost_estimate_usd"] = 0.004
    payload["summary"]["pricing"] = {"version": "2026-11-13", "currency": "USD"}
    payload["summary"]["agents"] = [
        {"name": "a11y", "status": "ok", "model": "m", "cost_estimate_usd": 0.004}
    ]

    old = Report.model_validate(payload)

    assert "cost_estimate_usd" not in old.summary.model_dump()
    assert "pricing" not in old.summary.model_dump()
    assert "cost_estimate_usd" not in old.summary.agents[0].model_dump()
