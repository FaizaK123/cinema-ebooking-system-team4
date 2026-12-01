"""CheckoutFacade: one entry point that runs the whole checkout.

The routes call `CheckoutFacade.checkout(user, data)` and don't need to know about seats, cards,
bookings or email. The facade runs these steps in order:

    1. validate seats     the showtime is upcoming, the email is confirmed, every seat is still held by this visitor
    2. choose the card    a saved card or a new, validated one
    3. update seats       HELD -> BOOKED
    4. save the booking   bookings row + one tickets row per seat
    5. process payment    charge the card, then record the payment
    6. save the card      only if the customer asked for it
    7. send the email     after the transaction has committed

Steps 1-6 share ONE database transaction. The charge (step 5) comes after the changes that can be
rolled back and just before the commit. If the card is declined, everything is rolled back and the
seats are HELD again, so the customer can try another card. A rolled-back booking never leaves a
payment without seats or seats without a payment. Email is sent last, so a mail failure can't undo a paid booking.

The collaborators (gateway, mailer, repositories) are passed in, so tests or a real payment
provider can replace them without changing this class.
"""
from backend.application.services import booking as booking_service
from backend.application.services.results import ServiceResult
from backend.data_access.db import db_transaction
from backend.data_access.repositories import (
    CardRepository,
    OrderRepository,
    SeatRepository,
    TicketTypeRepository,
)
from backend.infrastructure import booking_session, config
from backend.infrastructure.email_service import EmailService
from backend.infrastructure.payment_gateway import PaymentGateway
from backend.infrastructure.security import encrypt_card_number
from backend.infrastructure.timeutil import local_now, utc_now_iso
from backend.infrastructure.validators import validate_card, whole_number


class _CheckoutAborted(Exception):
    """Stops the checkout and rolls the transaction back. Carries the response to send to the customer."""

    def __init__(self, result, clear_booking=False):
        super().__init__()
        self.result = result
        self.clear_booking = clear_booking  # True when the booking in progress can't be continued


class CheckoutFacade:
    def __init__(self, gateway=PaymentGateway, mailer=EmailService, seats=SeatRepository,
                 orders=OrderRepository, cards=CardRepository, ticket_types=TicketTypeRepository):
        self._gateway = gateway
        self._mailer = mailer
        self._seats = seats
        self._orders = orders
        self._cards = cards
        self._ticket_types = ticket_types

    # ------------------------------------------------------------ the one public method

    def checkout(self, user, data):
        """Pay for the booking in progress. Returns a ServiceResult with the confirmed order, or an error."""
        data = data if isinstance(data, dict) else {}
        try:
            with db_transaction() as conn:
                conn.execute("BEGIN IMMEDIATE")  # nobody else can take these seats while we check and book them
                draft = self._validate_seats(conn)
                method = self._choose_payment_method(conn, user, data)

                summary = booking_service._selection_summary(conn, draft)
                subtotal, tax, total = booking_service._totals(summary["totalBeforeTax"])
                now = utc_now_iso()

                self._update_seats(conn, draft, now)
                booking_id = self._save_booking(conn, user, draft, summary, total)
                self._process_payment(conn, booking_id, total, method, now)
                self._save_card(conn, user, method, data)
        except _CheckoutAborted as stop:
            if stop.clear_booking:
                booking_session.clear_booking()
            return stop.result

        booking_session.clear_booking()
        order = booking_service._order_payload(
            f"CES-{booking_id:06d}", summary, subtotal, tax, total, method["label"]
        )
        emailed = self._send_confirmation(user, draft["email"], order)
        return ServiceResult({
            "message": "Payment successful. Your booking is confirmed!",
            "order": order,
            "email": draft["email"],
            "emailSent": emailed,
        })

    # ------------------------------------------------------------ steps

    def _validate_seats(self, conn):
        """Step 1: returns the booking in progress, or stops with the reason it can't be paid for."""
        draft, problem = booking_service._checkout_draft(conn)  # showtime upcoming + seats still held by this visitor
        if problem:
            raise _CheckoutAborted(problem)
        if not draft["email"]:
            raise _CheckoutAborted(booking_service._error(
                "Please confirm the email address for your order first.", 409, needsEmail=True))
        return draft

    def _choose_payment_method(self, conn, user, data):
        """Step 2: {'lastFour', 'label', 'newCard'} for the card the customer chose to pay with."""
        raw_id = data.get("cardId")
        card_id = whole_number(raw_id) if raw_id not in (None, "") else None
        if card_id is not None:
            saved = next((card for card in self._cards.list(conn, user.id) if card["id"] == card_id), None)
            if saved is None:
                raise _CheckoutAborted(booking_service._errors_result({"cardId": "That saved card wasn't found."}))
            today = local_now()
            if (saved["expYear"], saved["expMonth"]) < (today.year, today.month):
                raise _CheckoutAborted(booking_service._errors_result({"cardId": "That saved card has expired."}))
            return {"lastFour": saved["lastFour"], "label": f"{saved['brand']} ending in {saved['lastFour']}",
                    "newCard": None}

        card, errors = validate_card(data.get("card"))
        if errors:
            raise _CheckoutAborted(booking_service._errors_result(
                {f"card.{field}": message for field, message in errors.items()}))
        last_four = card["number"][-4:]
        return {"lastFour": last_four, "label": f"{card['brand']} ending in {last_four}", "newCard": card}

    def _update_seats(self, conn, draft, now):
        """Step 3: HELD -> BOOKED. Fails if any seat is no longer this visitor's unexpired hold."""
        token = booking_session.hold_token()
        if not self._seats.book(conn, draft["showId"], draft["seatIds"], token, now):
            raise _CheckoutAborted(
                booking_service._error(
                    "Your seat reservation expired before payment. You were not charged. "
                    "Please select your seats again.", 409, expired=True),
                clear_booking=True,
            )

    def _save_booking(self, conn, user, draft, summary, total):
        """Step 4: the bookings row and one tickets row per seat, with the price actually paid."""
        ticket_types = self._ticket_types.all(conn)
        show_seat_ids = self._seats.show_seat_ids(conn, draft["showId"], draft["seatIds"])
        booking_id = self._orders.create_booking(conn, user.id, total)
        categories = [t["type"] for t in summary["tickets"] for _ in range(t["quantity"])]
        for seat, category in zip(summary["seats"], categories):  # adults first, then children, then seniors
            self._orders.add_ticket(
                conn, booking_id, show_seat_ids[seat["seatId"]],
                ticket_types[category]["id"], ticket_types[category]["price"],
            )
        return booking_id

    def _process_payment(self, conn, booking_id, total, method, now):
        """Step 5: charge the card. A decline stops the checkout, which rolls steps 3-4 back."""
        charge = self._gateway.charge(round(total * 100), method["lastFour"])
        if not charge.approved:
            raise _CheckoutAborted(booking_service._error(charge.message, 402, paymentFailed=True))
        self._orders.add_payment(conn, booking_id, total, "PAID", now, charge.reference)

    def _save_card(self, conn, user, method, data):
        """Step 6: keep a new card for next time if the customer asked and there is room. Never stores the CVV."""
        card = method["newCard"]
        if card and data.get("saveCard") and self._cards.count(conn, user.id) < config.MAX_PAYMENT_CARDS:
            self._cards.add(conn, user.id, card, encrypt_card_number(card["number"]))

    def _send_confirmation(self, user, to_address, order):
        """Step 7: the receipt. Runs after the commit; a mail problem is reported but never undoes the booking."""
        try:
            return bool(self._mailer.send_order_confirmation(user.first_name, to_address, order))
        except Exception as error:
            print(f"[checkout] Order {order['orderNumber']} is booked but the email failed: {error}")
            return False
