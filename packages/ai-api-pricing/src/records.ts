import type { PricingTier } from "./types.js";

type Row = Record<string, unknown>;

function row(value: unknown): Row {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Invalid price record");
  return value as Row;
}

function check(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}

function tokenRates(model: Row, record: Row) {
  const mode = record.processing_mode;
  const context = record.context_class;
  const id = `price:${model.provider_id}/${model.model_id}:${mode}:${context}:current`;
  check(record.id === id && (mode === "standard" || mode === "batch") &&
    (context === "short" || context === "long"), "Unexpected price identity");
  check(record.verification_status === "verified" && record.currency === "USD" &&
    row(row(record.region_policy).availability).default === "available" &&
    record.calculation_default === (mode === "standard" && context === "short"), "Unavailable or unverified tier");
  check(Array.isArray(record.charges), "Missing charges");
  const prices = new Map<string, number>();
  for (const value of record.charges) {
    const charge = row(value);
    const key = charge.component === "cache_read" ? "cached_input" : charge.component;
    if (key !== "input" && key !== "output" && key !== "cached_input") continue;
    check(charge.id === `${id}:${charge.component}:text:per_1m_tokens` &&
      charge.unit === "per_1m_tokens" && charge.modality === "text" && !prices.has(key) &&
      typeof charge.amount === "string" && /^\d+(?:\.\d+)?$/.test(charge.amount) &&
      Number.isFinite(Number(charge.amount)), "Invalid or duplicate token charge");
    prices.set(key, Number(charge.amount));
  }
  const input = prices.get("input"), output = prices.get("output");
  check(input !== undefined && output !== undefined, "Missing input or output price");

  return { id, input, output, cachedInput: prices.get("cached_input") ?? null };
}

function checkRestrictedRates(model: Row, records: Row[]) {
  const pricing = row(model.pricing);
  check(pricing.currency === "USD" && pricing.unit === "1M tokens" && !model.pricing_tiers,
    "Unsupported restricted pricing");
  for (const mode of ["standard", "batch"]) {
    const prefix = mode === "standard" ? "" : "batch_";
    const rates = ["input", "output", "cached_input"].map(key => pricing[prefix + key] ?? null);
    const matches = records.filter(r => r.processing_mode === mode && r.pricing_status === "current");
    if (mode === "batch" && !matches.length && rates.every(rate => rate === null)) continue;
    check(matches.length === 1 && matches[0].context_class === "short", "Missing restricted contract");
    const { input, output, cachedInput } = tokenRates(model, matches[0]);
    check(input === rates[0] && output === rates[1] && cachedInput === rates[2], "Restricted rate mismatch");
  }
}

function parseRecord(model: Row, record: Row, short?: PricingTier): PricingTier {
  const { id, input, output, cachedInput } = tokenRates(model, record);
  const mode = record.processing_mode as PricingTier["processingMode"];
  const context = record.context_class;
  // A short-only Batch record has no independent boundary. Cap it at the
  // validated Standard short range; never extend its rate into long context.
  const capped = short && mode === "batch" && context === "short" &&
    record.tier_selection === null && record.prompt_token_threshold === null;
  const selection = capped ? {
    comparison: short.thresholdComparison, token_basis: short.thresholdTokenBasis,
    cached_prompt_tokens_included: true, whole_request_pricing: true,
  } : row(record.tier_selection);
  const threshold = capped ? short.promptTokenThreshold : record.prompt_token_threshold;
  const basis = selection.token_basis;
  const op = selection.comparison;
  check(typeof threshold === "number" && Number.isSafeInteger(threshold) && threshold > 0 &&
    (basis === "total_prompt_tokens" || basis === "input_tokens") &&
    selection.cached_prompt_tokens_included === true && selection.whole_request_pricing === true,
    "Unsupported prompt measurement");
  check(context === "short" ? op === "less_than" || op === "less_than_or_equal"
    : op === "greater_than" || op === "greater_than_or_equal", "Invalid tier boundary");
  return {
    id, processingMode: mode, pricingStatus: "current", calculationDefault: record.calculation_default === true,
    promptTokenThreshold: threshold, thresholdComparison: op as PricingTier["thresholdComparison"],
    thresholdTokenBasis: basis, cachedPromptTokensIncluded: true, wholeRequestPricing: true,
    currency: "USD", unit: "1M tokens", input, output, cachedInput,
  };
}

export function recordTiers(model: Row, expected: boolean): PricingTier[] {
  const records = model.price_records ?? [];
  check(Array.isArray(records), "Invalid price_records");
  const all = records.map(row);
  if (!expected && !all.some(r => r.context_class === "long" || r.tier_selection || r.prompt_token_threshold)) {
    if (model.access_status === "restricted") checkRestrictedRates(model, all);
    return [];
  }
  const current = all.filter(r => r.pricing_status === "current");
  const tiers: PricingTier[] = [];
  for (const mode of ["standard", "batch"]) {
    const rows = current.filter(r => r.processing_mode === mode);
    if (!rows.length && mode === "batch") continue;
    const shortOnly = mode === "batch" && rows.length === 1 && rows[0].context_class === "short" &&
      rows[0].tier_selection === null;
    check(rows.every(r => JSON.stringify(r.region_policy) === JSON.stringify(rows[0].region_policy)),
      "Inconsistent regional scope");
    const pair = rows.map(r => parseRecord(model, r, shortOnly ? tiers[0] : undefined));
    const lower = pair.find(t => t.thresholdComparison.startsWith("less"));
    const upper = pair.find(t => t.thresholdComparison.startsWith("greater"));
    check(lower && (shortOnly || (pair.length === 2 && upper &&
      lower.promptTokenThreshold === upper.promptTokenThreshold &&
      lower.thresholdTokenBasis === upper.thresholdTokenBasis &&
      (lower.thresholdComparison === "less_than") === (upper.thresholdComparison === "greater_than_or_equal"))),
      "Missing, overlapping or inconsistent tiers");
    tiers.push(...pair);
  }
  return tiers;
}
