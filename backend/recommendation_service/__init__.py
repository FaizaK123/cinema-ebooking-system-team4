"""Recommendation Service: a separate component that uses AI to suggest movies to customers.

Interface (see interface.py):
    get_engine().recommend(ProfileSummary, limit) -> list[Recommendation]

Engines:
    OpenAIRecommendationEngine      used when OPENAI_API_KEY is set in backend/.env
    ClaudeRecommendationEngine      used when ANTHROPIC_API_KEY is set instead

With no key, get_engine() raises RecommendationUnavailable: recommendations always come from AI.

Only summarized, non-identifiable data crosses this interface (the project rules for external
services): taste summaries and aggregate counts, never personal or payment data.
"""
from backend.infrastructure import config
from backend.recommendation_service.interface import (
    CandidateMovie,
    ProfileSummary,
    Recommendation,
    RecommendationEngine,
    RecommendationUnavailable,
)

_engine = None


def get_engine():
    """The configured AI engine (created once). Raises RecommendationUnavailable if no AI key is set."""
    global _engine
    if _engine is None:
        if config.OPENAI_API_KEY:
            from backend.recommendation_service.openai_engine import OpenAIRecommendationEngine
            _engine = OpenAIRecommendationEngine(config.OPENAI_API_KEY, config.OPENAI_MODEL)
        elif config.ANTHROPIC_API_KEY:
            from backend.recommendation_service.claude_engine import ClaudeRecommendationEngine
            _engine = ClaudeRecommendationEngine(config.ANTHROPIC_API_KEY, config.RECOMMENDER_MODEL)
        else:
            raise RecommendationUnavailable("No AI key is set. Add OPENAI_API_KEY to backend/.env.")
    return _engine


__all__ = [
    "CandidateMovie",
    "ProfileSummary",
    "Recommendation",
    "RecommendationEngine",
    "RecommendationUnavailable",
    "get_engine",
]
