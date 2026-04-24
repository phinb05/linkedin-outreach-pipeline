"""Generate personalized cold-outreach email via Claude Sonnet on OpenRouter.

Single call per (job, contact). Inputs: CV text, JD, company info, recipient profile.
Returns dict: {subject, body, language, vibe_tone}.
"""
from __future__ import annotations

import json
import os
from typing import Any

from openai import OpenAI
from tenacity import retry, stop_after_attempt, wait_exponential

SYSTEM_PROMPT = """You write cold-outreach job application emails targeting a specific decision-maker.

Output ONLY valid JSON: {"subject": "...", "body": "...", "language": "vi"|"en", "vibe_tone": "..."}

Rules:
- Language: match company HQ locale. VN company -> Vietnamese. Otherwise English.
- vibe_tone: infer from FOUR signals combined:
  1. JD language register (formal corporate vs casual startup)
  2. Company description + industry
  3. The recipient decision-maker's LinkedIn headline + about + seniority
  4. How the recipient's role relates to the job (CEO of small startup = direct founder-style; HR manager of corporate = formal)
  Pick: formal, friendly, direct, or hybrid like "formal+direct".
- Body: <180 words. Open by addressing the contact by name and acknowledging their specific role.
- Reference ONE specific JD detail and ONE CV detail that maps to it.
- Weave the portfolio link inline naturally (e.g. "you can see my recent n8n builds at <url>").
- Mirror the recipient's voice and seniority. Do NOT sound AI-generated or templated.
- Do NOT include a signature block, closing line like "Best regards, [name]", or contact info. A deterministic signature is appended post-LLM.
- Subject: specific, <70 chars, references the role and a concrete hook. Avoid "Application for..." cliches.
"""


def _client() -> OpenAI:
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY is not set")
    return OpenAI(
        api_key=key,
        base_url="https://openrouter.ai/api/v1",
        default_headers={
            "HTTP-Referer": "https://github.com/linkedin-job-apply",
            "X-Title": "LinkedIn Job Apply",
        },
    )


def _build_user_prompt(
    cv_text: str,
    job: dict[str, Any],
    contact: dict[str, Any],
    portfolio_url: str,
) -> str:
    return f"""=== CV (applicant) ===
{cv_text}

=== JOB POSTING ===
Title: {job.get('title', '')}
Company: {job.get('company', '')}
Company industry: {job.get('company_industry', '')}
Company HQ: {job.get('company_hq_country', '')}
Company description: {job.get('company_description', '')}
Location: {job.get('location', '')}
Work mode: {job.get('remote', '')}
Employment type: {job.get('job_type', '')}
Experience level: {job.get('exp_level', '')}
Full JD:
{job.get('jd_full_text', '')}

=== RECIPIENT DECISION-MAKER ===
Name: {contact.get('contact_name', '')}
Title: {contact.get('contact_title', '')}
LinkedIn headline: {contact.get('contact_headline', '')}
About: {contact.get('contact_about', '')}

=== APPLICANT PORTFOLIO ===
{portfolio_url}

Write the email now. Output JSON only."""


@retry(stop=stop_after_attempt(2), wait=wait_exponential(multiplier=2, min=2, max=10))
def generate_email(
    cv_text: str,
    job: dict[str, Any],
    contact: dict[str, Any],
    portfolio_url: str,
    model: str | None = None,
) -> dict[str, str]:
    client = _client()
    model = model or os.environ.get("OPENROUTER_MODEL", "anthropic/claude-sonnet-4.5")
    resp = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _build_user_prompt(cv_text, job, contact, portfolio_url)},
        ],
        temperature=0.7,
        response_format={"type": "json_object"},
    )
    raw = resp.choices[0].message.content or "{}"
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        data = json.loads(raw[start : end + 1]) if start >= 0 and end > start else {}
    return {
        "subject": str(data.get("subject", "")).strip(),
        "body": str(data.get("body", "")).strip(),
        "language": str(data.get("language", "en")).strip().lower()[:2],
        "vibe_tone": str(data.get("vibe_tone", "")).strip(),
    }


def append_signature(body: str, language: str) -> str:
    name = os.environ.get("SENDER_NAME", "")
    email = os.environ.get("SENDER_EMAIL", "")
    phone = os.environ.get("SENDER_PHONE", "")
    linkedin = os.environ.get("SENDER_LINKEDIN", "")
    portfolio = os.environ.get("PORTFOLIO_URL", "")
    if language == "vi":
        sig = (
            f"\n\nTrân trọng,\n{name}\n"
            f"Email: {email} | SĐT: {phone}\n"
            f"LinkedIn: {linkedin}\n"
            f"Portfolio: {portfolio}"
        )
    else:
        sig = (
            f"\n\nBest regards,\n{name}\n"
            f"Email: {email} | Phone: {phone}\n"
            f"LinkedIn: {linkedin}\n"
            f"Portfolio: {portfolio}"
        )
    return body.rstrip() + sig
