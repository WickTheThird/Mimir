import { test } from "node:test";
import assert from "node:assert/strict";
import { formatMinor, legacyFormat } from "../src/money.ts";

test("formats cents with two digits", () => {
  assert.equal(formatMinor(1205), "€12.05");
  assert.equal(formatMinor(-50), "-€0.50");
});

test("legacyFormat keeps the old shape", () => {
  assert.equal(legacyFormat(1250), "12.5");
});
