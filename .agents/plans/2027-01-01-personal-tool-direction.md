# Пересмотр направления: персональный инструмент, без оценки стоимости (2027-01-01)

Черновик плана работ. Код пока не меняется.

## Решение владельца

- SiteWarrant — персональный инструмент одного владельца. Многопользовательская авторизация
  не делается; **авторизация оператора остаётся как есть** (`web/middleware.ts`, `/login`,
  `SITEWARRANT_AUTH_*`).
- **Оценка стоимости прогона убирается** из кода, отчётов, API, интерфейса и документации.
  Денежный потолок `SITEWARRANT_AUDIT_COST_LIMIT_USD` — часть той же оценки.
- Очередь, worker, веб-консоль, дашборд, фиксы, evals, feedback — **не трогаем**.
  `tokens_in`, `tokens_out`, `llm_calls`, длительность и трассы остаются: это измеренные величины.

## Что остаётся и почему это дешево

`agent_version` (`api/app/core/version.py`) прайс-таблицу не хеширует: промпты, правила, модель,
инструменты, viewport и crawl-digest остаются прежними. Удаление цены не меняет детекцию и не требует
пере-замера эталонной выборки (`evals/runs/*` и `evals/audits/*` — исторические артефакты, их не
переписываем).

## Этап 0 — решения владельца до старта

Ответить номерами (рекомендации в скобках):

1. **Схема БД и колонки цены.** `audits.cost_estimate_usd`, `llm_calls.cost_estimate_usd`,
   `audits.config.pricing_version`.
   - (а) *(рекомендую)* миграцию не делать: перестать писать и отдавать эти поля, колонки остаются
     NULL/со старыми значениями; старые отчёты читаются. Минимум правок, откат бесплатный.
   - (б) миграция удаляет колонки — «ask first» из AGENTS.md, без дампа необратимо, старые
     `llm_calls` теряют историческую оценку.
2. **Чем заменить денежный стоп-кран.** Сейчас `SITEWARRANT_AUDIT_COST_LIMIT_USD=0.25` останавливает
   агентов на аудите. После удаления цены:
   - (а) *(рекомендую)* добавить потолок на аудит в **токенах** (например
     `SITEWARRANT_AUDIT_TOKEN_LIMIT`, дефолт подобрать по текущим прогонам) — свойство «потолок
     останавливает агентов, не аудит» сохраняется без денег; у агента остаётся свой `AgentBudget`
     (`max_tokens`, `max_tool_calls`, `timeout_s`).
   - (б) просто убрать денежный потолок; останутся только лимиты одного агента, общего на аудит нет.
3. **Что делать с историческими документами.**
   - `docs/ENGINEERING_REPORT.md` (в нём раздел про стоимость и `$0.0054/страницу`):
     (а) *(рекомендую)* оставить как исторический отчёт, добавить пометку в начало, что оценка
     стоимости удалена 2027-01-01; (б) переписать раздел без денежных чисел.
   - `idea.md` (исходная продуктовая идея, «Product analytics», «Audit cost per 100 pages»):
     (а) *(рекомендую)* не переписывать, добавить пометку о смене направления;
     (б) почистить продуктовые формулировки.
4. **Что из отложенного в PLAN §19.3 закрываем как «не наше»:** публичный API (6.2), публичный стенд
   (6.3), GitHub PR (4.3), UX-сценарии (3). Могу убрать публичный API/стенд и GitHub PR из плана,
   а UX-сценарии оставить — или вычеркнуть все четыре.

## Этап 1 — код: убрать оценку стоимости

Удалить:

- `pricing/pricing.yaml` и `api/app/pricing.py` (прайс-таблица, `Pricing`, `Price`, `pricing_version`).

Правки в `api/app/`:

- `agents/orchestrator.py` — убрать импорт `pricing`, `price`, `spent_usd`, параметр
  `cost_limit_usd`, `CostLimitExceeded` и `_cost_limit_in`, поля стоимости; оставить учёт токенов,
  `AgentBudget` и `budget_exhausted` (или новый токенный потолок по этапу 0).
- `agents/traced.py` — убрать `Price`, `_limit`/`cost_limit_usd`, `cost_estimate_usd` из трейса;
  токены и спаны остаются.
- `agents/models.py:114` — убрать `cost_estimate_usd` из результата агента.
- `audit.py` — убрать импорт `BASIS`/`pricing`/`pricing_version`, `cost`, `pricing_version` в
  `audits.config` (строка 420), блок `pricing` в `summary` (730–734), `cost_estimate_usd` у агентов
  (64, 649), денежный `ceiling` (119–124).
- `core/report.py` — убрать `cost_estimate_usd` из `AgentSummaryOut` (33) и `SummaryOut` (97),
  поле `pricing` (98), `_total_cost` и его вызов (142, 176–177, 192).
- `core/models.py` — `Audit.cost_estimate_usd` (46) и `LlmCall.cost_estimate_usd` (206) — по
  решению 1 этапа 0 (при варианте (а) поля в модели сохранить, писать `None`/не писать).
- `storage/repo.py` — убрать параметр и инкремент `cost_estimate_usd` в `add_audit_usage` (492–522)
  и `finish_audit` (506); SQL-инкремент токенов и вызовов не трогать.
- `survey.py` — убрать слияние `cost_estimate_usd` (93–96) и `pricing` (144).
- `dashboard.py` — убрать `cost_estimate_usd` из `HistoryPoint` и заполнение (57, 154–175).
- `core/config.py` — убрать `audit_cost_limit_usd` (88–90) (или заменить по решению 2).
- `core/version.py` — не трогать; убедиться, что `agent_version` не меняется (нет `pricing` в
  payload — подтверждено).

Конфигурация и инфраструктура:

- `.env.example` — убрать `SITEWARRANT_AUDIT_COST_LIMIT_USD` (строка с комментарием).
- `infra/demo.yml` — убрать переменную в обоих сервисах (35, 61).
- `api/app/chief/anchor.py:32` — это комментарий-пример `"main > pricing"`; не про стоимость, не трогать.

## Этап 2 — веб

- `web/app/lib/audits.ts:70` — убрать `cost_estimate_usd` из типа прогона.
- `web/app/lib/format.ts` — убрать `formatCostEstimate` (если больше нигде не нужен).
- `web/app/components/history-charts.tsx` — убрать серию/график стоимости (129–163, 440–455);
  подсказки про «cost still appears below» поправить.
- `web/app/sites/[host]/dashboard/page.tsx` — убрать KPI последней стоимости (106, 243).
- `web/app/audits/[id]/page.tsx` — убрать карточку стоимости из отчёта (70, 290, 378, 703).
- `web/app/audits/new/page.tsx` — проверить, не осталось ли стоимости (в текущем виде чисто).

## Этап 3 — тесты

Обновить/сократить:

- `api/tests/test_pricing_and_traces.py` — удалить тесты прайса, оставить/перенести тесты трасс и
  токенов (переименовать файл в `test_traces.py` или оставить имя — на выбор при правке).
- `api/tests/integration/test_observability.py` — проверки стоимости → токены/вызовы/спаны.
- `api/tests/test_dashboard.py`, `integration/test_queue_and_labels.py`, `integration/test_chief_audit.py`,
  `integration/test_sitemap_run.py`, `test_compare.py`, `test_survey.py`, `test_chief_narrate.py`,
  `test_eval_dataset.py`, `agents/test_traced_runner.py`, `test_chief_anchor.py`,
  `crawl/test_templates.py` — убрать фикстуры и ожидания `cost_estimate_usd`/`pricing`; где
  проверялась сумма стоимости — заменить на сумму токенов или удалить.
- Добавить проверку: старый `report.json` с полями `cost_estimate_usd` и `pricing` читается
  новым кодом (Pydantic игнорирует лишние поля) — один тест на чтение старого отчёта.

## Этап 4 — план и документация

- `AGENTS.md`:
  - статус (16, 21): убрать «cost estimate» и «cost» из описания дашборда;
  - инварианты: удалить «Tokens are measured, money is estimated…» (43–47), «A price version is
    recorded with the audit» (51–53); переписать «The cost ceiling stops agents, not audits»
    (56–59) под решение 2 этапа 0; проверить «Numbers carry their basis» (413);
  - layout: убрать `pricing/` (308) и упоминание `pricing.py` (292);
  - pitfalls: удалить «Flat LLM tariffs have no per-run bill» (413);
  - ставит точку в статусе: проект — персональный инструмент, авторизация оператора остаётся.
- `README.md`:
  - статус (10, 98);
  - таблица метрик: убрать строку `Audit cost per 100 pages` (77) и абзац про оценку (82);
  - пример отчёта (193);
  - раздел «Traces and cost» (285–300) → «Traces and tokens»: оставить токены/вызовы/трейсы,
    убрать `cost_estimate_usd` и `pricing` из примера JSON и текста;
  - дашборд (342): убрать «cost» из перечисления;
  - Demo/Deployment (320–357): убрать «публичный URL ждёт домен/DNS» и «public report links
    /share/<token>» как обещания; оставить описание личного запуска с авторизацией.
- `docs/PLAN.md`:
  - §2 «Кому» — один владелец, персональный инструмент;
  - §5 «Входит» и таблица — убрать `cost accounting`, строку «кропы — после замера стоимости»
    заменить на «кропы отложены»; non-goals оставить (аккаунты/биллинг уже там);
  - §7, §8 — убрать `cost_estimate_usd`/`pricing` из модели и структуры;
  - §12 P4/P7 — убрать шаги про стоимость/доллары, токены и трассы оставить;
  - §13 «Наблюдаемость и стоимость» → «Наблюдаемость и токены»: убрать прайс-пункты, оставить
    трассы, токены, лимиты (по решению 2);
  - §15 — риск «стоимость на 100 страниц» заменить на «токены на 100 страниц / лимиты агентов»;
  - §16.2 — убрать `cost per 100 pages` из DoD; §16.7 (публичный URL) — по решению 4 этапа 0;
  - §17 — решение 5а переформулировать (кропы отложены, причина — не стоимость); §17 3а и §18 —
    по решению 4;
  - §19.2 — убрать стоимость из описания дашборда (833–841); §19.3 — вычеркнуть закрытые пункты;
  - в конце добавить запись о решении 2027-01-01: персональный инструмент, оценка стоимости удалена.
- `docs/ENGINEERING_REPORT.md` — по решению 3.
- `idea.md` — по решению 3.
- `.coderabbit.yaml` (92, 158, 163) — убрать правила про price table и денежную оценку.
- Исторические `.agents/plans/*` и `docs/sitewarrant-improvement-plan.md` — не редактировать
  (записи прошлых решений; при желании — пометка, но не переписывание).

## Этап 5 — проверка

- `cd api && uv run ruff check . && uv run ruff format --check . && uv run mypy app`
- `uv run pytest -q -m "not integration and not network"`
- `uv run pytest -q -m "integration and not corpus"` (Postgres и fixture site подняты)
- `cd ../web && bunx biome check . && bunx tsc --noEmit`
- `cd .. && make check` — до зелёного.
- Один реальный прогон аудита с агентами на фикстуре: в `report.json` нет `cost_estimate_usd` и
  `pricing`, есть `tokens_in/tokens_out/llm_calls`; `/audits/[id]` и `/sites/[host]/dashboard`
  открываются под логином и не показывают стоимость.
- `grep` по `cost_estimate|pricing|COST_LIMIT` по коду и докам: остатки только в исторических
  артефактах (`evals/`, `api/artifacts/`), старых планах и (по решению 3) в `ENGINEERING_REPORT`/`idea.md`.
- `python3 ../benchmark/generate.py --check` — эталонная выборка не затронута.

## Порядок и оценка

1. Ответы на 4 вопроса этапа 0 (без них нельзя начинать с БД и стоп-крана).
2. Этап 1 + 3 (код и тесты) — один заход.
3. Этап 2 (веб) — один заход.
4. Этап 4 (документы) — один заход, финальным коммитом/PR по отдельному запросу.
5. Этап 5 — прогоны и отчёт.

Без миграции БД и токенного потолка — примерно день на всё; с миграцией/новым лимитом — плюс полдня.
