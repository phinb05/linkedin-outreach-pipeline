"""Enrich a company with top-N decision-maker contacts via Apify leads-finder.

Returns a list of normalized contact dicts. Never crashes on missing fields.
"""
from __future__ import annotations

import os
from typing import Any

from apify_client import ApifyClient
from tenacity import retry, stop_after_attempt, wait_exponential

SENIORITY_RANK = {
    "ceo": 100, "founder": 100, "co-founder": 95,
    "director": 80, "head of": 75, "vp": 85,
    "talent acquisition": 60, "hr manager": 60, "people": 55,
    "recruiter": 50,
}


def _score_title(title: str) -> int:
    if not title:
        return 0
    t = title.lower()
    return max((v for k, v in SENIORITY_RANK.items() if k in t), default=10)


def _normalize(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "contact_name": item.get("name") or item.get("fullName") or "",
        "contact_title": item.get("title") or item.get("jobTitle") or "",
        "contact_headline": item.get("headline") or "",
        "contact_about": item.get("about") or item.get("summary") or "",
        "contact_email": item.get("email") or item.get("workEmail") or "",
        "contact_phone": item.get("phone") or item.get("mobilePhone") or "",
        "contact_linkedin": item.get("linkedinUrl") or item.get("profileUrl") or "",
        "contact_location": item.get("location") or "",
        "_raw": item,
    }


@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=2, min=4, max=30))
def _run_actor(client: ApifyClient, actor_id: str, run_input: dict) -> list[dict]:
    run = client.actor(actor_id).call(run_input=run_input)
    if not run or "defaultDatasetId" not in run:
        return []
    return list(client.dataset(run["defaultDatasetId"]).iterate_items())


def enrich_company_contacts(
    company_name: str,
    company_linkedin_url: str = "",
    target_titles: list[str] | None = None,
    top_n: int = 3,
) -> list[dict[str, Any]]:
    token = os.environ.get("APIFY_TOKEN")
    if not token:
        raise RuntimeError("APIFY_TOKEN is not set")
    actor_id = os.environ.get("APIFY_CONTACTS_ACTOR", "code_crafter/leads-finder")

    client = ApifyClient(token)

    run_input: dict[str, Any] = {
        "company": company_name,
        "companyUrl": company_linkedin_url,
        "maxResults": max(top_n * 3, 10),
    }
    if target_titles:
        run_input["titles"] = target_titles

    try:
        items = _run_actor(client, actor_id, run_input)
    except Exception as e:
        print(f"[enrich_contacts] actor failed for {company_name}: {e}")
        return []

    normalized = [_normalize(i) for i in items if i]
    normalized = [c for c in normalized if c["contact_email"] or c["contact_linkedin"]]
    normalized.sort(key=lambda c: _score_title(c["contact_title"]), reverse=True)
    return normalized[:top_n]


if __name__ == "__main__":
    import json
    from dotenv import load_dotenv

    load_dotenv()
    contacts = enrich_company_contacts(
        company_name="Stavian Industrial Manufacturing",
        target_titles=["HR Manager", "CEO", "Director"],
        top_n=3,
    )
    print(json.dumps(contacts, indent=2, default=str))
