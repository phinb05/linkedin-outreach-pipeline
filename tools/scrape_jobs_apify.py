"""Scrape LinkedIn jobs via Apify harvestapi/linkedin-job-search.

Uses correct `jobTitles` field + array filters so LinkedIn filters server-side.
"""
from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timezone
from typing import Any

from apify_client import ApifyClient
from tenacity import retry, stop_after_attempt, wait_exponential

JOB_ID_RE = re.compile(r"/jobs/view/(\d+)")
WORLDWIDE_ALIASES = {"worldwide", "worldwide (remote)", "remote", ""}


def _title_blocked(title: str, blacklist: list[str] | None) -> bool:
    if not blacklist or not title:
        return False
    t = title.lower()
    for term in blacklist:
        if re.search(rf"\b{re.escape(term.lower())}\b", t):
            return True
    return False

WORKPLACE_MAP = {"remote": "remote", "hybrid": "hybrid", "on_site": "office"}
EMPTYPE_MAP = {
    "full_time": "full-time",
    "part_time": "part-time",
    "contract": "contract",
    "internship": "internship",
    "temporary": "temporary",
}
EXPLEVEL_MAP = {
    "internship": "internship",
    "entry_level": "entry",
    "associate": "associate",
    "mid_level": "mid-senior",
    "mid_senior": "mid-senior",
    "director": "director",
    "executive": "executive",
}
DATE_MAP = {"past_1h": "1h", "past_24h": "24h", "past_week": "week", "past_month": "month"}


def _parse_job_id(url: str) -> str | None:
    if not url:
        return None
    m = JOB_ID_RE.search(url)
    return m.group(1) if m else None


def _fallback_id(company: str, title: str, location: str) -> str:
    raw = f"{(company or '').strip().lower()}|{(title or '').strip().lower()}|{(location or '').strip().lower()}"
    return "hash_" + hashlib.sha1(raw.encode()).hexdigest()[:16]


def _parse_recruiter(item: dict[str, Any]) -> dict[str, str]:
    team = item.get("hiringTeam") or []
    if team and isinstance(team, list):
        r = team[0]
        return {"name": r.get("name") or "", "profile_url": r.get("linkedinUrl") or r.get("profileUrl") or ""}
    return {"name": "", "profile_url": ""}


def _normalize(item: dict[str, Any]) -> dict[str, Any]:
    company_raw = item.get("company") or {}
    if isinstance(company_raw, str):
        company_name = company_raw
        company_linkedin = ""
        company_industry = ""
        company_location = ""
        company_description = ""
    else:
        company_name = company_raw.get("name") or ""
        company_linkedin = company_raw.get("linkedinUrl") or company_raw.get("url") or ""
        industries_raw = company_raw.get("industries") or company_raw.get("industry") or []
        if isinstance(industries_raw, list):
            company_industry = ", ".join(i.get("name", "") for i in industries_raw if isinstance(i, dict) and i.get("name"))
        else:
            company_industry = industries_raw or ""
        locs_raw = company_raw.get("locations") or company_raw.get("location") or []
        if isinstance(locs_raw, list):
            company_location = locs_raw[0] if locs_raw and isinstance(locs_raw[0], str) else ""
        else:
            company_location = locs_raw or ""
        company_description = company_raw.get("description") or ""

    url = item.get("url") or item.get("jobUrl") or item.get("link") or item.get("linkedinUrl") or ""
    loc_raw = item.get("location") or ""
    if isinstance(loc_raw, dict):
        loc_str = (
            loc_raw.get("text")
            or loc_raw.get("linkedinText")
            or (loc_raw.get("parsed") or {}).get("text")
            or ""
        )
    else:
        loc_str = loc_raw
    job_id = _parse_job_id(url) or _fallback_id(company_name, item.get("title", ""), loc_str)

    return {
        "job_id": job_id,
        "title": item.get("title") or "",
        "company": company_name,
        "company_linkedin": company_linkedin,
        "company_description": company_description,
        "company_industry": company_industry,
        "company_hq_country": company_location,
        "location": loc_str,
        "remote": item.get("workplaceType") or "",
        "job_type": item.get("employmentType") or "",
        "exp_level": item.get("experienceLevel") or "",
        "date_posted": item.get("postedDate") or item.get("postedAt") or "",
        "job_url": url,
        "jd_full_text": item.get("description") or item.get("descriptionText") or "",
        "recruiter_on_post": _parse_recruiter(item),
        "scraped_at": datetime.now(timezone.utc).isoformat(),
        "_raw": item,
    }


@retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=2, min=4, max=30))
def _run_actor(client: ApifyClient, actor_id: str, run_input: dict) -> list[dict]:
    run = client.actor(actor_id).call(run_input=run_input)
    if not run or "defaultDatasetId" not in run:
        raise RuntimeError(f"Actor {actor_id} returned no dataset")
    return list(client.dataset(run["defaultDatasetId"]).iterate_items())


def _scrape_run(
    client: ApifyClient,
    actor_id: str,
    keywords: list[str],
    locations: list[str],
    remote_modes: list[str] | None,
    experience_levels: list[str] | None,
    job_types: list[str] | None,
    date_posted: str,
    max_results: int,
    title_blacklist: list[str] | None,
    seen_ids: set[str],
) -> list[dict[str, Any]]:
    workplace = [WORKPLACE_MAP[m] for m in (remote_modes or []) if m in WORKPLACE_MAP]
    emptype = [EMPTYPE_MAP[t] for t in (job_types or []) if t in EMPTYPE_MAP]
    explevel = [EXPLEVEL_MAP[e] for e in (experience_levels or []) if e in EXPLEVEL_MAP]
    posted = DATE_MAP.get(date_posted, "week")

    per_location_cap = max(1, max_results // max(1, len(locations)))
    out: list[dict[str, Any]] = []
    blocked = 0

    for loc in locations:
        is_worldwide = loc.lower().strip() in WORLDWIDE_ALIASES
        run_input: dict[str, Any] = {
            "jobTitles": keywords,
            "maxItems": per_location_cap,
            "postedLimit": posted,
            "sortBy": "date",
        }
        if not is_worldwide:
            run_input["locations"] = [loc]
        if workplace:
            run_input["workplaceType"] = workplace
        if emptype:
            run_input["employmentType"] = emptype
        if explevel:
            run_input["experienceLevel"] = explevel

        try:
            items = _run_actor(client, actor_id, run_input)
        except Exception as e:
            print(f"[scrape_jobs] actor failed for loc={loc}: {e}")
            continue

        for item in items:
            norm = _normalize(item)
            if norm["job_id"] in seen_ids:
                continue
            if _title_blocked(norm["title"], title_blacklist):
                blocked += 1
                continue
            seen_ids.add(norm["job_id"])
            out.append(norm)
            if len(out) >= max_results:
                break
        if len(out) >= max_results:
            break

    if blocked:
        print(f"[scrape_jobs] title_blacklist dropped {blocked} jobs")
    return out


def scrape_jobs_multi(
    runs: list[dict[str, Any]],
    keywords: list[str],
    experience_levels: list[str] | None = None,
    job_types: list[str] | None = None,
    date_posted: str = "past_week",
    title_blacklist: list[str] | None = None,
) -> list[dict[str, Any]]:
    token = os.environ.get("APIFY_TOKEN")
    if not token:
        raise RuntimeError("APIFY_TOKEN is not set")
    actor_id = os.environ.get("APIFY_JOBS_ACTOR", "harvestapi/linkedin-job-search")
    client = ApifyClient(token)

    seen_ids: set[str] = set()
    all_jobs: list[dict[str, Any]] = []
    for spec in runs:
        name = spec.get("name", "run")
        got = _scrape_run(
            client=client,
            actor_id=actor_id,
            keywords=keywords,
            locations=spec.get("locations") or [],
            remote_modes=spec.get("remote_modes"),
            experience_levels=experience_levels,
            job_types=job_types,
            date_posted=date_posted,
            max_results=int(spec.get("max_results", 10)),
            title_blacklist=title_blacklist,
            seen_ids=seen_ids,
        )
        print(f"[scrape_jobs] run={name} returned {len(got)} jobs")
        all_jobs.extend(got)
    return all_jobs


def scrape_jobs(
    keywords: list[str],
    locations: list[str],
    date_posted: str = "past_week",
    experience_levels: list[str] | None = None,
    job_types: list[str] | None = None,
    remote_modes: list[str] | None = None,
    max_results_per_run: int = 50,
    title_blacklist: list[str] | None = None,
) -> list[dict[str, Any]]:
    token = os.environ.get("APIFY_TOKEN")
    if not token:
        raise RuntimeError("APIFY_TOKEN is not set")
    actor_id = os.environ.get("APIFY_JOBS_ACTOR", "harvestapi/linkedin-job-search")
    client = ApifyClient(token)
    seen_ids: set[str] = set()
    return _scrape_run(
        client=client,
        actor_id=actor_id,
        keywords=keywords,
        locations=locations,
        remote_modes=remote_modes,
        experience_levels=experience_levels,
        job_types=job_types,
        date_posted=date_posted,
        max_results=max_results_per_run,
        title_blacklist=title_blacklist,
        seen_ids=seen_ids,
    )


if __name__ == "__main__":
    import json
    import yaml
    from dotenv import load_dotenv

    load_dotenv()
    with open("config/filters.yaml", "r", encoding="utf-8") as f:
        filters = yaml.safe_load(f)
    jobs = scrape_jobs_multi(
        runs=filters.get("runs") or [],
        keywords=filters["keywords"],
        experience_levels=filters.get("experience_levels"),
        job_types=filters.get("job_types"),
        date_posted=filters.get("date_posted", "past_week"),
        title_blacklist=filters.get("title_blacklist"),
    )
    print(f"Got {len(jobs)} jobs")
    print(json.dumps(jobs[:3], indent=2, default=str))
