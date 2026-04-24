# LinkedIn Job Outreach Pipeline

Daily automated pipeline that discovers entry-level AI/automation jobs on LinkedIn, enriches each listing with decision-maker contacts, generates a personalized cold-outreach email per contact, and creates Gmail drafts for human review. No email is ever auto-sent.

## What It Does

```
[LinkedIn Job Scrape — Apify]
           |
  [For each new job listing]
           |
    [Skip if already seen]  ←  Google Sheets dedup
           |
  [Enrich: find top 3 decision-makers — Apify leads-finder]
           |
  [Detect language — VN company → Vietnamese, else English]
           |
  [Generate personalized email — OpenRouter + CV + JD + contact profile]
           |
  [Create Gmail draft — CV attached, label: job-apply-pending]
           |
  [Log to Google Sheets — status: pending_review]
```

Runs daily at 09:00 Asia/Ho_Chi_Minh via Modal cron.

## Architecture: WAT Framework

This project uses the WAT (Workflows / Agents / Tools) architecture:

| Layer | Role | Location |
|---|---|---|
| **Workflows** | Plain-language SOPs defining the objective, tool order, edge cases | `workflows/` |
| **Agents** | Claude Code reads the workflow and orchestrates tools intelligently | (you + Claude Code) |
| **Tools** | Python scripts that execute deterministic API calls | `tools/` |

This separation keeps AI handling orchestration and reasoning, while deterministic scripts handle execution — preventing compounding errors across multi-step pipelines.

## Tech Stack

| Component | Technology |
|---|---|
| Job scraping | Apify (`harvestapi/linkedin-job-search`) |
| Contact enrichment | Apify (`code_crafter/leads-finder`) |
| Email generation | OpenRouter (GPT-4o-mini) |
| Gmail drafts | Gmail API (OAuth 2.0) |
| Tracking | Google Sheets |
| Scheduling | Modal (cron `0 2 * * *` UTC) |
| Language | Python 3.11+ |

## Tools

| Script | What it does |
|---|---|
| `pipeline.py` | Main orchestrator — calls all tools in sequence |
| `scrape_jobs_apify.py` | Scrape LinkedIn jobs matching filters |
| `enrich_contacts_apify.py` | Find decision-makers for each company |
| `gen_email_openrouter.py` | Generate personalized subject + body via LLM |
| `gmail_draft.py` | Create Gmail draft with CV attachment |
| `sheet_client.py` | Read/write Google Sheets (dedup + logging) |
| `language_detect.py` | Detect Vietnamese vs English context |
| `pending_count.py` | Log current pending draft count |
| `modal_linkedin_job_apply.py` | Modal deployment script (daily cron) |

## Setup

1. Clone the repo and install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

2. Copy `.env.example` to `.env` and fill in all values

3. Add your CV PDF to the repo root (update `CV_PDF_PATH` in `.env`)

4. Authenticate Gmail:
   ```bash
   python tools/gmail_draft.py --auth-init
   ```

5. Configure job search filters in `config/filters.yaml`

6. Test run (no Gmail/Sheets writes):
   ```bash
   python tools/pipeline.py --limit 3 --no-drafts
   ```

7. Full run:
   ```bash
   python tools/pipeline.py
   ```

## Deployment (Modal)

```bash
# Test
modal run tools/modal_linkedin_job_apply.py

# Deploy (daily cron)
modal deploy tools/modal_linkedin_job_apply.py
```

Set up Modal secret `linkedin-job-apply-secrets` with all vars from `.env.example`.

See `workflows/linkedin_job_apply.md` for full edge case handling, learnings log, and deployment notes.

## Key Design Decisions

- **No auto-send** — every email goes to Gmail drafts for human review before sending
- **Dedup by job ID** — primary key is LinkedIn `job_id`, prevents duplicate outreach
- **3-layer contact fallback** — decision-maker → recruiter from post → skip with `no_contact` status
- **Bilingual generation** — detects Vietnamese companies, generates email in Vietnamese
- **Modal for scheduling** — zero-infrastructure daily runs, full logging in Modal dashboard
