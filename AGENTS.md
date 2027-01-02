# AGENTS.md

Working agreement for this repository. It covers how to run things, what must not break, and which
mistakes have already been made on paper so they are not made in code.

[docs/PLAN.md](docs/PLAN.md) is authoritative on product scope, metrics and phase order. If this file
disagrees with the plan, the plan is right — fix this file in the same change.

## Status

**Phases P0–P7 have landed code; the plan is not closed.** `api/` holds the FastAPI service, the
Playwright capture, eight deterministic channels at three viewports, the rule engine, the crawler, the
MCP fact server, eight budgeted agents behind the validator, the vision pass (`page_image`: `ui` and
`ux` read the full screenshot of each viewport as an image), the deterministic chief layer, the eval
runner over a frozen corpus, fixes with re-audits and a measured fix-acceptance run, and traces
with measured tokens. Since 2026-11-15 the audit runs in a separate worker process off a
Postgres queue (§19): `POST /audits` only writes a `queued` row. `web/`
is a closed Next.js interface: a ledger of audited hosts, one page per host, a list of current and
recent runs (queued, running with its stage, awaiting selection, finished), a run form that audits
one page, discovers a whole site for page-by-page selection (`scope: "site"`), or walks the site's
`sitemap.xml` directly (ten pages by default, fifty at most), a per-host dashboard of stored runs
(severity trend, opened/closed, categories, tokens; `web/app/sites/[host]/dashboard`), the stored
report, and a login gate in `web/middleware.ts`. `infra/` brings up Postgres and a fixture site with ten planted defects,
and `infra/demo.yml` runs the API and the worker on loopback.

Since 2027-01-02 `POST /audits` also accepts `scope: "site"`: the worker discovers a page list
(`/sitemap.xml` when readable, links walked from the start page otherwise), parks the row in
`discovered` without a lease, `GET /audits/{id}/pages` returns the candidates and
`POST /audits/{id}/confirm` queues only the pages the operator chose; `web/app/audits/[id]/pages`
is the selection screen and is the form's default scope (PLAN §21).

Still open, and the plan says so in each case:

- element crops for the vision pass — deferred by §17 decision 5а, so no report claims anything it
  could only have seen in a crop. The full-viewport capture is in and measured:
  `evals/audits/2026-11-14-fixture-vision.json` against `…-novision.json`.

SiteWarrant is a single-operator personal tool (PLAN §20, 2027-01-01): the login gate stays, user
accounts and a multi-user product are not planned, and UX scenarios, the GitHub PR integration, the
public API and the public demo stand were withdrawn.

The audit of a public site at 50+ pages (§16.1) is done: `evals/surveys/2026-11-13-docs-python.json`,
58 audited pages, two that timed out and stayed in the denominator as failures.

The commands below were executed at least once between 2026-11-12 and 2026-11-15 and are annotated with the
phase that makes them meaningful. Do not add a command to this file that has not been run.

## Invariants

- **Tokens are measured, and the report says so.** `tokens_in`, `tokens_out` and `llm_calls` come
  from the provider's reply and are the only usage figures kept. No dollar estimate is computed or
  stored; the legacy `cost_estimate_usd` columns stay for old rows and are never written.
- **Usage totals are a SQL increment, never `+=` on a loaded row.** One audit can be attempted
  twice, and the two attempts can record their calls at the same time; reading the totals and writing
  the sum back loses one of them while both look recorded. `add_audit_usage` adds in the `UPDATE`
  (`tokens_in = tokens_in + …`), so the database evaluates the increment against the row it writes.
- **A span that fails is still recorded.** `Tracer.span` marks `status="error"` with the message and
  re-raises: a trace that only shows successes is a marketing document.
- **The token ceiling stops agents, not audits.** `SITEWARRANT_AUDIT_TOKEN_LIMIT` (default 800 000
  tokens, `tokens_in + tokens_out`) bounds the whole audit; `budget_exceeded` on an agent, the same
  status on agents that never started, and the deterministic findings are still reported.
  `_token_limit_in` opens anyio's exception groups, because a ceiling hidden inside a group would be
  reported as `failed`.
- **A prompt change is accepted on precision, not on enthusiasm.** `app/eval/gate.py` gates precision
  and the false-positive rate, refuses to compare different corpora, and defaults its tolerance to
  zero.
- **Every route is closed except the login.** `web/middleware.ts` verifies an HMAC session cookie;
  only `/login` and `/auth/login` are public, and `/api/*` answers `401` without a session. The API
  binds loopback, so the Next app is the only entry point. There is one operator and no user
  accounts; a public share link is not planned, and any future exception would be an explicit entry
  in the middleware, never a blanket path.

- **A benchmark number is only as good as its denominator.** `app/eval/metrics.py` keeps counts next
  to ratios, and the run file stores the label set it was measured against, so a reader can redo the
  arithmetic. A comparison across two corpora is refused: it is not a comparison.
- **A dashboard point is a report, not a findings count.** `GET /sites/{host}/history`
  (`app/dashboard.py`) reads each run's stored report for the numbers and the audit row for what the
  run spent; the `findings` table keeps the duplicates the chief layer merged, so a SQL count per
  category would be larger than the report the chart shows. A run without a report keeps its
  place with `null`, and a pair of runs with no shared page carries the reason instead of a
  delta. The run before the window is read as comparison context and then dropped, so the
  first point of a short window is still measured against the last report before it.
- **The eval corpus is generated, never hand-edited.** `benchmark/generate.py --check` compares every
  byte; a hand-fixed page would make its label a lie. Its 1.0/1.0 is a floor (the generator plants
  exactly what the catalogue promises) and the README says so.
- **A fix that cannot be written is not written.** Five rules get a patch because their repair invents
  no text; `A11Y-IMG-ALT`, `A11Y-LABEL`, `A11Y-BUTTON-NAME`, `A11Y-LINK-NAME` and `A11Y-CONTRAST`
  get a recommendation and an explicit note, because a machine-made alt or link name would hide the
  defect instead of fixing it.
- **A patch is computed against the source, not the DOM.** Browsers serialise the DOM they were given,
  so a diff built from the captured HTML reorders attributes and fails to apply; `--site-dir` makes
  `fix` read the file that is actually served.
- **The Chief Auditor narrates, it does not group.** `app/chief/cluster.py` decides membership,
  anchor and priority; `app/chief/narrate.py` asks one model call for prose about those clusters and
  keeps a sentence only when every number in it is in the cluster's facts or in the text of its rule
  (the standard's constants). A rejected, failed or unreachable narration leaves the measured
  sentence: fewer words, never fewer facts, never a new finding.
- **Every new finding is a regression.** `reaudit` does not decide which new findings are acceptable;
  it lists them and exits `1`, and `diff_findings` keeps closed, remaining and new disjoint.
- **A repair is measured one finding at a time, and applying is not fixing.** `fix` composes a page's
  repairs into one diff, which is right for a human and wrong for a count: a composed diff cannot say
  which repair failed to apply. `sitewarrant fixes` gives each repair its own diff, applies it to a
  copy of the site and re-audits the page, and the artifact keeps `applied`, `closed` and
  `regression_free` apart — a diff that lands, the finding it was computed for going away, and a
  re-audit that finds no new findings (other findings may stay open: a repair answers one). A rate
  of 1.0 on `applied` with `closed` below it is the fix layer failing.
- **The element under the pointer is not the element that is positioned.** The occlusion probe records
  the chain `elementFromPoint` returns (`nth-of-type`, no classes, anchored at `html` — a fixed-depth
  cap can name two elements in identical subtrees) and, since 2026-11-15, the nearest ancestor that
  carries an offset — `absolute`, `fixed`, `sticky`, or `relative` with a `top`/`right`/`bottom`/
  `left` set. A plain `position: relative` wrapper carries no offset and is skipped, or every repair
  would move the wrapper. A repair that names the element
  under the pointer — `span { position: static !important }` — applies cleanly, moves unrelated
  elements and closes nothing; the corpus found it, the fixture had not. `selector_of` prefers a
  class or an id, falls back to the measured chain (valid CSS), and refuses a single bare tag.
- **An image is not a measurement.** `page_image` hands the model the stored full-page capture, one
  per viewport; every number in a finding still comes from an observation and the validator checks it,
  so a size or a ratio judged from the picture is rejected. The tool refuses — artifacts off, a
  viewport the audit never captured, a PNG over 4 MB — with a reason it puts in the transcript, never by
  shrinking the image or describing one it did not send.
- **A queued audit is a row, and a lease is what makes it recoverable.** `POST /audits` writes
  `status="queued"` and nothing executes in the API process; `sitewarrant-worker` claims the row with
  `FOR UPDATE SKIP LOCKED` and renews a lease while it works. A process that dies stops renewing, and
  `repo.requeue_expired` puts the row back; after `SITEWARRANT_WORKER_MAX_ATTEMPTS` the row is `failed`
  with the reason. Two workers cannot run one audit while the lease is current; after it expires the
  row can be reclaimed, and the writes of the old run are fenced on the worker id — `set_stage` and
  `finish_audit` update nothing for a worker that no longer holds the row, so the stale run stops at
  its next stage boundary and writes to its own attempt directory, never over the new owner's report.
- **The heartbeat is one conditional `UPDATE`.** `renew_lease` does not read the row first: a
  read-then-write blocks on recovery's lock and then stamps a lease onto a requeued row, or onto
  the next worker's claim, and still reports success. The condition (`id`, `worker_id`, `running`)
  is re-checked under the lock, so a lost row updates nothing and the worker stops. The whole
  budget is bounded: the sleep is `min(interval, remaining)` and the renewal runs under
  `asyncio.wait(timeout=remaining)` on a task with its own session, because a renewal that returns
  after the deadline would reset it while another worker may already hold the row. The task is
  cancelled and not awaited: a stalled connection can stall the session close just as long, and the
  deadline must not depend on that. A done-callback drains the abandoned task's exception.
- **The facts commit is fenced too.** Before the commit the agents need, `audit_page` asks
  `repo.audit_owner` whether the row is still this worker's and raises `LeaseLost` otherwise; the
  final `finish_audit` returning `False` rolls the pending findings back instead of committing them
  onto somebody else's audit. Stage and finish writes alone would leave that window open — the
  ownership check has to sit at the transaction boundary, not only at the stage. While that
  transaction is open the page insert holds a key-share lock on the audit row, so
  `requeue_expired`'s `FOR UPDATE ... SKIP LOCKED` skips it: recovery cannot requeue a run that is
  still writing, and the check covers the windows before and after the transaction.
- **A site run discovers before it queues, and the discovery row holds no lease.** `scope: "site"`
  parks in `discovered` once the candidate list is written (`audits/<id>/discovery.json`):
  `discovered` is neither `running` (recovery would requeue it) nor terminal (cancel still
  applies), so the worker is free while the operator chooses. `confirm` locks the row, checks
  the row is still `discovered`, validates every URL against the stored list and the cap against
  `config.pages_limit`, then queues ordinary page audits and closes the row as a `completed`
  dispatch; a cancel on `discovered` is immediate because nobody polls `cancel_requested` there.
  Discovery reads the sitemap across its whole index (bounded children and concurrency) and
  walks links from the start page, merging both and balancing candidates across templates and
  route sections (`/news`, `/games`, `/*` for one-segment paths) so a single sitemap family
  cannot fill the list; it returns `truncated` with its reason instead of losing what it found.
  The strict `scope: "sitemap"` run still reads only the first sitemap children and still fails
  when there is no sitemap — only `site` falls back and merges.
- **`stage` names the work in progress, not the work that finished.** `capture`, `facts`, `agents`,
  `chief` and `report` are written when their stage starts, because a stage written after the fact
  tells a polling reader nothing about the run it is watching; the row's terminal `status` is what
  says the work ended. A stage left on a terminal row would be the lie — `finish_audit` clears it.
- **A cancelled run leaves no report.** `POST /audits/{id}/cancel` cancels a queued row at once and
  sets `cancel_requested` on a running one; the worker checks only at stage boundaries, so the row
  names the last stage it entered rather than a stage it stopped halfway through. The findings that
  were committed stay in the database, the artifact
  is not written, and `status` is `cancelled` — not a shorter `completed`.
- **A verdict is a new row, never an edit.** `finding_feedback` is append-only and the finding is
  untouched: the labels a live corpus exports are derived from these rows, so rewriting one would
  rewrite a measurement's ground truth.
- **Confidence has a basis, and self-report is not it.** `findings.confidence` is computed from
  measured independence — viewports, channels, evidence count — and `findings.basis` records the
  factors, including `self_reported`, which the score ignores. An agent that rates itself 0.99 with one
  citation gets 0.6.
- **A live corpus is a date, not a snapshot.** `source: "live"` manifests carry URL sets, labels and
  `captured_at`, never page bytes, and `run_eval` fetches them over the network (`allow_private=False`).
  They are not the CI corpus, and a live manifest without a date is refused.
- **A comparison says when it is not one.** `app/compare.py` refuses a different site or a disjoint
  page set (`comparable: false` with the reason) and labels a different `agent_version` as a comparison
  between instruments. `closed` / `remaining` / `new` stay disjoint, as in `reaudit`.
- **A schedule is one row per URL, advanced in the transaction that queues its audit.** The worker
  locks due rows with `SKIP LOCKED`, inserts the audit and moves `next_run_at` together, so two workers
  cannot queue the same schedule twice. A page already in flight pushes the schedule by 60 s instead of
  starting a second browser, and a re-enabled schedule waits a whole interval rather than catching up.

These are not style preferences. Breaking one silently invalidates the published metrics.

1. **Tools compute facts; the model interprets them.** Contrast ratios, header values, timings, overflow
   and touch-target sizes come from code. An agent that asserts a number not present in `observations`
   is producing a defect, not a finding.
2. **No evidence, no finding.** Every finding references at least one `observations` row from the same
   audit. The validator rejects the rest; it is not a warning.
3. **Root causes are clustered deterministically.** The cluster key is built from shared layout
   component, shared DOM ancestor and rule family. The model writes rationale and impact only. A cluster
   is a root cause only if its symptoms span at least two categories.
4. **`agent_version` is a hash.** sha256 over prompts, rule corpus, model identifiers and tool config —
   probes and the per-agent tool surface included. Changing a prompt, a probe or the tools an agent may
   call creates a new version; every audit and eval run records it, and a recorded baseline is stale
   until it is re-run.
5. **Numbers carry their basis.** Any published figure comes from a run artifact under `evals/runs/`
   with a denominator and a date. A zero denominator yields `null`, not `0`. Tokens and call counts
   are measured.

## Commands

Verified commands, annotated with the phase that makes each one meaningful. `uv run` needs the `api/`
project, so the blocks run from `api/`; the `../` paths follow from that. The CLI defaults
(`benchmark/dataset.json`, `evals/runs/latest.json`) are relative to the working directory, so from
`api/` they point nowhere — pass `--dataset` and `--out` explicitly, as the commands below do.

```bash
# Infrastructure [P0, verified]
docker compose -f infra/docker-compose.yml up -d --wait   # ports bound to 127.0.0.1

# Backend [P0, verified]
cd api && uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy app
uv run pytest -q -m "not integration and not network"    # unit, no network, no database
uv run pytest -q -m "integration and not corpus"          # database, fixture site, Chromium
uv run pytest -q -m corpus                                # the frozen benchmark, one site per test
uv run alembic upgrade head

# Audit [P0, verified]
uv run sitewarrant audit http://localhost:8081/ --allow-private --out report.json
uv run sitewarrant audit https://example.com --out report.json
uv run sitewarrant audit https://example.com --ignore-robots --out report.json
uv run sitewarrant version
uv run sitewarrant index-rules                        # corpus into Postgres (pgvector)
uv run sitewarrant audit http://localhost:8081/ --allow-private --agents a11y --out report.json

# Queue and comparison [§19, verified 2026-11-15]: the API only queues; this process audits
uv run sitewarrant-worker                             # claims queued rows under a lease
uv run sitewarrant compare <id|report.json> <id|report.json> --out /tmp/comparison.json
uv run sitewarrant labels --host localhost:8081 --out /tmp/live-corpus.json

# Crawl [P1, verified]
uv run sitewarrant crawl http://localhost:8081/ --allow-private --out pages.json
uv run sitewarrant crawl https://example.com --max-pages 50 --max-depth 3 --out pages.json

# Survey [P1 + DoD §16.1, verified 2026-11-13]: crawl, audit every selected page, merge into one report
uv run sitewarrant survey https://docs.python.org/3/ --max-pages 60 --pages-per-template 50 \
  --out ../evals/surveys/2026-11-13-docs-python.json
uv run sitewarrant survey http://localhost:8081/ --allow-private --max-pages 4 --out /tmp/survey.json

# Evals [P5, verified 2026-11-13]
python3 ../benchmark/generate.py --check          # the corpus still matches its generator
uv run sitewarrant eval --dataset ../benchmark --out ../evals/runs/latest.json
uv run sitewarrant eval --dataset ../benchmark --sites northwind --out /tmp/one-site.json
uv run sitewarrant eval --dataset ../benchmark --out ../evals/runs/latest.json \
  --compare ../evals/runs/2026-11-13-baseline-corpus-bytes.json
uv run sitewarrant prompt-check --baseline ../evals/runs/base.json --candidate ../evals/runs/new.json

# Fixes and re-audit [P6, verified]
uv run sitewarrant fix <audit_id> --site-dir ../benchmark/fixtures/site --out fixes/<audit_id>
uv run sitewarrant reaudit <audit_id> --against-report old.json \
  --patch fixes/<audit_id>/fixes.patch --site-dir ../benchmark/fixtures/site
uv run sitewarrant fixes --dataset ../benchmark --out ../evals/runs/2026-11-15-fix-acceptance.json

# MCP fact server [P3, verified]: there is no console script — the orchestrator spawns it over stdio
uv run python -m app.mcp.server                    # needs SITEWARRANT_MCP_AUDIT_ID, one audit per process

# Frontend [P4, verified], from api/
cd ../web && bun install
bun run dev
bun run build
bunx biome check .
bunx tsc --noEmit

# Single gate before a commit [verified]; `make check` is read from the repository root
cd .. && make check
```

`make check` is the contract: ruff, mypy, pytest, biome and `tsc` in one command. It runs against the
committed state of both apps; run it before claiming a change is verified.

## Review

Pull requests get an automated CodeRabbit review. [.coderabbit.yaml](.coderabbit.yaml) restates the
invariants above as review instructions; where a comment disagrees with this file or `docs/PLAN.md`,
the document wins. The configuration is read from the base branch, so it takes effect once it is on
`main`.

## Layout

What exists today:

```
api/app/api/       FastAPI app: health, create audit, fetch stored report
api/app/core/      config, database engine, ORM models, report schema, agent_version, page_key
api/app/crawl/     crawler (BFS, limits), links, sitemap, template clustering, crawl report, digest
api/app/survey.py  a site-level audit: crawl and merge (CLI `survey`), the sitemap dispatch, and
                   the site discovery (`scope: "site"`) that parks a page list for selection
api/app/rules/     catalog.py (10 rules), engine.py (facts to findings), corpus, store (pgvector)
api/app/agents/    specs, prompts/, runner (budgeted loop), validator, orchestrator, llm client
api/app/chief/     anchor (where a finding lives), cluster (dedupe, root causes, priority) and
                   narrate (one model call explaining the clusters) with prompts/chief.md
api/app/fixes/     patch (five mechanical rules), recommend (every finding), reaudit (closed/new),
                   measure (fix acceptance and fix safety over the corpus)
api/app/eval/      dataset (manifest and digest), metrics (denominators), runner, compare,
                   labels (feedback → live-corpus manifest)
api/app/mcp/       fact server (stdio, one audit per process, seven tools including `page_image`, the
                   full-page capture as an image) and the agent loop's MCP client
api/app/storage/   repository functions over the ORM, including the queue (claim, lease, cancel)
api/app/tools/     eight channels: http_probe, dom_probe, axe, contrast, responsive, occlusion,
                   performance, screenshot; fetch (Playwright), http_get (httpx), guard (SSRF), robots
api/app/lifecycle.py  the audit's status table: which moves exist, and which are refused
api/app/worker.py  `sitewarrant-worker`: claims queued rows, renews the lease, recovers lost work
api/app/compare.py two stored audits: comparability, closed/remaining/new, grouped by cause
api/app/cli.py     the `sitewarrant` commands; telemetry.py sits beside it
api/Dockerfile     the API image `infra/demo.yml` and CI build; the worker runs the same image
api/migrations/    Alembic environment and revisions
api/tests/         unit tests (math, thresholds, merge, validator, runner on cassettes),
                   tests/agents/cassettes (recorded exchanges), tests/crawl (in-memory sites)
                   and tests/integration (fixture site, database, browser, MCP, agents, fixes, evals,
                   queue and label export)
rules/             claims.jsonl: 22 claims + 12 WCAG criteria, the corpus agents may cite
web/app/           Next.js interface: sites, site pages, the per-host dashboard, audit form, current
                   audits, report, login; the shell (sidebar, top bar) in components/, the shadcn
                   primitives in components/ui/, and Tailwind tokens in globals.css
web/middleware.ts  session gate: every route but /login and /auth/login needs a signed cookie
benchmark/fixtures/  static site with ten planted defects, expected.json, robots.txt, sitemap.xml
benchmark/sites/     eight generated sites + their labels (never hand-edited)
benchmark/generate.py  the only writer of benchmark/sites and dataset.json; `--check` re-digests
evals/runs/          recorded eval runs; a number in the docs must name one of these files
infra/             docker-compose (Postgres with pgvector, fixture site) and demo.yml (api + worker)
scripts/           report_screenshot.py — the CI job that captures the report page
.github/workflows/ ci.yml (gate, image build, report screenshot), eval.yml (weekly corpus run)
docs/              PLAN.md (authoritative) and ENGINEERING_REPORT.md
designs/           archived UI mockups: the three report-page directions considered before PR #28
                   (`sitewarrant-web-redesign/`: README, PNGs, OpenPencil `.fig`)
```

The API never audits: `POST /audits` writes a `queued` row with the id the caller gets, and
`sitewarrant-worker` claims it with `FOR UPDATE SKIP LOCKED` under a lease. A restart loses the run,
not the task — an expired lease returns the row to the queue — and two workers cannot run one audit.
A row submitted with `scope: "sitemap"` is a dispatch: the worker reads `/sitemap.xml`, queues one
page audit per entry (up to `max_pages`) and finishes its own row without a report.
A live corpus (`source: "live"`) names URLs and labels with a date instead of storing page bytes, so
the repository does not grow by a copy of somebody's site.

## Code conventions

- **Python 3.12.** Functional style: data in and out as pydantic models, logic in small functions.
  Classes only where a framework or protocol demands them. No `Manager`, `Helper`, `Processor`, `Util`.
- **TypeScript.** Next.js app router, function components, named exports. No classes. Universal names
  from the domain, not from the framework.
- **The interface is Tailwind v4 with shadcn components.** `web/app/components/ui/` holds the
  primitives (button, badge, card, input, label, progress, avatar, select); a page composes them and
  adds utility classes. `web/app/globals.css` carries the theme tokens and nothing page-specific, so a
  new style is a component prop, not a stylesheet rule.
- **Prompts are code.** English, one file per agent under `api/app/agents/prompts/`, reviewed like code,
  versioned through `agent_version`.
- **Names are domain names.** `observation`, `finding`, `root_cause`, `page_key`, `severity` mean exactly
  what `docs/PLAN.md` section 3 says. Do not introduce a second word for the same thing.
- **Formatting** is not a discussion: ruff for Python, biome for TypeScript. Never hand-format.

## Boundaries

**Always**

- Run `make check` before a commit and paste the real result when reporting.
- Add a fixture expectation in `benchmark/fixtures/expected.json` whenever a rule is added or changed.
- Keep every evidence reference resolvable after a change; a broken reference is a broken finding.
- Update `docs/PLAN.md` in the same change when a decision or scope changes, then this file if commands
  or invariants moved.
- Respect `robots.txt` and the SSRF guard while crawling, including in tests.

**Ask first**

- Adding a dependency, especially anything that pulls a browser, a vector store or a queue.
- Changing the database schema or a migration already applied.
- Changing eval thresholds, the matching rule, or what counts as a gold label.
- Changing default crawl limits, concurrency or egress rules.
- Adding a fifth severity level or a ninth audit direction.

**Never**

- Commit secrets, API keys, `.env` files or captured customer pages.
- Disable the SSRF guard, redirect re-validation or response size caps "just for this site".
- Make CI depend on a third-party website; CI runs against the local fixture site only.
- Delete, skip or weaken a test to make a change pass. Show the failure and ask.
- Publish a metric without its run artifact, denominator and date.
- Let an agent fabricate evidence. If a finding lacks an observation, the finding is dropped, not patched.

## Pitfalls

- **The API no longer executes an audit, and a test that expects it to has to start a worker.** The
  row is `queued` until `sitewarrant-worker` (or, in a test, `app.worker.run_forever` in a fixture)
  claims it; a `202` with `status: "queued"` is the contract, not a race to poll through.
- **The stage callback opens its own session on purpose.** `audits.stage` is written from outside the
  audit's transaction; writing it inside would make the progress invisible until the audit commits,
  which is exactly when nobody needs it.
- **`finish_audit` returns `False` instead of raising when the row is already terminal.** A
  cancellation can win the race with the last stage, and an error handler that raises while handling
  an error hides the original one.
- **Recovery discards the dead attempt's facts.** `requeue_expired` deletes the audit's pages, and
  the cascade takes its snapshots, observations, root causes and findings: the next attempt writes
  its own pages under the same id, and the agents read the audit by id, so a leftover observation
  would be citable evidence from a run that never finished. `llm_calls` stays — those tokens were
  really spent — and feedback on a discarded finding goes with it.
- **`claim_audit` rewrites `started_at` to the claim time.** The queue orders by it and the run page
  shows elapsed from it; a submission that waited ten minutes for a worker did not start ten minutes ago.
- **A dedupe test needs no worker running.** `find_recent_duplicate` matches the URL and the agents list
  inside the window; a claimed row still matches, so a second submission gets that same audit with
  `deduplicated: true`. Only `failed` and `cancelled` are skipped — a retry after a failure is the
  caller's point.
- **A label export includes only fully reviewed pages, and reads the last verdict.** Every finding
  on the page needs a verdict; an unreviewed finding would otherwise be counted as a false positive,
  and a page with no findings is not a clean control until a human says so. Feedback is append-only,
  so a `confirmed` corrected to `false_positive` is withdrawn: the export reads the newest row, never
  any row.
- **A live page is a whole URL.** The export names the audited URL (scheme, host, path and query), not
  a path under one base: `?id=1` is a different page, and one base URL cannot serve two origins.
  `Dataset.page_url` passes an absolute page through and only prefixes a relative one.
- **A page only one audit covered is not a closed finding.** `compare` buckets findings on unshared
  pages into `uncompared` and says so in its notes: the later run did not look, so nothing closed.
  Coverage is `report.pages`, not the pages that happened to have a finding.
- **`run_eval` takes `allow_private` from the manifest.** A snapshot is served from loopback, a live
  corpus is fetched from the internet; a live manifest without `captured_at` is refused.
- **Network tests flake.** Third-party sites change hourly. CI uses the fixture site; the real benchmark
  runs weekly — `.github/workflows/eval.yml`, Monday 04:00 UTC, plus `workflow_dispatch` — and is
  not a merge gate.
- **Lighthouse is noisy on a VPS.** Take the median of three runs, never a single number. Performance
  figures stay out of CI gates.
- **INP cannot be measured in a lab.** Use TBT as a proxy and say so in the report. Do not label TBT as INP.
- **Duplicate findings are expected from agents.** Collapse them in the chief auditor, never suppress them
  inside an agent — silent suppression hides the recall loss.
- **`page_key` normalisation decides the metrics.** Drop query and hash, strip the trailing slash. A change
  here silently changes precision and recall, so it is an "ask first" change.
- **Raw `|` inside a code span breaks a Markdown table.** Escape it or write the expression without pipes;
  the documentation checker will flag it.
- **The benchmark is only as good as its labels.** Four severities with written definitions, one matching
  rule, and a weekly re-read. Disagreements go into the label note instead of being averaged away.
- **Scope is the real risk, not difficulty.** Eight directions plus evals in eighty hours is tight. If time
  runs out, cut P6 (fix diffs), never P5 (evals) — a platform without measured quality is a demo.
- **The viewport set is configuration, not a per-site choice.** `SITEWARRANT_VIEWPORTS` defaults to
  `390x844,768x1024,1440x900`, mobile first. Discovery renders at the first entry, so the viewport
  that decides which pages are found is inside the hashed set — there is no second viewport setting. Comparing two agent versions needs identical conditions, so
  a per-site viewport would make the comparison meaningless.
- **Commit the facts before the agents run.** The MCP server is a separate process and reads only
  committed rows, so an agent started inside the audit's open transaction sees an empty audit.
  `run_audit` commits before `run_agents`; without that the agent fails with an empty audit.
- **`mcp>=2.0` is a real floor, not a preference.** `Client` is not exported from `mcp.client` in
  1.9, and the server uses `MCPServer`; the pin is what keeps a fresh install working.
- **MCP 2.x renamed things.** The server class is `MCPServer` (`mcp.server.mcpserver`), `FastMCP`
  is gone, and the tool schema field is `input_schema` on the model while OpenAI clients expect
  `inputSchema`. `app/mcp/client.py` reads both.
- **A tool message carries text only, and the images belong after all of them.** An
  OpenAI-compatible tool result has no image part, so the loop collects the captures of one assistant
  reply and hands them over as a single user turn once every tool response for that reply exists
  (`app/agents/runner.py::image_message`, appended after the tool loop). A user message between two
  `tool` messages is not a conversation a strict provider reads, and a tool that expects its image
  inside the tool reply produces a transcript the model never sees.
- **`mcp.types.ImageContent` is built with the alias and read by the field name.** The constructor
  takes `mimeType`, the model exposes `mime_type`; Pyright follows the stubs, runtime follows
  pydantic, and both spellings appear in this code for that reason.
- **`page_image` needs the artifacts on disk.** An eval run sets `store_artifacts=False`, keeps the
  screenshot keys empty and therefore answers the vision tool with a refusal — a vision finding
  cannot come out of a corpus run, and the refusal is the honest result.
- **The provider downsizes an image before tokenising it.** A 1440x4000 capture measured 952 input
  tokens on its own, so a full capture per viewport is affordable; do not budget from pixel counts,
  and do not crop on the assumption that detail survives at full resolution.
- **The model gateway is not a plain OpenAI endpoint.** Cloudflare answers 1010 to a request with
  no User-Agent, the Go plan requires an `x-opencode-session` header on every call, and the base URL
  is `https://opencode.ai/zen/go/v1`. `deepseek-v4.1-flash` does support tool calling, and it accepts
  images, which is what decision 5а relies on.
- **Cassettes cannot contain observation ids**, because ids are generated per audit. A cassette
  writes `{{first:contrast_violation}}` and `CassetteClient` substitutes the first id of that channel
  or kind in the audit under test; a missing channel fails the call instead of inventing an id. A
  cassette is also a fixed conversation: if the loop needs one more exchange than was recorded, the
  run ends with `llm_error` naming the cassette, which is how a validator change shows up as a test
  failure instead of a silent pass.
- **Grouped numbers can carry decimals**: `1,000.50` is one token, the comma groups and the dot
  is the decimal point; `to_float` strips commas before parsing, and the claimed precision comes
  from the part after the dot.
- **Numbers in advice are allowed to be constants.** A claim's own text carries the standard's
  constants ("24 by 24 CSS pixels", "4.5:1"), so repeating one is not a measurement claim and is
  allowed anywhere in the finding. A number that is neither measured nor in the claim is rejected.
- **A revision that has run anywhere is not edited to carry a backfill.** `a7c41d2e8b90` had already
  been applied on the branch database, so an `UPDATE` added to its `upgrade` would never run there;
  `c9e53f4a0d12` carries it instead and its downgrade is a documented no-op. Adding SQL to an applied
  revision looks like a fix and is a no-op on every database that matters.
- **Both destructive downgrades ask for the flag.** The P3 one also documents how to keep the call
  log: `pg_dump --data-only --table=llm_calls` before the downgrade, restore after re-upgrade. The P3 downgrade drops `llm_calls`, which
  cannot be regenerated, so it needs `SITEWARRANT_ALLOW_DESTRUCTIVE_DOWNGRADE=1` like P0's.
- **`pages_count` becomes 1 only after a commit persisted the page.** The failure handler reports
  what is in the database, so a run that dies before the commit says 0 and one that dies after says 1.
- **Agent names are resolved before anything is written.** An unknown name raises before the
  audit row exists, so a failed audit never claims zero pages while its facts are committed.
- **The narration is one call, checked before it lands.** `app/chief/narrate.py` sends the cluster's
  facts (anchor, categories, counts, rule ids, subjects) and accepts a sentence only if no number in
  it is missing from those facts or from the rule text quoted with them — "Six findings" is checked
  as 6, and "4.5:1" is allowed because it is the standard, not a measurement of this page. The answer
  is data, not a transcript: a non-JSON reply is `unusable_reply`, an overlong sentence is rejected
  with its reason in `summary.agents[chief].error`, and both leave the deterministic text in place.
- **A cassette owns the conversation, so narration is off while one is set.** The recording is a
  fixed agent exchange; an unrecorded narration call would spend the next replay step and end the
  agent with `llm_error`. A test that wants narration stubs `app.audit.explain_causes` instead of
  recording it (`tests/integration/test_chief_audit.py`).
- **The chief prompt is in `agent_version`.** `app/chief/prompts/chief.md` is hashed by
  `compute_agent_version` next to the agent prompts, so editing the brief moves every published
  number and the eval baseline has to be re-run.
- **A survey is N audits and one report.** `app/survey.py` discovers with the crawler, runs
  `run_audit` per selected page and merges findings, causes, observations and durations into a
  report whose `pages_audited` is the number of pages that were actually audited. A page that fails
  makes the survey `partial` and is listed in the CLI output — a shorter report with no failure
  line would read like a clean site.
- **A survey does not re-cluster across pages.** `root_cause_id` already carries `page_key`, and a
  cause is a block on a page: two pages with a `header` are two causes, and merging them would
  claim one fix for two different blocks. `merge_reports` concatenates each page's causes as they
  came.
- **The template limit decides a survey's coverage.** Every page of one template counts against
  `--pages-per-template`, so a single-template site yields that many pages however high
  `--max-pages` is; a documentation site is a handful of templates and needs both raised.
- **A sitemap run is a dispatch row, not a merged report.** `scope: "sitemap"` on `POST /audits`
  queues one ordinary page audit per `/sitemap.xml` entry (`app/survey.py::run_sitemap_audit`) and
  finishes its own row with `pages_count` and no `report_key`. Writing the merged report onto that
  row would count every finding twice once the page rows land in `/sites/{host}`; claiming it is a
  page audit would describe a page nobody opened. The submitted URL goes first, the cap
  (`max_pages`, 10 by default, 50 at most) is stored in `audits.config`, and a sitemap that is
  missing or filtered to nothing fails the dispatch instead of quietly auditing one page — the
  submitted URL is only added once an entry survived, so an allowed seed cannot mask an empty run.
- **Dispatch rows are not pages, and the site views say so in SQL.** `repo.page_scope_only()` filters
  `latest_audit_per_url` and `audit_counts_per_url` to `scope: "page"` (a missing scope reads as
  `page`). Filtering in Python would not do: a dispatch row would already have replaced the page's
  newest row in the result, so the page would vanish from the ledger rather than fall back to its
  own report.
- **A dispatch row is fenced like any other.** `finish_audit(worker_id=…)` refuses the write when
  the lease moved on, the page rows it queues are written in one transaction with that finish, and a
  cancel is checked on both sides of discovery (which runs under a 60 s aggregate deadline, because
  `http_get` bounds a read, not the discovery).
- **Typer collapses a single-command app to the root.** With one command, `sitewarrant audit <url>` becomes
  `sitewarrant <url>` and the documented command breaks. The `version` command exists partly to keep the
  subcommand shape that `docs/PLAN.md` promises.
- **The stdlib `robotparser` does not implement longest-match precedence.** `Allow: /` before
  `Disallow: /private` allows everything, because the first matching rule wins. `app/tools/robots.py` uses
  protego and `tests/test_robots.py` pins that case; do not "simplify" it back to the stdlib.
- **A crawl without its start page is not a crawl.** The start URL is required: if robots.txt refuses it,
  the guard blocks it or it answers 4xx, `crawl` raises `CrawlFailed` and exits 2. Recording it as a
  skipped page would produce a report that looks like a successful run of an empty site.
- **Template clustering is deterministic on purpose.** `app/crawl/templates.py` maps ids to `*` by path
  shape, with no model call and no heuristic on link text. The cluster key reaches published metrics, so
  a change here is an "ask first" change like `page_key`.
- **Discovery never leaves the audited host.** Sitemap entries, links and redirect targets are filtered
  against the start host, and every URL passes robots.txt, the SSRF guard and the peer check before it is
  fetched. `tests/crawl/test_crawler.py` and the fixture sitemap pin both directions. A `<sitemapindex>`
  child is a URL like any other: `app/crawl/sitemap.py` skips one whose host is not the audited host
  *before* fetching it, and `robots_hop_check` is consulted for `/sitemap.xml` itself as well as for each
  child, because the sitemap is a document this tool fetches. A refusal there leaves the run without a
  sitemap — the crawl still starts from its start page, and a sitemap dispatch fails with its reason — and
  is never a finding.
- **The agent budget is 12 tool calls, 60k tokens and 180 s**, and the loop warns at 70 % of the
  tokens: after the warning a read is refused and the only way forward is `submit_findings`. Without
  that, a thorough agent reads until the budget dies and contributes nothing. The token number is a
  warning threshold, not a hard cap: two more calls are allowed past it so the submission fits, which
  is why a real a11y run can report ~92k input tokens. The deadline is a real cap on awaited work and
  has to stay above the client's own `SITEWARRANT_LLM_TIMEOUT_S` (120 s), or it preempts it.
- **An agent's failure is the agent's, never the audit's.** Client construction, the MCP
  subprocess and the conversation all sit inside the per-agent boundary; a broken cassette or a
  missing key yields one `failed` run and a `partial` report with the deterministic findings.
- **The deadline covers awaited work.** Loading the tool schemas, each model call and each tool call
  run under `asyncio.timeout` with the time the agent has left, and a call that would start with no
  time left is a timeout instead of a 100 ms grant. A slow reply cannot end the agent after its
  budget in `ok`.
- **Accepted findings survive a rejected sibling.** A retry usually resubmits only the candidate
  that failed validation, so accepted candidates are kept across rounds; identical resubmissions
  are dropped by their text and evidence.
- **`evidence.kind` must name the channel** (`dom`, `contrast`, …) or the stored observation kind
  (`contrast_violation`); a DOM observation labelled `axe` is rejected, because the kind is copied
  into the report.
- **A subject must be a string *value* from the payload, never a field name.** `canonical` is a
  key, so it distinguishes nothing and the copies collapse; a selector or a URL does distinguish.
- **`subject` is what makes two findings on one observation distinct.** Two small targets in one
  responsive report are two findings, so the candidate carries what it is about; without a subject
  the cited evidence is the identity, and the same claim twice in one submission is one finding.
- **An excerpt is evidence, so its numbers are checked** against the observation it names — not
  against the union of everything the finding cites, and not against the claim's constants: "24 by
  24 pixels" is the rule, and a quote that contains it is a fabricated measurement.
- **A root cause is a place, not a rule family.** The anchor is read from the selectors in the cited
  observations: the raw first path segment that is not a page wrapper, positional selector included,
  because `section:nth-of-type(1)` and `section:nth-of-type(2)` are different blocks and grouping
  them invents a cause. `RootCauseOut.label` carries the readable tag name for display only. A
  finding that names its own target (the subject is one of the cited selectors) resolves its anchor
  from that target alone, because one occlusion report can hold hits from across the whole page. A finding whose evidence spans two
  blocks has no place and joins no cluster, and a group needs two findings from two categories before
  it is called a cause (docs/PLAN.md invariant 4).
- **Dedupe merges only what is the same thing.** Identity is claim + place + subject (compared as
  written: CSS selectors are case-sensitive), and without a subject the findings must share a cited
  observation. Every retained candidate is searched, not just the first one, because a block can
  hold several findings of one rule.
- **axe nodes carry `path`.** axe reports `.icon-link`, which names no place, so `run_axe` adds the
  element's full nth-of-type path in the same evaluate — the whole path, because the anchor reads the
  outermost block and a depth cap would hide it.
- **A selector is only a selector under a selector key.** `selectors_in` ignores free text that
  happens to contain ` > `, and agreement between two paths is decided on the raw segment:
  `section:nth-of-type(1)` and `section:nth-of-type(2)` are different blocks.
- **The validator is the only path from a candidate to a finding.** An agent proposes; the
  validator checks the claim exists in the corpus, the category matches, severity is not lowered,
  every cited observation belongs to this audit, the channel is allowed for that claim, and every
  number in the text is either in a cited payload, in the cited observation's viewport, or a
  constant from the claim itself. Rejected candidates go back to the
  model with reasons, which is how the loop fixes itself.
- **Prompts, the corpus and the model id are in `agent_version`.** A different brief or a
  different model is a different agent, and its numbers are not comparable with the old one.
- **A channel must report that it ran, even with nothing to report.** Each tool writes a run
  observation (`axe_run`, `contrast_run`) next to its findings. Without it, "the tool found nothing"
  and "the tool never executed" look identical in the database, and the report would score a category
  nobody measured.
- **One rule, one finding, N evidence items.** The same defect at 390, 768 and 1440 px is one claim.
  `draft_findings` merges by `rule_id` and deduplicates evidence by observation id; a per-viewport
  finding triples the report for no new information.
- **`page.add_init_script` takes source, not a function expression.** Passing `() => {...}` defines a
  function and never calls it, so the LCP/CLS/long-task observers silently never register. Wrap the
  script in `(() => { ... })()`; `app/tools/performance.py` does.
- **LCP is not in `performance.getEntriesByType`.** It only exists through a
  `PerformanceObserver({type: 'largest-contentful-paint', buffered: true})` created before the first
  paint, which is why the observer is installed as an init script before navigation.
- **Never round a value before comparing it to a threshold.** A contrast ratio of 4.496 stored as
  4.5 claims a pass WCAG does not give, and a 23.999 px target stored as 24 hides the reason it was
  reported. Keep full precision in the fact and in the comparison; round only for display.
- **Alpha is part of the colour.** `rgb()` has three channels and is opaque; only `rgba()` and the
  slash syntax carry alpha. Composite a translucent colour over its resolved backdrop before
  measuring, or the probe reports a colour the user never sees.
- **CLS is the largest session window, not the sum of shifts**, and TBT only counts long tasks after
  the first paint and before the measurement window closes. The window closes before the geometry
  probes run, because their long tasks are the auditor's work.
- **robots.txt applies to every redirect hop.** A redirect target is a URL the tool fetches;
  `http_get` takes a `hop_check` callback and `robots.robots_hop_check` is what the audit and the
  crawler pass. The browser navigation is checked for the start URL only.
- **Performance numbers are excluded from the determinism check.** TTFB, FCP, LCP, CLS and TBT move
  between runs on the same machine; `tests/integration/test_fact_layer.py` compares every other channel
  and says so. Do not "fix" the comparison by loosening it for other tools.
- **The corpus tests carry their own `corpus` marker, and the gate excludes them.** Each one audits
  a whole benchmark site: `test_eval_corpus` twice (13 pages at three viewports), `test_fix_acceptance`
  once with a re-audit per repair. So `-m "integration and not corpus"` is the gate a commit answers
  to (about 3 min) and `-m corpus` is the measured half in its own CI job (about 2.5 min). Selecting
  `-m integration` alone returns the suite to six minutes and lets a corpus failure read as a broken
  fixture. Repeatability, self-description and "an eval writes no screenshot" share one test in
  `test_eval_corpus.py` for the same reason: a second site audited only for the payload or the disk
  listing would repeat the browser work for a fact the run in hand already carries.
- **The benchmark digest covers the markup, not only the labels.** `dataset_digest` hashes each
  site's page paths, the digest of every page's rendered text, and the labels planted in them; a
  manifest carrying a digest that does not match is refused. Labels alone would let two corpora with
  identical defects in different pages be compared as one measurement. `benchmark/generate.py` and
  `app/eval/dataset.py` must hash the same text — a test pins the generator's digest against the
  loader's, so change both or neither.
- **The crawl digest is part of `agent_version`.** `app/crawl/version.py` hashes the discovery sources,
  because which pages get audited changes the report. Editing the crawler changes every version string
  and every published number — expected, not a bug. A change to `sitemap.py`, `crawler.py` or `links.py`
  therefore lands with its own re-baseline (`sitewarrant eval` and `sitewarrant fixes` into `evals/runs/`)
  and the new hash in every place the docs publish one; the hash is never hand-edited to match old runs.
- **Rebinding is narrowed, not closed.** The browser is launched with
  `--host-resolver-rules=MAP <host> <ip>` for the page host, and an `httpx` response whose peer address
  is private is refused (`app/tools/guard.py::peer_is_blocked`). Third-party subresources are resolved by
  the browser and are covered only by the per-request guard check, so do not claim the window is shut.
- **`pytest-asyncio` gives each test its own event loop.** A pooled SQLAlchemy engine then hands a
  connection from a dead loop to the next test and fails with "Event loop is closed". Tests set
  `SITEWARRANT_DB_NULL_POOL=1`; do not remove it to make tests "faster".
- **Playwright must run against a Chromium that exists.** `uv run playwright install chromium` is a
  separate step from `uv sync`, and CI does it explicitly.
- **Alembic autogenerate omits the `postgresql` import for JSONB columns.** The generated revision fails
  with `NameError` until the template renders `${imports}` (it now does) or the import is added by hand.
- **Playwright's route handler never sees a redirect hop.** The browser follows a redirect without calling
  the handler again, so `context.route` cannot guard redirects; CDP `Fetch.requestPaused` fires for each
  hop. `tests/integration/test_guard_redirects.py` pins the difference — do not "simplify" the guard back
  to `context.route`.
- **`add_script_tag` fails under a strict CSP.** Inject axe through `Runtime.evaluate` instead; the
  `csp.html` fixture fails if anyone switches it back.
- **Private access is an allowlist of hosts, not a boolean.** `SITEWARRANT_ALLOW_PRIVATE_HOSTS` names the
  hosts that may resolve to private addresses, so auditing the local fixture does not also permit a
  redirect to a cloud metadata address.
- **The initial migration refuses a silent downgrade.** It drops every table, so it raises unless
  `SITEWARRANT_ALLOW_DESTRUCTIVE_DOWNGRADE=1` is set. That is deliberate; do not remove the guard to
  make a reset script shorter.
- **The report screenshot job signs in; it never opens the app.** `scripts/report_screenshot.py` reads
  `SITEWARRANT_AUTH_LOGIN` and `SITEWARRANT_AUTH_PASSWORD` and submits the login form when the
  middleware redirects the capture to `/login`; the CI job mints a throwaway operator per run. A red
  report job is a broken gate or a broken page, not a reason to turn the session off for the artifact.
- **The screenshot job stops its own servers before the step ends.** `uv run` holds the uv cache
  lock while its child lives, and the `setup-uv` action prunes that cache in its post step: a
  leftover `sitewarrant-api` turns a successful capture into a red job five minutes later ("Cache
  is currently in-use, waiting for other uv processes to finish"), with every step of the job marked
  green. Each server is started under `setsid` and the step's `trap` kills its process group, waiting
  up to five seconds and escalating to `SIGKILL` if the group ignores `SIGTERM`; the trap keeps the
  step's own exit status and warns instead of dying quietly — verified locally: the success path,
  a failing capture (status 7 preserved), a server that had already stopped, and a server that
  ignores `SIGTERM` all end with no processes left, and `prune` waits while a `uv run` lives and
  returns immediately once the group is gone.
- **A Recharts category axis keyed on a repeated label draws no bars.** Two runs in the same minute
  share a time string, Recharts' category scale collapses the duplicates and the bar layer comes out
  empty while the line still draws — which reads like a data problem in the endpoint. Key the axis on
  the row index and put the readable label in `tickFormatter`/`labelFormatter`; keep
  `isAnimationActive={false}` so a screenshot does not depend on an animation that may not have run.

## Where decisions live

| Question | Document |
| --- | --- |
| What is built, in what order, how it is measured | [docs/PLAN.md](docs/PLAN.md) |
| How to work here, what not to break | this file |
| Why the project exists and what it should feel like | [idea.md](idea.md) |
| Why the name is SiteWarrant | [.agents/plans/2026-11-12-naming.md](.agents/plans/2026-11-12-naming.md) |

Decisions are listed in `docs/PLAN.md` section 17 with the date they were taken. Do not change one
inside a change: a decision moves when the owner answers with item numbers, and the change then cites
the new answer.
