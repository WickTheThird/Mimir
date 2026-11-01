import { test } from "node:test";
import assert from "node:assert/strict";
import { applyCode } from "../src/discount.ts";

test("known codes discount", () => {
  assert.equal(applyCode(1000, "save10"), 900);
  assert.equal(applyCode(1000, "nope"), 1000);
});
