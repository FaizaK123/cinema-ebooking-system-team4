"""AI recommendation engine backed by Claude (Anthropic API). Used when ANTHROPIC_API_KEY is set."""
import anthropic
import pydantic

from backend.recommendation_service.interface import RecommendationEngine, RecommendationUnavailable
from backend.recommendation_service.prompt import SYSTEM_PROMPT, Picks, build_prompt, to_recommendations


class ClaudeRecommendationEngine(RecommendationEngine):
    source = "ai"

    def __init__(self, api_key, model, timeout_seconds=45.0):
        self.model = model
        self.client = anthropic.Anthropic(api_key=api_key, timeout=timeout_seconds, max_retries=1)

    def recommend(self, profile, limit):
        if not profile.candidates:
            return []
        try:
            response = self.client.beta.messages.parse(
                model=self.model,
                max_tokens=8000,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": build_prompt(profile, limit)}],
                output_format=Picks,
                output_config={"effort": "low"},  # a short ranking task, so keep it quick and cheap
                # If the model declines, the API retries on a fallback model in the same call.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.AuthenticationError as error:
            raise RecommendationUnavailable("The ANTHROPIC_API_KEY was rejected.") from error
        except anthropic.RateLimitError as error:
            raise RecommendationUnavailable("The AI service is rate limiting requests.") from error
        except anthropic.APIStatusError as error:
            raise RecommendationUnavailable(f"The AI service returned HTTP {error.status_code}.") from error
        except anthropic.APIConnectionError as error:
            raise RecommendationUnavailable("Could not reach the AI service.") from error
        except pydantic.ValidationError as error:
            raise RecommendationUnavailable("The AI service returned an unexpected format.") from error

        if response.stop_reason == "refusal" or response.parsed_output is None:
            raise RecommendationUnavailable(f"The AI service gave no answer (stop reason: {response.stop_reason}).")
        return to_recommendations(response.parsed_output)
