"""Mock payment gateway. Stands in for a real processor (Stripe, etc.); no money moves.

The service layer only calls PaymentGateway.charge(), so a real provider can replace this file later.
Test behaviour: a card whose number ends in 0002 is declined, every other card is approved.
"""
import secrets
from dataclasses import dataclass

DECLINE_SUFFIX = "0002"


@dataclass
class ChargeResult:
    approved: bool
    reference: str = None
    message: str = None


class PaymentGateway:
    @staticmethod
    def charge(amount_cents, last_four):
        if amount_cents <= 0:
            return ChargeResult(False, message="The order total must be more than $0.00.")
        if last_four == DECLINE_SUFFIX:
            return ChargeResult(False, message="Your card was declined. Please try a different card.")
        return ChargeResult(True, reference="MOCK-" + secrets.token_hex(8).upper())
