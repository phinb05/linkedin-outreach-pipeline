"""Modal deployment for the LinkedIn job apply pipeline.

Secret: linkedin-job-apply-secrets (contains every env var from .env.example).
Schedule: 09:00 Asia/Ho_Chi_Minh daily = 02:00 UTC.
"""
from __future__ import annotations

import os
import sys

import modal

APP_NAME = "linkedin-job-apply"
SECRET_NAME = "linkedin-job-apply-secrets"

image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install_from_requirements("requirements.txt")
    .add_local_dir("tools", remote_path="/app/tools")
    .add_local_dir("config", remote_path="/app/config")
    .add_local_dir("workflows", remote_path="/app/workflows")
    .add_local_file("Resume_Phi_Nguyen.pdf", remote_path="/app/Resume_Phi_Nguyen.pdf")
)

app = modal.App(APP_NAME, image=image)


@app.function(
    secrets=[modal.Secret.from_name(SECRET_NAME)],
    schedule=modal.Cron("0 2 * * *"),
    timeout=60 * 60,
)
def run_daily():
    os.chdir("/app")
    sys.path.insert(0, "/app")
    os.makedirs(".tmp", exist_ok=True)
    from tools.pipeline import run
    summary = run(limit=None, no_drafts=False)
    return summary


@app.local_entrypoint()
def main(limit: int = 5, no_drafts: bool = False):
    """Manual test: `modal run tools/modal_linkedin_job_apply.py --limit 3 --no-drafts`"""
    os.chdir("/app")
    sys.path.insert(0, "/app")
    os.makedirs(".tmp", exist_ok=True)
    from tools.pipeline import run
    summary = run(limit=limit, no_drafts=no_drafts)
    print(summary)
