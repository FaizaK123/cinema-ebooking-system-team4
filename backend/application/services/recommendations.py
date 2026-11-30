"""Use case: movie recommendations for the signed-in customer.

This layer gathers the customer's data from the database, turns it into an anonymous
ProfileSummary, and asks the Recommendation Service for suggestions. It also checks the
service's answer and saves it, so the AI is only asked again when the customer's taste changes.
"""
from backend.application.services.results import ServiceResult
from backend.data_access.db import db_transaction, get_db_connection
from backend.data_access.repositories import (
    FavoriteRepository,
    MovieRepository,
    RecommendationRepository,
)
from backend.infrastructure import config
from backend.recommendation_service import (
    CandidateMovie,
    ProfileSummary,
    Recommendation,
    RecommendationUnavailable,
    get_engine,
)

MAX_REASON_CHARS = 200


def get_recommendations(user, refresh=False):
    limit = config.RECOMMENDATION_COUNT
    conn = get_db_connection()
    try:
        saved = [] if refresh else RecommendationRepository.list_saved(conn, user.id)
        if saved:
            return ServiceResult({"source": "saved", "rows": saved})
        profile = build_profile_summary(conn, user.id)
    finally:
        conn.close()

    try:
        recommendations = clean_recommendations(get_engine().recommend(profile, limit), profile, limit)
    except RecommendationUnavailable as error:
        print(f"[recommendations] AI recommendations unavailable: {error}")
        return ServiceResult({"error": "Recommendations aren't available right now. Please try again later."}, 503)

    if recommendations:
        with db_transaction() as conn:
            RecommendationRepository.replace(conn, user.id, recommendations)

    conn = get_db_connection()
    try:
        movies = {row["id"]: row for row in MovieRepository.search(conn)}
    finally:
        conn.close()
    rows = [
        {**dict(movies[rec.movie_id]), "rec_score": rec.score, "reason": rec.reason}
        for rec in recommendations if rec.movie_id in movies
    ]
    return ServiceResult({"source": "ai", "rows": rows})


def build_profile_summary(conn, customer_id):
    """Everything the Recommendation Service gets to see, with no personal identifiers in it."""
    split = MovieRepository._split_genres
    favorites = FavoriteRepository.list_movies(conn, customer_id)
    favorite_ids = {row["id"] for row in favorites}
    popularity = RecommendationRepository.popularity(conn)
    candidates = tuple(
        CandidateMovie(
            movie_id=row["id"],
            title=row["title"],
            genres=tuple(split(row["genre"])),
            rating=row["rating"] or "",
            now_showing=row["status"] == "CURRENTLY_RUNNING",
            description=row["description"] or "",
            favorites_count=popularity.get(row["id"], (0, 0))[0],
            tickets_sold=popularity.get(row["id"], (0, 0))[1],
        )
        for row in MovieRepository.search(conn)
        if row["id"] not in favorite_ids  # don't recommend what they already favorited
    )
    return ProfileSummary(
        favorite_genres=tuple(FavoriteRepository.list_genres(conn, customer_id)),
        liked_titles=tuple((row["title"], tuple(split(row["genre"]))) for row in favorites),
        candidates=candidates,
    )


def clean_recommendations(recommendations, profile, limit):
    """Keep only valid picks: real candidate ids, no duplicates, score in 0..1, short non-empty reason."""
    candidate_ids = {movie.movie_id for movie in profile.candidates}
    cleaned, seen = [], set()
    for rec in recommendations:
        if rec.movie_id not in candidate_ids or rec.movie_id in seen:
            continue
        seen.add(rec.movie_id)
        reason = " ".join((rec.reason or "").split())[:MAX_REASON_CHARS] or "Picked for you."
        cleaned.append(Recommendation(rec.movie_id, round(min(max(float(rec.score), 0.0), 1.0), 3), reason))
    cleaned.sort(key=lambda rec: -rec.score)
    return cleaned[:limit]
