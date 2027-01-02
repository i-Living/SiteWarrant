"""Audit the pages a crawl selected, and merge them into one report for the site.

One page audits itself; a site needs discovery first, because auditing the home page says nothing
about the fifty pages behind it. This module runs the existing per-page audit over the crawl's
selection and merges the results into one artifact, so a site has one `report.json` instead of
fifty (docs/PLAN.md, definition of done §16.1).

It deliberately does not re-cluster across pages. A root cause is a block on a page — two pages that
both carry a `header` do not share a cause, and merging them would invent one neither page has
(docs/PLAN.md section 6, invariant 3). The merged report therefore keeps the per-page causes as they
came, and `pages_audited` says how many pages they describe.

The second shape is a sitemap run: the worker reads /sitemap.xml, queues one ordinary page audit
per entry (bounded) and finishes its own row as the dispatch. A site audit is therefore a batch of
page audits, not a second kind of report — `pages` rows stay per page, and the site ledger keeps one
result per page.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import Counter, deque
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

from protego import Protego
from pydantic import BaseModel, Field
from sqlalchemy import select

from app import lifecycle
from app.audit import (
    AuditCancelled,
    LeaseLost,
    artifact_dir,
    audit_config,
    current_agent_version,
    read_artifact,
    run_audit,
    write_artifact,
)
from app.core.config import Settings
from app.core.db import session_scope
from app.core.models import Audit
from app.core.report import AgentSummaryOut, Report, build_report
from app.core.urls import page_key
from app.crawl.crawler import crawl as crawl_site
from app.crawl.crawler import normalize_url, policy_for, render_links
from app.crawl.links import is_crawlable, parse_html, same_host
from app.crawl.models import CrawlLimits, CrawlReport
from app.crawl.sitemap import sitemap_urls
from app.crawl.templates import template_pattern
from app.storage import repo
from app.tools.http_get import HttpGetBlocked, HttpGetFailed, http_get, is_html
from app.tools.robots import fetch_robots, robots_hop_check

FAILURE_CHARS = 300

# A sitemap run is a convenience, not a crawler: ten pages by default, fifty at most, so one
# submission cannot turn into an hour of browsers. The number travels in the audit's config.
SITEMAP_DEFAULT_PAGES = 10
SITEMAP_MAX_PAGES = 50

# The whole discovery — the sitemap and one level of index children, with the root fallback —
# has to finish inside this. `http_get` bounds a read, not the discovery, and a slow-dripping
# sitemap would otherwise hold the dispatch row in `running`.
SITEMAP_TIMEOUT_S = 60.0


class SurveyResult(BaseModel):
    """The merged report, the pages it covers, and what could not be audited."""

    report: Report
    crawl: CrawlReport
    pages: list[str] = Field(default_factory=list)
    failures: list[tuple[str, str]] = Field(default_factory=list)

    @property
    def status(self) -> str:
        """`partial` when a page failed outright or when a page came back partial itself.

        A page audit whose agent failed returns `partial` without raising, so counting only the
        exceptions would call a survey complete while its merged agent row says `failed`.
        """
        return "partial" if self.failures or self.report.status != "completed" else "completed"


def merge_agents(reports: Sequence[Report]) -> list[AgentSummaryOut]:
    """One row per agent name, with the measured totals of every page it ran on.

    Status is `ok` only when every page was `ok`: an agent that failed once did not cover the site,
    and reporting it as ok would be the same lie as dropping the failure.
    """
    merged: dict[str, AgentSummaryOut] = {}
    for report in reports:
        for agent in report.summary.agents:
            seen = merged.get(agent.name)
            if seen is None:
                merged[agent.name] = agent.model_copy()
                continue
            merged[agent.name] = seen.model_copy(
                update={
                    "status": "ok"
                    if seen.status == "ok" and agent.status == "ok"
                    else (seen.status if seen.status != "ok" else agent.status),
                    "findings": seen.findings + agent.findings,
                    "rejected": seen.rejected + agent.rejected,
                    "tool_calls": seen.tool_calls + agent.tool_calls,
                    "llm_calls": seen.llm_calls + agent.llm_calls,
                    "tokens_in": seen.tokens_in + agent.tokens_in,
                    "tokens_out": seen.tokens_out + agent.tokens_out,
                    "latency_ms": seen.latency_ms + agent.latency_ms,
                    "error": seen.error or agent.error,
                }
            )
    return list(merged.values())


def merge_reports(
    reports: Sequence[Report],
    *,
    site: str,
    failures: Sequence[tuple[str, str]] = (),
    audit_id: str | None = None,
) -> Report:
    """Concatenate what the pages measured into one report, keeping each page's causes."""
    if not reports:
        raise ValueError("a survey needs at least one audited page")
    first = reports[0]
    findings = [finding for report in reports for finding in report.findings]
    causes = [cause for report in reports for cause in report.root_causes]
    observations: Counter[str] = Counter()
    for report in reports:
        observations.update(report.summary.observations_by_tool)
    measured = {category for report in reports for category in report.summary.scores}
    duplicates = sum(report.summary.duplicates_removed for report in reports)
    page_is_partial = any(report.status != "completed" for report in reports)
    pages = list(dict.fromkeys(page for report in reports for page in report.pages))
    return build_report(
        audit_id=audit_id or str(uuid.uuid4()),
        site=site,
        agent_version=first.agent_version,
        status="partial" if failures or page_is_partial else "completed",
        findings=findings,
        pages_audited=len(reports),
        duration_ms=sum(report.summary.duration_ms for report in reports),
        measured_categories=measured,
        observations_by_tool=dict(observations),
        agents=merge_agents(reports),
        root_causes=causes,
        duplicates_removed=duplicates,
        pages=pages,
    )


async def run_survey(
    url: str,
    *,
    limits: CrawlLimits,
    settings: Settings,
    allowed_private_hosts: frozenset[str],
    allow_private: bool = False,
    ignore_robots: bool = False,
    agents: Sequence[str] = (),
) -> SurveyResult:
    """Discover the site, then audit every page the crawl selected.

    A page that fails is recorded and the survey continues: one broken page out of fifty is a
    partial survey, not a failed one, and the failures are in the result.
    """
    crawl_report = await crawl_site(
        url,
        limits=limits,
        settings=settings,
        allowed_private_hosts=allowed_private_hosts,
        ignore_robots=ignore_robots,
    )
    pages = [page.url for page in crawl_report.pages if page.selected]
    reports: list[Report] = []
    failures: list[tuple[str, str]] = []
    for page_url in pages:
        try:
            reports.append(
                await run_audit(
                    page_url,
                    allow_private=allow_private,
                    ignore_robots=ignore_robots,
                    agents=agents,
                )
            )
        except Exception as error:  # one page must not end the survey
            failures.append((page_url, f"{type(error).__name__}: {error}"[:FAILURE_CHARS]))
    if not reports:
        raise RuntimeError(
            f"no page of {url} could be audited: "
            + "; ".join(f"{page}: {error}" for page, error in failures[:3])
        )
    merged = merge_reports(reports, site=url, failures=failures)
    return SurveyResult(report=merged, crawl=crawl_report, pages=pages, failures=failures)


class SitemapUnavailable(RuntimeError):
    """The site published nothing a sitemap run could audit."""


ProgressFn = Callable[[str], Awaitable[None]]
CancelFn = Callable[[], Awaitable[bool]]


def select_sitemap_pages(
    url: str,
    entries: Sequence[str],
    *,
    max_pages: int,
    policy: Protego | None = None,
    user_agent: str = "",
) -> list[str]:
    """The pages a sitemap run audits: the sitemap's entries, with the submitted URL first.

    Everything here is the guard the crawler already applies to sitemap entries: the entry has
    to be crawlable HTML on the audited host, robots.txt has to allow it (when a policy was
    fetched), and two spellings of one page count once (`page_key`). The cap is on the run, not
    on the sitemap, so a sitemap of five hundred entries costs ten audits by default.

    An empty result means the sitemap yielded nothing this run may audit, and the caller fails
    the dispatch: the submitted URL is only added in front once at least one entry survived,
    because one page audited under a sitemap request would present a fallback as the thing that
    was asked for.
    """
    host = (urlsplit(url).hostname or "").lower()

    def allowed(candidate: str) -> str | None:
        page = normalize_url(candidate)
        if not is_crawlable(page) or not same_host(page, host):
            return None
        if policy is not None and not policy.can_fetch(page, user_agent):
            return None
        return page

    selected: list[str] = []
    seen: set[str] = set()
    for candidate in entries:
        page = allowed(candidate)
        if page is None or page_key(page) in seen:
            continue
        seen.add(page_key(page))
        selected.append(page)
        if len(selected) >= max_pages:
            break
    if not selected:
        return []
    seed = allowed(url)
    if seed is None:
        return selected
    key = page_key(seed)
    # The submitted page is audited first, and in the spelling the operator gave: a sitemap that
    # already lists it must not leave a second spelling ahead of it in the queue.
    selected = [page for page in selected if page_key(page) != key]
    selected.insert(0, seed)
    del selected[max_pages:]
    return selected


async def sitemap_pages(
    url: str,
    *,
    max_pages: int,
    settings: Settings,
    allowed_private_hosts: frozenset[str],
    ignore_robots: bool = False,
    deadline_s: float = SITEMAP_TIMEOUT_S,
) -> list[str]:
    """Read /sitemap.xml and keep the entries this run may audit.

    A site with no sitemap is an error, not a shorter run: answering "one page audited" here would
    present the fallback as the thing that was asked for. An empty sitemap after filtering is the
    same failure with a different cause, so the message names which one it was.

    A sitemap lives at the site root far more often than beside the page that was submitted, so the
    origin's `/sitemap.xml` is tried when the path-relative one publishes nothing: a run pointed at
    `https://example.com/pricing` still walks `https://example.com/sitemap.xml`.
    """
    timeout_s = settings.page_timeout_ms / 1000
    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc.strip()}/"
    hop_check = (
        None
        if ignore_robots
        else robots_hop_check(settings.user_agent, allowed_private_hosts=allowed_private_hosts)
    )
    tried = url
    try:
        # `http_get` bounds each read, not the discovery: a sitemap host that drips a byte at a
        # time would keep the dispatch row running and its operator waiting. The aggregate
        # deadline is what bounds it, and a sitemap that misses it fails the dispatch with a
        # reason instead of hanging in `running`.
        async with asyncio.timeout(deadline_s):
            entries = await sitemap_urls(
                url,
                user_agent=settings.user_agent,
                allowed_private_hosts=allowed_private_hosts,
                timeout_s=timeout_s,
                hop_check=hop_check,
            )
            if not entries and page_key(origin) != page_key(url):
                entries = await sitemap_urls(
                    origin,
                    user_agent=settings.user_agent,
                    allowed_private_hosts=allowed_private_hosts,
                    timeout_s=timeout_s,
                    hop_check=hop_check,
                )
                tried = origin
    except TimeoutError as error:
        raise SitemapUnavailable(
            f"reading /sitemap.xml of {url} took longer than {deadline_s:g} s"
        ) from error
    if not entries:
        raise SitemapUnavailable(
            f"{tried} publishes no /sitemap.xml this run may read "
            "(absent, unreadable, or disallowed by robots.txt)"
        )
    policy = (
        None
        if ignore_robots
        else await fetch_robots(
            url, settings.user_agent, allowed_private_hosts=allowed_private_hosts
        )
    )
    pages = select_sitemap_pages(
        url, entries, max_pages=max_pages, policy=policy, user_agent=settings.user_agent
    )
    if not pages:
        raise SitemapUnavailable(
            f"no /sitemap.xml entry of {tried} is left on that host and allowed by robots.txt"
        )
    return pages


async def finish_dispatch(
    audit_id: uuid.UUID, *, status: str, error: str | None, worker_id: str | None
) -> None:
    """Close a dispatch row: its work was to queue page audits, so it has no report of its own."""
    async with session_scope() as session:
        await repo.finish_audit(
            session,
            audit_id=audit_id,
            status=status,
            pages_count=0,
            report_key=None,
            error=error,
            worker_id=worker_id,
        )
        await session.commit()


async def run_sitemap_audit(
    url: str,
    *,
    audit_id: uuid.UUID,
    pages_limit: int,
    settings: Settings,
    agents: Sequence[str] = (),
    ignore_robots: bool = False,
    worker_id: str | None = None,
    progress: ProgressFn | None = None,
    cancelled: CancelFn | None = None,
) -> list[uuid.UUID]:
    """Queue one page audit per sitemap entry and finish the dispatch row with the count.

    The row the worker claimed is not turned into a report: a merged report would count the same
    finding twice once the page rows land in the site ledger, and a batch that claims to be an
    audit of a page would have to invent one. `pages_count` says what was queued, and the page rows
    carry the findings.
    """
    limit = max(1, min(pages_limit, SITEMAP_MAX_PAGES))

    async def stop_if_cancelled() -> None:
        """A cancel is honoured at both boundaries: before discovery and before the queue."""
        if cancelled is not None and await cancelled():
            await finish_dispatch(
                audit_id,
                status=lifecycle.CANCELLED,
                error="cancelled by the operator",
                worker_id=worker_id,
            )
            raise AuditCancelled("cancelled by the operator")

    try:
        # The stage write is fenced: a row another worker has claimed raises LeaseLost here, and
        # the except below lets that through instead of finishing somebody else's run.
        if progress is not None:
            await progress("discover")
        await stop_if_cancelled()
        pages = await sitemap_pages(
            url,
            max_pages=limit,
            settings=settings,
            allowed_private_hosts=settings.allowed_private_host_set,
            ignore_robots=ignore_robots,
        )
        # Discovery can take a minute on a slow site; an operator who cancelled while it ran must
        # not get page audits queued behind a row that then claims to be completed.
        await stop_if_cancelled()
        async with session_scope() as session:
            queued = [
                await repo.create_audit(
                    session,
                    site_url=page,
                    agent_version=current_agent_version(settings),
                    config=audit_config(
                        settings, agents=agents, ignore_robots=ignore_robots, scope="page"
                    ),
                    status=lifecycle.QUEUED,
                    owner_id=settings.owner_id,
                    commit=False,
                )
                for page in pages
            ]
            finished = await repo.finish_audit(
                session,
                audit_id=audit_id,
                status=lifecycle.COMPLETED,
                pages_count=len(queued),
                report_key=None,
                worker_id=worker_id,
            )
            if not finished:
                await session.rollback()
                raise LeaseLost(f"{audit_id} was finished by another owner")
            await session.commit()
        return queued
    except (AuditCancelled, LeaseLost):
        raise
    except Exception as error:
        await finish_dispatch(
            audit_id, status=lifecycle.FAILED, error=str(error)[:2000], worker_id=worker_id
        )
        raise


# A site run discovers a page list and waits for the operator to choose from it. The caps keep
# one submission from turning into an hour of browsers: the list is bounded as discovery, the
# selection is bounded as work, and the numbers travel in the audit's config.
SITE_DEFAULT_PAGES = SITEMAP_DEFAULT_PAGES
SITE_MAX_PAGES = SITEMAP_MAX_PAGES
SITE_MAX_CANDIDATES = 200
SITE_MAX_DEPTH = 3
SITE_MAX_RENDERED = 3
SITE_TIMEOUT_S = 60.0
SITE_PER_TEMPLATE = 2
DISCOVERY_ARTIFACT = "discovery.json"

DiscoverySource = Literal["start", "link", "sitemap"]


class DiscoveryFailed(RuntimeError):
    """The site published nothing a site run could offer the operator."""


class SelectionError(ValueError):
    """A selection that does not fit the discovery it names (or nothing was selected)."""


class SelectionStateError(SelectionError):
    """The row is not waiting for a selection (already confirmed, cancelled, still running)."""


class PageCandidate(BaseModel):
    """One page of the discovered list: what it is, where it came from, and whether it is
    ticked by default."""

    url: str
    page_key: str
    template: str
    depth: int | None = None
    source: DiscoverySource
    recommended: bool = False


class DiscoveryReport(BaseModel):
    """The candidate pages of a site run, before any of them is audited.

    `method` says where the list came from: `sitemap` when the site published entries this run
    could read, `links` when discovery had to walk the start page's links instead. `truncated`
    is explicit because a shorter list that looks complete is the lie here.
    """

    site: str
    start_url: str
    discovered_at: datetime
    method: Literal["sitemap", "links"]
    max_pages: int
    pages: list[PageCandidate] = Field(default_factory=list)
    skipped: dict[str, int] = Field(default_factory=dict)
    truncated: bool = False
    truncation_reason: str | None = None


def mark_recommended(pages: Sequence[PageCandidate], *, max_pages: int) -> list[PageCandidate]:
    """Tick the default selection: the submitted page first, then at most two per template.

    The same shape `select_pages` gives an automatic crawl, so the recommendation is what the
    site run would have queued without asking; the operator changes it before anything runs.
    """
    ordered = sorted(pages, key=lambda page: 0 if page.source == "start" else 1)
    per_template: Counter[str] = Counter()
    chosen: set[str] = set()
    for page in ordered:
        if len(chosen) >= max_pages:
            break
        if per_template[page.template] >= SITE_PER_TEMPLATE:
            continue
        per_template[page.template] += 1
        chosen.add(page.page_key)
    return [page.model_copy(update={"recommended": page.page_key in chosen}) for page in pages]


def discovery_key(audit_id: uuid.UUID) -> str:
    return f"{artifact_dir(audit_id, None)}/{DISCOVERY_ARTIFACT}"


def read_discovery(audit_id: uuid.UUID) -> DiscoveryReport:
    return DiscoveryReport.model_validate_json(read_artifact(discovery_key(audit_id)))


async def _sitemap_candidates(
    url: str,
    *,
    max_pages: int,
    settings: Settings,
    allowed_private_hosts: frozenset[str],
    ignore_robots: bool,
) -> list[PageCandidate]:
    """Entries of `/sitemap.xml` this run may offer, or an empty list when there is no usable
    sitemap (absent, unreadable, disallowed by robots, or not yielding an allowed page).

    Discovery treats a missing sitemap as "try links instead" — the sitemap is an accelerator
    here, not the thing that was asked for; the strict `scope: "sitemap"` run keeps its own
    error on an empty sitemap.
    """
    timeout_s = settings.page_timeout_ms / 1000
    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc.strip()}/"
    hop_check = (
        None
        if ignore_robots
        else robots_hop_check(settings.user_agent, allowed_private_hosts=allowed_private_hosts)
    )
    try:
        async with asyncio.timeout(SITEMAP_TIMEOUT_S):
            entries = await sitemap_urls(
                url,
                user_agent=settings.user_agent,
                allowed_private_hosts=allowed_private_hosts,
                timeout_s=timeout_s,
                hop_check=hop_check,
            )
            if not entries and page_key(origin) != page_key(url):
                entries = await sitemap_urls(
                    origin,
                    user_agent=settings.user_agent,
                    allowed_private_hosts=allowed_private_hosts,
                    timeout_s=timeout_s,
                    hop_check=hop_check,
                )
    except TimeoutError:
        return []
    if not entries:
        return []
    policy = (
        None
        if ignore_robots
        else await fetch_robots(
            url, settings.user_agent, allowed_private_hosts=allowed_private_hosts
        )
    )
    picked = select_sitemap_pages(
        url,
        entries,
        max_pages=SITE_MAX_CANDIDATES,
        policy=policy,
        user_agent=settings.user_agent,
    )
    start_key = page_key(normalize_url(url))
    return [
        PageCandidate(
            url=candidate,
            page_key=page_key(candidate),
            template=template_pattern(candidate),
            depth=None,
            source="start" if page_key(candidate) == start_key else "sitemap",
        )
        for candidate in picked
    ]


async def _link_candidates(
    url: str,
    *,
    max_pages: int,
    settings: Settings,
    allowed_private_hosts: frozenset[str],
    ignore_robots: bool,
    deadline_s: float = SITE_TIMEOUT_S,
) -> DiscoveryReport:
    """Bounded BFS over the start page's links, used when the site has no readable sitemap.

    Nothing outside the audited host is fetched, robots.txt is consulted per URL and the SSRF
    guard applies to every request, as in the crawler. The deadline is checked inside the walk
    instead of around it, so a slow site still answers with what it found and says it stopped
    early instead of losing the whole discovery to a timeout.
    """
    start = normalize_url(url)
    host = urlsplit(start).hostname or ""
    if not host:
        raise DiscoveryFailed(f"{start} has no host to crawl")
    deadline = time.monotonic() + deadline_s
    hop_check = (
        None
        if ignore_robots
        else robots_hop_check(settings.user_agent, allowed_private_hosts=allowed_private_hosts)
    )
    queue: deque[tuple[str, int, DiscoverySource]] = deque([(start, 0, "start")])
    seen: set[str] = set()
    pages: list[PageCandidate] = []
    skipped: Counter[str] = Counter()
    policies: dict[str, Protego | None] = {}
    rendered = 0
    truncated = False
    truncation_reason: str | None = None
    start_failed: str | None = None

    while queue and len(pages) < SITE_MAX_CANDIDATES:
        if time.monotonic() >= deadline:
            truncated = True
            truncation_reason = "deadline"
            break
        candidate_url, depth, source = queue.popleft()
        key = page_key(candidate_url)
        if key in seen:
            continue
        seen.add(key)
        if not ignore_robots:
            policy = await policy_for(
                candidate_url,
                settings,
                allowed_private_hosts=allowed_private_hosts,
                cache=policies,
            )
            if policy is not None and not policy.can_fetch(candidate_url, settings.user_agent):
                skipped["robots"] += 1
                if source == "start":
                    start_failed = "robots"
                continue
        remaining = max(0.1, deadline - time.monotonic())
        try:
            async with asyncio.timeout(remaining):
                response = await http_get(
                    candidate_url,
                    user_agent=settings.user_agent,
                    allowed_private_hosts=allowed_private_hosts,
                    timeout_s=min(settings.page_timeout_ms / 1000, remaining),
                    hop_check=hop_check,
                )
        except HttpGetBlocked:
            skipped["blocked"] += 1
            if source == "start":
                start_failed = "blocked"
            continue
        except HttpGetFailed:
            skipped["fetch_failed"] += 1
            if source == "start":
                start_failed = "fetch_failed"
            continue
        except TimeoutError:
            truncated = True
            truncation_reason = "deadline"
            if source == "start":
                start_failed = "deadline"
            break
        if response.status_code >= 400:
            skipped[f"http_{response.status_code}"] += 1
            if source == "start":
                start_failed = f"http_{response.status_code}"
            continue
        if not is_html(response.content_type):
            skipped["not_html"] += 1
            if source == "start":
                start_failed = "not_html"
            continue
        parsed = parse_html(response.text, response.url)
        if not parsed.has_text and not parsed.links and rendered < SITE_MAX_RENDERED:
            rendered += 1
            try:
                rendered_links = await render_links(
                    response.url, settings, allowed_private_hosts=allowed_private_hosts
                )
            except (HttpGetBlocked, HttpGetFailed):
                rendered_links = []
            parsed = parsed.model_copy(
                update={"links": list(dict.fromkeys([*parsed.links, *rendered_links]))}
            )
        final_key = page_key(response.url)
        if final_key != key and final_key in seen:
            continue
        seen.add(final_key)
        pages.append(
            PageCandidate(
                url=response.url,
                page_key=final_key,
                template=template_pattern(response.url),
                depth=depth,
                source=source,
            )
        )
        if response.truncated or depth >= SITE_MAX_DEPTH or parsed.nofollow:
            continue
        for link in parsed.links:
            if same_host(link, host):
                queue.append((link, depth + 1, "link"))

    if not pages:
        reason = start_failed or "no readable page"
        raise DiscoveryFailed(f"start URL {start} could not be discovered: {reason}")
    if queue and len(pages) >= SITE_MAX_CANDIDATES:
        truncated = True
        truncation_reason = truncation_reason or "candidate_limit"
    return DiscoveryReport(
        site=host,
        start_url=start,
        discovered_at=datetime.now(UTC),
        method="links",
        max_pages=max_pages,
        pages=mark_recommended(pages, max_pages=max_pages),
        skipped={key: count for key, count in sorted(skipped.items()) if count},
        truncated=truncated,
        truncation_reason=truncation_reason,
    )


async def discover_site_pages(
    url: str,
    *,
    max_pages: int,
    settings: Settings,
    allowed_private_hosts: frozenset[str],
    ignore_robots: bool = False,
) -> DiscoveryReport:
    """The candidate pages of a site run: sitemap entries when the site publishes them, links
    walked from the start page when it does not."""
    host = (urlsplit(url).hostname or "").lower()
    sitemap_pages = await _sitemap_candidates(
        url,
        max_pages=max_pages,
        settings=settings,
        allowed_private_hosts=allowed_private_hosts,
        ignore_robots=ignore_robots,
    )
    if sitemap_pages:
        return DiscoveryReport(
            site=host,
            start_url=normalize_url(url),
            discovered_at=datetime.now(UTC),
            method="sitemap",
            max_pages=max_pages,
            pages=mark_recommended(sitemap_pages, max_pages=max_pages),
        )
    return await _link_candidates(
        url,
        max_pages=max_pages,
        settings=settings,
        allowed_private_hosts=allowed_private_hosts,
        ignore_robots=ignore_robots,
    )


async def run_site_discovery(
    url: str,
    *,
    audit_id: uuid.UUID,
    pages_limit: int,
    settings: Settings,
    agents: Sequence[str] = (),
    ignore_robots: bool = False,
    worker_id: str | None = None,
    progress: ProgressFn | None = None,
    cancelled: CancelFn | None = None,
) -> DiscoveryReport:
    """Discover a site run's candidate pages and park the row for the operator's selection.

    The row is a dispatch, not a report: confirming the selection queues one ordinary page audit
    per chosen page. The row is parked in `discovered` without a lease because it is waiting for
    a person, not for a worker; `POST /audits/{id}/confirm` finishes it.
    """
    limit = max(1, min(pages_limit, SITE_MAX_PAGES))

    async def stop_if_cancelled() -> None:
        if cancelled is not None and await cancelled():
            await finish_dispatch(
                audit_id,
                status=lifecycle.CANCELLED,
                error="cancelled by the operator",
                worker_id=worker_id,
            )
            raise AuditCancelled("cancelled by the operator")

    try:
        if progress is not None:
            await progress("discover")
        await stop_if_cancelled()
        report = await discover_site_pages(
            url,
            max_pages=limit,
            settings=settings,
            allowed_private_hosts=settings.allowed_private_host_set,
            ignore_robots=ignore_robots,
        )
        await stop_if_cancelled()
        write_artifact(audit_id, DISCOVERY_ARTIFACT, report.model_dump_json(indent=2))
        async with session_scope() as session:
            assert worker_id is not None, "a discovered row is only parked by the worker holding it"
            parked = await repo.finish_discovery(session, audit_id=audit_id, worker_id=worker_id)
            if not parked:
                await session.rollback()
                raise LeaseLost(f"{audit_id} was finished by another owner")
            await session.commit()
        return report
    except (AuditCancelled, LeaseLost):
        raise
    except Exception as error:
        await finish_dispatch(
            audit_id, status=lifecycle.FAILED, error=str(error)[:2000], worker_id=worker_id
        )
        raise


async def confirm_site_pages(
    audit_id: uuid.UUID, selected: Sequence[str], *, settings: Settings
) -> Audit:
    """Queue the chosen pages as ordinary page audits and close the discovery as a dispatch.

    The selection is checked against the stored discovery: a URL the discovery did not offer is
    refused instead of audited, and the cap is the run's own `pages_limit`, so a forged request
    body cannot turn one submission into more work than the form allowed. The row is locked for
    the whole write, so two confirmations cannot both queue pages for the same discovery.
    """
    async with session_scope() as session:
        audit = (
            await session.execute(select(Audit).where(Audit.id == audit_id).with_for_update())
        ).scalar_one_or_none()
        if audit is None:
            raise LookupError("audit not found")
        if audit.status != lifecycle.DISCOVERED:
            raise SelectionStateError(
                f"audit {audit_id} is {audit.status}, not waiting for a page selection"
            )
        try:
            report = read_discovery(audit_id)
        except (OSError, ValueError) as error:
            raise SelectionError("the discovered page list is not available") from error
        offered = {page.url: page for page in report.pages}
        wanted: set[str] = set()
        for value in selected:
            page = offered.get(value)
            if page is None:
                raise SelectionError(f"{value} was not discovered for this run")
            wanted.add(page.page_key)
        ordered = [page.url for page in report.pages if page.page_key in wanted]
        if not ordered:
            raise SelectionError("select at least one page")
        limit = int(audit.config.get("pages_limit") or 1)
        if len(ordered) > limit:
            raise SelectionError(f"select at most {limit} page(s)")
        agents = tuple(str(name) for name in (audit.config.get("agents") or []))
        ignore_robots = audit.config.get("robots") == "ignored"
        queued = [
            await repo.create_audit(
                session,
                site_url=page_url,
                agent_version=current_agent_version(settings),
                config=audit_config(
                    settings,
                    agents=agents,
                    ignore_robots=ignore_robots,
                    scope="page",
                    pages_limit=1,
                ),
                status=lifecycle.QUEUED,
                owner_id=audit.owner_id,
                commit=False,
            )
            for page_url in ordered
        ]
        lifecycle.ensure_transition(audit.status, lifecycle.COMPLETED)
        audit.status = lifecycle.COMPLETED
        audit.stage = None
        audit.worker_id = None
        audit.lease_expires_at = None
        audit.pages_count = len(queued)
        audit.report_key = None
        audit.error = None
        audit.finished_at = datetime.now(UTC)
        audit.config = {**dict(audit.config), "selected": ordered}
        await session.commit()
        return audit
