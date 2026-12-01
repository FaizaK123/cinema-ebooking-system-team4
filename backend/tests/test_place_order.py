"""Test cases: Use Case 10, Place the Order (POST /api/booking/pay).

Covers what the order must save, seat booking, double-booking, failed payments, database failures
rolling back, and repeated Pay requests.
"""
import sqlite3
from datetime import date
from unittest import mock

from backend.data_access.db import get_db_connection
from backend.data_access.repositories import OrderRepository
from backend.infrastructure.payment_gateway import PaymentGateway
from backend.tests.helpers import ApiTestCase, make_customer

GOOD_CARD = {
    "cardholderName": "Test Customer", "number": "4242424242424242",
    "expiration": f"{date.today().year + 3}-12", "cvv": "123",
}
DECLINED_CARD = {**GOOD_CARD, "number": "4000000000000002"}
TICKETS = {"adult": 2, "child": 1, "senior": 0}


def table_counts():
    conn = get_db_connection()
    try:
        return {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("bookings", "tickets", "payments")}
    finally:
        conn.close()


def seat_rows(show_id, seat_ids):
    conn = get_db_connection()
    try:
        rows = conn.execute(
            f"SELECT seat_id, status, held_by, held_until FROM show_seats WHERE show_id = ? "
            f"AND seat_id IN ({','.join('?' * len(seat_ids))})",
            (show_id, *seat_ids),
        ).fetchall()
        return {row["seat_id"]: dict(row) for row in rows}
    finally:
        conn.close()


class PlaceOrderTests(ApiTestCase):
    customers = {}

    def setUp(self):
        super().setUp()
        self.show = self.upcoming_show(5)
        self.show_id = self.show["showId"]

    def customer(self, email, phone):
        """(customer id, logged-in client). Each email is created once per test run."""
        if email not in PlaceOrderTests.customers:
            PlaceOrderTests.customers[email] = make_customer(email, phone)
        client = self.client()
        self.login(client, email)
        return PlaceOrderTests.customers[email], client

    def ready_to_pay(self, client, tickets=TICKETS):
        """Reserve seats, then confirm the order email, so the next step is Pay. Returns the seat ids."""
        seat_ids = self.free_seat_ids(client, self.show_id, sum(tickets.values()))
        held = client.post("/api/booking/seats",
                           json={"showId": self.show_id, "tickets": tickets, "seatIds": seat_ids})
        self.assertEqual(held.status_code, 200, held.get_json())
        self.assertEqual(client.post("/api/booking/email", json={}).status_code, 200)
        return seat_ids

    def pay(self, client, card=GOOD_CARD):
        return client.post("/api/booking/pay", json={"card": card})

    # ---- Booking persistence and seat booking

    def test_successful_order_saves_booking_tickets_and_payment(self):
        customer_id, client = self.customer("order-saved@example.com", "7065559701")
        seat_ids = self.ready_to_pay(client)

        response = self.pay(client)
        self.assertEqual(response.status_code, 200, response.get_json())
        booking_id = int(response.get_json()["order"]["orderNumber"].replace("CES-", ""))

        conn = get_db_connection()  # a fresh connection: the order is committed to the database file
        try:
            booking = conn.execute("SELECT * FROM bookings WHERE booking_id = ?", (booking_id,)).fetchone()
            tickets = conn.execute(
                "SELECT ss.show_id, ss.seat_id, tt.category, t.price_paid, tt.price FROM tickets t "
                "JOIN show_seats ss ON ss.show_seat_id = t.show_seat_id "
                "JOIN ticket_types tt ON tt.ticket_type_id = t.ticket_type_id WHERE t.booking_id = ?",
                (booking_id,),
            ).fetchall()
            payment = conn.execute("SELECT * FROM payments WHERE booking_id = ?", (booking_id,)).fetchone()
        finally:
            conn.close()

        self.assertEqual(booking["customer_id"], customer_id)
        self.assertEqual(booking["status"], "CONFIRMED")
        self.assertEqual(booking["total_amount"], response.get_json()["order"]["total"])
        self.assertEqual(len(tickets), 3)                                    # one ticket per seat
        self.assertEqual({row["show_id"] for row in tickets}, {self.show_id})  # the right showtime
        self.assertEqual(sorted(row["seat_id"] for row in tickets), sorted(seat_ids))
        self.assertEqual(sorted(row["category"] for row in tickets), ["ADULT", "ADULT", "CHILD"])
        for row in tickets:
            self.assertEqual(row["price_paid"], row["price"])
        self.assertEqual(payment["status"], "PAID")
        self.assertEqual(payment["amount"], booking["total_amount"])
        self.assertTrue(payment["provider_reference"].startswith("MOCK-"))

        for seat in seat_rows(self.show_id, seat_ids).values():  # BOOKED, hold information cleared
            self.assertEqual(seat["status"], "BOOKED")
            self.assertIsNone(seat["held_by"])
            self.assertIsNone(seat["held_until"])

    def test_booked_seats_stay_unavailable_to_a_new_session(self):
        _, client = self.customer("order-booked@example.com", "7065559702")
        seat_ids = self.ready_to_pay(client)
        self.assertEqual(self.pay(client).status_code, 200)

        stranger = self.client()
        statuses = {seat["seatId"]: seat["status"] for seat in self.seats_of(stranger, self.show_id)["seats"]}
        self.assertEqual({statuses[seat_id] for seat_id in seat_ids}, {"BOOKED"})
        grab = stranger.post("/api/booking/seats",
                             json={"showId": self.show_id, "tickets": {"adult": 1}, "seatIds": seat_ids[:1]})
        self.assertEqual(grab.status_code, 409)

    # ---- Double booking

    def test_two_customers_cannot_buy_the_same_seats(self):
        _, alice = self.customer("order-alice@example.com", "7065559703")
        bob_id, bob = self.customer("order-bob@example.com", "7065559704")
        seat_ids = self.ready_to_pay(alice)

        # Bob can't reserve Alice's held seats...
        grab = bob.post("/api/booking/seats",
                        json={"showId": self.show_id, "tickets": {"adult": 3}, "seatIds": seat_ids})
        self.assertEqual(grab.status_code, 409)

        # ...and can't pay for them even with a hand-made booking in his session.
        with bob.session_transaction() as session:
            session["hold_token"] = "bobs-own-token"
            session["booking"] = {"showId": self.show_id, "tickets": {"ADULT": 3}, "seatIds": sorted(seat_ids),
                                  "email": "order-bob@example.com"}
        before = table_counts()
        forged = self.pay(bob)
        self.assertEqual(forged.status_code, 409)
        self.assertEqual(table_counts(), before)

        self.assertEqual(self.pay(alice).status_code, 200)  # Alice still gets her seats
        conn = get_db_connection()
        try:
            bobs = conn.execute("SELECT COUNT(*) FROM bookings WHERE customer_id = ?", (bob_id,)).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(bobs, 0)

    def test_expired_hold_cannot_be_purchased(self):
        _, client = self.customer("order-expired@example.com", "7065559705")
        seat_ids = self.ready_to_pay(client)
        conn = get_db_connection()
        try:
            conn.execute("UPDATE show_seats SET held_until = '2000-01-01T00:00:00.000000Z' WHERE show_id = ? "
                         f"AND seat_id IN ({','.join('?' * len(seat_ids))})", (self.show_id, *seat_ids))
            conn.commit()
        finally:
            conn.close()

        before = table_counts()
        response = self.pay(client)
        self.assertEqual(response.status_code, 409)
        self.assertTrue(response.get_json()["expired"])
        self.assertEqual(table_counts(), before)
        self.assertNotIn("BOOKED", {seat["status"] for seat in seat_rows(self.show_id, seat_ids).values()})

    def test_invalid_selection_is_rejected(self):
        _, client = self.customer("order-invalid@example.com", "7065559706")
        self.ready_to_pay(client)
        with client.session_transaction() as session:  # 4 tickets but only 3 seats
            session["booking"] = {**session["booking"], "tickets": {"ADULT": 4}}
        before = table_counts()
        response = self.pay(client)
        self.assertEqual(response.status_code, 409)
        self.assertTrue(response.get_json()["noSelection"])
        self.assertEqual(table_counts(), before)

    # ---- Failed payments and database failures

    def test_declined_payment_saves_nothing_and_keeps_the_seats_held(self):
        _, client = self.customer("order-declined@example.com", "7065559707")
        seat_ids = self.ready_to_pay(client)
        before = table_counts()

        response = self.pay(client, DECLINED_CARD)
        self.assertEqual(response.status_code, 402)
        self.assertTrue(response.get_json()["paymentFailed"])
        self.assertEqual(table_counts(), before)  # no booking, tickets or payment
        self.assertEqual({seat["status"] for seat in seat_rows(self.show_id, seat_ids).values()}, {"HELD"})

        self.assertEqual(self.pay(client).status_code, 200)  # the customer can try another card

    def test_database_failure_rolls_back_and_charges_nothing(self):
        _, client = self.customer("order-dbfail@example.com", "7065559708")
        seat_ids = self.ready_to_pay(client)
        before = table_counts()

        calls = {"n": 0}
        real_add_ticket = OrderRepository.add_ticket

        def fail_on_second_ticket(*args):
            calls["n"] += 1
            if calls["n"] == 2:
                raise sqlite3.OperationalError("disk I/O error")
            return real_add_ticket(*args)

        with mock.patch.object(OrderRepository, "add_ticket", side_effect=fail_on_second_ticket), \
                mock.patch.object(PaymentGateway, "charge", wraps=PaymentGateway.charge) as charge:
            response = self.pay(client)
        self.assertEqual(response.status_code, 503)
        self.assertIn("not charged", response.get_json()["error"])
        charge.assert_not_called()
        self.assertEqual(table_counts(), before)  # the booking and first ticket were rolled back
        self.assertEqual({seat["status"] for seat in seat_rows(self.show_id, seat_ids).values()}, {"HELD"})

        self.assertEqual(self.pay(client).status_code, 200)  # the held seats can still be bought

    def test_failure_after_an_approved_charge_is_reported_honestly(self):
        _, client = self.customer("order-postcharge@example.com", "7065559709")
        seat_ids = self.ready_to_pay(client)
        before = table_counts()

        with mock.patch.object(OrderRepository, "add_payment", side_effect=sqlite3.OperationalError("disk full")):
            response = self.pay(client)
        self.assertEqual(response.status_code, 500)
        body = response.get_json()
        self.assertTrue(body["paymentReference"].startswith("MOCK-"))
        self.assertIn(body["paymentReference"], body["error"])
        self.assertNotIn("refund", body["error"].lower())  # the mock gateway can't refund, so don't claim one
        self.assertEqual(table_counts(), before)
        self.assertNotIn("BOOKED", {seat["status"] for seat in seat_rows(self.show_id, seat_ids).values()})

    # ---- Repeated requests

    def test_repeated_pay_requests_do_not_duplicate_the_order(self):
        _, client = self.customer("order-double@example.com", "7065559710")
        self.ready_to_pay(client)
        with client.session_transaction() as session:  # the cookie a double click sends twice
            before_pay = dict(session)
        before = table_counts()

        with mock.patch.object(PaymentGateway, "charge", wraps=PaymentGateway.charge) as charge:
            first = self.pay(client)
            with client.session_transaction() as session:  # second click, still carrying the old cookie
                session.clear()
                session.update(before_pay)
            second = self.pay(client)
            third = self.pay(client)  # a retry after the session was cleared

        self.assertEqual(first.status_code, 200, first.get_json())
        for repeat in (second, third):
            self.assertEqual(repeat.status_code, 200, repeat.get_json())
            self.assertTrue(repeat.get_json()["alreadyPaid"])
            self.assertEqual(repeat.get_json()["order"]["orderNumber"], first.get_json()["order"]["orderNumber"])
        self.assertEqual(charge.call_count, 1)
        after = table_counts()
        self.assertEqual(after["bookings"], before["bookings"] + 1)
        self.assertEqual(after["tickets"], before["tickets"] + 3)
        self.assertEqual(after["payments"], before["payments"] + 1)
