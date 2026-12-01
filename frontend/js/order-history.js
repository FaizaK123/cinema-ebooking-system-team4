/* Customer order history. All user-supplied values are inserted as text, not HTML. */
document.addEventListener("DOMContentLoaded", async () => {
    const container = document.getElementById("orders-list");
    const status = document.getElementById("orders-status");
    const result = await CES.api("/api/booking/history");
    if (!result.ok) {
        if (result.status === 401) {
            window.location.href = CES.loginUrl();
            return;
        }
        status.textContent = result.data.error || "Could not load your orders.";
        return;
    }
    const orders = result.data.orders || [];
    status.textContent = orders.length ? `${orders.length} order(s) found` : "No orders yet. Book a movie to see it here!";
    const line = (parent, label, value) => {
        const paragraph = document.createElement("p");
        const heading = document.createElement("strong");
        heading.textContent = `${label}: `;
        paragraph.append(heading, document.createTextNode(String(value ?? "—")));
        parent.appendChild(paragraph);
    };
    orders.forEach((order) => {
        const card = document.createElement("article");
        card.className = "profile-card order-card";
        const heading = document.createElement("h2");
        heading.textContent = `${order.orderNumber} · ${order.movie.title}`;
        card.appendChild(heading);
        line(card, "Status", order.status);
        line(card, "Booked on", order.bookingDate);
        line(card, "Showtime", `${order.show.date} at ${order.show.timeLabel}`);
        line(card, "Showroom", order.show.showroom);
        line(card, "Seats", order.seats.join(", "));
        line(card, "Ticket numbers", (order.ticketNumbers || []).join(", "));
        order.tickets.forEach((ticket) => line(card, ticket.label, `${ticket.quantity} × $${Number(ticket.pricePerTicket).toFixed(2)}`));
        line(card, "Total paid", `$${Number(order.total).toFixed(2)}`);
        line(card, "Payment reference", order.paymentReference);
        const link = document.createElement("a");
        link.href = `/pages/public/Confirmation_Page.html?order=${encodeURIComponent(order.orderNumber.replace("CES-", ""))}`;
        link.textContent = "View confirmation";
        card.appendChild(link);
        container.appendChild(card);
    });
});
