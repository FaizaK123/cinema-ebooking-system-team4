"""Sends account emails (confirmation, password reset, profile-change notices).

With SMTP settings in backend/.env, emails are really sent (e.g. through Gmail).
Without them, each email is saved as a text file in backend/instance/outbox/ and
printed to the terminal, so the app still works on a teammate's machine.
"""
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage

from backend.infrastructure import config


class EmailService:
    @staticmethod
    def send(to_address, subject, body):
        """Returns True if the email was delivered (or saved to the dev outbox)."""
        if not config.SMTP_HOST:
            return EmailService._save_to_outbox(to_address, subject, body)

        message = EmailMessage()
        message["From"] = f"Cinema E-Booking <{config.MAIL_FROM}>"
        message["To"] = to_address
        message["Subject"] = subject
        message.set_content(body)
        try:
            with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=15) as smtp:
                smtp.starttls(context=ssl.create_default_context())
                if config.SMTP_USERNAME:
                    smtp.login(config.SMTP_USERNAME, config.SMTP_PASSWORD)
                smtp.send_message(message)
            return True
        except (smtplib.SMTPException, OSError) as error:
            print(f"[email] Could not send '{subject}' to {to_address}: {error}")
            return False

    @staticmethod
    def check_connection():
        """Logs in to the SMTP server once at startup and prints a clear warning if it fails."""
        if not config.SMTP_HOST:
            print("[email] SMTP not configured: emails will be saved to backend/instance/outbox/.")
            return
        try:
            with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=15) as smtp:
                smtp.starttls(context=ssl.create_default_context())
                if config.SMTP_USERNAME:
                    smtp.login(config.SMTP_USERNAME, config.SMTP_PASSWORD)
            print(f"[email] SMTP login OK ({config.SMTP_USERNAME}).")
        except (smtplib.SMTPException, OSError) as error:
            print(f"[email] WARNING: SMTP login failed, so no emails will be sent: {error}\n"
                  "        Check SMTP_PASSWORD in backend/.env (Gmail needs 2-Step Verification on and a valid app password).")

    @staticmethod
    def _save_to_outbox(to_address, subject, body):
        config.OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        path = config.OUTBOX_DIR / f"{stamp}.txt"
        path.write_text(f"To: {to_address}\nSubject: {subject}\n\n{body}\n", encoding="utf-8")
        print(f"[email] SMTP not configured. Saved '{subject}' for {to_address} to {path}")
        return True

    # ---- Message templates ----

    @staticmethod
    def send_verification(user_first_name, to_address, link):
        body = (
            f"Hi {user_first_name},\n\n"
            "Thanks for signing up for Cinema E-Booking! Confirm your email address to activate your account:\n\n"
            f"{link}\n\n"
            f"This link expires in {config.VERIFY_TOKEN_HOURS} hours. "
            "If you didn't create an account, you can ignore this email.\n"
        )
        return EmailService.send(to_address, "Confirm your Cinema E-Booking account", body)

    @staticmethod
    def send_password_reset(user_first_name, to_address, link):
        body = (
            f"Hi {user_first_name},\n\n"
            "We received a request to reset your Cinema E-Booking password. Choose a new password here:\n\n"
            f"{link}\n\n"
            f"This link expires in {config.RESET_TOKEN_MINUTES} minutes and can only be used once. "
            "If you didn't ask to reset your password, you can ignore this email; your password won't change.\n"
        )
        return EmailService.send(to_address, "Reset your Cinema E-Booking password", body)

    @staticmethod
    def send_promotion(user_first_name, to_address, promotion):
        """Marketing email. Only ever sent to customers who opted in to promotions."""
        body = (
            f"Hi {user_first_name},\n\n"
            f"{promotion['emailBody']}\n\n"
            f"Promo code: {promotion['promoCode']} ({promotion['discountPercent']}% off)\n"
            f"Valid {promotion['startDate']} to {promotion['endDate']}\n\n"
            "You're receiving this because you subscribed to promotions from Cinema E-Booking. "
            "You can turn promotion emails off any time on your profile page.\n"
        )
        return EmailService.send(to_address, promotion["emailSubject"], body)

    @staticmethod
    def send_order_confirmation(first_name, to_address, order):
        """Receipt sent after a successful payment. `order` is the confirmation dict built by the booking service."""
        ticket_lines = "\n".join(
            f"  - {t['quantity']} x {t['label']} (${t['pricePerTicket']:.2f} each)" for t in order["tickets"]
        )
        body = (
            f"Hi {first_name},\n\n"
            f"Your booking is confirmed! Order number: {order['orderNumber']}\n\n"
            f"Movie:    {order['movie']['title']}\n"
            f"Date:     {order['show']['date']}\n"
            f"Time:     {order['show']['timeLabel']}\n"
            f"Showroom: {order['show']['showroom']}\n"
            f"Seats:    {', '.join(order['seats'])}\n\n"
            f"Ticket numbers: {', '.join(order.get('ticketNumbers', []))}\n"
            f"Tickets:\n{ticket_lines}\n\n"
            f"Subtotal: ${order['subtotal']:.2f}\n"
            f"Tax:      ${order['tax']:.2f}\n"
            f"Booking fee: ${order.get('bookingFee', 0):.2f}\n"
            f"Total:    ${order['total']:.2f}\n"
            f"Paid with: {order['paymentMethod']}\n\n"
            f"Payment reference: {order.get('paymentReference') or 'N/A'}\n\n"
            "Please show this email at the theater. Enjoy the movie!\n"
        )
        return EmailService.send(to_address, f"Your Cinema E-Booking order {order['orderNumber']}", body)

    @staticmethod
    def send_account_change(user_first_name, to_address, changes):
        """Security notice sent whenever profile, address, card or password details change."""
        change_lines = "\n".join(f"  - {change}" for change in changes)
        body = (
            f"Hi {user_first_name},\n\n"
            "The following changes were made to your Cinema E-Booking account:\n\n"
            f"{change_lines}\n\n"
            f"Time: {datetime.now().strftime('%B %d, %Y at %I:%M %p')}\n\n"
            "If you made these changes, no action is needed. If you didn't, reset your password "
            "right away using 'Forgot Password?' on the login page.\n"
        )
        return EmailService.send(to_address, "Your Cinema E-Booking account was updated", body)
