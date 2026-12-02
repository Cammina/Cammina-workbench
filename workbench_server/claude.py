"""Claude for the workbench, through Amazon Bedrock in London.

The browser never holds a key. It sends the server the same request it used to send to
Claude directly; the server checks it, sends it on, and returns Claude's reply unchanged.

Checks on every request:
- only approved models, by the names the workbench uses (`WORKBENCH_MODELS` maps each
  name to the id the server calls);
- only the request fields the workbench uses; anything else is refused, not passed on;
- no more than `WORKBENCH_MAX_TOKENS` per reply;
- each person has a daily token limit.

What is recorded: who, when, which model, how many tokens. Never the text.
"""

from __future__ import annotations

from typing import Any, Protocol

from workbench_server.config import Settings
from workbench_server.records import Records

ALLOWED_FIELDS = {"model", "max_tokens", "messages", "system", "temperature", "top_p", "top_k",
                  "stop_sequences", "output_config", "thinking"}

# Settings the workbench sends for Claude's own service (with its "server-side fallback" beta)
# that are not passed on: accepted from the page and dropped before the request leaves.
DROPPED_FIELDS = {"fallbacks"}


class ClaudeRefused(Exception):
    def __init__(self, message: str, status: int):
        super().__init__(message)
        self.status = status


class Engine(Protocol):
    name: str

    def create(self, model_id: str, body: dict[str, Any]) -> dict[str, Any]: ...


class BedrockEngine:
    """Claude through Amazon Bedrock. AWS credentials come from the server's own role or
    environment, never from a request."""

    name = "bedrock"

    def __init__(self, region: str):
        from anthropic import AnthropicBedrock
        self._client = AnthropicBedrock(aws_region=region)

    def create(self, model_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._client.messages.create(**{**body, "model": model_id}).model_dump(mode="json")


class AnthropicEngine:
    """Claude directly, for development on one machine before Bedrock is set up."""

    name = "anthropic"

    def __init__(self, api_key: str):
        from anthropic import Anthropic
        if not api_key:
            raise ValueError("WORKBENCH_CLAUDE_ENGINE=anthropic needs ANTHROPIC_API_KEY")
        self._client = Anthropic(api_key=api_key)

    def create(self, model_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._client.messages.create(**{**body, "model": model_id}).model_dump(mode="json")


class DemoEngine:
    """A canned reply, for trying the screens on one computer without calling any model."""

    name = "demo"

    def create(self, model_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return {"id": "msg_demo", "type": "message", "role": "assistant", "model": model_id,
                "content": [{"type": "text", "text": "Demo reply from the workbench server. No model was called."}],
                "stop_reason": "end_turn", "usage": {"input_tokens": 0, "output_tokens": 0}}


def engine_from_settings(settings: Settings) -> Engine | None:
    if settings.claude_engine == "demo":
        if settings.auth != "local":
            raise ValueError("WORKBENCH_CLAUDE_ENGINE=demo is for one computer only (WORKBENCH_AUTH=local)")
        return DemoEngine()
    if settings.claude_engine == "bedrock":
        return BedrockEngine(settings.aws_region)
    if settings.claude_engine == "anthropic":
        return AnthropicEngine(settings.anthropic_api_key)
    return None


class ClaudeRoute:
    def __init__(self, settings: Settings, engine: Engine | None, records: Records):
        self.settings, self.engine, self.records = settings, engine, records

    def ask(self, actor: str, body: Any) -> dict[str, Any]:
        if self.engine is None:
            raise ClaudeRefused("Claude is not switched on for this server.", 503)
        if not isinstance(body, dict):
            raise ClaudeRefused("The request must be a JSON object.", 400)
        body = {k: v for k, v in body.items() if k not in DROPPED_FIELDS}
        extra = sorted(set(body) - ALLOWED_FIELDS)
        if extra:
            raise ClaudeRefused(f"These request fields are not allowed: {', '.join(extra)}.", 400)
        name = body.get("model")
        model_id = self.settings.models.get(name) if isinstance(name, str) else None
        if not model_id:
            approved = ", ".join(sorted(self.settings.models)) or "none yet"
            raise ClaudeRefused(f"The model {name!r} is not approved. Approved: {approved}.", 400)
        max_tokens = body.get("max_tokens")
        if not isinstance(max_tokens, int) or max_tokens < 1 or max_tokens > self.settings.max_tokens:
            raise ClaudeRefused(f"max_tokens must be between 1 and {self.settings.max_tokens}.", 400)
        if not isinstance(body.get("messages"), list) or not body["messages"]:
            raise ClaudeRefused("The request has no messages.", 400)
        used = self.records.tokens_today(actor)
        if used >= self.settings.daily_token_limit:
            raise ClaudeRefused("You have reached today's Claude limit. It resets at midnight (UTC).", 429)

        try:
            reply = self.engine.create(model_id, body)
        except Exception as exc:                        # the provider's message can carry request details
            self.records.claude_call(actor, name, 0, 0, f"error:{type(exc).__name__}")
            raise ClaudeRefused(f"Claude could not answer ({type(exc).__name__}). Try again.", 502) from None
        usage = reply.get("usage") or {}
        self.records.claude_call(actor, name, usage.get("input_tokens") or 0, usage.get("output_tokens") or 0, "ok")
        return reply
