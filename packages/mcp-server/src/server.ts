import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import * as z from "zod/v4";
import {
  currentQuoteIssue,
  loadPricingSession,
  loadPrices,
  UnsupportedPricingError,
  type DataSource,
  type FetchLike,
  type ModelPrice,
  type PriceCatalog,
} from "ai-api-pricing";
import { bundledPriceChangeEvents } from "./generated/bundled-events.js";
import { computePriceImpact, eventDate, type ImpactWorkload } from "./impact.js";
import { bundledModelPageUrls } from "./generated/bundled-pages.js";

const SITEMAP_URL = "https://aicostbudget.com/sitemap.xml";
const PRICE_CHANGES_URL = "https://raw.githubusercontent.com/aicostbudget/ai-api-pricing-data/main/data/price-change-events/events.jsonl";
const MODELS_INDEX_URL = "https://aicostbudget.com/en/models";
const PRICE_MONITOR_URL = "https://aicostbudget.com/en/model-price-monitor";
const CACHE_TTL_MS = 24 * 60 * 60 * 1000;
const FETCH_TIMEOUT_MS = 10_000;

const outputSchema = {
  data: z.record(z.string(), z.unknown()),
  source: z.enum(["live", "bundled"]),
  bundled_fallback: z.boolean(),
  official_source_urls: z.array(z.string().url()),
  verified_at: z.string(),
  aicostbudget_url: z.string().url(),
};

type RawRecord = Record<string, unknown>;

interface ToolEnvelope extends Record<string, unknown> {
  data: RawRecord;
  source: DataSource;
  bundled_fallback: boolean;
  official_source_urls: string[];
  verified_at: string;
  aicostbudget_url: string;
}

export interface PricingMcpServerOptions {
  fetchImpl?: FetchLike;
  pricingSource?: DataSource;
  /** Clock for the in-effect / scheduled split; tests pin it. */
  now?: () => Date;
}

interface PriceChangeResult {
  events: RawRecord[];
  source: DataSource;
  fallbackReason?: string;
}

function asRecord(value: unknown): RawRecord {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("Expected an object");
  }
  return value as RawRecord;
}

// $2.43 for normal amounts; keep significant digits for sub-cent totals ($0.0042).
function formatUsd(value: number): string {
  const fractionDigits = value !== 0 && Math.abs(value) < 0.01 ? 6 : 2;
  return new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", minimumFractionDigits: 2, maximumFractionDigits: fractionDigits }).format(value);
}

function dateOnly(value: string): string {
  return value.slice(0, 10);
}

function unique(values: string[]): string[] {
  return [...new Set(values.filter(Boolean))];
}

function textResult(summary: string, envelope: ToolEnvelope, fallbackReason?: string) {
  const fallback = envelope.bundled_fallback
    ? `\nData source: bundled fallback${fallbackReason ? ` (${fallbackReason})` : ""}.`
    : "";
  const footer = [
    `Official source URL(s): ${envelope.official_source_urls.join(", ") || "none"}`,
    `Verified ${dateOnly(envelope.verified_at)}`,
    `AICostBudget: ${envelope.aicostbudget_url}`,
  ].join("\n");
  return {
    content: [{ type: "text" as const, text: `${summary}${fallback}\n${footer}` }],
    structuredContent: envelope,
  };
}

function errorResult(message: string, footer: { sources?: string[]; verifiedAt?: string; pageUrl?: string } = {}) {
  const suffix = [
    `Official source URL(s): ${(footer.sources ?? []).join(", ") || "none"}`,
    `Verified ${dateOnly(footer.verifiedAt ?? new Date(0).toISOString())}`,
    `AICostBudget: ${footer.pageUrl ?? MODELS_INDEX_URL}`,
  ].join("\n");
  return { isError: true, content: [{ type: "text" as const, text: `${message}\n${suffix}` }] };
}

function slugForModel(modelId: string): string {
  return `${modelId.toLowerCase().replaceAll(".", "-").replace(/[^a-z0-9-]/g, "")}-pricing`;
}

function parseSitemap(xml: string): Set<string> {
  return new Set(
    [...xml.matchAll(/<loc>\s*(https:\/\/aicostbudget\.com\/en\/models\/[^<]+)\s*<\/loc>/g)]
      .map((match) => match[1].trim()),
  );
}

function normalizeSearch(value: string): string {
  return value.toLowerCase().replace(/[^a-z0-9]/g, "");
}

function levenshtein(left: string, right: string): number {
  const row = Array.from({ length: right.length + 1 }, (_, index) => index);
  for (let i = 1; i <= left.length; i += 1) {
    let previous = row[0];
    row[0] = i;
    for (let j = 1; j <= right.length; j += 1) {
      const current = row[j];
      row[j] = Math.min(row[j] + 1, row[j - 1] + 1, previous + (left[i - 1] === right[j - 1] ? 0 : 1));
      previous = current;
    }
  }
  return row[right.length];
}

function suggestions(models: ModelPrice[], query: string): ModelPrice[] {
  const needle = normalizeSearch(query);
  return [...models].sort((left, right) => {
    const leftScore = Math.min(levenshtein(needle, normalizeSearch(left.modelId)), levenshtein(needle, normalizeSearch(left.displayName)));
    const rightScore = Math.min(levenshtein(needle, normalizeSearch(right.modelId)), levenshtein(needle, normalizeSearch(right.displayName)));
    return leftScore - rightScore || left.modelId.localeCompare(right.modelId);
  }).slice(0, 5);
}

function resolveModel(catalog: PriceCatalog, query: string, lookupOnly = false): { model?: ModelPrice; candidates: ModelPrice[] } {
  const needle = normalizeSearch(query);
  const exact = catalog.models.filter(model => [model.modelId, model.displayName].some(value =>
    lookupOnly ? normalizeSearch(value) === needle : value.toLowerCase() === query.trim().toLowerCase()));
  if (exact.length === 1) return { model: exact[0], candidates: exact };
  if (exact.length > 1) return { candidates: exact };
  const partial = catalog.models.filter((model) => {
    const id = normalizeSearch(model.modelId);
    const name = normalizeSearch(model.displayName);
    return id.includes(needle) || name.includes(needle) || needle.includes(id);
  });
  if (lookupOnly && partial.length === 1) return { model: partial[0], candidates: partial };
  return { candidates: partial.length > 0 ? partial.slice(0, 10) : suggestions(catalog.models, query) };
}

async function fetchText(fetchImpl: FetchLike, url: string): Promise<string> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const response = await fetchImpl(url, { signal: controller.signal });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return await response.text();
  } finally {
    clearTimeout(timeout);
  }
}

function parseEvents(jsonl: string): RawRecord[] {
  return jsonl.split(/\r?\n/).filter(Boolean).map((line) => asRecord(JSON.parse(line)));
}

export function createPricingMcpServer(options: PricingMcpServerOptions = {}): McpServer {
  const server = new McpServer({ name: "ai-api-pricing-mcp", version: "0.3.4" });
  const fetchImpl = options.fetchImpl ?? globalThis.fetch;
  let sitemapCache: { expiresAt: number; urls: Set<string> } | undefined;

  async function catalog(): Promise<PriceCatalog> {
    return loadPrices({ source: options.pricingSource, fetchImpl });
  }

  async function modelPage(modelId: string): Promise<string> {
    if (!sitemapCache || sitemapCache.expiresAt <= Date.now()) {
      try {
        if (!fetchImpl) throw new Error("global fetch is unavailable");
        const urls = parseSitemap(await fetchText(fetchImpl, SITEMAP_URL));
        if (urls.size === 0) throw new Error("sitemap has no English model pages");
        sitemapCache = { expiresAt: Date.now() + CACHE_TTL_MS, urls };
      } catch {
        sitemapCache = { expiresAt: Date.now() + CACHE_TTL_MS, urls: new Set(bundledModelPageUrls) };
      }
    }
    const candidate = `${MODELS_INDEX_URL}/${slugForModel(modelId)}`;
    return sitemapCache.urls.has(candidate) ? candidate : MODELS_INDEX_URL;
  }

  async function priceChanges(): Promise<PriceChangeResult> {
    try {
      if (!fetchImpl) throw new Error("global fetch is unavailable");
      return { events: parseEvents(await fetchText(fetchImpl, PRICE_CHANGES_URL)), source: "live" };
    } catch (error) {
      return {
        events: bundledPriceChangeEvents.map(asRecord),
        source: "bundled",
        fallbackReason: error instanceof Error ? error.message : String(error),
      };
    }
  }

  const annotations = { readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true };

  server.registerTool("get_model_price", {
    title: "Get model price",
    description: "Find a model by ID or display name and return source-linked prices.",
    inputSchema: { model: z.string().min(1) },
    outputSchema,
    annotations,
  }, async ({ model }) => {
    const prices = await catalog();
    const resolved = resolveModel(prices, model, true);
    // A unique partial match can drop the Fast service identity from a Highspeed query.
    if (resolved.model?.modelId === "kimi-k2.7-code" && normalizeSearch(model).includes("kimik27codehighspeed")) {
      return errorResult("Kimi K2.7 Code Highspeed requires separate Fast pricing. This catalog cannot verify the Fast rate. Do not use Standard or Batch prices.", {
        sources: [resolved.model.officialSourceUrl],
        verifiedAt: resolved.model.lastVerifiedAt,
      });
    }
    if (!resolved.model) {
      const names = resolved.candidates.map((candidate) => candidate.modelId);
      const newest = resolved.candidates.map((candidate) => candidate.lastVerifiedAt).sort().at(-1) ?? prices.lastVerifiedAt;
      return errorResult(`Ambiguous or unknown model '${model}'. Did you mean: ${names.join(", ") || "no close match"}?`, {
        sources: unique(resolved.candidates.map((candidate) => candidate.officialSourceUrl)),
        verifiedAt: newest,
      });
    }
    const page = await modelPage(resolved.model.modelId);
    // The sitemap lookup can cross the cutoff after the catalog was loaded.
    const historical = currentQuoteIssue(resolved.model.providerId, resolved.model.modelId);
    if (historical) resolved.model.pricingIssue = historical;
    const envelope: ToolEnvelope = {
      data: { model: resolved.model },
      source: prices.source,
      bundled_fallback: prices.source === "bundled",
      official_source_urls: [resolved.model.officialSourceUrl],
      verified_at: resolved.model.lastVerifiedAt,
      aicostbudget_url: page,
    };
    return textResult(`${resolved.model.displayName} (${resolved.model.modelId})\n${JSON.stringify({ ...resolved.model.pricing, pricingTiers: resolved.model.pricingTiers, pricingIssue: resolved.model.pricingIssue, rateNotice: resolved.model.rateNotice, status: resolved.model.status, accessStatus: resolved.model.accessStatus }, null, 2)}`, envelope, prices.fallbackReason);
  });

  server.registerTool("list_models", {
    title: "List models",
    description: "List source-linked models, optionally filtering by provider and maximum base token prices. Check request tiers before estimating.",
    inputSchema: {
      provider: z.string().min(1).optional(),
      max_input_price: z.number().nonnegative().optional(),
      max_output_price: z.number().nonnegative().optional(),
    },
    outputSchema,
    annotations,
  }, async ({ provider, max_input_price, max_output_price }) => {
    const prices = await catalog();
    const models = prices.models.map(model => {
      const issue = currentQuoteIssue(model.providerId, model.modelId);
      return issue ? {...model, pricingIssue: issue} : model;
    }).filter((model) =>
      ((max_input_price === undefined && max_output_price === undefined) ||
        (!currentQuoteIssue(model.providerId, model.modelId) && !model.pricingIssue && model.accessStatus !== "restricted")) &&
      (!provider || model.providerId.toLowerCase() === provider.toLowerCase()) &&
      (max_input_price === undefined || (model.pricing.input !== null && model.pricing.input <= max_input_price)) &&
      (max_output_price === undefined || (model.pricing.output !== null && model.pricing.output <= max_output_price)));
    const envelope: ToolEnvelope = {
      data: { models },
      source: prices.source,
      bundled_fallback: prices.source === "bundled",
      official_source_urls: unique(models.map((model) => model.officialSourceUrl)),
      verified_at: models.map((model) => model.lastVerifiedAt).sort().at(-1) ?? prices.lastVerifiedAt,
      aicostbudget_url: MODELS_INDEX_URL,
    };
    return textResult(`${models.length} model(s) matched.\n${models.map((model) => `${model.modelId}: input ${model.pricing.input}, output ${model.pricing.output}${model.rateNotice ? " — " + model.rateNotice : ""}${currentQuoteIssue(model.providerId, model.modelId) ? " (historical rates only; unavailable for current estimates)" : ""}`).join("\n")}`, envelope, prices.fallbackReason);
  });

  server.registerTool("estimate_monthly_cost", {
    title: "Estimate monthly cost",
    description: "Estimate monthly token cost from request volume, with optional cached-input and batch pricing.",
    inputSchema: {
      model: z.string().min(1),
      input_tokens_per_request: z.number().int().nonnegative(),
      output_tokens_per_request: z.number().int().nonnegative(),
      requests_per_month: z.number().int().nonnegative(),
      cached_input_ratio: z.number().min(0).max(1).optional(),
      short_context: z.boolean().optional(),
      endpoint: z.enum(["global","regional","us-geo","eu-geo","us-multi"]).optional(),
      processing_mode: z.enum(["standard","batch","priority","flex"]).optional(),
      modality: z.enum(["text","text-to-audio","audio-to-text"]).optional(),
      cache_write_5m_tokens: z.number().int().nonnegative().optional(),
      cache_write_1h_tokens: z.number().int().nonnegative().optional(),
      use_batch: z.boolean().optional(),
      access_assumption: z.literal("restricted").optional().describe("Single-model budget only. Assumes verified access; does not grant or verify access."),
    },
    outputSchema,
    annotations,
  }, async (args) => {
    const session = await loadPricingSession({ source: options.pricingSource, fetchImpl });
    const prices = session.catalog;
    const resolved = resolveModel(prices, args.model);
    if (!resolved.model) {
      return errorResult(`Ambiguous or unknown model '${args.model}'. Did you mean: ${resolved.candidates.map((model) => model.modelId).join(", ")}?`, {
        sources: unique(resolved.candidates.map((model) => model.officialSourceUrl)),
        verifiedAt: resolved.candidates.map((model) => model.lastVerifiedAt).sort().at(-1) ?? prices.lastVerifiedAt,
      });
    }
    try {
      const page = resolved.model.rateNotice ? await modelPage(resolved.model.modelId) : undefined;
      const estimate = session.estimate({
        modelId: args.access_assumption ? args.model : resolved.model.modelId,
        accessAssumption: args.access_assumption,
        inputTokens: args.input_tokens_per_request,
        outputTokens: args.output_tokens_per_request,
        requests: args.requests_per_month,
        cachedInputRatio: args.cached_input_ratio,
        shortContext: args.short_context, endpoint: args.endpoint, processingMode: args.processing_mode, modality: args.modality,
        cacheWrite5mTokens: args.cache_write_5m_tokens, cacheWrite1hTokens: args.cache_write_1h_tokens,
        batch: args.use_batch,
      });
      const envelope: ToolEnvelope = {
        data: { estimate, requests_per_month: args.requests_per_month },
        source: estimate.source,
        bundled_fallback: estimate.source === "bundled",
        official_source_urls: [estimate.officialSourceUrl],
        verified_at: estimate.lastVerifiedAt,
        aicostbudget_url: page ?? await modelPage(estimate.modelId),
      };
      const retired = currentQuoteIssue(resolved.model.providerId, resolved.model.modelId);
      if (retired) throw new UnsupportedPricingError(retired);
      return textResult(
        `${estimate.accessAssumption ? "Conditional budget assuming restricted access (not verified). " : ""}${resolved.model.rateNotice ? resolved.model.rateNotice + "\n" : ""}Estimated monthly cost: ${formatUsd(estimate.total)}\n${JSON.stringify(estimate.breakdown, null, 2)}`,
        envelope,
        estimate.source === "bundled" ? prices.fallbackReason : undefined,
      );
    } catch (error) {
      return errorResult(error instanceof Error ? error.message : String(error), {
        sources: [resolved.model.officialSourceUrl],
        verifiedAt: resolved.model.lastVerifiedAt,
        pageUrl: await modelPage(resolved.model.modelId),
      });
    }
  });

  server.registerTool("compare_models", {
    title: "Compare models",
    description: "Compare monthly costs for multiple models and sort them from lowest to highest total.",
    inputSchema: {
      models: z.array(z.string().min(1)).min(1),
      input_tokens_per_request: z.number().int().nonnegative(),
      output_tokens_per_request: z.number().int().nonnegative(),
      requests_per_month: z.number().int().nonnegative(),
      cached_input_ratio: z.number().min(0).max(1).optional(),
      short_context: z.boolean().optional(),
      endpoint: z.enum(["global","regional","us-geo","eu-geo","us-multi"]).optional(),
      processing_mode: z.enum(["standard","batch","priority","flex"]).optional(),
      modality: z.enum(["text","text-to-audio","audio-to-text"]).optional(),
      cache_write_5m_tokens: z.number().int().nonnegative().optional(),
      cache_write_1h_tokens: z.number().int().nonnegative().optional(),
      use_batch: z.boolean().optional(),
    },
    outputSchema,
    annotations,
  }, async (args) => {
    const session = await loadPricingSession({ source: options.pricingSource, fetchImpl });
    const prices = session.catalog;
    const resolved = args.models.map((query) => ({ query, result: resolveModel(prices, query) }));
    const ambiguous = resolved.find((item) => !item.result.model);
    if (ambiguous) {
      return errorResult(`Ambiguous or unknown model '${ambiguous.query}'. Did you mean: ${ambiguous.result.candidates.map((model) => model.modelId).join(", ")}?`, {
        sources: unique(ambiguous.result.candidates.map((model) => model.officialSourceUrl)),
        verifiedAt: ambiguous.result.candidates.map((model) => model.lastVerifiedAt).sort().at(-1) ?? prices.lastVerifiedAt,
      });
    }
    const modelIds = resolved.map((item) => item.result.model!.modelId);
    try {
      const comparisons = session.compare(modelIds, {
        inputTokens: args.input_tokens_per_request,
        outputTokens: args.output_tokens_per_request,
        requests: args.requests_per_month,
        cachedInputRatio: args.cached_input_ratio,
        shortContext: args.short_context, endpoint: args.endpoint, processingMode: args.processing_mode, modality: args.modality,
        cacheWrite5mTokens: args.cache_write_5m_tokens, cacheWrite1hTokens: args.cache_write_1h_tokens,
        batch: args.use_batch,
      });
      const envelope: ToolEnvelope = {
        data: { comparisons, requests_per_month: args.requests_per_month },
        source: comparisons[0]?.source ?? prices.source,
        bundled_fallback: comparisons[0]?.source === "bundled",
        official_source_urls: unique(comparisons.map((comparison) => comparison.officialSourceUrl)),
        verified_at: comparisons.map((comparison) => comparison.lastVerifiedAt).sort().at(-1) ?? prices.lastVerifiedAt,
        aicostbudget_url: MODELS_INDEX_URL,
      };
      return textResult(
        comparisons.map(comparison => {
          const notice = prices.models.find(m => m.modelId === comparison.modelId)?.rateNotice;
          return `${comparison.modelId}: ${formatUsd(comparison.total)}${notice ? " — " + notice : ""}`;
        }).join("\n"),
        envelope,
        comparisons[0]?.source === "bundled" ? prices.fallbackReason : undefined,
      );
    } catch (error) {
      return errorResult(error instanceof Error ? error.message : String(error), {
        sources: unique(resolved.map((item) => item.result.model!.officialSourceUrl)),
        verifiedAt: resolved.map((item) => item.result.model!.lastVerifiedAt).sort().at(-1) ?? prices.lastVerifiedAt,
      });
    }
  });

  server.registerTool("price_changes", {
    title: "Price changes",
    description: "List up to 20 newest source-linked price-change events.",
    inputSchema: {
      since: z.string().date().optional(),
      provider: z.string().min(1).optional(),
    },
    outputSchema,
    annotations,
  }, async ({ since, provider }) => {
    const result = await priceChanges();
    const events = result.events.filter((event) =>
      (!provider || String(event.provider_id).toLowerCase() === provider.toLowerCase()) &&
      (!since || String(event.detected_at ?? event.verified_at ?? event.effective_from) >= since))
      .sort((left, right) => String(right.detected_at ?? right.verified_at).localeCompare(String(left.detected_at ?? left.verified_at)))
      .slice(0, 20);
    const sources = unique(events.flatMap((event) => [
      typeof event.official_source_url === "string" ? event.official_source_url : "",
      typeof event.announcement_url === "string" ? event.announcement_url : "",
    ]));
    const verifiedAt = events.map((event) => String(event.verified_at ?? "")).sort().at(-1) || "1970-01-01";
    const envelope: ToolEnvelope = {
      data: { events },
      source: result.source,
      bundled_fallback: result.source === "bundled",
      official_source_urls: sources,
      verified_at: verifiedAt,
      aicostbudget_url: PRICE_MONITOR_URL,
    };
    return textResult(`${events.length} price change(s).\n${events.map((event) => `${event.detected_at}: ${event.provider_id}/${event.model_id} ${event.change_type}`).join("\n")}`, envelope, result.fallbackReason);
  });

  server.registerTool("get_price_impact", {
    title: "Get price impact",
    description: "Show what each recorded price change of one model does to a monthly workload: the monthly cost before and after, the difference, and whether the change is in effect or only announced.",
    inputSchema: {
      model: z.string().min(1),
      input_tokens_per_request: z.number().int().nonnegative(),
      output_tokens_per_request: z.number().int().nonnegative(),
      requests_per_month: z.number().int().nonnegative(),
      cached_input_ratio: z.number().min(0).max(1).optional(),
      since: z.string().date().optional(),
      include_scheduled: z.boolean().optional(),
      endpoint: z.literal("global").optional(),
      processing_mode: z.literal("standard").optional(),
      modality: z.literal("text").optional(),
      use_batch: z.literal(false).optional(),
      cache_write_5m_tokens: z.literal(0).optional(),
      cache_write_1h_tokens: z.literal(0).optional(),
    },
    outputSchema,
    annotations,
  }, async (args) => {
    const session = await loadPricingSession({ source: options.pricingSource, fetchImpl });
    const prices = session.catalog;
    const resolved = resolveModel(prices, args.model);
    if (!resolved.model) {
      return errorResult(`Ambiguous or unknown model '${args.model}'. Did you mean: ${resolved.candidates.map((model) => model.modelId).join(", ")}?`, {
        sources: unique(resolved.candidates.map((model) => model.officialSourceUrl)),
        verifiedAt: resolved.candidates.map((model) => model.lastVerifiedAt).sort().at(-1) ?? prices.lastVerifiedAt,
      });
    }
    const model = resolved.model;
    const pageUrl = await modelPage(model.modelId);
    const workload: ImpactWorkload = {
      inputTokensPerRequest: args.input_tokens_per_request,
      outputTokensPerRequest: args.output_tokens_per_request,
      requestsPerMonth: args.requests_per_month,
      cachedInputRatio: args.cached_input_ratio ?? 0,
    };
    const fail = (message: string) => errorResult(message, { sources: [model.officialSourceUrl], verifiedAt: model.lastVerifiedAt, pageUrl });
    // The events carry the standard per-1M-token rates only, so a request that the catalog prices from a long-context tier cannot be evaluated.
    try {
      const probe = session.estimate({ modelId: model.modelId, inputTokens: workload.inputTokensPerRequest, outputTokens: 0 });
      const tier = probe.pricesUsed.tierId ? model.pricingTiers.find((candidate) => candidate.id === probe.pricesUsed.tierId) : undefined;
      const standard = model.pricing;
      if (tier && (tier.input !== standard.input || tier.output !== standard.output || tier.cachedInput !== standard.cachedInput)) {
        return fail(`A request of ${workload.inputTokensPerRequest} input tokens is priced from the ${tier.id} tier for ${model.modelId}, at rates other than the standard ones. Price-change events carry only the standard rates, so the impact cannot be calculated for this workload.`);
      }
    } catch (error) {
      if (error instanceof UnsupportedPricingError) return fail(error.message);
      // A missing current price does not stop the impact calculation: the events carry their own prices.
    }
    const result = await priceChanges();
    // The event fetch can straddle retirement after the initial eligibility probe.
    const retired = currentQuoteIssue(model.providerId, model.modelId);
    if (retired) return fail(retired);
    if (model.rateNotice && model.pricingIssue) return fail(model.pricingIssue);
    const today = (options.now?.() ?? new Date()).toISOString().slice(0, 10);
    const impact = computePriceImpact(result.events, model.modelId, workload, { since: args.since, includeScheduled: args.include_scheduled, today });
    const eventDates = result.events.map((event) => eventDate(event)).filter(Boolean).sort();
    const feedStart = eventDates[0] ?? null;

    let currentMonthly: number | null = null;
    try {
      currentMonthly = session.estimate({ modelId: model.modelId,
        inputTokens: workload.inputTokensPerRequest, outputTokens: workload.outputTokensPerRequest,
        cachedInputRatio: workload.cachedInputRatio, requests: workload.requestsPerMonth,
      }).total;
    } catch {
      currentMonthly = null;
    }
    const notes = [
      ...(model.rateNotice ? [model.rateNotice] : []),
      "Prices are the standard per-1M-token rates in the price-change events, before taxes, negotiated discounts, credits, and provider rounding.",
      ...(model.rateNotice && currentMonthly !== null ? [`Current Global estimate: ${formatUsd(currentMonthly)} per month. Historical events retain their original rates.`] : []),
      feedStart ? `The event feed starts on ${feedStart}; earlier changes are not in it.` : "The event feed has no events.",
    ];
    const newestInEffect = impact.entries.find((entry) => entry.status === "in_effect");
    if (currentMonthly !== null && newestInEffect && Math.abs(newestInEffect.after_monthly_usd - currentMonthly) > 1e-9 * Math.max(1, Math.abs(currentMonthly))) {
      notes.push(`The newest change in effect ends at ${formatUsd(newestInEffect.after_monthly_usd)} a month, but the current catalog price gives ${formatUsd(currentMonthly)}, so a later change is not in the event feed.`);
    }
    const sources = unique([model.officialSourceUrl, ...impact.entries.flatMap((entry) => [entry.official_source_url ?? "", entry.announcement_url ?? ""])]);
    const verifiedAt = result.events
      .filter((event) => String(event.model_id).toLowerCase() === model.modelId.toLowerCase())
      .map((event) => String(event.verified_at ?? "")).sort().at(-1) || model.lastVerifiedAt;
    const envelope: ToolEnvelope = {
      data: {
        model: { model_id: model.modelId, display_name: model.displayName },
        workload: { ...workload },
        entries: impact.entries,
        skipped: impact.skipped,
        net: impact.net,
        net_unavailable_reason: impact.net_unavailable_reason,
        current_monthly_usd: currentMonthly,
        event_feed: { source: result.source, earliest_event_date: feedStart, events_checked: result.events.length },
        notes,
      },
      source: result.source,
      bundled_fallback: result.source === "bundled",
      official_source_urls: sources,
      verified_at: verifiedAt,
      aicostbudget_url: pageUrl,
    };
    const percent = (value: number | null) => value === null ? "" : ` (${value > 0 ? "+" : value < 0 ? "−" : ""}${Math.abs(value).toFixed(1)}%)`;
    const money = (value: number) => `${value < 0 ? "−" : value > 0 ? "+" : ""}${formatUsd(Math.abs(value))}`;
    const label = (entry: { date: string; status: string; date_basis: string }) =>
      entry.status === "scheduled" ? `${entry.date} (announced, not yet in effect)` : entry.date_basis === "first_observed" ? `${entry.date} (first seen by the monitor)` : entry.date;
    const lines = [
      `${model.displayName} (${model.modelId}): ${impact.entries.length} price change(s) priced for ${workload.requestsPerMonth} requests a month, ${workload.inputTokensPerRequest} input and ${workload.outputTokensPerRequest} output tokens each, ${Math.round(workload.cachedInputRatio * 100)}% of input cached.`,
      ...impact.entries.map((entry) => `${label(entry)}: ${formatUsd(entry.before_monthly_usd)} to ${formatUsd(entry.after_monthly_usd)} a month, ${money(entry.delta_monthly_usd)}${percent(entry.delta_percent)}: ${entry.direction.replaceAll("_", " ")}`),
      ...impact.skipped.map((item) => `${label(item)}: not priced. ${item.reason}`),
      impact.net
        ? `Net across ${impact.net.changes} change(s) in effect, ${impact.net.from_date} to ${impact.net.to_date}: ${formatUsd(impact.net.before_monthly_usd)} to ${formatUsd(impact.net.after_monthly_usd)} a month, ${money(impact.net.delta_monthly_usd)}${percent(impact.net.delta_percent)}.`
        : `No net total: ${impact.net_unavailable_reason}`,
      ...notes,
    ];
    return textResult(lines.join("\n"), envelope, result.fallbackReason);
  });

  return server;
}
