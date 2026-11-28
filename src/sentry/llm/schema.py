"""F16 — the structured review schema, validated by pydantic."""
from __future__ import annotations

from pydantic import BaseModel, Field


class ReviewResult(BaseModel):
    summary: str = Field(description="One-paragraph summary of what the PR does")
    intent_match: str = Field(default="unknown",
                              description="matches | partly | mismatch | unknown — "
                                          "diff vs linked-issue intent")
    concerns: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0,
                              description="0..1 — how sure the reviewer is")
    unknowns: list[str] = Field(default_factory=list,
                                description="things the reviewer could not determine")
