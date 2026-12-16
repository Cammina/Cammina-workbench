"""Every setting the server reads, in one place.

Settings come from the environment (or a `.env` file the start script loads). Keys are
read here and passed only to the code that needs them. They are never logged, stored or
returned in a reply.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# Folders the workbench may save into. Anything else in the vault (scripts, tools,
# settings, the .github folder) can only be changed through GitHub by a person.
DEFAULT_WRITE_FOLDERS = (
    "00-inbox", "01-classified", "02-candidate-new", "03-promoted",
    "04-checks", "04-evidence-queue", "04-linguistic-review", "04-profile-cards", "04-tests",
    "05-design-guidance", "06-demographics", "07-events", "08-organisation-promises",
    "09-copy-test-runs", "10-research-needed", "11-standalone-tests",
    "_captures/message-bank",
)

# Single files outside those folders that the workbench writes.
DEFAULT_WRITE_FILES = (
    "_taxonomy/review-decisions.json",
    "_taxonomy/plain-english-examples.json",
    "_taxonomy/linguistic-markers-export.json",
    "_taxonomy/term-definitions.json",
    "_taxonomy/topic-overviews.json",
    "_taxonomy/evidence-groups.json",
    "_taxonomy/evidence-scan-list.json",
    "_taxonomy/outside-facts-list.json",
    "_taxonomy/evidence-verifications.json",
    "_taxonomy/context-words.json",
    "_taxonomy/house-styles.json",
)

DEFAULT_WRITE_EXTENSIONS = (".md", ".json")

# The names the workbench uses for models, mapped to the model the server calls.
# The Bedrock ids are filled in when Bedrock is set up (roadmap stage 3).
DEFAULT_MODELS: dict[str, str] = {}


def _list(value: str | None) -> tuple[str, ...]:
    return tuple(v.strip() for v in (value or "").split(",") if v.strip())


def _models(value: str | None) -> dict[str, str]:
    """`name=id,name=id`: the workbench's model name and the id the server calls."""
    out = {}
    for pair in _list(value):
        name, _, model_id = pair.partition("=")
        if name.strip() and model_id.strip():
            out[name.strip()] = model_id.strip()
    return out


@dataclass(frozen=True)
class Settings:
    # Sign-in. "access": Cloudflare Access, checked on every request (the server).
    # "local": one named person, and only from this computer (development).
    auth: str = "access"
    access_team: str = ""
    access_aud: str = ""
    local_user: str = ""
    origin: str = ""                                  # e.g. https://vault.cammina.dev
    save_allow: tuple[str, ...] = ()                  # emails that may save

    # The vault on GitHub.
    github_token: str = field(default="", repr=False)
    github_repo: str = "VanessaP71/Cammina-Vault"
    github_branch: str = "master"
    github_api: str = "https://api.github.com"
    head_cache_seconds: float = 5.0

    # What a save may touch.
    write_folders: tuple[str, ...] = DEFAULT_WRITE_FOLDERS
    write_files: tuple[str, ...] = DEFAULT_WRITE_FILES
    write_extensions: tuple[str, ...] = DEFAULT_WRITE_EXTENSIONS
    max_file_bytes: int = 2_000_000
    max_files_per_save: int = 300

    # Claude. "bedrock" in production, "anthropic" for local development, "demo" (local only)
    # for a canned reply when testing screens, "off" to disable.
    claude_engine: str = "off"
    aws_region: str = "eu-west-2"
    anthropic_api_key: str = field(default="", repr=False)
    models: dict[str, str] = field(default_factory=dict)
    max_tokens: int = 16_000
    daily_token_limit: int = 2_000_000                # per person, input + output

    # Records and the page.
    db_path: Path = Path("data/workbench.sqlite")
    page_path: Path | None = None                     # a file on disk; unset = read from the vault
    page_vault_path: str = "_tools/cammina-workbench.html"


def from_env(env: dict[str, str] | None = None) -> Settings:
    e = os.environ if env is None else env
    page = e.get("WORKBENCH_PAGE")
    return Settings(
        auth=(e.get("WORKBENCH_AUTH") or "access").strip().lower(),
        access_team=e.get("WORKBENCH_ACCESS_TEAM", ""),
        access_aud=e.get("WORKBENCH_ACCESS_AUD", ""),
        local_user=(e.get("WORKBENCH_LOCAL_USER") or "").strip().lower(),
        origin=(e.get("WORKBENCH_ORIGIN") or "").rstrip("/"),
        save_allow=tuple(x.lower() for x in _list(e.get("WORKBENCH_SAVE_ALLOW"))),
        github_token=e.get("GITHUB_TOKEN", ""),
        github_repo=e.get("WORKBENCH_GITHUB_REPO") or "VanessaP71/Cammina-Vault",
        github_branch=e.get("WORKBENCH_GITHUB_BRANCH") or "master",
        github_api=e.get("WORKBENCH_GITHUB_API") or "https://api.github.com",
        claude_engine=(e.get("WORKBENCH_CLAUDE_ENGINE") or "off").strip().lower(),
        aws_region=e.get("WORKBENCH_AWS_REGION") or "eu-west-2",
        anthropic_api_key=e.get("ANTHROPIC_API_KEY", ""),
        models=_models(e.get("WORKBENCH_MODELS")) or dict(DEFAULT_MODELS),
        max_tokens=int(e.get("WORKBENCH_MAX_TOKENS") or 16_000),
        daily_token_limit=int(e.get("WORKBENCH_DAILY_TOKEN_LIMIT") or 2_000_000),
        db_path=Path(e.get("WORKBENCH_DB") or "data/workbench.sqlite"),
        page_path=Path(page) if page else None,
        page_vault_path=e.get("WORKBENCH_PAGE_VAULT_PATH") or "_tools/cammina-workbench.html",
    )
