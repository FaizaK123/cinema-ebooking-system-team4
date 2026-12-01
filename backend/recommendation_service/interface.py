"""The Recommendation Service's public interface.

The rest of the system talks to the service only through these types:

    engine.recommend(profile: ProfileSummary, limit: int) -> list[Recommendation]

ProfileSummary is deliberately anonymous. It holds a summary of one moviegoer's taste
(favorite genres and the titles they marked as favorites) plus aggregated, system-wide
popularity counts. It has no field for a name, email, phone number, user id, payment data or
order record, so none of those can reach an engine, including an external AI service.
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass(frozen=True)
class CandidateMovie:
    """A movie the engine may recommend, with public catalog info and aggregated popularity."""
    movie_id: int
    title: str
    genres: tuple
    rating: str
    now_showing: bool
    description: str = ""
    favorites_count: int = 0   # how many customers in total favorited it
    tickets_sold: int = 0      # how many tickets in total were sold for it


@dataclass(frozen=True)
class ProfileSummary:
    """Non-identifiable summary of one moviegoer's taste, plus the movies to choose from."""
    favorite_genres: tuple = ()      # genres the user picked on their profile
    liked_titles: tuple = ()         # (title, genres) pairs of movies the user favorited
    candidates: tuple = field(default_factory=tuple)  # CandidateMovie objects (favorites excluded)

    @property
    def has_taste_signal(self):
        return bool(self.favorite_genres or self.liked_titles)


@dataclass(frozen=True)
class Recommendation:
    movie_id: int
    score: float   # 0..1, higher is a better match
    reason: str    # one short sentence shown to the user


class RecommendationUnavailable(Exception):
    """An engine couldn't produce recommendations (network error, bad key, refusal...)."""


class RecommendationEngine(ABC):
    """Every recommendation engine implements this one method."""

    #: Short name reported to the frontend, e.g. "ai".
    source = "unknown"

    @abstractmethod
    def recommend(self, profile: ProfileSummary, limit: int) -> list:
        """Return up to `limit` Recommendation objects, best first.

        Raises RecommendationUnavailable if no recommendations can be produced.
        """
