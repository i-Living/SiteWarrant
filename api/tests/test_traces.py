import pytest

from app.telemetry import Tracer, current_span_id, current_trace_id


def test_spans_nest_and_carry_the_trace() -> None:
    tracer = Tracer()
    assert current_trace_id() is None
    with tracer.span("audit", site="http://x/") as audit:
        with tracer.span("agent", agent="seo") as agent:
            with tracer.span("llm.call", model="m") as call:
                assert current_trace_id() == tracer.trace_id
                assert current_span_id() == call.span_id
                assert agent.span_id == call.parent_id
            assert current_span_id() == agent.span_id
        assert agent.parent_id == audit.span_id
    assert current_span_id() is None
    assert current_trace_id() is None
    assert [span.name for span in tracer.spans] == ["llm.call", "agent", "audit"]


def test_a_failing_span_is_recorded_with_its_error() -> None:
    tracer = Tracer()
    with pytest.raises(RuntimeError), tracer.span("tool.call", tool="list_pages"):
        raise RuntimeError("mcp died")
    span = tracer.spans[0]
    assert span.status == "error"
    assert "mcp died" in (span.error or "")
    assert span.duration_ms >= 0


def test_the_trace_is_written_as_json_lines() -> None:
    tracer = Tracer()
    with tracer.span("audit"), tracer.span("page", viewport="390x844"):
        pass
    lines = tracer.to_jsonl().strip().splitlines()
    assert len(lines) == 2
    assert all('"trace_id"' in line for line in lines)
    assert tracer.summary() == {"audit": 1, "page": 1}
