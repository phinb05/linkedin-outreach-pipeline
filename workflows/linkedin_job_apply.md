# Workflow: LinkedIn Job Apply (Automation Roles)

## Objective

Daily automated pipeline that discovers entry-level automation/AI-workflow jobs on LinkedIn, enriches each listing with top-3 decision-maker contacts, generates a personalized cold-outreach email per contact (based on CV + JD + company + the specific recipient), and creates Gmail drafts for human review. No email is ever auto-sent.

## Required Inputs

- `config/filters.yaml` — keywords, locations, experience, job types, target titles
- `Resume_Phi_Nguyen.pdf` — the CV (parsed once per run)
- Env vars per `.env.example` — Apify token, OpenRouter key, Gmail OAuth, Sheet ID, sender identity

## Tool Order

1. `tools/pending_count.py` — log current pending draft count (informational only, no gate)
2. `tools/scrape_jobs_apify.py` — run `bebity/linkedin-jobs-scraper` for each (keyword × location) with filters
3. For each job returned:
   a. `tools/sheet_client.py::is_seen(job_id)` — skip if already in Sheet
   b. `tools/enrich_contacts_apify.py` — run `code_crafter/leads-finder` for company + `target_titles`, take top 3
   c. If 0 contacts, fall back to recruiter listed on the post. If still 0, write `status=no_contact` row and skip.
   d. `tools/language_detect.py` — VN company → `vi`, else `en`
   e. For each contact (max 3):
      - `tools/gen_email_openrouter.py` — single call with CV text + JD + company info + recipient profile → `{subject, body, language, vibe_tone}`
      - `tools/gmail_draft.py::create_draft()` — attach CV PDF, append deterministic signature, apply label `job-apply-pending`
      - `tools/sheet_client.py::append_row()` — log full row with `status=pending_review` + `draft_id`
4. Write run summary to `.tmp/run_<timestamp>.json`

## Expected Outputs

- New Gmail drafts under label `job-apply-pending`, each with CV attached and personalized body
- New rows in the Google Sheet (`SHEET_ID`) using whatever column headers already exist — `sheet_client.py` maps pipeline fields to existing columns dynamically
- `.tmp/run_*.json` summary with counts: scraped, deduped, drafted, no_contact, errors

## Edge Cases

- **Dedup**: primary key is LinkedIn `job_id` parsed from the job URL (`/jobs/view/<id>/`). Fallback: `sha1(company + title + location)`.
- **No decision-maker found**: try recruiter from the job post → else `status=no_contact`, log, skip draft.
- **Company name drift** (e.g. "Acme Inc." vs "Acme, Inc"): match contacts to jobs by LinkedIn company URL when both actors return it; fall back to normalized-name fuzzy match.
- **Actor schema drift**: defensive parsing — never crash on missing fields, log and continue.
- **Rate limits**: Apify returns 429 → use `tenacity` exponential backoff, 3 retries.
- **Gmail OAuth expiry (Testing mode)**: tokens expire every 7 days. Re-run `python tools/gmail_draft.py --auth-init` locally and re-paste `GMAIL_TOKEN_JSON` into Modal secret.
- **Sheet row schema mismatch**: if the Sheet has no column for a pipeline field, log a warning and skip that field. Don't crash.
- **LLM JSON parse failure**: retry once with a stricter system prompt; on second failure, log row with `status=error` and `notes` = raw LLM output truncated.

## Daily Schedule

Modal cron: `0 2 * * *` UTC = 09:00 Asia/Ho_Chi_Minh.

## Manual Test Commands

```bash
# Dry run — scrape + enrich + print emails, no Gmail writes, no Sheet writes
python tools/pipeline.py --limit 3 --no-drafts

# Full run, capped at 3 jobs
python tools/pipeline.py --limit 3

# Full run, default limit from filters.yaml
python tools/pipeline.py
```

## Automated Deployment (Modal)

- Secret name: `linkedin-job-apply-secrets` (contains all env vars from `.env.example`)
- Cron: `0 2 * * *` UTC
- Test: `modal run tools/modal_linkedin_job_apply.py`
- Deploy: `modal deploy tools/modal_linkedin_job_apply.py`
- Monitor: Modal dashboard → `linkedin-job-apply` app → runs tab
- Update Gmail token: regenerate locally via `gmail_draft.py --auth-init`, then `modal secret create linkedin-job-apply-secrets --from-dotenv .env` (or edit in dashboard)

## Learnings Log

(Update this section whenever you hit a rate limit, schema change, or unexpected behavior.)

- **2026-04-21 — Actor enum values**: `harvestapi/linkedin-job-search` requires lowercase/hyphenated values, not Title Case. Correct: `workplaceType=["remote","hybrid","office"]`, `employmentType=["full-time","part-time","contract","internship","temporary"]`, `experienceLevel=["internship","entry","associate","mid-senior","director","executive"]`. Wrong values cause `ApifyApiError: Input is not valid`.
- **2026-04-21 — "Worldwide" location**: Actor does not accept "Worldwide" as a location string. Omit `locations` key entirely for worldwide search. The `WORLDWIDE_ALIASES` check in `scrape_jobs` handles this correctly.
- **2026-04-21 — Actor schema**: `linkedinUrl` field holds the job URL (not `url`/`jobUrl`/`link`). Location is a nested object — use `location.linkedinText` or `location.parsed.text`. Company `industries` is a list of objects with `name` key. Company `locations` is a list of strings.
- **2026-04-21 — `experienceLevel` filter is lossy**: senior/lead titles still leak through even with `experienceLevel=["internship","entry"]`. Actor does not return per-item `experienceLevel`, so can't verify server-side. Defense: client-side `title_blacklist` in `filters.yaml` applied in `_title_blocked()` (word-boundary regex). Default blocks: `senior, sr, lead, staff, principal, manager, head, director, vp, architect, chief`.
- **2026-04-21 — Config schema: `runs` list**: `filters.yaml` now has a `runs` list where each entry owns its own `locations` + `remote_modes` + `max_results`. Lets Vietnam allow remote/hybrid/on-site while Worldwide restricts to remote-only in a single pipeline invocation. Entry point is `scrape_jobs_multi()`; old `scrape_jobs()` kept for single-run callers.
