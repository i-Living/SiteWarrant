"""A site run discovers a page list first and queues only what the operator confirms.

The row the operator submits is not a report: discovery parks it in `discovered` without a
lease, the operator picks from the list, and confirmation queues one ordinary page audit per
chosen page and closes the row as a dispatch. A site with no sitemap is discovered by walking
its links, which is the case the strict sitemap scope refuses.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import delete, select

from app import lifecycle
from app.api.main import app
from app.core.config import get_settings
from app.core.db import session_scope
from app.core.models import Audit
from app.worker import context_for, run_once
from tests.conftest import Route, Site

pytestmark = pytest.mark.integration

FIXTURE_URL = "http://localhost:8081/"


def html_page(title: str, links: list[str]) -> bytes:
    items = "".join(f'<li><a href="{link}">{link}</a></li>' for link in links)
    return (
        f'<!doctype html><html lang="en"><body><h1>{title}</h1><ul>{items}</ul></body></html>'
    ).encode()


def linked_site(origin: str) -> dict[str, Route]:
    """A site with pages reachable only by links: no sitemap at all."""
    routes: dict[str, Route] = {
        "/robots.txt": (200, {"Content-Type": "text/plain"}, b"User-agent: *\nAllow: /\n"),
        "/": (
            200,
            {},
            html_page("home", ["/about.html", "/blog/1.html", "/blog/2.html", "/blog/3.html"]),
        ),
        "/about.html": (200, {}, html_page("about", ["/"])),
    }
    for index in (1, 2, 3):
        routes[f"/blog/{index}.html"] = (200, {}, html_page(f"post {index}", ["/"]))
    return routes


def one_page_site(origin: str) -> dict[str, Route]:
    return {
        "/robots.txt": (200, {"Content-Type": "text/plain"}, b"User-agent: *\nAllow: /\n"),
        "/": (200, {}, html_page("home", [])),
    }


def empty_site(origin: str) -> dict[str, Route]:
    """Nothing answers: even the start page is a 404."""
    return {}


def indexed_sitemap_site(origin: str) -> dict[str, Route]:
    """A sitemap index whose first child is a big news family and later children are routes."""
    routes: dict[str, Route] = {
        "/robots.txt": (200, {"Content-Type": "text/plain"}, b"User-agent: *\nAllow: /\n"),
        "/": (200, {}, html_page("home", ["/about.html"])),
        "/about.html": (200, {}, html_page("about", [])),
        "/sitemap.xml": (
            200,
            {"Content-Type": "application/xml"},
            (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                f"<sitemap><loc>{origin}/sitemap/news.xml</loc></sitemap>"
                f"<sitemap><loc>{origin}/sitemap/games.xml</loc></sitemap>"
                f"<sitemap><loc>{origin}/sitemap/help.xml</loc></sitemap>"
                "</sitemapindex>"
            ).encode(),
        ),
    }
    families = {
        "news": [f"{origin}/news/{index}.html" for index in range(1, 31)],
        "games": [f"{origin}/games/game-{index}.html" for index in range(1, 6)],
        "help": [f"{origin}/help/{index}.html" for index in range(1, 3)],
    }
    for name, locs in families.items():
        body = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            + "".join(f"<url><loc>{loc}</loc></url>" for loc in locs)
            + "</urlset>"
        ).encode()
        routes[f"/sitemap/{name}.xml"] = (
            200,
            {"Content-Type": "application/xml"},
            body,
        )
    return routes


async def client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        timeout=120.0,
    )


async def clear_queue() -> None:
    """A worker test claims the oldest row, so leftovers from other tests have to go first."""
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(Audit).where(Audit.status.in_([lifecycle.QUEUED, lifecycle.RUNNING]))
            )
        ).scalars()
        for row in rows:
            row.status = lifecycle.CANCELLED
            row.error = "left over from another test"
        await session.commit()


async def start_site_run(http: httpx.AsyncClient, url: str, max_pages: int = 3) -> str:
    created = await http.post(
        "/audits",
        json={"url": url, "scope": "site", "max_pages": max_pages, "force": True},
    )
    assert created.status_code == 202, created.text
    body = created.json()
    assert body["status"] == "queued"
    return str(body["audit_id"])


async def queued_children(dispatch_id: uuid.UUID) -> list[Audit]:
    async with session_scope() as session:
        return list(
            (
                await session.execute(
                    select(Audit).where(Audit.id != dispatch_id, Audit.status == lifecycle.QUEUED)
                )
            )
            .scalars()
            .all()
        )


async def cancel(rows: list[Audit]) -> None:
    async with session_scope() as session:
        for row in rows:
            stored = await session.get(Audit, row.id)
            if stored is not None and stored.status == lifecycle.QUEUED:
                stored.status = lifecycle.CANCELLED
                stored.error = "cancelled by the site discovery test"
        await session.commit()


@pytest.mark.parametrize("site", [linked_site], indirect=True)
async def test_a_site_without_a_sitemap_discovers_by_links_and_queues_the_selection(
    site: Site,
) -> None:
    await clear_queue()
    url = site.url("/")
    async with await client() as http:
        audit_id = await start_site_run(http, url, max_pages=3)

        assert await run_once(context_for(get_settings())) is True

        summary = (await http.get(f"/audits/{audit_id}")).json()
        assert summary["status"] == lifecycle.DISCOVERED
        assert summary["scope"] == "site"
        assert summary["pages_count"] == 0
        assert summary["has_report"] is False

        discovered = await http.get(f"/audits/{audit_id}/pages")
        assert discovered.status_code == 200, discovered.text
        body = discovered.json()
        assert body["method"] == "links"
        assert body["truncated"] is False
        offered = {page["url"] for page in body["pages"]}
        assert offered == {
            url,
            site.url("/about.html"),
            site.url("/blog/1.html"),
            site.url("/blog/2.html"),
            site.url("/blog/3.html"),
        }
        recommended = {page["url"] for page in body["pages"] if page["recommended"]}
        assert recommended == {url, site.url("/about.html"), site.url("/blog/1.html")}
        assert len(recommended) == 3, "the recommendation respects the run's page cap"
        assert body["selected"] == []

        too_many = await http.post(
            f"/audits/{audit_id}/confirm",
            json={
                "pages": [
                    url,
                    site.url("/about.html"),
                    site.url("/blog/1.html"),
                    site.url("/blog/2.html"),
                ]
            },
        )
        assert too_many.status_code == 422, too_many.text
        unknown = await http.post(
            f"/audits/{audit_id}/confirm", json={"pages": ["https://elsewhere.example/"]}
        )
        assert unknown.status_code == 422, unknown.text
        empty = await http.post(f"/audits/{audit_id}/confirm", json={"pages": []})
        assert empty.status_code == 422, empty.text

        confirmed = await http.post(
            f"/audits/{audit_id}/confirm",
            json={"pages": [site.url("/blog/1.html"), url]},
        )
        assert confirmed.status_code == 200, confirmed.text
        closed = confirmed.json()
        assert closed["status"] == lifecycle.COMPLETED
        assert closed["pages_count"] == 2
        assert closed["has_report"] is False

        children = await queued_children(uuid.UUID(audit_id))
        try:
            assert {row.site_url for row in children} == {url, site.url("/blog/1.html")}
            assert all(row.config["scope"] == "page" for row in children)
            assert all(row.config["pages_limit"] == 1 for row in children)
        finally:
            await cancel(children)

        again = await http.post(f"/audits/{audit_id}/confirm", json={"pages": [url]})
        assert again.status_code == 409, again.text
        revisited = (await http.get(f"/audits/{audit_id}/pages")).json()
        assert revisited["status"] == lifecycle.COMPLETED
        assert revisited["selected"] == [url, site.url("/blog/1.html")]


async def test_a_site_with_a_sitemap_discovers_from_the_sitemap() -> None:
    await clear_queue()
    async with await client() as http:
        audit_id = await start_site_run(http, FIXTURE_URL, max_pages=3)

        assert await run_once(context_for(get_settings())) is True

        discovered = await http.get(f"/audits/{audit_id}/pages")
        assert discovered.status_code == 200, discovered.text
        body = discovered.json()
        assert body["status"] == lifecycle.DISCOVERED
        assert body["method"] == "both"
        assert len(body["pages"]) >= 2
        assert body["pages"][0]["url"] == FIXTURE_URL, "the submitted URL is offered first"
        assert any(page["source"] == "link" for page in body["pages"])
        assert all(page["depth"] is None or page["source"] != "sitemap" for page in body["pages"])

        confirmed = await http.post(
            f"/audits/{audit_id}/confirm", json={"pages": [body["pages"][0]["url"]]}
        )
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["status"] == lifecycle.COMPLETED
        children = await queued_children(uuid.UUID(audit_id))
        try:
            assert [row.site_url for row in children] == [FIXTURE_URL]
        finally:
            await cancel(children)


@pytest.mark.parametrize("site", [one_page_site], indirect=True)
async def test_a_single_page_site_offers_that_page_and_can_be_cancelled(site: Site) -> None:
    await clear_queue()
    url = site.url("/")
    async with await client() as http:
        audit_id = await start_site_run(http, url, max_pages=10)

        assert await run_once(context_for(get_settings())) is True
        body = (await http.get(f"/audits/{audit_id}/pages")).json()
        assert [page["url"] for page in body["pages"]] == [url]
        assert body["pages"][0]["recommended"] is True

        cancelled = await http.post(f"/audits/{audit_id}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == lifecycle.CANCELLED
        assert await queued_children(uuid.UUID(audit_id)) == []

        refused = await http.post(f"/audits/{audit_id}/confirm", json={"pages": [url]})
        assert refused.status_code == 409, refused.text


@pytest.mark.parametrize("site", [empty_site], indirect=True)
async def test_a_site_with_nothing_to_discover_fails_without_offering_a_page(site: Site) -> None:
    await clear_queue()
    async with await client() as http:
        audit_id = await start_site_run(http, site.url("/"), max_pages=3)

        assert await run_once(context_for(get_settings())) is True

        summary = (await http.get(f"/audits/{audit_id}")).json()
        assert summary["status"] == lifecycle.FAILED
        assert "could not be discovered" in (summary["error"] or "")
        assert await queued_children(uuid.UUID(audit_id)) == []
        missing = await http.get(f"/audits/{audit_id}/pages")
        assert missing.status_code == 404


@pytest.mark.parametrize("site", [linked_site], indirect=True)
async def test_a_queued_site_run_cannot_be_confirmed_and_cancels_cleanly(site: Site) -> None:
    """Before a worker has discovered anything there is no list to select from."""
    await clear_queue()
    async with await client() as http:
        audit_id = await start_site_run(http, site.url("/"), max_pages=3)

        refused = await http.post(f"/audits/{audit_id}/confirm", json={"pages": [site.url("/")]})
        assert refused.status_code == 409, refused.text
        assert (await http.get(f"/audits/{audit_id}/pages")).status_code == 404
        cancelled = await http.post(f"/audits/{audit_id}/cancel")
        assert cancelled.json()["status"] == lifecycle.CANCELLED
        # No page audits were queued by any of this.
        async with session_scope() as session:
            leftovers = await queued_children(uuid.UUID(audit_id))
            for row in leftovers:
                await session.execute(delete(Audit).where(Audit.id == row.id))
            await session.commit()


@pytest.mark.parametrize("site", [indexed_sitemap_site], indirect=True)
async def test_a_sitemap_index_is_read_across_families_and_news_does_not_fill_the_list(
    site: Site,
) -> None:
    """The first sitemap child may be a 500-page news family; later children are routes too."""
    await clear_queue()
    async with await client() as http:
        audit_id = await start_site_run(http, site.url("/"), max_pages=10)

        assert await run_once(context_for(get_settings())) is True
        body = (await http.get(f"/audits/{audit_id}/pages")).json()

    assert body["method"] == "both"
    urls = [page["url"] for page in body["pages"]]
    news = [url for url in urls if "/news/" in url]
    games = [url for url in urls if "/games/" in url]
    help_pages = [url for url in urls if "/help/" in url]
    assert urls[0] == site.url("/")
    assert set(games) == {site.url(f"/games/game-{index}.html") for index in range(1, 6)}
    assert set(help_pages) == {site.url(f"/help/{index}.html") for index in (1, 2)}
    assert len(news) == 20, "the template cap keeps news from crowding the list"
    assert len(urls) <= 200
