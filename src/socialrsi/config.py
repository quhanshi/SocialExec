"""Configuration schemas and YAML loading for SocialRSI experiments."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class ReasoningCondition(BaseModel):
    """API-level reasoning / thinking configuration for a single experimental condition."""

    name: str
    max_tokens: int = 4096
    temperature: float | None = None
    top_p: float | None = None
    reasoning_effort: str | None = None
    thinking_type: str | None = None  # e.g. "enabled", "disabled"
    extra_body: dict[str, Any] = Field(default_factory=dict)

    def build_client_kwargs(self) -> dict[str, Any]:
        """Convert condition into kwargs accepted by LLMClient.chat_completion."""
        kwargs: dict[str, Any] = {"max_tokens": self.max_tokens}
        if self.temperature is not None:
            kwargs["temperature"] = self.temperature
        if self.top_p is not None:
            kwargs["top_p"] = self.top_p
        if self.reasoning_effort is not None:
            kwargs["reasoning_effort"] = self.reasoning_effort

        eb = dict(self.extra_body)
        if self.thinking_type is not None:
            eb["thinking"] = {"type": self.thinking_type}
        if eb:
            kwargs["extra_body"] = eb
        return kwargs


class BenchmarkSpec(BaseModel):
    """Configuration for a benchmark run target."""

    benchmark: str  # "simpletom" | "avalon" | "tombench"
    prompt_mode: str = "baseline"
    tasks: list[str] = Field(default_factory=list)
    condition_names: list[str] | None = None
    limit: int | None = None
    seed: int = 42
    repeats: int = 1
    options: dict[str, Any] = Field(default_factory=dict)


class ExperimentConfig(BaseModel):
    """Top-level configuration for a Phase 1/2 evaluation run."""

    run_name: str
    description: str = ""
    concurrency: int = 8
    timeout_s: float = 120.0
    max_retries: int = 4
    retry_errors: bool = True
    conditions: list[ReasoningCondition]
    benchmarks: list[BenchmarkSpec]

    @classmethod
    def from_yaml(cls, path: Path | str) -> ExperimentConfig:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        return cls.model_validate(data)
