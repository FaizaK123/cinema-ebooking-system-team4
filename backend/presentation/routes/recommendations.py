"""HTTP endpoint for the Recommendation Service."""
from flask import Blueprint, request

from backend.application.services import recommendations as recommendation_service
from backend.infrastructure.security import current_user, login_required
from backend.presentation.presenters import recommendations_response

recommendations_bp = Blueprint("recommendations", __name__)


@recommendations_bp.get("/api/recommendations")
@login_required(role="CUSTOMER")
def get_recommendations():
    """Movies picked for the signed-in customer. ?refresh=1 asks the service again instead of using saved picks."""
    refresh = request.args.get("refresh") == "1"
    return recommendations_response(
        recommendation_service.get_recommendations(current_user(), refresh=refresh)
    )
