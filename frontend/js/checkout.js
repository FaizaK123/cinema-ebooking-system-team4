/* Booking -> checkout -> payment -> confirmation. Order data lives on the server (seat holds + session);
   the backend re-checks seats, prices, email and card at every step. */
const TICKET_TYPES = ["ADULT", "CHILD", "SENIOR"];
const EMAIL_PATTERN = /^[^ @]+@[^ @]+[.][^ @]+$/;

function money(value) {
    return Number(value).toFixed(2);
}

function showError(id, message) {
    const element = document.getElementById(id);
    if (!element) return;
    element.textContent = message || "";
    element.hidden = !message;
}

/* An expired or empty booking sends the customer back to start again. */
function restartBooking(message) {
    alert(message || "Please select your tickets and seats first.");
    location.replace("/pages/public/Home_Page.html");
}

/* The specific field messages from a 400 response, or its general error message. */
function errorDetails(data) {
    const details = Object.values(data.errors || {}).join(" ");
    return details || data.error;
}

function setText(id, value) {
    const element = document.getElementById(id);
    if (element) element.textContent = value;
}

function readText(id) {
    const element = document.getElementById(id);
    return element ? element.textContent.trim() : "";
}

function setupBooking() {
    const button = document.getElementById("proceed-to-checkout");
    if (!button) return;

    button.addEventListener("click", async function () {
        const tickets = {};

        for (const type of TICKET_TYPES) {
            const input = document.getElementById(type.toLowerCase() + "-ticket");

            if (!input || !/^[0-9]+$/.test(input.value.trim())) {
                alert("Enter valid ticket quantities.");
                return;
            }
            tickets[type.toLowerCase()] = Number(input.value);  // the API expects "adult", "child", "senior"
        }

        const count = Object.values(tickets).reduce(function (a, b) {
            return a + b;
        }, 0);

        if (count < 1) {
            alert("Select at least 1 ticket.");
            return;
        }

        const selected = Array.from(
            document.querySelectorAll(".booking-seat.selected")
        );

        if (selected.length !== count) {
            CES.toast(selected.length > count
                ? "You can select only " + count + " seats for your tickets."
                : "Select all " + count + " seats before continuing.", "error");
            return;
        }

        const showId = Number(new URLSearchParams(location.search).get("showId"));
        const seatIds = selected.map(function (seat) {
            return Number(seat.dataset.seatId);
        });

        button.disabled = true;

        const started = await CES.api("/api/booking/start", {
            method: "POST", body: { showId, tickets }
        });
        if (!started.ok) {
            button.disabled = false;
            CES.toast(errorDetails(started.data), "error");
            return;
        }

        const reserved = await CES.api("/api/booking/seats", {
            method: "POST", body: { showId, tickets, seatIds }
        });
        if (!reserved.ok) {
            button.disabled = false;
            CES.toast(errorDetails(reserved.data), "error");
            if (reserved.status === 409) {
                setTimeout(function () { location.reload(); }, 1800);
            }
            return;
        }

        location.href = "/pages/public/Checkout_Page.html";
    });
}

async function requireCustomer() {
    let user;

    try {
        user = await CES.currentUser(true);
    } catch {
        alert("Unable to verify your account.");
        return null;
    }

    if (!user || user.role !== "CUSTOMER") {
        const next = encodeURIComponent(
            location.pathname + location.search
        );

        location.replace("/pages/auth/Login_Page.html?next=" + next);
        return null;
    }

    return user;
}

function renderTickets(tickets, containerId) {
    const container = document.getElementById(containerId);
    container.replaceChildren();

    tickets.forEach(function (ticket) {
        const row = document.createElement("div");
        row.className = "checkout-ticket-row";

        const label = document.createElement("span");
        label.textContent = ticket.label + " x " + ticket.quantity;

        const price = document.createElement("span");
        price.textContent = "$" + money(ticket.lineTotal);

        row.append(label, price);
        container.appendChild(row);
    });
}

function renderConfirmationTickets(tickets) {
    const container = document.getElementById("confirm-tickets");
    container.replaceChildren();

    tickets.forEach(function (ticket) {
        const row = document.createElement("div");
        row.className = "confirmation-ticket-row";

        const number = document.createElement("strong");
        number.textContent = ticket.ticketNumber;

        const seat = document.createElement("span");
        seat.textContent = "Seat " + ticket.seat;

        const type = document.createElement("span");
        type.textContent = ticket.type;

        row.append(number, seat, type);
        container.appendChild(row);
    });
}

async function setupCheckout() {
    const form = document.getElementById("checkout-form");
    if (!form) return;

    const user = await requireCustomer();
    if (!user) return;

    const result = await CES.api("/api/booking/order-summary");
    if (!result.ok) {
        restartBooking(result.data.error);
        return;
    }
    const order = result.data;

    setText("order-movie", order.movie.title);
    setText("order-date", order.show.date);
    setText("order-time", order.show.timeLabel);
    setText("order-showroom", order.show.showroom);
    setText("order-seats", order.seats.map(function (seat) {
        return seat.label;
    }).join(", "));
    setText("order-count", order.ticketCount);
    setText("order-subtotal", money(order.subtotal));
    setText("order-tax", money(order.tax));
    setText("order-fee", money(order.bookingFee));
    setText("order-total", money(order.total));

    renderTickets(order.tickets, "order-tickets");

    const email = document.getElementById("checkout-email");
    email.value = order.email || user.email || "";

    document.getElementById("back-to-booking").addEventListener(
        "click",
        function () {
            location.href = "/pages/public/Booking_Page.html?showId=" + order.show.showId;
        }
    );

    form.addEventListener("submit", async function (event) {
        event.preventDefault();
        showError("checkout-error", "");

        const value = email.value.trim();
        if (value.length > 254 || !EMAIL_PATTERN.test(value)) {
            showError("checkout-error", "Enter a valid email address.");
            return;
        }

        const saved = await CES.api("/api/booking/email", {
            method: "POST", body: { email: value }
        });
        if (!saved.ok) {
            if (saved.data.expired || saved.data.noSelection) {
                restartBooking(saved.data.error);
                return;
            }
            showError("checkout-error",
                (saved.data.errors && saved.data.errors.email) || saved.data.error);
            return;
        }

        location.href = "/pages/public/Payment_Page.html";
    });
}

async function setupPayment() {
    const form = document.getElementById("payment-form");
    if (!form) return;

    const user = await requireCustomer();
    if (!user) return;

    const result = await CES.api("/api/booking/payment");
    if (!result.ok) {
        if (result.data.needsEmail) {
            location.replace("/pages/public/Checkout_Page.html");
        } else {
            restartBooking(result.data.error);
        }
        return;
    }
    const page = result.data;
    const order = page.order;

    setText("payment-movie", order.movie.title);
    setText("payment-date", order.show.date);
    setText("payment-time", order.show.timeLabel);
    setText("payment-showroom", order.show.showroom);
    setText("payment-seats", order.seats.map(function (seat) {
        return seat.label;
    }).join(", "));
    setText("payment-email", page.email);
    setText("payment-subtotal", money(page.subtotal));
    setText("payment-tax", money(page.tax));
    setText("payment-fee", money(page.bookingFee));
    setText("payment-total", money(page.total));
    setText("payment-hold", page.holdMinutes);

    const cardSelect = document.getElementById("saved-card");
    const newCardFields = document.getElementById("new-card-fields");

    page.savedCards.forEach(function (card) {
        const option = document.createElement("option");
        option.value = card.id;
        option.textContent = card.brand + " ending in " + card.lastFour +
            " (exp " + String(card.expMonth).padStart(2, "0") + "/" + card.expYear + ")";
        cardSelect.appendChild(option);
    });

    const newOption = document.createElement("option");
    newOption.value = "";
    newOption.textContent = "Use a new card";
    cardSelect.appendChild(newOption);
    cardSelect.value = page.savedCards.length ? String(page.savedCards[0].id) : "";

    function syncCardFields() {
        newCardFields.hidden = cardSelect.value !== "";
    }
    cardSelect.addEventListener("change", syncCardFields);
    syncCardFields();

    document.getElementById("back-to-checkout").addEventListener(
        "click",
        function () {
            location.href = "/pages/public/Checkout_Page.html";
        }
    );

    const payButton = document.getElementById("pay-button");

    form.addEventListener("submit", async function (event) {
        event.preventDefault();
        showError("payment-error", "");

        const body = {};
        if (cardSelect.value !== "") {
            body.cardId = Number(cardSelect.value);
        } else {
            body.card = {
                cardholderName: document.getElementById("card-name").value.trim(),
                number: document.getElementById("card-number").value.trim(),
                expiration: document.getElementById("card-expiry").value,
                cvv: document.getElementById("card-cvv").value.trim()
            };
            body.saveCard = document.getElementById("save-card").checked;
        }

        payButton.disabled = true;
        const paid = await CES.api("/api/booking/pay", { method: "POST", body });

        if (!paid.ok) {
            payButton.disabled = false;
            if (paid.data.expired || paid.data.noSelection) {
                restartBooking(paid.data.error);
                return;
            }
            const details = Object.values(paid.data.errors || {}).join(" ");
            showError("payment-error", details || paid.data.error);
            return;
        }

        form.reset();  // don't leave card details in the page
        const bookingId = Number(paid.data.order.orderNumber.replace("CES-", ""));
        location.replace("/pages/public/Confirmation_Page.html?order=" + bookingId);
    });
}

async function setupConfirmation() {
    if (!document.getElementById("confirm-number")) return;

    const user = await requireCustomer();
    if (!user) return;

    const bookingId = Number(new URLSearchParams(location.search).get("order"));
    const result = Number.isSafeInteger(bookingId) && bookingId > 0
        ? await CES.api("/api/booking/confirmation/" + bookingId)
        : { ok: false, data: { error: "That order wasn't found." } };

    if (!result.ok) {
        showError("confirm-error", result.data.error);
        document.getElementById("confirm-details").hidden = true;
        return;
    }

    const order = result.data.order;
    setText("confirm-number", order.orderNumber);
    setText("confirm-movie", order.movie.title);
    setText("confirm-date", order.show.date);
    setText("confirm-time", order.show.timeLabel);
    setText("confirm-showroom", order.show.showroom);
    setText("confirm-seats", order.seats.join(", "));
    setText("confirm-subtotal", money(order.subtotal));
    setText("confirm-tax", money(order.tax));
    setText("confirm-fee", money(order.bookingFee));
    setText("confirm-total", money(order.total));
    setText("confirm-payment-reference", order.paymentReference || "Unavailable");
    renderConfirmationTickets(order.ticketDetails);
}

document.addEventListener("DOMContentLoaded", function () {
    setupBooking();
    setupCheckout();
    setupPayment();
    setupConfirmation();
});
