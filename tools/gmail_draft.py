"""Gmail draft creation with CV attachment and pending label.

Supports dual-path OAuth: env vars (Modal) or local files (dev).
Run once locally with `python tools/gmail_draft.py --auth-init` to generate token.json.
"""
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
from email.message import EmailMessage
from functools import lru_cache
from typing import Any

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/spreadsheets",
]


def _load_creds() -> Credentials:
    token_json = os.environ.get("GMAIL_TOKEN_JSON")
    if token_json:
        info = json.loads(token_json)
        creds = Credentials.from_authorized_user_info(info, SCOPES)
    else:
        token_path = "token.json"
        if not os.path.exists(token_path):
            raise RuntimeError(
                "No token.json found. Run `python tools/gmail_draft.py --auth-init` first."
            )
        creds = Credentials.from_authorized_user_file(token_path, SCOPES)

    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    return creds


def auth_init() -> None:
    """One-time OAuth flow. Produces token.json in cwd."""
    cred_env = os.environ.get("GMAIL_CREDENTIALS_JSON")
    if cred_env:
        client_config = json.loads(cred_env)
        flow = InstalledAppFlow.from_client_config(client_config, SCOPES)
    else:
        cred_path = "credentials.json"
        if not os.path.exists(cred_path):
            raise RuntimeError(
                "credentials.json not found. Download OAuth desktop client from Google Cloud Console."
            )
        flow = InstalledAppFlow.from_client_secrets_file(cred_path, SCOPES)
    creds = flow.run_local_server(port=0)
    with open("token.json", "w", encoding="utf-8") as f:
        f.write(creds.to_json())
    print("token.json written. Paste its contents into GMAIL_TOKEN_JSON secret for Modal.")


@lru_cache(maxsize=1)
def _service():
    return build("gmail", "v1", credentials=_load_creds(), cache_discovery=False)


@lru_cache(maxsize=1)
def _get_or_create_label(label_name: str) -> str:
    svc = _service()
    labels = svc.users().labels().list(userId="me").execute().get("labels", [])
    for lbl in labels:
        if lbl["name"].lower() == label_name.lower():
            return lbl["id"]
    created = (
        svc.users()
        .labels()
        .create(
            userId="me",
            body={
                "name": label_name,
                "labelListVisibility": "labelShow",
                "messageListVisibility": "show",
            },
        )
        .execute()
    )
    return created["id"]


def count_pending_drafts(label_name: str | None = None) -> int:
    label_name = label_name or os.environ.get("PENDING_LABEL", "job-apply-pending")
    svc = _service()
    try:
        label_id = _get_or_create_label(label_name)
    except HttpError:
        return 0
    results = svc.users().drafts().list(userId="me", maxResults=500).execute()
    drafts = results.get("drafts", [])
    count = 0
    for d in drafts:
        msg = svc.users().messages().get(userId="me", id=d["message"]["id"], format="minimal").execute()
        if label_id in msg.get("labelIds", []):
            count += 1
    return count


def _build_message(
    to_email: str,
    subject: str,
    body: str,
    cv_path: str | None,
    from_name: str,
    from_email: str,
) -> EmailMessage:
    msg = EmailMessage()
    msg["To"] = to_email
    msg["From"] = f"{from_name} <{from_email}>" if from_name else from_email
    msg["Subject"] = subject
    msg.set_content(body)

    if cv_path and os.path.exists(cv_path):
        ctype, encoding = mimetypes.guess_type(cv_path)
        if ctype is None or encoding is not None:
            ctype = "application/octet-stream"
        maintype, subtype = ctype.split("/", 1)
        with open(cv_path, "rb") as f:
            msg.add_attachment(
                f.read(),
                maintype=maintype,
                subtype=subtype,
                filename=os.path.basename(cv_path),
            )
    return msg


def create_draft(
    to_email: str,
    subject: str,
    body: str,
    cv_path: str | None = None,
    label_name: str | None = None,
) -> dict[str, Any]:
    if not to_email:
        raise ValueError("to_email is required")
    svc = _service()
    from_name = os.environ.get("SENDER_NAME", "")
    from_email = os.environ.get("SENDER_EMAIL", "")
    label_name = label_name or os.environ.get("PENDING_LABEL", "job-apply-pending")

    msg = _build_message(to_email, subject, body, cv_path, from_name, from_email)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()

    draft = (
        svc.users()
        .drafts()
        .create(userId="me", body={"message": {"raw": raw}})
        .execute()
    )

    label_id = _get_or_create_label(label_name)
    svc.users().messages().modify(
        userId="me",
        id=draft["message"]["id"],
        body={"addLabelIds": [label_id]},
    ).execute()

    return {"draft_id": draft["id"], "message_id": draft["message"]["id"]}


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("--auth-init", action="store_true", help="Run one-time OAuth flow")
    parser.add_argument("--count-pending", action="store_true")
    parser.add_argument("--test-draft", metavar="EMAIL")
    args = parser.parse_args()

    if args.auth_init:
        auth_init()
    elif args.count_pending:
        print("pending:", count_pending_drafts())
    elif args.test_draft:
        result = create_draft(
            to_email=args.test_draft,
            subject="Test draft from pipeline",
            body="This is a test draft.",
            cv_path=os.environ.get("CV_PDF_PATH"),
        )
        print(result)
