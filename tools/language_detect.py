"""Pick email language from company HQ country / location string."""
from __future__ import annotations


def pick_language(company_hq_country: str, job_location: str = "") -> str:
    blob = f"{company_hq_country} {job_location}".lower()
    if any(k in blob for k in ("vietnam", "viet nam", "vn", "hanoi", "ho chi minh", "saigon", "da nang")):
        return "vi"
    return "en"
