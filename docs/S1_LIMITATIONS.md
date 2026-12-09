# S1 known limitations and next steps to production (V8, D5)

Scenario 1: ASSA ABLOY New Zealand returns (SGR) and warranty claims.
**In one line:** nothing listed here pays money wrongly; the gaps are service gaps, a one-copy deployment, and a demo setup (synthetic data, a fixed clock, no customer login). Every claim's state already lives in Postgres, so scaling out is mainly a hosting change.

Each line points to the file that proves it. A design reason is a source link, or "config, no source".

---

## 1. Known limitations

**In one line:** each row is one gap and what it costs.

### Service gaps (full detail in [S1_FAILURE_LOG.md](S1_FAILURE_LOG.md), "Known limits")

| ID | Limitation | Consequence |
|---|---|---|
| L1 | The expired-claim reply promises "we will reopen it", but there is no reopen action ([app/replies.py:54-55](../app/replies.py)) | The customer is promised something staff cannot do; any staff decision on it gets 409 |
| L2 | An expired claim shows two different messages ([app/main.py:143](../app/main.py) vs the EXPIRED reply) | The customer is unsure who contacts whom |
| L3 | A claim sent again after expiry starts from zero; time limits still count from the order / delivery date | Staff don't see the earlier expired claim, and our own 48 h delay can make the new claim "too late" |
| L4 | Expiry runs inside the one app instance ([app/worker.py:1-5](../app/worker.py)) | Two copies would both run it, so the app is pinned to 1 replica |
| L5 | After a staff decision the customer is never told why; the note is private ([app/replies.py:107-108](../app/replies.py)) | Safe (no invented reasons), but the customer gets no context |

### AI faults still open

| ID | Limitation | Consequence |
|---|---|---|
| F7 | The AI summary still leaves out the quantity in 13 of 36 runs (completeness 3.44 → 4.28 after the fix) | Staff read the quantity from the history instead; code checks the quantity itself |
| F8 | A named invoice can be ignored when a sibling invoice has the same product; seen once live, not yet measured | The claim waits for a person when code could have decided it. Safe direction: nothing is paid |

### Deployment and demo setup

| Limitation | Consequence |
|---|---|
| One replica, 0.25 vCPU / 0.5 GiB, Burstable B1ms Postgres ([infra/deploy.sh:58-60](../infra/deploy.sh), [:111-116](../infra/deploy.sh)) | No high availability; a restart pauses all work until the app is back (then it resumes from the last checkpoint) |
| Claim work runs inside the web process (FastAPI background task, [app/main.py:41](../app/main.py); worker thread, [app/main.py:22](../app/main.py)) | Heavy AI traffic and web requests share the same small container |
| No load test has been run | Capacity is not a measured number yet |
| The app clock is fixed to the answer-key date so the test cases stay true ([app/config.py:13-20](../app/config.py)); the deploy sets no `CLOCK_NOW` ([infra/deploy.sh:156-158](../infra/deploy.sh)) | On Azure, time rules count from that fixed date, and a live review never reaches its 48 h limit (expiry is proven in tests by moving the clock) |
| Any account in our Entra tenant counts as staff; there is no staff role or group check ([app/main.py:45-60](../app/main.py)) | Every signed-in user can decide claims |
| No customer login; a customer picker stands in for it ([app/main.py:165-169](../app/main.py)) | Any signed-in user can view any customer's claims and submit for them |
| Postgres accepts connections from any Azure service (`--public-access 0.0.0.0`, [infra/deploy.sh:62](../infra/deploy.sh)) | Network access is wider than one app needs; the password is still required |
| Synthetic data only, New Zealand rules only ([README.md](../README.md) "Data", [docs/S1_TEST_CASES.md](S1_TEST_CASES.md)) | Accuracy on real customer wording and other countries' rules is untested |
| Prices are synthetic: sized from a public South African price book (rand ÷ 10.5, config, no source) or labelled "no price source" ([docs/S1_TEST_CASES.md](S1_TEST_CASES.md) "Sample data") | Credit amounts show the logic, not real NZ prices |
| The credit service is a fake (a `payments` table, [app/db.py:83-87](../app/db.py), [app/db.py:481-486](../app/db.py)) | A real ERP / credit system still has to be connected |
| Customer messages and invoice lines go to OpenRouter ([app/ai.py:67](../app/ai.py)) | Fine for synthetic data; real data needs a provider agreement first |

---

## 2. How it scales today

**In one line:** it is one copy on purpose; the state is in Postgres, not in memory, so more copies need a hosting change, not a rewrite.

- **Measured numbers we have:** AI cost per AI run is USD 0.00056 with the cheap model set, against USD 0.00638 with the strong model on every step, on the same 19 cases (91% saving, [docs/eval/COST_COMPARISON.md](eval/COST_COMPARISON.md)). Hosting is about $1/day ([README.md](../README.md), deploy section). There is no measured throughput number (no load test).
- **Why it can scale out:** every step of every claim is saved in Postgres as a LangGraph checkpoint, written before the next step starts ([app/workflow.py:214-229](../app/workflow.py)). Any copy can pick up any claim, and after a crash the worker resumes unfinished claims from their last step without re-running the AI ([app/workflow.py:232-243](../app/workflow.py), [app/worker.py:15-21](../app/worker.py)). Test: `test_crash_after_investigate_then_restart_finishes_without_rerunning_the_ai`.
- **Money is already safe with many copies:** idempotency key is unique in the database ([app/db.py:38](../app/db.py)); one payment per run ([app/db.py:85](../app/db.py)); invoice row locked during credit ([app/db.py:331-345](../app/db.py)); staff decision is one atomic update ([app/db.py:447-453](../app/db.py)). Test: `test_two_simultaneous_claims_for_the_same_goods_pay_exactly_once`.
- **Why 1 copy today:** the background helper (resume unfinished claims, expire 48 h reviews) runs inside the app, so two copies would both run it (`--min-replicas 1 --max-replicas 1`, [infra/deploy.sh:111-116](../infra/deploy.sh); [app/worker.py:4](../app/worker.py)).

---

## 3. Next steps to production

**In one line:** move background work out of the web app first; then scale the web part on traffic, share work safely, and grow the database.

1. **Background work into its own jobs.** Expiry becomes a scheduled Container Apps job; new claims go to a queue read by worker containers. This closes L4. Source: [Container Apps jobs](https://learn.microsoft.com/azure/container-apps/jobs).
2. **Scale the web part on traffic** with an HTTP scale rule, from 1 to N copies. Source: [Container Apps scaling](https://learn.microsoft.com/azure/container-apps/scale-app).
3. **Workers share the queue safely** with Postgres `FOR UPDATE SKIP LOCKED`, which PostgreSQL documents for many consumers reading a queue-like table. Source: [PostgreSQL SELECT, locking clause](https://www.postgresql.org/docs/current/sql-select.html).
4. **Connection pooling:** turn on the built-in PgBouncer so many copies don't run out of database connections. Source: [Azure PostgreSQL PgBouncer](https://learn.microsoft.com/azure/postgresql/flexible-server/concepts-pgbouncer).
5. **Database tier:** Burstable B1ms → General Purpose. Source: [Azure PostgreSQL compute options](https://learn.microsoft.com/azure/postgresql/flexible-server/concepts-compute).
6. **AI provider fallbacks and rate limits** in LiteLLM, the one place every model call already goes through ([app/ai.py:67](../app/ai.py)). Source: [LiteLLM routing and fallbacks](https://docs.litellm.ai/docs/routing).
7. **Load test** to turn "should scale" into a measured number. Source: [Azure Load Testing](https://learn.microsoft.com/azure/load-testing/overview-what-is-azure-load-testing).
8. **Staff role check and a real customer login:** require an Entra app role for staff endpoints, and give customers their own sign-in so they can only see their own claims. Source: [Entra app roles](https://learn.microsoft.com/entra/identity-platform/howto-add-app-roles-in-apps).
9. **Private database network** instead of "any Azure service". Source: [Azure PostgreSQL networking](https://learn.microsoft.com/azure/postgresql/flexible-server/concepts-networking).
10. **Real clock and real systems:** run with the real time instead of the fixed demo clock; connect the real credit / ERP system in place of the fake `payments` table; then fix L1-L3 (reopen action, one expiry message, earlier expired claims shown to staff).

---

## 4. With more time (ideas, not built)

**In one line:** each idea builds on something already live; a human still approves every change.

1. **Learning loop from staff notes.** Every staff decision already carries a note, and staff can download all decisions as one Markdown file ([app/main.py:209-218](../app/main.py)). Next: an AI reads that file on a schedule, finds patterns, and proposes a change to the rule table as a pull request. A human approves it, and the 19 eval cases must still pass before merge. The AI never edits the rules itself. Source: separation of duties, NIST SP 800-53 Rev. 5, control AC-5.
2. **"Escalate to lead" button.** A staff member who is unsure hands the claim to a team lead, with their note, instead of deciding. This adds a second level of review, for example for high amounts or repeat customers. Config, no source.
3. **Tell the customer why (closes L5).** Add a second, customer-facing reason field next to the private note, labelled "the customer will read this". Code inserts it word for word as a reply placeholder, so the AI still cannot invent or change the reason. The private note stays for the audit trail ([S1_FAILURE_LOG.md](S1_FAILURE_LOG.md), L5).

Security controls that are already in place are in [S1_SECURITY.md](S1_SECURITY.md).
