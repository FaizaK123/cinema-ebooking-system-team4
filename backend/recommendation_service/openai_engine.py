"""AI recommendation engine backed by OpenAI (Responses API). Used when OPENAI_API_KEY is set."""
import openai
import pydantic

from backend.recommendation_service.interface import RecommendationEngine, RecommendationUnavailable
from backend.recommendation_service.prompt import SYSTEM_PROMPT, Picks, build_prompt, to_recommendations


class OpenAIRecommendationEngine(RecommendationEngine):
    source = "ai"

    def __init__(self, api_key, model, timeout_seconds=45.0):
        self.model = model
        self.client = openai.OpenAI(api_key=api_key, timeout=timeout_seconds, max_retries=1)

    def recommend(self, profile, limit):
        if not profile.candidates:
            return []
        try:
            response = self.client.responses.parse(
                model=self.model,
                instructions=SYSTEM_PROMPT,
                input=build_prompt(profile, limit),
                text_format=Picks,                 # structured output: the answer must match Picks
                reasoning={"effort": "low"},       # a short ranking task, so keep it quick and cheap
                max_output_tokens=8000,
            )
        except openai.AuthenticationError as error:
            raise RecommendationUnavailable("The OPENAI_API_KEY was rejected.") from error
        except openai.RateLimitError as error:
            raise RecommendationUnavailable("The AI service is rate limiting requests (or the account has no credit).") from error
        except openai.APIStatusError as error:
            raise RecommendationUnavailable(f"The AI service returned HTTP {error.status_code}.") from error
        except openai.APIConnectionError as error:
            raise RecommendationUnavailable("Could not reach the AI service.") from error
        except pydantic.ValidationError as error:
            raise RecommendationUnavailable("The AI service returned an unexpected format.") from error

        print(f"[recommendations] OpenAI answered with model {response.model}")
        if response.output_parsed is None:  # refusal, or the answer was cut off
            raise RecommendationUnavailable(f"The AI service gave no answer (status: {response.status}).")
        return to_recommendations(response.output_parsed)
