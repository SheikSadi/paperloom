import assert from "node:assert/strict";
import test from "node:test";
import { ApiError } from "./api";
import { isManagedCapCode, MANAGED_CAP_CODE } from "./managed-cap";

test("structured cap errors keep the machine code for the assistant prompt", () => {
  const error = new ApiError(402, "The managed AI credit limit has been reached.", {
    code: MANAGED_CAP_CODE,
    message: "The managed AI credit limit has been reached.",
  });
  assert.equal(error.status, 402);
  assert.equal(isManagedCapCode(error.code), true);
});

test("generic 503 responses are not treated as the managed cap", () => {
  const error = new ApiError(503, "Managed Gemini is not available.");
  assert.equal(error.status, 503);
  assert.equal(isManagedCapCode(error.code), false);
});
