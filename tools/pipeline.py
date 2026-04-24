"""Orchestrator: scrape -> dedup -> enrich -> generate -> draft -> log."""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pdfplumber
import yaml
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.enrich_contacts_apify import enrich_company_contacts
from tools.gen_email_openrouter import append_signature, generate_email
from tools.gmail_draft import create_draft
from tools.language_detect import pick_language
from tools.pending_count import log_pending
from tools.scrape_jobs_apify import scrape_jobs_multi
from tools.sheet_client import SheetClient


def _load_filters() -> dict[str, Any]:
    path = Path("config/filters.yaml")
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _parse_cv(pdf_path: str) -> str:
    chunks: list[str] = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            chunks.append(text)
    return "\n".join(chunks).strip()


def _jd_snippet(text: str, n: int = 500) -> str:
    text = (text or "").replace("\n", " ").strip()
    return text[:n]


def _summary_path() -> Path:
    Path(".tmp").mkdir(exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return Path(f".tmp/run_{ts}.json")


def run(limit: int | None = None, no_drafts: bool = False, no_enrich: bool = False) -> dict[str, Any]:
    load_dotenv()
    filters = _load_filters()

    cv_path = os.environ.get("CV_PDF_PATH", "./Resume_Phi_Nguyen.pdf")
    portfolio_url = os.environ.get("PORTFOLIO_URL", "")
    if not os.path.exists(cv_path):
        raise RuntimeError(f"CV PDF not found at {cv_path}")
    cv_text = _parse_cv(cv_path)
    print(f"[pipeline] CV parsed: {len(cv_text)} chars")

    summary: dict[str, Any] = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "scraped": 0,
        "deduped": 0,
        "no_contact": 0,
        "drafted": 0,
        "errors": 0,
        "details": [],
    }

    if not no_drafts:
        try:
            summary["pending_before"] = log_pending()
        except Exception as e:
            print(f"[pipeline] pending_count failed (non-fatal): {e}")
            summary["pending_before"] = None

    runs_cfg = filters.get("runs") or []
    if limit is not None and runs_cfg:
        n = max(1, limit // max(1, len(runs_cfg)))
        runs_cfg = [{**r, "max_results": n} for r in runs_cfg]
    jobs = scrape_jobs_multi(
        runs=runs_cfg,
        keywords=filters["keywords"],
        experience_levels=filters.get("experience_levels"),
        job_types=filters.get("job_types"),
        date_posted=filters.get("date_posted", "past_week"),
        title_blacklist=filters.get("title_blacklist"),
    )
    summary["scraped"] = len(jobs)
    print(f"[pipeline] scraped {len(jobs)} unique jobs")

    sheet = SheetClient()

    target_titles = filters.get("target_titles", [])
    contacts_per_job = filters.get("contacts_per_job", 3)

    for job in jobs:
        try:
            if sheet.is_seen(job["job_id"]):
                summary["deduped"] += 1
                continue

            if no_enrich:
                sheet.append_row({
                    "job_id": job["job_id"],
                    "scraped_at": job["scraped_at"],
                    "title": job["title"],
                    "company": job["company"],
                    "company_linkedin": job.get("company_linkedin", ""),
                    "company_industry": job.get("company_industry", ""),
                    "location": job["location"],
                    "remote": job.get("remote", ""),
                    "job_type": job.get("job_type", ""),
                    "exp_level": job.get("exp_level", ""),
                    "date_posted": job.get("date_posted", ""),
                    "job_url": job["job_url"],
                    "jd_snippet": _jd_snippet(job.get("jd_full_text", "")),
                    "status": "scraped",
                    "notes": "enrich skipped",
                })
                summary["drafted"] += 1
                print(f"[pipeline] logged: {job['company']} - {job['title']}")
                continue

            contacts = enrich_company_contacts(
                company_name=job["company"],
                company_linkedin_url=job.get("company_linkedin", ""),
                target_titles=target_titles,
                top_n=contacts_per_job,
            )

            if not contacts:
                recruiter = job.get("recruiter_on_post") or {}
                rec_name = recruiter.get("name", "")
                if rec_name:
                    contacts = [{
                        "contact_name": rec_name,
                        "contact_title": "Recruiter (from job post)",
                        "contact_headline": "",
                        "contact_about": "",
                        "contact_email": "",
                        "contact_phone": "",
                        "contact_linkedin": recruiter.get("profile_url", ""),
                    }]

            contacts = [c for c in contacts if c.get("contact_email")]

            if not contacts:
                summary["no_contact"] += 1
                sheet.append_row({
                    "job_id": job["job_id"],
                    "scraped_at": job["scraped_at"],
                    "title": job["title"],
                    "company": job["company"],
                    "company_linkedin": job.get("company_linkedin", ""),
                    "location": job["location"],
                    "remote": job.get("remote", ""),
                    "job_type": job.get("job_type", ""),
                    "exp_level": job.get("exp_level", ""),
                    "date_posted": job.get("date_posted", ""),
                    "job_url": job["job_url"],
                    "jd_snippet": _jd_snippet(job.get("jd_full_text", "")),
                    "status": "no_contact",
                    "notes": "no email contact found by leads-finder or recruiter_on_post",
                })
                continue

            language = pick_language(
                job.get("company_hq_country", ""), job.get("location", "")
            )

            for contact in contacts[:contacts_per_job]:
                email_obj = generate_email(
                    cv_text=cv_text,
                    job=job,
                    contact=contact,
                    portfolio_url=portfolio_url,
                )
                final_lang = email_obj.get("language") or language
                full_body = append_signature(email_obj["body"], final_lang)

                if no_drafts:
                    print(f"\n--- DRAFT PREVIEW ({job['company']} / {contact['contact_name']}) ---")
                    print(f"To: {contact['contact_email']}")
                    print(f"Subject: {email_obj['subject']}")
                    print(f"Vibe: {email_obj.get('vibe_tone', '')}")
                    print(full_body)
                    print("--- END ---\n")
                    summary["drafted"] += 1
                    continue

                draft = create_draft(
                    to_email=contact["contact_email"],
                    subject=email_obj["subject"],
                    body=full_body,
                    cv_path=cv_path,
                )

                sheet.append_row({
                    "job_id": job["job_id"],
                    "scraped_at": job["scraped_at"],
                    "title": job["title"],
                    "company": job["company"],
                    "company_linkedin": job.get("company_linkedin", ""),
                    "location": job["location"],
                    "remote": job.get("remote", ""),
                    "job_type": job.get("job_type", ""),
                    "exp_level": job.get("exp_level", ""),
                    "date_posted": job.get("date_posted", ""),
                    "job_url": job["job_url"],
                    "jd_snippet": _jd_snippet(job.get("jd_full_text", "")),
                    "recruiter_on_post": job.get("recruiter_on_post", {}),
                    "contact_name": contact["contact_name"],
                    "contact_title": contact["contact_title"],
                    "contact_email": contact["contact_email"],
                    "contact_phone": contact.get("contact_phone", ""),
                    "contact_linkedin": contact.get("contact_linkedin", ""),
                    "language": final_lang,
                    "vibe_tone": email_obj.get("vibe_tone", ""),
                    "draft_id": draft["draft_id"],
                    "draft_created_at": datetime.now(timezone.utc).isoformat(),
                    "status": "pending_review",
                    "notes": "",
                })
                summary["drafted"] += 1
                print(f"[pipeline] drafted: {job['company']} -> {contact['contact_email']}")

        except Exception as e:
            summary["errors"] += 1
            err = f"{type(e).__name__}: {e}"
            print(f"[pipeline] ERROR on {job.get('company', '?')}: {err}")
            traceback.print_exc()
            summary["details"].append({"job_id": job.get("job_id"), "error": err})

    summary["ended_at"] = datetime.now(timezone.utc).isoformat()
    path = _summary_path()
    path.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    print(f"[pipeline] summary written to {path}")
    print(json.dumps({k: v for k, v in summary.items() if k != "details"}, indent=2))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None, help="Override max_results_per_run")
    parser.add_argument("--no-drafts", action="store_true", help="Dry run: print, no Gmail/Sheet writes")
    parser.add_argument("--no-enrich", action="store_true", help="Skip contact enrichment, write bare job rows to sheet")
    args = parser.parse_args()
    run(limit=args.limit, no_drafts=args.no_drafts, no_enrich=args.no_enrich)
