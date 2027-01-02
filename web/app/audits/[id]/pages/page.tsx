"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { PageHeader } from "../../../components/page-header";
import { StatusStamp } from "../../../components/status-stamp";
import { Badge } from "../../../components/ui/badge";
import { Button } from "../../../components/ui/button";
import { Card, CardContent } from "../../../components/ui/card";
import { Input } from "../../../components/ui/input";
import type { AuditSummary, Discovery } from "../../../lib/audits";
import { splitSite } from "../../../lib/format";

const POLL_MS = 1500;
// A template with more pages than this starts collapsed: news feeds and catalogues can run to
// dozens of entries, and a page of them is longer than the routes around them.
const COLLAPSED_GROUP_SIZE = 4;

export default function ChoosePagesPage() {
  const params = useParams<{ id: string }>();
  const auditId = params.id;
  const router = useRouter();
  const [summary, setSummary] = useState<AuditSummary | null>(null);
  const [discovery, setDiscovery] = useState<Discovery | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const initialized = useRef(false);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    async function loadSummary() {
      try {
        const response = await fetch(
          `/api/audits/${encodeURIComponent(auditId)}`,
          { cache: "no-store" },
        );
        if (!response.ok) {
          throw new Error(`The audit API answered ${response.status}.`);
        }
        const body = (await response.json()) as AuditSummary;
        if (cancelled) {
          return;
        }
        setSummary(body);
        setError(null);
        if (body.status === "discovered" || body.status === "completed") {
          await loadDiscovery();
          return;
        }
        if (body.status === "queued" || body.status === "running") {
          timer = setTimeout(() => void loadSummary(), POLL_MS);
        }
      } catch (cause) {
        if (!cancelled) {
          setError(
            cause instanceof Error
              ? cause.message
              : "The audit API could not be reached.",
          );
          timer = setTimeout(() => void loadSummary(), POLL_MS);
        }
      }
    }

    async function loadDiscovery() {
      try {
        const response = await fetch(
          `/api/audits/${encodeURIComponent(auditId)}/pages`,
          { cache: "no-store" },
        );
        if (response.status === 404) {
          return;
        }
        if (!response.ok) {
          throw new Error(`The audit API answered ${response.status}.`);
        }
        const body = (await response.json()) as Discovery;
        if (cancelled) {
          return;
        }
        setDiscovery(body);
        if (!initialized.current) {
          initialized.current = true;
          setSelected(
            new Set(
              body.pages
                .filter((page) => page.recommended)
                .map((page) => page.url),
            ),
          );
        }
      } catch (cause) {
        if (!cancelled) {
          setError(
            cause instanceof Error
              ? cause.message
              : "The discovered page list could not be read.",
          );
        }
      }
    }

    void loadSummary();
    return () => {
      cancelled = true;
      if (timer !== undefined) {
        clearTimeout(timer);
      }
    };
  }, [auditId]);

  const { host, path } = splitSite(discovery?.site ?? summary?.site ?? "");
  const maxPages = discovery?.max_pages ?? 1;

  const groups = useMemo(() => {
    const visible = (discovery?.pages ?? []).filter((page) =>
      page.url.toLowerCase().includes(filter.trim().toLowerCase()),
    );
    const byTemplate = new Map<string, typeof visible>();
    for (const page of visible) {
      const group = byTemplate.get(page.template) ?? [];
      group.push(page);
      byTemplate.set(page.template, group);
    }
    return [...byTemplate.entries()];
  }, [discovery, filter]);

  function toggleExpanded(template: string) {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(template)) {
        next.delete(template);
      } else {
        next.add(template);
      }
      return next;
    });
  }

  function togglePage(url: string) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(url)) {
        next.delete(url);
      } else if (next.size < maxPages) {
        next.add(url);
      }
      return next;
    });
  }

  function toggleGroup(urls: string[]) {
    setSelected((current) => {
      const next = new Set(current);
      if (urls.every((url) => next.has(url))) {
        for (const url of urls) {
          next.delete(url);
        }
        return next;
      }
      for (const url of urls) {
        if (next.size >= maxPages) {
          break;
        }
        next.add(url);
      }
      return next;
    });
  }

  async function confirm() {
    if (selected.size === 0 || submitting) {
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const response = await fetch(
        `/api/audits/${encodeURIComponent(auditId)}/confirm`,
        {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ pages: [...selected] }),
        },
      );
      if (!response.ok) {
        setError(
          `The API refused the selection (${response.status}). ${await response.text()}`,
        );
        return;
      }
      router.push(`/audits#${auditId}`);
    } catch (cause) {
      setError(
        cause instanceof Error
          ? cause.message
          : "The audit API could not be reached.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function cancel() {
    setSubmitting(true);
    try {
      await fetch(`/api/audits/${encodeURIComponent(auditId)}/cancel`, {
        method: "POST",
      });
      router.push("/audits");
    } finally {
      setSubmitting(false);
    }
  }

  if (summary === null) {
    return (
      <>
        <PageHeader
          title="Choose pages"
          description={
            error === null
              ? "Loading the site run…"
              : "The site run could not be read."
          }
        />
        {error !== null && (
          <Card className="border-red-200 bg-red-50/60">
            <CardContent className="py-1 text-sm text-red-800">
              {error}
            </CardContent>
          </Card>
        )}
      </>
    );
  }

  const active = summary.status === "queued" || summary.status === "running";
  const waiting = summary.status === "discovered";
  const closed = summary.status === "completed";

  return (
    <>
      <PageHeader
        title={`Choose pages${host === "" ? "" : ` · ${host}`}`}
        description={
          waiting
            ? "Discovery finished. Pick the pages to audit; each selected page becomes its own audit with its own token budget."
            : active
              ? "The worker is discovering pages for this site run."
              : closed
                ? "This site run was confirmed; the pages below were queued."
                : "This site run did not produce a page list."
        }
        actions={
          <Button asChild variant="outline" size="sm">
            <Link href="/audits">Back to runs</Link>
          </Button>
        }
      />

      {path !== "" && (
        <p className="mb-4 truncate font-mono text-xs text-muted-foreground">
          {discovery?.site ?? summary.site}
        </p>
      )}

      <div className="mb-4 flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
        <StatusStamp status={summary.status} />
        {waiting && discovery !== null && (
          <>
            <span>
              {discovery.pages.length}{" "}
              {discovery.pages.length === 1 ? "page" : "pages"} found
            </span>
            <span aria-hidden="true">·</span>
            <span>
              {discovery.method === "both"
                ? "from sitemap.xml and followed links"
                : discovery.method === "sitemap"
                  ? "from sitemap.xml"
                  : "by following links"}
            </span>
          </>
        )}
      </div>

      {error !== null && (
        <Card className="mb-5 border-red-200 bg-red-50/60">
          <CardContent className="py-1 text-sm text-red-800">
            {error}
          </CardContent>
        </Card>
      )}

      {active && (
        <Card>
          <CardContent className="flex flex-col gap-3 py-5">
            <p className="text-sm">
              Discovering pages
              {summary.stage !== null && (
                <span className="text-muted-foreground">
                  {" "}
                  · stage {summary.stage}
                </span>
              )}
              …
            </p>
            <p className="text-xs text-muted-foreground">
              The worker reads /sitemap.xml when the site publishes one, and
              walks the site&apos;s links when it does not. Nothing is audited
              until you choose pages.
            </p>
            <div>
              <Button
                variant="outline"
                size="sm"
                onClick={() => void cancel()}
                disabled={submitting}
              >
                Cancel discovery
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {!active && !waiting && !closed && (
        <Card>
          <CardContent className="flex flex-col items-start gap-3 py-5">
            <p className="text-sm">
              {summary.status === "cancelled"
                ? "The discovery was cancelled; no pages were queued."
                : "The discovery failed; no pages were queued."}
            </p>
            {summary.error !== null && (
              <p className="font-mono text-xs break-words text-muted-foreground">
                {summary.error}
              </p>
            )}
            <Button asChild variant="outline" size="sm">
              <Link href="/audits/new">New audit</Link>
            </Button>
          </CardContent>
        </Card>
      )}

      {closed && (
        <Card>
          <CardContent className="flex flex-col items-start gap-3 py-5">
            <p className="text-sm">
              {summary.pages_count}{" "}
              {summary.pages_count === 1 ? "page was" : "pages were"} queued for
              this site run.
            </p>
            <Button asChild variant="outline" size="sm">
              <Link href={`/audits#${summary.audit_id}`}>Open runs</Link>
            </Button>
          </CardContent>
        </Card>
      )}

      {waiting && discovery !== null && (
        <>
          {discovery.truncated && (
            <Card className="mb-4 border-amber-200 bg-amber-50/60">
              <CardContent className="py-2 text-xs text-amber-900">
                {discovery.truncation_reason === "deadline"
                  ? "Discovery stopped at its time limit, so this list may be incomplete."
                  : "The list is capped at the discovery limit, so more pages may exist."}
              </CardContent>
            </Card>
          )}
          {Object.keys(discovery.skipped).length > 0 && (
            <p className="mb-4 text-xs text-muted-foreground">
              Skipped:{" "}
              {Object.entries(discovery.skipped)
                .map(
                  ([reason, count]) =>
                    `${count} ${reason.replaceAll("_", " ")}`,
                )
                .join(" · ")}
            </p>
          )}

          <div className="mb-4 flex flex-wrap items-center gap-3">
            <Input
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              placeholder="Filter pages"
              className="max-w-xs"
              aria-label="Filter pages"
            />
            <span className="text-xs tabular-nums text-muted-foreground">
              {selected.size} of {maxPages} selected
            </span>
            <Button
              variant="ghost"
              size="sm"
              onClick={() =>
                setSelected(
                  new Set(
                    discovery.pages
                      .filter((page) => page.recommended)
                      .map((page) => page.url),
                  ),
                )
              }
              disabled={submitting}
            >
              Recommended
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setSelected(new Set())}
              disabled={submitting || selected.size === 0}
            >
              Clear
            </Button>
          </div>

          <div className="flex flex-col gap-3">
            {groups.map(([template, pages]) => {
              const urls = pages.map((page) => page.url);
              const allSelected = urls.every((url) => selected.has(url));
              const groupSelected = urls.filter((url) =>
                selected.has(url),
              ).length;
              const filtering = filter.trim() !== "";
              const collapsible =
                pages.length > COLLAPSED_GROUP_SIZE && !filtering;
              const open = !collapsible || expanded.has(template);
              return (
                <Card key={template} className="gap-0 overflow-hidden py-0">
                  <div className="flex flex-wrap items-center gap-3 border-b border-border bg-muted/30 px-4 py-2">
                    <label className="flex cursor-pointer items-center gap-2">
                      <input
                        type="checkbox"
                        className="size-4 accent-foreground"
                        checked={allSelected}
                        onChange={() => toggleGroup(urls)}
                        disabled={submitting}
                        aria-label={`Select all pages in ${template}`}
                      />
                      <span className="font-mono text-xs font-medium">
                        {template}
                      </span>
                    </label>
                    <Badge variant="muted" className="ml-auto text-[10px]">
                      {groupSelected} of {pages.length} selected
                    </Badge>
                    {collapsible && (
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => toggleExpanded(template)}
                        aria-expanded={open}
                      >
                        {open ? "Hide" : `Show ${pages.length}`}
                      </Button>
                    )}
                  </div>
                  {open && (
                    <ul>
                      {pages.map((page) => {
                        const checked = selected.has(page.url);
                        return (
                          <li
                            key={page.url}
                            className="flex items-start gap-2.5 border-b border-border/60 px-4 py-2 last:border-b-0"
                          >
                            <input
                              type="checkbox"
                              className="mt-0.5 size-4 shrink-0 accent-foreground"
                              checked={checked}
                              onChange={() => togglePage(page.url)}
                              disabled={
                                submitting ||
                                (!checked && selected.size >= maxPages)
                              }
                              aria-label={`Select ${page.url}`}
                            />
                            <div className="min-w-0 flex-1">
                              <p className="text-sm break-all">{page.url}</p>
                              <p className="mt-0.5 text-[11px] text-muted-foreground">
                                {page.source === "start"
                                  ? "submitted page"
                                  : page.source === "sitemap"
                                    ? "from sitemap"
                                    : "found via link"}
                                {page.depth !== null && (
                                  <> · depth {page.depth}</>
                                )}
                                {page.recommended && <> · recommended</>}
                              </p>
                            </div>
                          </li>
                        );
                      })}
                    </ul>
                  )}
                </Card>
              );
            })}
            {groups.length === 0 && (
              <Card>
                <CardContent className="py-5 text-sm text-muted-foreground">
                  No discovered page matches the filter.
                </CardContent>
              </Card>
            )}
          </div>

          <div className="mt-5 flex flex-wrap items-center gap-3">
            <Button
              variant="brand"
              onClick={() => void confirm()}
              disabled={selected.size === 0 || submitting}
            >
              {submitting
                ? "Queueing…"
                : `Audit ${selected.size} ${selected.size === 1 ? "page" : "pages"}`}
            </Button>
            <p className="text-xs text-muted-foreground">
              Only the selected pages are audited; the rest stay unqueued.
            </p>
          </div>
        </>
      )}
    </>
  );
}
