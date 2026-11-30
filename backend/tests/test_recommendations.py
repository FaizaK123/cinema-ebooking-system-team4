"""Test cases: the Recommendation Service (interface, engines, privacy, saving) and its API endpoint."""
from datetime import date
from types import SimpleNamespace
from unittest import mock

from backend.application.services import recommendations as recommendation_service
from backend.data_access.db import get_db_connection
from backend.infrastructure import config
from backend.recommendation_service import (
    CandidateMovie,
    ProfileSummary,
    Recommendation,
    RecommendationEngine,
    RecommendationUnavailable,
)
from backend.recommendation_service.claude_engine import ClaudeRecommendationEngine
from backend.recommendation_service.openai_engine import OpenAIRecommendationEngine
from backend.recommendation_service.prompt import Pick as _Pick
from backend.recommendation_service.prompt import Picks as _Picks
from backend.recommendation_service.prompt import build_prompt
from backend.tests.helpers import ApiTestCase, make_customer


class FakeAIEngine(RecommendationEngine):
    """Stands in for the AI engine: returns fixed picks and counts how often it was asked."""
    source = "ai"

    def __init__(self, picks):
        self.picks = picks
        self.calls = []

    def recommend(self, profile, limit):
        self.calls.append(profile)
        return list(self.picks)


class FailingEngine(RecommendationEngine):
    source = "ai"

    def recommend(self, profile, limit):
        raise RecommendationUnavailable("AI is down")


class RecommendationApiTests(ApiTestCase):
    def customer(self, email, phone):
        make_customer(email, phone)
        client = self.client()
        self.login(client, email)
        return client

    def test_only_customers_get_recommendations(self):
        self.assertEqual(self.client().get("/api/recommendations").status_code, 401)
        self.assertEqual(self.admin_client().get("/api/recommendations").status_code, 403)

    def test_no_ai_key_means_no_recommendations(self):
        client = self.customer("rec-nokey@example.com", "7065559801")
        response = client.get("/api/recommendations")  # tests run with no AI key set
        self.assertEqual(response.status_code, 503)
        self.assertIn("aren't available", response.get_json()["error"])

    def test_ai_picks_are_cleaned_saved_and_refreshed_when_taste_changes(self):
        client = self.customer("rec-ai@example.com", "7065559802")
        dune, odyssey = self.movie_by_title("Dune: Part Two"), self.movie_by_title("The Odyssey")
        engine = FakeAIEngine([
            Recommendation(dune["id"], 1.7, "  You love   epic sci-fi.  "),   # score clamped, reason tidied
            Recommendation(dune["id"], 0.5, "Duplicate"),                    # duplicate dropped
            Recommendation(999999, 0.9, "Not a real movie"),                 # unknown id dropped
            Recommendation(odyssey["id"], 0.8, "A grand adventure."),
        ])
        with mock.patch.object(recommendation_service, "get_engine", return_value=engine):
            body = client.get("/api/recommendations").get_json()
            self.assertEqual(body["source"], "ai")
            self.assertEqual(body["movies"][0]["title"], "Dune: Part Two")
            self.assertEqual(body["movies"][0]["matchScore"], 1.0)
            self.assertEqual(body["movies"][0]["reason"], "You love epic sci-fi.")
            self.assertEqual(body["movies"][1]["title"], "The Odyssey")
            self.assertEqual(len(body["movies"]), 2)  # only the AI's valid picks, nothing added

            again = client.get("/api/recommendations").get_json()  # served from the database
            self.assertEqual(again["source"], "saved")
            self.assertEqual([m["id"] for m in again["movies"]][:2], [dune["id"], odyssey["id"]])
            self.assertEqual(len(engine.calls), 1)

            client.post("/api/profile/favorites", json={"movieId": odyssey["id"]})  # taste changed
            self.assertEqual(client.get("/api/recommendations").get_json()["source"], "ai")
            self.assertEqual(len(engine.calls), 2)
            self.assertNotIn(odyssey["id"], [movie.movie_id for movie in engine.calls[1].candidates])

            client.get("/api/recommendations?refresh=1")  # the refresh button asks again
            self.assertEqual(len(engine.calls), 3)

    def test_ai_failure_returns_an_error_and_saves_nothing(self):
        client = self.customer("rec-fail@example.com", "7065559803")
        with mock.patch.object(recommendation_service, "get_engine", return_value=FailingEngine()):
            response = client.get("/api/recommendations")
        self.assertEqual(response.status_code, 503)
        conn = get_db_connection()
        try:
            saved = conn.execute("SELECT COUNT(*) FROM recommendations r JOIN users u ON u.user_id = r.customer_id "
                                 "WHERE u.email = 'rec-fail@example.com'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(saved, 0)  # nothing saved, so the AI is asked again next time

    def test_profile_summary_contains_no_personal_data(self):
        user_id = make_customer("rec-private@example.com", "7065559804")
        client = self.client()
        self.login(client, "rec-private@example.com")
        client.post("/api/profile/favorites", json={"movieId": self.movie_by_title("Jaws")["id"]})
        card = client.post("/api/profile/cards", json={
            "cardholderName": "Test Customer", "number": "4111111111111111",
            "expiration": f"{date.today().year + 2}-12", "cvv": "123",
        })
        self.assertEqual(card.status_code, 201, card.get_json())

        conn = get_db_connection()
        try:
            profile = recommendation_service.build_profile_summary(conn, user_id)
        finally:
            conn.close()
        prompt = build_prompt(profile, 6)  # what both the OpenAI and Claude engines send
        for private in ("rec-private@example.com", "7065559804", "Test Customer", "4111",
                        "customer_id", "user_id", "email", "phone", "card", "booking"):
            self.assertNotIn(private, prompt)
        self.assertIn("Jaws", prompt)                  # taste summary is there
        self.assertIn('"favorited_by_customers"', prompt)  # aggregate counts only


class ClaudeEngineTests(ApiTestCase):
    PROFILE = ProfileSummary(
        favorite_genres=("Sci-Fi",),
        liked_titles=(("Dune: Part Two", ("Sci-Fi",)),),
        candidates=(CandidateMovie(11, "Dune: Part Three", ("Sci-Fi",), "PG-13", False, "Paul returns."),),
    )

    def engine_with_response(self, response):
        engine = ClaudeRecommendationEngine(api_key="test-key", model="claude-opus-5-5")
        engine.client = mock.Mock()
        engine.client.beta.messages.parse.return_value = response
        return engine

    def test_sends_the_summary_and_reads_structured_picks(self):
        picks = _Picks(recommendations=[_Pick(movie_id=11, score=0.9, reason="More of the Dune saga you love.")])
        engine = self.engine_with_response(SimpleNamespace(stop_reason="end_turn", parsed_output=picks))

        result = engine.recommend(self.PROFILE, 3)

        self.assertEqual(result, [Recommendation(11, 0.9, "More of the Dune saga you love.")])
        kwargs = engine.client.beta.messages.parse.call_args.kwargs
        self.assertEqual(kwargs["model"], "claude-opus-5-5")
        self.assertIs(kwargs["output_format"], _Picks)
        self.assertIn("Dune: Part Three", kwargs["messages"][0]["content"])

    def test_refusal_or_missing_output_is_reported_as_unavailable(self):
        engine = self.engine_with_response(SimpleNamespace(stop_reason="refusal", parsed_output=None))
        with self.assertRaises(RecommendationUnavailable):
            engine.recommend(self.PROFILE, 3)


class OpenAIEngineTests(ApiTestCase):
    PROFILE = ClaudeEngineTests.PROFILE

    def engine_with_response(self, response):
        engine = OpenAIRecommendationEngine(api_key="test-key", model="gpt-5.4-mini")
        engine.client = mock.Mock()
        engine.client.responses.parse.return_value = response
        return engine

    def test_sends_the_summary_and_reads_structured_picks(self):
        picks = _Picks(recommendations=[_Pick(movie_id=11, score=0.8, reason=" The Dune saga continues. ")])
        engine = self.engine_with_response(SimpleNamespace(status="completed", model="gpt-5.4-mini", output_parsed=picks))

        result = engine.recommend(self.PROFILE, 3)

        self.assertEqual(result, [Recommendation(11, 0.8, "The Dune saga continues.")])
        kwargs = engine.client.responses.parse.call_args.kwargs
        self.assertEqual(kwargs["model"], "gpt-5.4-mini")
        self.assertIs(kwargs["text_format"], _Picks)
        self.assertIn("Dune: Part Three", kwargs["input"])

    def test_refusal_or_missing_output_is_reported_as_unavailable(self):
        engine = self.engine_with_response(SimpleNamespace(status="incomplete", model="gpt-5.4-mini", output_parsed=None))
        with self.assertRaises(RecommendationUnavailable):
            engine.recommend(self.PROFILE, 3)

    def test_engine_is_chosen_by_which_key_is_set(self):
        import backend.recommendation_service as service
        with mock.patch.object(config, "OPENAI_API_KEY", "sk-test"), \
                mock.patch.object(config, "ANTHROPIC_API_KEY", "also-set"), \
                mock.patch.object(service, "_engine", None):
            self.assertIsInstance(service.get_engine(), OpenAIRecommendationEngine)
        with mock.patch.object(config, "ANTHROPIC_API_KEY", "claude-key"),                 mock.patch.object(service, "_engine", None):
            self.assertIsInstance(service.get_engine(), ClaudeRecommendationEngine)
        with mock.patch.object(service, "_engine", None):  # no keys during tests
            with self.assertRaises(RecommendationUnavailable):
                service.get_engine()
