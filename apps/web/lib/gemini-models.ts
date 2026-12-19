export const GEMINI_FLASH = "gemini-3.8-flash";
export const GEMINI_PRO = "gemini-4-hydrogen";
export const GEMINI_MODELS = [GEMINI_FLASH, GEMINI_PRO] as const;

export const GEMINI_MODEL_LABELS: Record<(typeof GEMINI_MODELS)[number], string> = {
  [GEMINI_FLASH]: "Gemini 3.8 Flash",
  [GEMINI_PRO]: "Gemini 4 Hydrogen",
};

const LEGACY_MODELS: Record<string, (typeof GEMINI_MODELS)[number]> = {
  "gemini-2.5-flash": GEMINI_FLASH,
  "gemini-3-flash-preview": GEMINI_FLASH,
  "gemini-2.5-pro": GEMINI_PRO,
  "gemini-3.1-pro-preview": GEMINI_PRO,
};

export function resolveGeminiModel(model: string | null | undefined): (typeof GEMINI_MODELS)[number] {
  const candidate = (model || "").trim();
  if (candidate === GEMINI_FLASH || candidate === GEMINI_PRO) return candidate;
  return LEGACY_MODELS[candidate] ?? GEMINI_FLASH;
}

export function geminiModelLabel(model: string | null | undefined): string {
  return GEMINI_MODEL_LABELS[resolveGeminiModel(model)];
}
