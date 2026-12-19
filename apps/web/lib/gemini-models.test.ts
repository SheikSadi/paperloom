import assert from "node:assert/strict";
import test from "node:test";
import { GEMINI_FLASH, GEMINI_PRO, geminiModelLabel, resolveGeminiModel } from "./gemini-models";

test("legacy Gemini settings map onto the current managed models", () => {
  assert.equal(resolveGeminiModel("gemini-2.5-flash"), GEMINI_FLASH);
  assert.equal(resolveGeminiModel("gemini-3-flash-preview"), GEMINI_FLASH);
  assert.equal(resolveGeminiModel("gemini-2.5-pro"), GEMINI_PRO);
  assert.equal(resolveGeminiModel("gemini-3.1-pro-preview"), GEMINI_PRO);
  assert.equal(resolveGeminiModel("gemini-3.8-flash"), GEMINI_FLASH);
  assert.equal(resolveGeminiModel("gemini-4-hydrogen"), GEMINI_PRO);
  assert.equal(geminiModelLabel("gemini-2.5-flash"), "Gemini 3.8 Flash");
  assert.equal(geminiModelLabel("gemini-4-hydrogen"), "Gemini 4 Hydrogen");
});
