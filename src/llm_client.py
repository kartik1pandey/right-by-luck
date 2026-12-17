"""One interface for any OpenAI-compatible provider (NVIDIA NIM by default, Ollama etc. as
fallback), with retries. Caching lives in generate.py (keyed by question_id)."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass

from openai import APIStatusError, OpenAI, RateLimitError, APIConnectionError, APITimeoutError

from data import ROOT, config


def _load_dotenv() -> None:
    """Read KEY=VALUE lines from right-by-luck/.env (gitignored) without overriding the env."""
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_dotenv()


@dataclass
class Completion:
    text: str
    prompt_tokens: int | None
    completion_tokens: int | None
    seconds: float
    finish_reason: str | None


class LLMClient:
    def __init__(self, base_url: str | None = None, api_key_env: str | None = None):
        cfg = config()["llm"]
        self.base_url = base_url or cfg["base_url"]
        key = os.environ.get(api_key_env or cfg["api_key_env"])
        if not key:
            raise RuntimeError(f"Set {api_key_env or cfg['api_key_env']} to call {self.base_url}")
        self.client = OpenAI(base_url=self.base_url, api_key=key, timeout=180, max_retries=0)
        self.cfg = cfg
        self._seed_ok: dict[str, bool] = {}

    def list_models(self) -> list[str]:
        return sorted(m.id for m in self.client.models.list().data)

    def complete(self, model: str, prompt: str, retries: int = 8) -> Completion:
        kwargs = dict(model=model, messages=[{"role": "user", "content": prompt}],
                      temperature=self.cfg["temperature"], max_tokens=self.cfg["max_tokens"])
        if self.cfg.get("extra_body"):
            kwargs["extra_body"] = self.cfg["extra_body"]
        if self._seed_ok.get(model, True):
            kwargs["seed"] = self.cfg["seed"]
        delay = 5.0
        for attempt in range(retries):
            t0 = time.perf_counter()
            try:
                r = self.client.chat.completions.create(**kwargs)
                u = r.usage
                return Completion(text=r.choices[0].message.content or "",
                                  prompt_tokens=getattr(u, "prompt_tokens", None),
                                  completion_tokens=getattr(u, "completion_tokens", None),
                                  seconds=time.perf_counter() - t0,
                                  finish_reason=r.choices[0].finish_reason)
            except APIStatusError as e:
                if e.status_code in (400, 422) and "seed" in kwargs and "seed" in str(e).lower():
                    self._seed_ok[model] = False   # provider rejects seed: drop it, retry now
                    kwargs.pop("seed")
                    continue
                if e.status_code not in (429, 500, 502, 503, 504) or attempt == retries - 1:
                    raise
            except (RateLimitError, APIConnectionError, APITimeoutError):
                if attempt == retries - 1:
                    raise
            time.sleep(delay)
            delay = min(delay * 2, 120)
        raise RuntimeError("unreachable")
