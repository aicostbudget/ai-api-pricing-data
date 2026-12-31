import { recordTiers } from "./records.js";
import { bundledPriceDocument, bundledSnapshotGeneratedAt } from "./generated/bundled.js";
import type {
  CostEstimate,
  DataSource,
  EstimateCostInput,
  FetchLike,
  ListModelsOptions,
  LoadPricesOptions,
  ModelComparison,
  ModelPrice,
  PriceCatalog,
  Pricing,
  PricingComponent,
  PricingTier,
  PricesUsed,
  Workload,
} from "./types.js";

export type * from "./types.js";

export const LIVE_PRICES_URL = "https://aicostbudget.github.io/ai-api-pricing-data/api/v1/prices.json";
const FETCH_TIMEOUT_MS = 10_000;

export class PricingDataError extends Error {
  constructor(message: string, readonly code: string) {
    super(message);
    this.name = new.target.name;
  }
}

export class ModelNotFoundError extends PricingDataError {
  constructor(modelId: string) {
    super(`Unknown model: ${modelId}`, "MODEL_NOT_FOUND");
  }
}

export class MissingPriceError extends PricingDataError {
  constructor(modelId: string, component: string) {
    super(`Cannot estimate ${modelId}: required ${component} price is missing.`, "MISSING_PRICE");
  }
}

export class InvalidWorkloadError extends PricingDataError {
  constructor(message: string) {
    super(message, "INVALID_WORKLOAD");
  }
}

export class UnsupportedPricingError extends PricingDataError {
  constructor(message: string) {
    super(message, "UNSUPPORTED_PRICING");
  }
}

interface RawDocument {
  generated_at?: unknown;
  last_verified_at?: unknown;
  licenses?: { data?: unknown };
  models?: unknown;
}

type RawRecord = Record<string, unknown>;

function asRecord(value: unknown): RawRecord {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new PricingDataError("Pricing document contains a non-object record.", "INVALID_DATA");
  }
  return value as RawRecord;
}

function requiredString(value: unknown, field: string): string {
  if (typeof value !== "string" || value.length === 0) {
    throw new PricingDataError(`Pricing document is missing ${field}.`, "INVALID_DATA");
  }
  return value;
}

function nullableString(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function nullableNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function normalizePricing(value: unknown): Pricing {
  const raw = asRecord(value);
  if (raw.currency !== "USD") {
    throw new PricingDataError("Only USD pricing is supported by this package.", "UNSUPPORTED_CURRENCY");
  }
  const unit = raw.unit === "1M tokens" ? "1M tokens" : null;
  return {
    currency: "USD",
    unit,
    input: nullableNumber(raw.input),
    output: nullableNumber(raw.output),
    cachedInput: nullableNumber(raw.cached_input),
    cacheWrite: nullableNumber(raw.cache_write),
    cacheWrite1h: nullableNumber(raw.cache_write_1h),
    batchInput: nullableNumber(raw.batch_input),
    batchCachedInput: nullableNumber(raw.batch_cached_input),
    batchOutput: nullableNumber(raw.batch_output),
  };
}

function normalizeTier(value: unknown): PricingTier {
  const raw = asRecord(value);
  const comparison = requiredString(raw.threshold_comparison, "pricing_tiers[].threshold_comparison");
  if (!["less_than", "less_than_or_equal", "greater_than", "greater_than_or_equal"].includes(comparison)) {
    throw new PricingDataError(`Unsupported tier comparison: ${comparison}`, "INVALID_DATA");
  }
  if (raw.currency !== "USD" || raw.unit !== "1M tokens") {
    throw new PricingDataError("Tier pricing must be USD per 1M tokens.", "INVALID_DATA");
  }
  const input = nullableNumber(raw.input);
  const cachedInput = nullableNumber(raw.cached_input);
  const output = nullableNumber(raw.output);
  const threshold = nullableNumber(raw.prompt_token_threshold);
  if (input === null || cachedInput === null || output === null || threshold === null) {
    throw new PricingDataError("Tier pricing contains a missing numeric field.", "INVALID_DATA");
  }
  return {
    id: requiredString(raw.id, "pricing_tiers[].id"),
    processingMode: requiredString(raw.processing_mode, "pricing_tiers[].processing_mode"),
    pricingStatus: requiredString(raw.pricing_status, "pricing_tiers[].pricing_status"),
    calculationDefault: raw.calculation_default === true,
    promptTokenThreshold: threshold,
    thresholdComparison: comparison as PricingTier["thresholdComparison"],
    thresholdTokenBasis: requiredString(raw.threshold_token_basis, "pricing_tiers[].threshold_token_basis"),
    cachedPromptTokensIncluded: raw.cached_prompt_tokens_included === true,
    wholeRequestPricing: raw.whole_request_pricing === true,
    currency: "USD",
    unit: "1M tokens",
    input,
    cachedInput,
    output,
  };
}

const snapshot = (bundledPriceDocument as { models: RawRecord[] }).models;
const baseline = new Map(snapshot.map(m => [String(m.model_id).toLowerCase(), m]));
const tieredIds = new Set(snapshot.filter(m => Array.isArray(m.price_records) &&
  m.price_records.some(r => r.context_class === "long")).map(m => m.model_id));

// Official retiredAt: https://docs.mistral.ai/models/codestral-25-08
const codestralRetirement = Date.parse("2026-12-31T12:00:00Z");
export function codestralIssue(provider: unknown, id: unknown): string | undefined {
  if (Date.now() < codestralRetirement) return;
  if (String(provider).trim().toLowerCase() !== "mistral-ai" && !String(id).trim().toLowerCase().startsWith("mistral-ai/")) return;
  const name = String(id).trim().toLowerCase().replace(/^mistral-ai\//, "");
  if (["codestral-2508", "codestral-latest", "codestral-25-08", "codestral"].includes(name)) {
    return "Codestral 25.08 retired; historical prices only";
  }
}

// A quote must not gain eligibility by deleting identity fields or replaying a stale row.
function eligibilityIssue(raw: RawRecord, stale: boolean): string | undefined {
  if (stale) return "Snapshot predates the bundled catalog or has an invalid timestamp";
  const known = baseline.get(String(raw.model_id).trim().toLowerCase());
  if (!known) return raw.access_status === "restricted" ? "Unknown restricted identity" : undefined;
  if (known.provider_id !== raw.provider_id || known.model_id !== raw.model_id) return "Conflicting model identity";
  if (known.status === "retired" || raw.status === "retired") return "Retired model";
  if (known.binding_status === "unresolved" || raw.binding_status === "unresolved") return "Unresolved model identity";
  if ((known.binding_status && raw.binding_status !== known.binding_status) ||
      (known.access_status && raw.access_status !== known.access_status)) return "Missing or conflicting eligibility";
  if (raw.access_status === "restricted") {
    const evidence = (items: unknown, claim: string) => Array.isArray(items) &&
      items.some(e => e?.claim_type === claim && e.official_model_id === raw.model_id);
    if (known.access_status !== "restricted" || raw.binding_status !== "approved" || raw.status !== "active" ||
        !evidence(raw.access_evidence, "official_access_restricted") ||
        !evidence(raw.binding_evidence, "official_identity_binding")) return "Unverified restricted access";
  }
}

// Google publishes calendar dates without a settlement time zone. From the
// earliest UTC+14 midnight to the latest UTC-12 midnight, no single rate is safe.
const firstMidnight = Date.parse("2026-12-31T10:00:00Z");
const lastMidnight = Date.parse("2027-01-01T12:00:00Z");
const datedFlash = /^vertex-gemini-3\.[78]-flash$/i;

function flashContract(raw: RawRecord, model: ModelPrice): ModelPrice {
  if (!datedFlash.test(model.modelId.trim())) return model;
  const safeRow = (value: unknown): RawRecord =>
    value && typeof value === "object" && !Array.isArray(value) ? value as RawRecord : {};
  const approved = baseline.get(model.modelId);
  const rows = Array.isArray(raw.price_records) ? raw.price_records.map(safeRow) : [];
  const reference = approved?.price_records as RawRecord[] | undefined;
  // Match by identity, not array position or the snapshot's current/future flags.
  // Never combine a live half-contract with a bundled half-contract.
  const valid = model.providerId === "google-cloud" && !model.pricingTiers.length &&
    reference?.length === 8 && rows.length === 8 && reference.every(expected => {
      const row = rows.find(r => r.id === expected.id);
      if (!row || safeRow(row.region_policy).pricing_geography !== "global_base" || !Array.isArray(row.charges) || row.charges.length !== 4 ||
          !["currency", "context_class", "processing_mode", "effective_from",
            "effective_until", "verification_status", "prompt_token_threshold"].every(k => row[k] === expected[k])) return false;
      const charges = row.charges.map(safeRow);
      return (expected.charges as RawRecord[]).every(component =>
        charges.some(charge => ["id", "amount", "unit", "modality", "component"].every(k => charge[k] === component[k])));
    });
  const blocked = model.pricingIssue ?? (!valid ? "Missing or conflicting Vertex Flash price periods" : undefined);
  const unavailable = normalizePricing({ currency: "USD", unit: "1M tokens" });
  function periodRates(from2027: boolean): Pricing {
    if (blocked) return unavailable;
    const rates = (mode: string) => {
      const row = rows.find(r => r.processing_mode === mode &&
        (from2027 ? r.effective_from === "2027-01-01" : r.effective_until === "2026-12-31"))!;
      const charges = row.charges as RawRecord[];
      return (component: string) => Number(charges.find(c => c.component === component)!.amount);
    };
    const standard = rates("standard"), batch = rates("batch");
    return { ...unavailable, input: standard("input"), cachedInput: standard("cached_input"), output: standard("output"),
      batchInput: batch("input"), batchCachedInput: batch("cached_input"), batchOutput: batch("output") };
  }
  const intro = periodRates(false), regular = periodRates(true);
  const start = String(reference?.find(r => r.processing_mode === "standard" && r.effective_until === "2026-12-31")?.effective_from);
  function current() {
    const now = Date.now();
    const issue = blocked ?? (!Number.isFinite(now) || now < Date.parse(start) ||
      (now >= firstMidnight && now < lastMidnight)
      ? "Vertex Flash rate unavailable: uncertain billing date at the 2027-01-01 transition" : undefined);
    const promotion = now < firstMidnight;
    const scope = "Vertex AI Global only. Assumes eligible access. Regional pricing, cache storage and grounding excluded.";
    return {
      issue, rates: issue ? unavailable : promotion ? intro : regular,
      from: issue ? null : promotion ? start : "2027-01-01",
      notice: issue ?? (scope + (promotion
        ? " Effective cost after 50% promotional credits on eligible net spend through 2026-12-31, not the invoice amount. Credits expire 30 days after issuance."
        : " Standard and Batch rates from 2027-01-01, without promotional credits.")),
    };
  }
  // Held catalog references must observe the next period without a reload.
  return { ...model,
    get pricing() { return { ...current().rates }; },
    get effectiveFrom() { return current().from; },
    get pricingIssue() { return current().issue; },
    get rateNotice() { return current().notice; },
  };
}

function normalizeModel(value: unknown, source: DataSource, stale: boolean): ModelPrice {
  const raw = asRecord(value);
  let pricingTiers: PricingTier[] = [];
  let pricingIssue = eligibilityIssue(raw, stale) ?? codestralIssue(raw.provider_id, raw.model_id);
  try {
    if (raw.pricing_tiers != null && !Array.isArray(raw.pricing_tiers)) throw new Error("Invalid pricing_tiers");
    const legacy = Array.isArray(raw.pricing_tiers) ? raw.pricing_tiers.map(normalizeTier) : [];
    const current = recordTiers(raw, tieredIds.has(raw.model_id));
    if (current.length && legacy.length && (current.length !== legacy.length ||
      current.some(t => !legacy.some(old => JSON.stringify(old) === JSON.stringify(t))))) {
      throw new Error("Conflicting pricing contracts");
    }
    pricingTiers = current.length ? current : legacy;
  } catch (error) {
    pricingIssue = errorMessage(error);
  }
  return flashContract(raw, {
    modelId: requiredString(raw.model_id, "models[].model_id"),
    providerId: requiredString(raw.provider_id, "models[].provider_id"),
    displayName: requiredString(raw.display_name, "models[].display_name"),
    status: requiredString(raw.status, "models[].status"),
    pricing: normalizePricing(raw.pricing),
    pricingTiers,
    ...(pricingIssue ? { pricingIssue } : {}),
    accessStatus: nullableString(raw.access_status) ?? undefined,
    bindingStatus: nullableString(raw.binding_status) ?? undefined,
    pricingComponents: Array.isArray(raw.pricing_components)
      ? raw.pricing_components.map((component) => ({ ...asRecord(component) } as PricingComponent))
      : [],
    officialSourceUrl: requiredString(raw.official_source_url, "models[].official_source_url"),
    lastVerifiedAt: requiredString(raw.last_verified_at, "models[].last_verified_at"),
    releasedAt: nullableString(raw.released_at),
    effectiveFrom: nullableString(raw.effective_from),
    notes: typeof raw.notes === "string" ? raw.notes : "",
    source,
  });
}

function normalizeDocument(value: unknown, source: DataSource, fallbackReason?: string): PriceCatalog {
  const raw = asRecord(value) as RawDocument;
  if (!Array.isArray(raw.models)) {
    throw new PricingDataError("Pricing document is missing models[].", "INVALID_DATA");
  }
  const generated = Date.parse(requiredString(raw.generated_at, "generated_at"));
  const stale = !Number.isFinite(generated) || generated < Date.parse(bundledSnapshotGeneratedAt);
  return {
    generatedAt: requiredString(raw.generated_at, "generated_at"),
    lastVerifiedAt: requiredString(raw.last_verified_at, "last_verified_at"),
    license: requiredString(raw.licenses?.data, "licenses.data"),
    models: raw.models.map((model) => normalizeModel(model, source, stale)),
    source,
    ...(fallbackReason ? { fallbackReason } : {}),
  };
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

async function fetchLive(fetchImpl: FetchLike): Promise<unknown> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const response = await fetchImpl(LIVE_PRICES_URL, { signal: controller.signal });
    if (!response.ok) {
      if (response.status < 500) throw new PricingDataError(`HTTP ${response.status}`, "INVALID_DATA");
      throw new Error(`HTTP ${response.status}`);
    }
    try {
      return await response.json();
    } catch {
      throw new PricingDataError("Invalid live pricing JSON", "INVALID_DATA");
    }
  } finally {
    clearTimeout(timeout);
  }
}

export async function loadPrices(options: LoadPricesOptions = {}): Promise<PriceCatalog> {
  if ((options.source ?? "live") === "bundled") {
    return normalizeDocument(bundledPriceDocument, "bundled");
  }
  let document: unknown;
  try {
    const fetchImpl = options.fetchImpl ?? globalThis.fetch;
    if (!fetchImpl) {
      throw new Error("global fetch is unavailable");
    }
    document = await fetchLive(fetchImpl);
  } catch (error) {
    if (error instanceof PricingDataError || error instanceof SyntaxError) throw error;
    return normalizeDocument(bundledPriceDocument, "bundled", errorMessage(error));
  }
  return normalizeDocument(document, "live");
}

function findModel(catalog: PriceCatalog, modelId: string): ModelPrice {
  const normalized = modelId.trim().toLowerCase();
  const matches = catalog.models.filter(candidate => candidate.modelId.toLowerCase() === normalized);
  if (matches.length > 1) throw new UnsupportedPricingError(`Ambiguous model ${modelId}.`);
  const model = matches[0];
  if (!model) {
    throw new ModelNotFoundError(modelId);
  }
  return model;
}

export async function getPrice(modelId: string, options: LoadPricesOptions = {}): Promise<ModelPrice> {
  return findModel(await loadPrices(options), modelId);
}

export async function listModels(options: ListModelsOptions = {}): Promise<ModelPrice[]> {
  const catalog = await loadPrices(options);
  const provider = options.provider?.trim().toLowerCase();
  const status = options.status?.trim().toLowerCase();
  return catalog.models.filter((model) =>
    (!provider || model.providerId.toLowerCase() === provider) &&
    (!status || model.status.toLowerCase() === status));
}

function assertTokenCount(name: string, value: number): void {
  if (!Number.isFinite(value) || value < 0 || !Number.isSafeInteger(value)) {
    throw new InvalidWorkloadError(`${name} must be a non-negative integer.`);
  }
}

function thresholdMatches(tier: PricingTier, promptTokens: number): boolean {
  switch (tier.thresholdComparison) {
    case "less_than": return promptTokens < tier.promptTokenThreshold;
    case "less_than_or_equal": return promptTokens <= tier.promptTokenThreshold;
    case "greater_than": return promptTokens > tier.promptTokenThreshold;
    case "greater_than_or_equal": return promptTokens >= tier.promptTokenThreshold;
  }
}

function selectTier(model: ModelPrice, promptTokens: number, batch: boolean): PricingTier | null {
  const mode = batch ? "batch" : "standard";
  const tiers = model.pricingTiers.filter((tier) => tier.pricingStatus === "current" && tier.processingMode === mode);
  if (!model.pricingTiers.length) return null;
  if (tiers.some(t => !["total_prompt_tokens", "input_tokens"].includes(t.thresholdTokenBasis) ||
    !t.wholeRequestPricing || !t.cachedPromptTokensIncluded)) {
    throw new UnsupportedPricingError(`Unsupported tier semantics for ${model.modelId}.`);
  }
  const matches = tiers.filter(t => thresholdMatches(t, promptTokens));
  if (matches.length !== 1) {
    throw new UnsupportedPricingError(`No unique ${mode} tier for ${model.modelId} at ${promptTokens} tokens.`);
  }
  return matches[0];
}

function requiredRate(model: ModelPrice, component: string, value: number | null, tokens: number): number | null {
  if (tokens === 0) return value;
  if (value === null) throw new MissingPriceError(model.modelId, component);
  return value;
}

function estimateFromModel(model: ModelPrice, workload: Workload, conditional = false): CostEstimate {
  // Long-lived sessions can hold a catalog loaded before the retirement boundary.
  const retired = codestralIssue(model.providerId, model.modelId);
  if (retired) throw new UnsupportedPricingError(retired);
  if (model.pricingIssue || !["active", "preview", "deprecated", "latest"].includes(model.status) ||
    (model.accessStatus && model.accessStatus !== "public" && !(conditional && model.accessStatus === "restricted")) ||
    (model.bindingStatus && model.bindingStatus !== "approved")) {
    throw new UnsupportedPricingError(`Cannot price ${model.modelId}: ${model.pricingIssue ?? "lifecycle, access or identity restriction"}.`);
  }
  const requests = workload.requests ?? 1;
  assertTokenCount("requests", requests);
  if (workload.batch !== undefined && typeof workload.batch !== "boolean") {
    throw new InvalidWorkloadError("batch must be a boolean.");
  }
  const ratio = workload.cachedInputRatio;
  if (ratio !== undefined && (!Number.isFinite(ratio) || ratio < 0 || ratio > 1 || workload.cachedInputTokens !== undefined)) {
    throw new InvalidWorkloadError("Specify either cachedInputTokens or a cachedInputRatio between 0 and 1.");
  }
  const perRequestCached = workload.cachedInputTokens ?? 0;
  const batch = workload.batch ?? false;
  assertTokenCount("inputTokens", workload.inputTokens);
  assertTokenCount("outputTokens", workload.outputTokens);
  assertTokenCount("cachedInputTokens", perRequestCached);
  if (perRequestCached > workload.inputTokens) {
    throw new InvalidWorkloadError("cachedInputTokens cannot exceed inputTokens.");
  }
  const input = workload.inputTokens * requests;
  const output = workload.outputTokens * requests;
  assertTokenCount("total input", input);
  assertTokenCount("total output", output);
  const cached = ratio === undefined ? perRequestCached * requests : Math.round(input * ratio);
  const uncached = input - cached;
  const tier = selectTier(model, workload.inputTokens, batch);
  // Use one price vector for the entire request, including cache hits.
  const pricing = model.pricing;
  const notice = model.rateNotice;
  if (notice && model.pricingIssue) throw new UnsupportedPricingError(model.pricingIssue);
  if (!tier && pricing.unit !== "1M tokens") {
    throw new UnsupportedPricingError(`${model.modelId} is not priced per 1M tokens.`);
  }

  const rawInputRate = tier ? tier.input : (batch ? pricing.batchInput : pricing.input);
  const rawCachedRate = tier ? tier.cachedInput : (batch ? pricing.batchCachedInput : pricing.cachedInput);
  const rawOutputRate = tier ? tier.output : (batch ? pricing.batchOutput : pricing.output);
  const inputRate = requiredRate(model, batch ? "batch input" : "input", rawInputRate, uncached);
  const cachedRate = requiredRate(model, batch ? "batch cached input" : "cached input", rawCachedRate, cached);
  const outputRate = requiredRate(model, batch ? "batch output" : "output", rawOutputRate, output);
  const inputCost = uncached * (inputRate ?? 0) / 1_000_000;
  const cachedCost = cached * (cachedRate ?? 0) / 1_000_000;
  const outputCost = output * (outputRate ?? 0) / 1_000_000;
  const pricesUsed: PricesUsed = {
    currency: "USD",
    unit: "1M tokens",
    input: inputRate,
    cachedInput: cachedRate,
    output: outputRate,
    batch,
    tierId: tier?.id ?? null,
  };
  const assumptions = [
    ...(conditional ? ["Conditional budget only. Assumes the requesting organization and project have access to this model and mode. Access is not verified."] : []),
    "Token counts are per request. Split mixed request lengths before estimating.",
    "inputTokens includes cachedInputTokens; only the remainder is billed at the uncached input rate.",
    ...(notice ? [notice, "Taxes, negotiated discounts and provider rounding excluded."] : [
        "Catalog rates exclude taxes, negotiated discounts, credits, and provider-specific rounding.",
        tier ? `Tier ${tier.id} prices the whole request using total prompt tokens.` : "The dataset compatibility/default token rates are used.",
    ]),
  ];
  return {
    modelId: model.modelId,
    ...(conditional ? { accessAssumption: "restricted" as const } : {}),
    total: inputCost + cachedCost + outputCost,
    breakdown: { input: inputCost, cachedInput: cachedCost, output: outputCost },
    pricesUsed,
    assumptions,
    officialSourceUrl: model.officialSourceUrl,
    lastVerifiedAt: model.lastVerifiedAt,
    source: model.source,
  };
}

function quote(catalog: PriceCatalog, input: EstimateCostInput): CostEstimate {
  const model = findModel(catalog, input.modelId);
  const assumption = input.accessAssumption;
  if (assumption !== undefined && (assumption !== "restricted" || model.accessStatus !== "restricted" ||
      input.modelId !== model.modelId)) {
    throw new UnsupportedPricingError("A restricted scenario requires the exact restricted model ID.");
  }
  return estimateFromModel(model, input, assumption === "restricted");
}

// Never accept a caller's ModelPrice or PriceCatalog as billing authority.
// MCP resolves names against a detached view and quotes against the private copy.
export async function loadPricingSession(options: LoadPricesOptions = {}) {
  const catalog = await loadPrices(options);
  const view = structuredClone(catalog);
  catalog.models.forEach((model, index) => {
    if (!model.rateNotice) return;
    for (const key of ["pricing", "pricingIssue", "effectiveFrom", "rateNotice"]) {
      Object.defineProperty(view.models[index]!, key, Object.getOwnPropertyDescriptor(model, key)!);
    }
  });
  return {
    catalog: view,
    estimate: (input: EstimateCostInput) => quote(catalog, input),
    compare: (ids: string[], workload: Workload) => compareFromCatalog(catalog, ids, workload),
  };
}

export async function estimateCost(input: EstimateCostInput): Promise<CostEstimate> {
  return quote(await loadPrices(input), input);
}

export async function compareModels(modelIds: string[], workload: Workload): Promise<ModelComparison[]> {
  return compareFromCatalog(await loadPrices(workload), modelIds, workload);
}

function compareFromCatalog(catalog: PriceCatalog, modelIds: string[], workload: Workload): ModelComparison[] {
  if (!Array.isArray(modelIds) || modelIds.length === 0) {
    throw new InvalidWorkloadError("modelIds must contain at least one model.");
  }
  return modelIds.map((modelId) => {
    const model = findModel(catalog, modelId);
    return {
      ...estimateFromModel(model, workload),
      displayName: model.displayName,
      providerId: model.providerId,
    };
  }).sort((left, right) => left.total - right.total || left.modelId.localeCompare(right.modelId));
}
