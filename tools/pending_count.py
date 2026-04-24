"""Informational log of pending drafts. Does NOT gate pipeline."""
from __future__ import annotations

from tools.gmail_draft import count_pending_drafts


def log_pending() -> int:
    n = count_pending_drafts()
    print(f"[pending_count] {n} drafts currently labeled job-apply-pending")
    return n


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    log_pending()
