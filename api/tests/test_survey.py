"""A survey merges pages without inventing a cause that lives on none of them."""

import asyncio
import uuid

import pytest
from protego import Protego
from pydantic import ValidationError

from app.api.main import AuditRequest
from app.core.report import (
    AgentSummaryOut,
    EvidenceOut,
    FindingOut,
    ImpactOut,
    Report,
    RootCauseOut,
    SummaryOut,
)
from app.survey import (
    PageCandidate,
    limit_candidates,
    mark_recommended,
    merge_agents,
    merge_reports,
    section_of,
    select_sitemap_pages,
)


def finding(*, page_key: str, rule_id: str = "SEO-H1", severity: str = "major") -> FindingOut:
    return FindingOut(
        id=str(uuid.uuid4()),
        rule_id=rule_id,
        category="seo",
        severity=severity,  # type: ignore[arg-type]
        title="Page has no h1",
        summary="measured",
        suggested_fix="add one",
        impact=ImpactOut(conversion=0, seo=2, ux=0),
        confidence=1.0,
        agent="rules",
        page_url=f"https://example.test/{page_key}",
        page_key=page_key,
        evidence=[EvidenceOut(kind="dom", observation_id=f"obs-{page_key}")],
    )


def cause(*, page_key: str, finding_ids: list[str]) -> RootCauseOut:
    return RootCauseOut(
        id=f"rc-{page_key}",
        kind="dom_anchor",
        anchor="header:nth-of-type(1)",
        label="header",
        categories=["a11y", "responsive"],
        summary="two findings share header",
        rationale="A11Y-LINK-NAME, LAYOUT-OCCLUSION",
        severity="major",
        priority=9.0,
        finding_ids=finding_ids,
    )


def page_report(
    *, page_key: str, findings: int, agents: list[AgentSummaryOut] | None = None
) -> Report:
    items = [finding(page_key=page_key) for _ in range(findings)]
    return Report(
        audit_id=str(uuid.uuid4()),
        site=f"https://example.test/{page_key}",
        agent_version="sha256:test",
        status="completed",
        generated_at="2026-11-13T00:00:00Z",  # type: ignore[arg-type]
        summary=SummaryOut(
            pages_audited=1,
            findings_total=findings,
            by_severity={"blocker": 0, "major": findings, "minor": 0, "info": 0},
            scores={"seo": 80.0},
            duration_ms=1000,
            observations_by_tool={"http": 8, "dom": 3},
            duplicates_removed=1,
            root_causes=1,
            agents=agents or [],
        ),
        findings=items,
        root_causes=[cause(page_key=page_key, finding_ids=[item.id for item in items])],
    )


def test_the_merged_report_counts_pages_findings_and_durations() -> None:
    merged = merge_reports(
        [page_report(page_key="a", findings=2), page_report(page_key="b", findings=3)],
        site="https://example.test/",
    )

    assert merged.summary.pages_audited == 2
    assert merged.summary.findings_total == 5
    assert merged.summary.duration_ms == 2000
    assert merged.summary.observations_by_tool == {"http": 16, "dom": 6}
    assert merged.summary.duplicates_removed == 2
    assert merged.summary.scores.keys() == {"seo"}
    assert merged.status == "completed"


def test_each_page_keeps_its_own_cause() -> None:
    """Two pages with a header each are two causes: the block is the same, the page is not."""
    merged = merge_reports(
        [page_report(page_key="a", findings=2), page_report(page_key="b", findings=2)],
        site="https://example.test/",
    )

    assert {cause.id for cause in merged.root_causes} == {"rc-a", "rc-b"}
    assert len(merged.root_causes) == 2
    assert {finding.root_cause_id for finding in merged.findings if finding.root_cause_id} <= {
        "rc-a",
        "rc-b",
    }


def test_a_failed_page_makes_the_survey_partial() -> None:
    merged = merge_reports(
        [page_report(page_key="a", findings=1)],
        site="https://example.test/",
        failures=[("https://example.test/b", "CaptureFailed: 500")],
    )

    assert merged.status == "partial"
    assert merged.summary.pages_audited == 1, "a page that failed is not counted as audited"


def test_an_empty_survey_is_an_error_not_an_empty_report() -> None:
    """A report of zero pages would read like a clean site."""
    with pytest.raises(ValueError):
        merge_reports([], site="https://example.test/")


def test_agent_totals_add_up_and_status_is_the_worst_case() -> None:
    ok = AgentSummaryOut(
        name="a11y",
        status="ok",
        model="m",
        findings=1,
        llm_calls=2,
        tokens_in=100,
        tokens_out=20,
        latency_ms=500,
    )
    failed = AgentSummaryOut(
        name="a11y",
        status="failed",
        model="m",
        findings=0,
        llm_calls=1,
        tokens_in=50,
        tokens_out=5,
        latency_ms=300,
        error="llm_error",
    )
    unmatched = AgentSummaryOut(name="seo", status="ok", model="unpriced", findings=3)

    merged = {
        agent.name: agent
        for agent in merge_agents(
            [
                page_report(page_key="a", findings=1, agents=[ok, unmatched]),
                page_report(page_key="b", findings=0, agents=[failed]),
            ]
        )
    }

    assert merged["a11y"].tokens_in == 150
    assert merged["a11y"].llm_calls == 3
    assert merged["a11y"].status == "failed", "one failed page means the agent covered no site"
    assert merged["a11y"].error == "llm_error"
    assert merged["seo"].findings == 3


def test_a_partial_page_makes_the_survey_partial_without_a_failure() -> None:
    """An agent that failed on a page returns `partial` without raising; the survey must say so."""
    ok = page_report(page_key="a", findings=1)
    partial = page_report(page_key="b", findings=1).model_copy(update={"status": "partial"})

    merged = merge_reports([ok, partial], site="https://example.test/")

    assert merged.status == "partial"
    assert not merged.summary.agents or all(agent.status == "ok" for agent in merged.summary.agents)


def test_a_sitemap_run_starts_at_the_submitted_page_and_stops_at_the_cap() -> None:
    """The operator's URL is audited first; the cap counts pages, not sitemap entries."""
    pages = select_sitemap_pages(
        "https://example.test/",
        [
            "https://example.test/about",
            "https://example.test/",
            "https://example.test/blog/post-1",
            "https://example.test/blog/post-2",
        ],
        max_pages=3,
    )

    assert pages == [
        "https://example.test/",
        "https://example.test/about",
        "https://example.test/blog/post-1",
    ]


def test_a_sitemap_entry_needs_the_audited_host_html_and_robots_permission() -> None:
    policy = Protego.parse("User-agent: *\nDisallow: /blocked\n")

    pages = select_sitemap_pages(
        "https://example.test/",
        [
            "https://example.test/blocked",
            "https://elsewhere.test/page",
            "https://example.test/guide.pdf",
            "https://example.test/about",
        ],
        max_pages=10,
        policy=policy,
        user_agent="SiteWarrant/0.1",
    )

    assert pages == ["https://example.test/", "https://example.test/about"]


def test_two_spellings_of_one_sitemap_page_are_one_audit() -> None:
    pages = select_sitemap_pages(
        "https://example.test/guide",
        [
            "https://example.test/guide/",
            "https://example.test/guide?from=sitemap",
            "https://example.test/guide#top",
        ],
        max_pages=10,
    )

    assert pages == ["https://example.test/guide"]


def test_the_api_accepts_a_sitemap_scope_and_caps_it_at_fifty_pages() -> None:
    assert AuditRequest(url="https://example.test/").scope == "page"
    assert AuditRequest(url="https://example.test/", scope="sitemap", max_pages=50).max_pages == 50
    assert AuditRequest(url="https://example.test/", scope="site", max_pages=10).scope == "site"
    with pytest.raises(ValidationError):
        AuditRequest(url="https://example.test/", scope="sitemap", max_pages=51)
    with pytest.raises(ValidationError):
        AuditRequest(url="https://example.test/", scope="everywhere")


def test_a_sitemap_that_yields_nothing_is_an_empty_run_not_one_page() -> None:
    """An allowed submitted URL must not turn a filtered-out sitemap into a one-page run."""
    pages = select_sitemap_pages(
        "https://example.test/",
        ["https://elsewhere.test/page", "https://example.test/guide.pdf"],
        max_pages=10,
    )

    assert pages == []


def test_the_submitted_page_takes_a_slot_from_the_capped_sitemap() -> None:
    pages = select_sitemap_pages(
        "https://example.test/elsewhere",
        [
            "https://example.test/a",
            "https://example.test/b",
            "https://example.test/c",
        ],
        max_pages=2,
    )

    assert pages == ["https://example.test/elsewhere", "https://example.test/a"]


async def test_a_sitemap_that_never_answers_is_a_failed_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`http_get` bounds a read, so the discovery needs its own aggregate deadline."""
    from app.core.config import get_settings
    from app.survey import SitemapUnavailable, sitemap_pages

    async def hangs(*_: object, **__: object) -> list[str]:
        await asyncio.sleep(5)
        return []

    monkeypatch.setattr("app.survey.sitemap_urls", hangs)

    with pytest.raises(SitemapUnavailable, match="took longer"):
        await sitemap_pages(
            "https://example.test/",
            max_pages=3,
            settings=get_settings(),
            allowed_private_hosts=frozenset({"example.test"}),
            deadline_s=0.05,
        )


def candidate(url: str, *, source: str = "link", template: str | None = None) -> PageCandidate:
    from app.core.urls import page_key
    from app.crawl.templates import template_pattern

    return PageCandidate(
        url=url,
        page_key=page_key(url),
        template=template or template_pattern(url),
        source=source,  # type: ignore[arg-type]
    )


def test_the_recommended_selection_starts_at_the_submitted_page_and_spares_templates() -> None:
    """Two pages per template, start page first, capped — the same shape `select_pages` uses."""
    pages = [
        candidate("https://example.test/blog/1.html"),
        candidate("https://example.test/blog/2.html"),
        candidate("https://example.test/blog/3.html"),
        candidate("https://example.test/about.html"),
        candidate("https://example.test/", source="start"),
    ]

    marked = mark_recommended(pages, max_pages=3)

    recommended = {page.url for page in marked if page.recommended}
    assert recommended == {
        "https://example.test/",
        "https://example.test/blog/1.html",
        "https://example.test/blog/2.html",
    }


def test_no_recommendation_exceeds_the_run_cap() -> None:
    pages = [candidate(f"https://example.test/p{i}.html") for i in range(10)]

    marked = mark_recommended(pages, max_pages=4)

    assert sum(1 for page in marked if page.recommended) == 4


def test_candidates_are_balanced_across_sections_instead_of_taking_the_first_family() -> None:
    """A sitemap lists its families in order; the candidate list must not be only the first one."""
    pages = (
        [candidate("https://example.test/", source="start")]
        + [candidate(f"https://example.test/news/{index}") for index in range(1, 11)]
        + [candidate(f"https://example.test/games/{index}") for index in range(1, 6)]
        + [candidate(f"https://example.test/nick{index}") for index in range(1, 4)]
    )

    limited = limit_candidates(pages, max_candidates=6, per_template=2, per_section=3)

    sections = [section_of(page.url) for page in limited]
    assert limited[0].url == "https://example.test/"
    assert len(limited) == 6
    assert sections.count("/news") == 2, "a template cap keeps news from taking the list"
    assert set(sections) == {"/", "/news", "/games", "/*"}


def test_a_single_family_cannot_fill_the_candidate_list() -> None:
    pages = [candidate(f"https://example.test/news/{index}") for index in range(1, 21)]

    limited = limit_candidates(pages, max_candidates=10, per_template=20, per_section=4)

    assert len(limited) == 4


def test_single_segment_routes_share_one_bucket() -> None:
    """A thousand profile pages at `/nickname` are one route family, not a thousand sections."""
    assert section_of("https://example.test/") == "/"
    assert section_of("https://example.test/Nikichar") == "/*"
    assert section_of("https://example.test/news/18888") == "/news"
    assert section_of("https://example.test/Games/dota") == "/games"
