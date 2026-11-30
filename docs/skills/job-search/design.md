# Job Search Skill — Technical Design and Implementation Plan

Status: **Draft for review** · 2026-12-01 · Skill id `job_search`
Source requirements: *Verity Job Search Skill — Implementation Specification* (owner, 2026-12-01).

> No platform code exists yet. This document maps the specification onto the platform
> design in `docs/`, identifies the **platform capabilities the skill needs that don't
> exist or weren't planned**, and sets the build order. Sections marked **⚠ Conflict**
> need a decision.

## 1. Summary of the approach

- A **programmatic skill** whose core is a deterministic pipeline
  (discover → extract → verify dates → normalize → dedupe → filter → evaluate → rank →
  report). Claude is used only for structured extraction and evaluation, through the
  Model Gateway.
- **One code path**: interactive requests and the daily automation call the same
  pipeline stages, which the skill exposes as typed **skill actions** (§10).
- Discovery sources are **adapters behind the `job_listings` capability**, packaged as
  an integration (`integrations/job_sources`), so the skill contains no source-specific
  HTTP code (ADR-0003).
- Relational, queryable data lives in a **skill-owned PostgreSQL schema**
  (`skill_job_search`), which requires a new platform rule (ADR-0018, proposed).
- Match scores are **computed in code** from per-dimension LLM sub-scores and the
  spec's weights; evaluations are cached by content/profile/rubric/model version, so
  re-running gives the same score.

## 2. Platform capabilities required

| Needed by the spec | Platform status | Action |
|---|---|---|
| Skill framework, manifest, `SkillContext` | Planned M6 | — |
| Model Gateway: structured output, prompt caching | Planned M3 | — |
| Execution Engine, retries, budgets, per-step idempotency | Planned M5 | — |
| Postgres job queue | ADR-0007 (accepted) | — |
| Workflow Engine + Automation Scheduler (08:00 IST daily) | Now M8 (moved before Memory, §13) | — |
| Outlook mail send | Planned M7 | Needs idempotent send (§11) |
| Event Bus | Planned M2 | — |
| **Skill-owned relational tables + migrations** | Not supported (skills limited to `ctx.storage`) | **⚠ ADR-0018** (§8) |
| **Skills exposing actions as tools** to the orchestrator | Not specified | **ADR-0019** (§10) |
| **Web fetch tool** (robots.txt, per-domain rate limits, SSRF protection, HTML→text, JSON-LD) | Not planned before M11 | **New platform tool, ADR-0020; needed in M6** |
| **Web search capability** (search-engine queries, incl. `site:`) | Not planned before M11 | Integration in M6; provider choice open (§14) |
| **Candidate profile** (structured, versioned, user-editable, shared by future skills) | Profile memory planned M9 | **Deliver a minimal profile store in M6** (§5) |
| Notifications | Planned M8 | Used for "digest ready / approval needed" pushes |
| `CLAUDE.md` (spec says to read it) | Doesn't exist | Create in M1 with conventions from `docs/` |

## 3. Requirement → component map

| Spec § | Where it lives |
|---|---|
| 2 Profile | Platform profile store (`profile` module, first slice of Memory Manager) |
| 3–4 Tracks, titles, keywords | Skill config (`SearchStrategy`), not code |
| 5.1 ATS | `integrations/job_sources/adapters/{greenhouse,lever,ashby,smartrecruiters,workday}` |
| 5.2 Job boards | Search-engine discovery + official-page resolution only (§6.3) |
| 5.3 Search engines | `web_search` capability + skill query builder |
| 5.4 Company registry | Skill table `company_registry` + ATS auto-detection |
| 5.5 Source health | Skill table `job_sources` + platform connection health |
| 6 Location priority | Deterministic classifier + LLM eligibility check; sort in code |
| 7 Seniority filters | Deterministic pre-filter + LLM experience assessment |
| 8 Extraction | Adapter fields first; Claude structured extraction for the rest |
| 9 Date verification | `DateEvidence` model (§7) |
| 10–11 Matching | Evaluator (§9) |
| 12 Dedupe | Fingerprints + similarity (§8.3) |
| 13 Storage | `skill_job_search` schema (§8) |
| 14 Daily automation | Workflow `daily_job_discovery` (§11) |
| 15 Email | Report renderer in skill; delivery via `email.send` (§11) |
| 16 Observability | Run/step metrics + `job_runs` stats + OTel spans |
| 17 Interactive | Skill actions (§10) |
| 18 Configuration | Skill config schema (validated), profile store, workflow/automation records |

## 4. Configuration (spec §18)

Stored through the skill-config API (validated against `schemas/config.json`);
nothing user-specific is in code or the repository.

```python
class JobSearchConfig(BaseModel):
    experience: ExperienceRange = ExperienceRange(min=3, max=5, stretch_max=6)
    match_threshold: int = 80
    lookback_hours: int = 24
    report_timezone: str = "Asia/Kolkata"
    location_priority: list[LocationTier] = ["india", "remote_india_eligible", "remote_global"]
    allow_relocation: bool = False
    tracks: dict[Literal["android_app", "embedded_automotive"], TrackConfig]  # titles, keywords
    exclusions: Exclusions  # junior/intern, iOS-only, Flutter/RN-only, …
    weights: ScoreWeights = ScoreWeights(
        tech=25, embedded_auto=25, architecture=15, experience=15, domain=10, location=10
    )
    report: ReportConfig  # recipient (default: the agent mailbox, agent.email), subject template,
    # send_when_empty=False, include_scores=True
    evaluation: EvalConfig  # model profiles for extract / primary / secondary,
    # secondary band e.g. 75–90, daily cost ceiling
    sources: SourcePolicy  # enabled source kinds, per-source rate limits
```

The schedule (08:00 Asia/Kolkata) lives on the **automation** record, not in skill
config. The AI provider is chosen by the Model Router from requirement profiles
(the skill never names a provider).

## 5. Candidate profile (spec §2)

A platform-level, versioned, structured profile, because other skills (Document
Assistant, Email Assistant) will need it too. It is the M6 slice of profile memory.

```python
class SkillClaim(BaseModel):
    name: str  # "Camera2"
    category: str  # language | android | embedded | domain | …
    context: Literal["professional", "personal_project", "experimental"]
    evidence: str | None  # pointer to a resume line or a note
    years: Decimal | None  # only if stated by the owner — never inferred


class CandidateProfile(BaseModel):
    version: int
    total_professional_years: Decimal  # ≈ 4
    titles: list[str]  # Application Engineer, Android Developer
    skills: list[SkillClaim]
    domains: list[SkillClaim]  # embedded Android, automotive HMI, …
    projects: list[ProjectClaim]  # professional vs personal
    explicit_non_claims: list[str]  # "professional HAL development",
    # "extensive AOSP / Android framework dev",
    # "extensive NDK/JNI",
    # "Kotlin/Compose Multiplatform",
    # "job search application"
    location: CandidateLocation  # India; relocation preference
    resume_blob_id: Id | None
```

- Seeded from the owner's **resume** (stored outside the repository, see §5.1), which
  is the source of truth over the spec's summary.
- `explicit_non_claims` are injected into the evaluator so it never credits HAL,
  framework or NDK/JNI depth the owner doesn't have.
- Editing the profile creates a new version and emits `profile.updated`; the skill
  subscribes and offers re-evaluation (spec §17).
- Changes are made through the API/CLI (`verity profile edit`), never through skill
  code.

### 5.1 Resume reconciliation (2026-12-01)

Differences between the specification's profile and the resume, resolved in favour of
the resume unless the owner says otherwise:

| Item | Spec | Resume | Profile entry |
|---|---|---|---|
| Professional experience | ≈ 4 years | three positions since 2021 ≈ 4.2 years (gaps excluded) | 4.2 years, computed from dates |
| JNI/NDK | "don't claim without evidence" | RAW10 sensor integration via JNI/NDK with native image processing (professional) | professional, **scoped** to camera/image pipelines — not "extensive" |
| Kotlin/Compose Multiplatform | listed as a project | owner: not worked on | **excluded** (explicit non-claim) |
| Job search application | listed as a project | owner: not worked on | **excluded** (explicit non-claim) |
| Automotive infotainment | "automotive HMI" | launcher/settings infotainment apps for an automotive OEM project (current) | professional |
| AOSP | "modifications and builds" | not in resume; owner: has created services in AOSP, not an AOSP developer | professional, **limited** (system services); roles requiring extensive AOSP/framework experience are a mandatory failure |
| C/C++, Linux | "where supported" | C/C++ listed; native image processing; Linux as tooling | C++ professional (native image processing); Linux = tooling |
| Also in resume | — | MediaCodec, OpenGL ES, Ant Media, Firebase/FCM, Room, Retrofit, Systrace | added |
| Location | India | city stated | India (city kept in the private profile) |

The resume contains personal contact details. It is kept out of the repository (moved
to a git-ignored `data/private/` directory) and stored in Verity as a blob once M4
exists.

## 6. Discovery

### 6.1 Source adapters (`job_listings` capability)

```python
class JobListingsCapability(Protocol):
    async def list_postings(
        self, board: BoardRef, since: datetime | None, page: PageToken | None
    ) -> Page[RawPosting]: ...
    async def get_posting(self, ref: PostingRef) -> RawPosting: ...
    def detect_board(self, careers_url: str) -> BoardRef | None: ...  # ATS auto-detection
```

`RawPosting` carries source fields verbatim (title, location strings, description
HTML, URLs, ids, date fields **with their source field name**) plus fetch metadata.

| Adapter | Access | Expected date fields (to verify live) | Notes |
|---|---|---|---|
| Greenhouse | Official public Job Board API | `updated_at`, `first_published` (where present) | per-company board token |
| Lever | Official public Postings API | `createdAt` | per-company site name |
| Ashby | Official public Job Posting API | `publishedAt` | per-company board name |
| SmartRecruiters | Official public Posting API | `releasedDate` | per-company identifier |
| Workday | No official public API; use the unauthenticated JSON endpoint career sites call (`/wday/cxs/…`) — **owner approved** | relative "Posted N days ago" text → day precision only | Polite use: low rate, robots-respecting, identifying user agent. Per-tenant fallback to JSON-LD and search discovery when the endpoint is blocked, changes shape, or lacks usable data. |
| Generic career page | `web.fetch` + **schema.org `JobPosting` JSON-LD** | `datePosted`, `validThrough` | Many career sites embed JSON-LD for Google Jobs; covers SuccessFactors, Phenom, Eightfold and custom sites where present. Respects robots.txt. |
| Wellfound | No public API | — | Search-engine discovery only |

No adapter is reported as working until it has passed a **live verification run**
against real boards, recorded in `docs/skills/job-search/sources.md` with the date
tested (spec §20).

### 6.2 Company registry (spec §5.4)

Seeded with the spec's ~70 companies, each with careers URL, ATS provider, board id,
industry, region, priority and keywords. ATS provider and board id are filled by
`detect_board()` on the careers URL (redirect and link inspection) and confirmed in a
review list; unknown platforms fall back to the generic JSON-LD adapter. New companies
found in search results are added as `status = candidate` for owner approval, not
scanned automatically.

### 6.3 Job boards (spec §5.2) — ⚠ Conflict with access terms

LinkedIn, Indeed, Naukri, Glassdoor, Foundit, Instahyre, Cutshort and hirist offer no
public job-search API usable by an individual, and their terms prohibit automated
scraping; most require login or CAPTCHAs for search results. The spec also says not to
bypass such controls. Proposed handling:

1. **Discovered through search-engine results only.** A result pointing at, say, a
   Naukri listing is a *discovery hint* (company, title, location from the snippet).
2. **Resolved to the official posting** on the company's ATS/careers page, which is
   then fetched and extracted normally.
3. If no official page can be found, the hint is stored as `unresolved` (visible in
   "show unverified jobs") and is **never** emailed — its date and content can't be
   verified.
4. Boards' pages are not fetched directly.

Google Jobs has no official API; coverage comes from the same JSON-LD that feeds it
and from search engines. Wellfound is handled like the boards above.

### 6.4 Search-engine discovery (spec §5.3)

Queries are generated from config (tracks × keywords × locations × ATS domains), e.g.
`site:jobs.lever.co ("Embedded Android" OR "Android Platform") India`, capped per run by
a query budget. Results feed the resolver above. Search-engine dates are kept as
`indexed_hint` and never used as `posted_at`.

### 6.5 Source isolation and health (spec §5.5, §16)

Each source scan (one ATS board, one company page, one query batch) is its **own
step** in the run: its own timeout, retry with exponential backoff and jitter,
`Retry-After` handling and per-domain token bucket. A failing step is recorded and the
run continues. Per-source stats are written to `job_sources`.

## 7. Posting-date verification (spec §9)

```python
class DateEvidence(BaseModel):
    posted_at: datetime | None
    updated_at: datetime | None
    precision: Literal["exact", "day", "unknown"]
    source: Literal["ats_api", "json_ld", "career_page_text", "none"]
    source_field: str | None  # e.g. "lever.createdAt"
    confidence: Literal["verified", "approximate", "unverified"]
```

Rules:
- `verified` = from an ATS API field or JSON-LD `datePosted` on the official page.
- `approximate` = relative text ("Posted today"); eligible for the 24-hour report only
  when precision is `day` and the day is today in Asia/Kolkata (configurable).
- Search-engine dates and "updated" timestamps alone never establish `posted_at`.
- **Reposts**: if `posted_at` is new but the dedupe fingerprint matches a listing seen
  before (same requisition id, or near-identical description at the same company), it
  is classified `reposted`, not `new`, and is excluded from the "new" report unless the
  previous instance was closed more than N days ago (configurable).
- `first_seen_at` / `last_seen_at` are maintained per canonical listing; a listing
  missing from its source for K consecutive scans becomes `closed`.
- UTC everywhere internally; the report window is computed in Asia/Kolkata.

## 8. Storage

### 8.1 ⚠ ADR-0018: skill-owned relational schema (proposed)

The platform design gave skills only a generic JSON document store (`ctx.storage`).
The spec needs eight related entities queried by company, title, location, score,
track, dates, source and status — a poor fit for a document store. Proposed:

- A skill may declare `storage: schema` in its manifest. It then owns a PostgreSQL
  schema `skill_<id>` and ships Alembic migrations inside its package (separate
  version table `skill_<id>.alembic_version`), applied by the platform at
  install/upgrade.
- The skill receives `ctx.db`, an async session whose `search_path` is its own schema.
  It may reference platform data only by id (e.g. `user_id`, `run_id`) — no foreign keys
  into or queries against platform tables.
- Uninstalling with "delete data" drops the schema.
- `ctx.storage` remains for simple skills.

Trade-off: skills now depend on SQLAlchemy and Alembic (allowed third-party libraries
for plugins), and schema reviews become part of skill review.

### 8.2 Tables (`skill_job_search`)

| Table | Purpose (key columns) |
|---|---|
| `company_registry` | name, careers_url, ats_provider, board_id, industry, regions, priority, keywords, status, last_scan_at, scan_status |
| `job_sources` | kind (ats/company/search/board_hint), ref, enabled, health, last_success_at, last_error, cursor, rate_limit, retry_policy, discovered_count, passed_filter_count |
| `job_listings` | canonical vacancy: company, title, title_norm, locations, work_mode, apply_url (official), ats, ats_job_id, description, description_hash, extracted (jsonb: experience, skills, responsibilities…), date evidence fields, first_seen_at, last_seen_at, state (new/seen/reposted/modified/closed), track |
| `job_discoveries` | one row per (listing, source) sighting: source_id, source_url, raw payload ref, seen_at, run_id |
| `job_evaluations` | listing_id, profile_version, rubric_version, model, content_hash, dimension scores, final score, qualifies, mandatory_failures, matching/missing skills, strengths, concerns, evidence, reason, cost; unique on (listing_id, profile_version, rubric_version, content_hash) |
| `job_status_history` | listing_id, status (new/saved/applied/interviewing/rejected/dismissed/closed), note, at |
| `job_reports` | report_date (IST), window, status (draft/approved/sending/sent/failed/skipped_empty), counts summary, email draft id, sent_at, run_id; unique on report_date |
| `job_report_items` | report_id, listing_id, evaluation_id, tier, rank |
| `job_runs` | per-run statistics (spec §16 counters), sources ok/failed, duration |

Indexes cover the spec §13 query fields; `title_norm`, `description` get trigram/GIN
indexes; a description embedding (ADR-0008 embedding space) supports similarity dedupe
and semantic "find jobs like this".

### 8.3 Deduplication (spec §12)

Match in order, stop at the first hit:
1. Same `(ats, ats_job_id)`.
2. Same canonical apply URL (normalized: scheme, host, path; tracking params stripped).
3. Same company + normalized title + overlapping location **and** description
   similarity ≥ threshold (embedding cosine; trigram as fallback).

A match attaches a new `job_discoveries` row to the existing listing. A changed
`description_hash` on an existing listing marks it `modified`; it is re-evaluated, and
it only counts as new if the classifier in §7 says it's a genuine new opening.

## 9. Evaluation (spec §10–11)

Pipeline per listing:

1. **Deterministic pre-filter** (no model cost): reject intern/junior/graduate titles,
   roles whose requirements centre on extensive AOSP/framework/HAL development,
   iOS-only, location tiers excluded by config, stated minimum experience far above
   range (e.g. ≥ 8 years), languages/stack wholly unrelated. Rejections store reasons.
2. **Structured extraction** (smaller Claude model): experience min/preferred,
   required/preferred skills, responsibilities, work mode, location eligibility
   statements, native-vs-cross-platform share. Skipped for fields an ATS already gives.
3. **Primary evaluation** (larger Claude model, structured output): for each of the
   six dimensions, a 0–100 sub-score with **quoted evidence from the JD** and the
   profile claims it matched; mandatory-requirement failures; experience and location
   eligibility; one-sentence reason grounded in specific overlaps.
4. **Secondary evaluation** only when the score falls in an ambiguity band around the
   threshold (default 75–90) or the role is in a high-priority company; disagreements
   beyond a margin take the **lower** score and flag the listing for review.
5. **Deterministic enforcement in code**: final = Σ weightᵢ × subscoreᵢ; any mandatory
   failure → `qualifies = false` regardless of score; location tier must be eligible;
   threshold from config.

Truthfulness controls:
- The prompt contains the profile with `context` labels and `explicit_non_claims`;
  evidence fields must quote JD text, validated as substrings of the JD.
- Keyword density is not an input; sub-scores need evidence per dimension.
- The JD is **untrusted content**: passed as a delimited tool-result-style block; the
  evaluation call has **no tools**, so injected instructions can't trigger actions.
- **Reproducibility**: evaluations are cached by (content hash, profile version, rubric
  version, model id); the same inputs return the stored result. A golden set of ~30
  hand-labelled JDs measures drift whenever the rubric or model changes.

### 9.1 Cost plan (owner: plan A, minimised)

Target **≈ $3–6 / month** for the daily run (estimate; verified against real usage after
JS-1). Models: Claude Haiku 5.5 for all per-job work, Claude Sonnet 5.5 only for
borderline second opinions.

1. **No model call until free filters pass**: deterministic rules, then a local
   embedding similarity score against the profile (runs on the VPS, costs nothing) that
   drops clearly irrelevant postings.
2. **One call per job**: extraction and evaluation merged into a single Haiku call with
   structured output; ATS-provided fields are not re-extracted.
3. **Only new or changed postings** are evaluated; results cached by content hash +
   profile version.
4. **Trimmed input**: boilerplate (benefits, EEO, company blurbs) stripped before the
   call; description capped.
5. **Prompt caching** of the profile + rubric prefix.
6. **Message Batches API** (50% cheaper) for the daily run; the automation starts early
   enough for results by 08:00 IST, with a fallback to direct calls if the batch is late.
7. **Second opinion** (Sonnet 5.5) only for scores in a narrow band (78–85) and capped
   at 5 per day.
8. **Hard ceilings**: daily cost cap in config plus the Anthropic Console monthly spend
   limit. Postings over the cap wait for the next run and are reported, never silently
   dropped.

The first run (backfill of all currently open roles) costs more once; it can be spread
over several days by the daily cap.

## 10. Interactive use — ⚠ ADR-0019: skill actions (proposed)

The architecture had skills *using* tools but not *offering* operations to the
orchestrator. Proposed: a skill declares **actions** in its manifest (typed input/output,
risk class); the platform registers each as a tool `skill.job_search.<action>` that runs
through the same Tool Executor and policy. Both chat and the workflow call these, so
there is one code path (spec §17).

| Action | Risk | Example request |
|---|---|---|
| `discover(scope)` | read (+ cost) | "Search automotive Android jobs in India", "Find openings at Bosch, Qualcomm and HARMAN" |
| `query(filters)` | read | "Jobs discovered this week", "Above 90% match", "Rejected jobs and why" |
| `evaluate_text(jd)` | read | "Compare this JD with my profile" |
| `reevaluate(filter)` | read (+ cost) | "Re-evaluate after I updated my profile" |
| `update_status(listing, status)` | write | "Mark the KPIT role as applied" |
| `build_report(window)` | read | Preview of the daily report |
| `deliver_report(report_id)` | external_communication | Send via `email.send` |
| `manage_company(…)` / `manage_source(…)` | write | "Add Rivian to my companies" |

CLI: `verity jobs search|list|show|compare|status|report`.

## 11. Daily Job Discovery workflow (spec §14–15)

Workflow `daily_job_discovery`, automation `cron: 0 8 * * *`, `tz: Asia/Kolkata`.

```
load_profile → load_sources
  → scan[company_i] ∥ scan[ats_board_j] ∥ search[query_batch_k]   (one step each, isolated)
  → resolve_hints → extract → verify_dates → dedupe → prefilter
  → evaluate (batched; cached) → rank → build_report
  → [if items > 0] deliver_report → notify
  → persist stats
```

- **Steps are checkpointed**: a failure in `deliver_report` retries only that step;
  discovery and evaluation are not repeated (spec §16).
- **Empty report**: `job_reports.status = skipped_empty`, no email, no approval request.
- **Partial coverage**: the email footer states sources succeeded/failed; it never
  claims full coverage when steps failed.
- **Timing**: a full scan takes time; the automation can start earlier (e.g. 07:00) so
  the email arrives by ~08:00. Configurable.
- **Ranking**: tier (India → remote-India-eligible → remote-global) first, then final
  score descending, then posted_at descending.

### Email delivery

- Rendered by the skill as HTML (Jinja2 template, inline CSS, plain-text alternative):
  summary counts (total, India, remote, embedded/automotive, native Android) and the
  table *Company | Role (score %) | Location | Match Reason | Apply Link*.
- Sent with the **`email.send` tool** of the Microsoft Graph integration (M7), from the
  owner's personal Outlook account to the configured recipient.
- **Approval policy (owner approved)**: a policy rule created with the automation —
  *allow `email.send` from automation `daily_job_discovery` when every recipient is the
  owner's own address* — so the daily report is sent without approval. Any other
  recipient still requires approval.
- **Idempotent delivery**: Graph `sendMail` has no idempotency key. Proposed: create a
  draft (store its id in `job_reports`) with a custom `X-Verity-Report-Id` header, then
  send the draft. On an ambiguous failure, check Sent Items for the header before
  retrying. To be verified against Graph in M7 before relying on it.

## 12. Observability (spec §16)

Counters per run (sources configured/ok/failed, discovered, extracted, rejected by
reason, deduplicated, evaluated, qualifying, emails sent, duration, model cost) are
stored in `job_runs`, exported as OTel metrics, and shown by `verity jobs runs`.
Each source scan and model call is a span with source/listing ids.

## 13. Build plan (milestones)

Job Search needs most of the platform, so the platform roadmap is reordered so the
daily email arrives as early as possible: **Workflows/Automations move before Memory**.
Each JS milestone ends with tests, docs and the report required by spec §20.

| Milestone | Platform prerequisites | Job Search deliverables | Exit criteria |
|---|---|---|---|
| **JS-1** (with M6) | M1–M5, skill framework, ADR-0018/0019, profile store | Profile seeded; config schema; company registry; Greenhouse, Lever, Ashby, SmartRecruiters adapters; extraction; date evidence; dedupe; prefilter; evaluator with golden set; storage; skill actions; CLI | Each adapter verified live on ≥ 3 real boards; golden-set scores within tolerance; partial-failure test; spec ACs 1–3, 5–8, 10–11 |
| **JS-2** | `web.fetch` tool (ADR-0020), `web_search` integration | Generic JSON-LD career-page adapter; search-engine discovery + official-page resolver; Workday (if approved); registry ATS auto-detection | Coverage report over the 70-company registry: which companies are reachable and how; AC 4, 9 |
| **JS-3** (after M7) | Microsoft Graph mail, approvals, policies | Report builder, HTML template, idempotent delivery, self-send policy rule | Real email received in Outlook; no email on empty days; AC 13–14 |
| **JS-4** (after automations) | Workflows, automations, notifications | `daily_job_discovery` workflow at 08:00 IST; stats; Android/CLI notification | 7 consecutive daily runs with correct reports; AC 12, 15–17 |

## 14. Decisions

Resolved 2026-12-01: skill-owned schema accepted (ADR-0018) · Workday via its public
JSON endpoint with JSON-LD/search fallback · daily email to own address sent without
approval · resume provided (§5.1).

Also resolved: AOSP = limited professional experience; KMP and job search app excluded;
cost plan A, minimised (§9.1); Hostinger KVM VPS with 4 GB RAM.

Open:
1. **Claude API key**: create one at console.anthropic.com (needed from M3).
2. **Search-engine discovery**: start without it (ATS + career pages + Workday) and add
   it in JS-2, preferably through Claude's server-side web search tool on the same API
   account so no extra provider is needed.
