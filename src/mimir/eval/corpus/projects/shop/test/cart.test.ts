import { test } from "node:test";
import assert from "node:assert/strict";
import { Cart } from "../src/cart.ts";

test("total multiplies by quantity", () => {
  const cart = new Cart();
  cart.add({ sku: "A", unitMinor: 250, qty: 2 });
  cart.add({ sku: "B", unitMinor: 100, qty: 1 });
  assert.equal(cart.total(), 600);
});

test("adding the same sku merges lines", () => {
  const cart = new Cart();
  cart.add({ sku: "A", unitMinor: 250, qty: 1 });
  cart.add({ sku: "A", unitMinor: 250, qty: 2 });
  assert.equal(cart.lines.length, 1);
  assert.equal(cart.total(), 750);
});
