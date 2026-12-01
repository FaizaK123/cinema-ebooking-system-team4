"""Order history access control and receipt details."""
from unittest.mock import patch

from backend.tests.helpers import ApiTestCase, make_customer


class OrderHistoryTests(ApiTestCase):
    def test_customer_only_and_no_orders(self):
        self.assertEqual(self.client().get("/api/booking/history").status_code, 401)
        email = "history-empty@example.com"
        make_customer(email, "7065550801")
        client = self.client()
        self.login(client, email)
        self.assertEqual(client.get("/api/booking/history").get_json(), {"orders": []})

    def test_paid_order_visible_only_to_owner_and_email_contains_receipt(self):
        from backend.tests.test_booking import CheckoutTests

        # Use a real order with tickets/payment to verify the end-to-end history flow.
        email = "history-paid@example.com"
        make_customer(email, "7065550802")
        client = self.client()
        show = self.upcoming_show()
        seat_id = self.free_seat_ids(client, show["showId"], 1)[0]
        client.post("/api/booking/start", json={"showId": show["showId"],
                                                 "tickets": {"adult": 1}})
        client.post("/api/booking/seats", json={"showId": show["showId"],
                                                "tickets": {"adult": 1}, "seatIds": [seat_id]})
        self.login(client, email)
        client.get("/api/booking/order-summary")
        client.post("/api/booking/email", json={"email": email})
        with patch("backend.infrastructure.email_service.EmailService.send", return_value=True) as send:
            paid = client.post("/api/booking/pay", json={"card": CheckoutTests.GOOD_CARD})
        self.assertEqual(paid.status_code, 200, paid.get_json())
        history = client.get("/api/booking/history").get_json()["orders"]
        order = next(o for o in history if o["orderNumber"] == paid.get_json()["order"]["orderNumber"])
        self.assertEqual(len(order["ticketNumbers"]), 1)
        self.assertTrue(order["paymentReference"])
        self.assertIn(order["ticketNumbers"][0], send.call_args.args[2])

        other_email = "history-other@example.com"
        make_customer(other_email, "7065550803")
        other = self.client()
        self.login(other, other_email)
        self.assertEqual(other.get("/api/booking/history").get_json(), {"orders": []})
        booking_id = int(order["orderNumber"].split("-")[1])
        self.assertEqual(other.get(f"/api/booking/confirmation/{booking_id}").status_code, 404)
