// Checkout at the shop.
//
// The cart is not kept when the connection drops yet: issue #14 delivers
// that, with one retry of the order after a drop.
"use strict";

function placeOrder(order) {
  return fetch("/checkout", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(order),
  });
}
