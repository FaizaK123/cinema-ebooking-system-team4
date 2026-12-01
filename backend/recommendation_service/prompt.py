"""What every AI engine sends and expects back, shared so Claude and OpenAI get the same request.

Privacy: the request is built only from a ProfileSummary (see interface.py), so an AI service sees
genres, movie titles and aggregate popularity counts, never who the user is.
"""
import json

from pydantic import BaseModel

from backend.recommendation_service.interface import Recommendation

MAX_DESCRIPTION_CHARS = 300

SYSTEM_PROMPT = """You are the recommendation engine for a single movie theater's online booking site.

You receive an anonymous summary of one moviegoer's taste and the theater's list of candidate \
movies. Choose the candidates this moviegoer is most likely to want to see, best match first.

Rules:
- Only use movie_id values that appear in the candidate list, and use each at most once.
- score is your confidence from 0.0 to 1.0 that the moviegoer will like the movie.
- reason is one friendly sentence of at most 20 words, written to the moviegoer ("you"), \
explaining the match. Refer to their tastes or to similar favorites; do not invent facts \
about a movie beyond what the candidate list says.
- When two movies fit about equally well, prefer the one that is now showing, since it can be \
booked today.
- If the moviegoer has no stated taste yet, recommend well-rounded, popular choices."""


class Pick(BaseModel):
    movie_id: int
    score: float
    reason: str


class Picks(BaseModel):
    """The JSON shape the AI must answer with (enforced by structured outputs)."""
    recommendations: list[Pick]


def build_prompt(profile, limit):
    """The exact text sent to the AI. Built only from the anonymous ProfileSummary."""
    summary = {
        "moviegoer_taste": {
            "favorite_genres": list(profile.favorite_genres),
            "favorite_movies": [
                {"title": title, "genres": list(genres)} for title, genres in profile.liked_titles
            ],
        },
        "candidates": [
            {
                "movie_id": movie.movie_id,
                "title": movie.title,
                "genres": list(movie.genres),
                "rating": movie.rating,
                "status": "now showing" if movie.now_showing else "coming soon",
                "description": movie.description[:MAX_DESCRIPTION_CHARS],
                "favorited_by_customers": movie.favorites_count,
                "tickets_sold": movie.tickets_sold,
            }
            for movie in profile.candidates
        ],
    }
    return (
        f"Recommend up to {limit} movies from the candidates.\n\n"
        f"<summary>\n{json.dumps(summary, indent=2)}\n</summary>"
    )


def to_recommendations(picks):
    return [Recommendation(pick.movie_id, pick.score, pick.reason.strip()) for pick in picks.recommendations]
