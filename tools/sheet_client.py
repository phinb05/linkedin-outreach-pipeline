"""Google Sheet client with dynamic column mapping.

Reads row 1 of the target sheet at init to build a {header_lower -> col_index} map.
Only writes pipeline fields whose names match an existing header.
Dedup via the `job_id` column if present.
"""
from __future__ import annotations

import json
import os
from functools import lru_cache
from typing import Any

import gspread
from google.oauth2.credentials import Credentials

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/gmail.modify",
]

# Aliases for fields that the user's sheet may label differently.
FIELD_ALIASES = {
    "job_id": ["job_id", "jobid", "id", "linkedin job id"],
    "scraped_at": ["scraped_at", "scraped at", "date scraped", "timestamp"],
    "title": ["title", "job title", "position", "role"],
    "company": ["company", "company name", "employer"],
    "company_linkedin": ["company_linkedin", "company url", "company linkedin"],
    "company_industry": ["company_industry", "industry"],
    "location": ["location", "city"],
    "remote": ["remote", "work type", "remote mode"],
    "job_type": ["job_type", "type", "employment type", "contract type"],
    "exp_level": ["exp_level", "experience", "experience level", "seniority"],
    "date_posted": ["date_posted", "posted", "posted at", "date posted"],
    "job_url": ["job_url", "url", "link", "job link"],
    "jd_snippet": ["jd_snippet", "description", "jd", "job description"],
    "recruiter_on_post": ["recruiter_on_post", "recruiter", "posted by"],
    "contact_name": ["contact_name", "name", "contact"],
    "contact_title": ["contact_title", "contact role"],
    "contact_email": ["contact_email", "email"],
    "contact_phone": ["contact_phone", "phone", "mobile"],
    "contact_linkedin": ["contact_linkedin", "linkedin"],
    "language": ["language", "lang"],
    "vibe_tone": ["vibe_tone", "tone", "vibe"],
    "draft_id": ["draft_id", "draft", "gmail draft id"],
    "draft_created_at": ["draft_created_at", "draft created"],
    "status": ["status", "state"],
    "notes": ["notes", "note", "comments"],
}


def _load_creds() -> Credentials:
    token_json = os.environ.get("GMAIL_TOKEN_JSON")
    if token_json:
        info = json.loads(token_json)
        return Credentials.from_authorized_user_info(info, SCOPES)
    token_path = "token.json"
    if os.path.exists(token_path):
        return Credentials.from_authorized_user_file(token_path, SCOPES)
    raise RuntimeError(
        "No OAuth token found. Run `python tools/gmail_draft.py --auth-init` first."
    )


@lru_cache(maxsize=1)
def _client() -> gspread.Client:
    creds = _load_creds()
    return gspread.authorize(creds)


class SheetClient:
    def __init__(self, sheet_id: str | None = None, worksheet_index: int = 0):
        self.sheet_id = sheet_id or os.environ.get("SHEET_ID")
        if not self.sheet_id:
            raise RuntimeError("SHEET_ID is not set")
        self.ws = _client().open_by_key(self.sheet_id).get_worksheet(worksheet_index)
        self._header_map = self._build_header_map()
        self._job_id_col = self._header_map.get("job_id")

    def _build_header_map(self) -> dict[str, int]:
        raw_headers = self.ws.row_values(1)
        headers_lower = [h.strip().lower() for h in raw_headers]
        mapping: dict[str, int] = {}
        for field, aliases in FIELD_ALIASES.items():
            for alias in aliases:
                if alias in headers_lower:
                    mapping[field] = headers_lower.index(alias)  # 0-based
                    break
        missing = [f for f in FIELD_ALIASES if f not in mapping]
        if missing:
            print(f"[sheet_client] no column match for fields: {missing}")
        self._num_cols = len(raw_headers)
        return mapping

    def is_seen(self, job_id: str) -> bool:
        if self._job_id_col is None or not job_id:
            return False
        col_values = self.ws.col_values(self._job_id_col + 1)  # 1-based
        return job_id in col_values[1:]  # skip header

    def append_row(self, fields: dict[str, Any]) -> None:
        row = [""] * self._num_cols
        for field, value in fields.items():
            col = self._header_map.get(field)
            if col is None:
                continue
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False, default=str)
            row[col] = str(value) if value is not None else ""
        self.ws.append_row(row, value_input_option="USER_ENTERED")


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    sc = SheetClient()
    print("header_map:", sc._header_map)
    print("num_cols:", sc._num_cols)
