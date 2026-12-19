// SPDX-License-Identifier: Apache-2.0
/** The dated Vietnamese evidence exported by the Trading Agents desktop. */

import { createHash } from "node:crypto";
import { open } from "node:fs/promises";
import { z } from "zod";
import { indicatorsOf } from "../../compute/indicators.js";
import { addDays, isCalendarDate } from "../../contracts/index.js";
import type {
  Capability,
  DailyBars,
  DataProvider,
  Instrument,
  InstrumentMatch,
  Quote,
  QuoteBatch,
  Statement,
} from "../capabilities.js";
import { DataError } from "../errors.js";
import { parseInstrument } from "../instrument-key.js";
import { archivedBankScreen, archivedOutlook } from "./banks.js";
import { archivedActions, archivedFilings, BID_RESULT } from "./disclosures.js";
import { bidNoticeSample } from "./insider.js";
import { archivedMacro } from "./macro.js";
import { archivedNews } from "./news.js";

const SOURCE = "Vietcap public data, Trading Agents Vietnam archive";
const WINDOW = 32 * 1024 * 1024;
const DAY = z.string().refine(isCalendarDate);
const BAR = z
  .object({
    date: DAY,
    open: z.number().positive(),
    high: z.number().positive(),
    low: z.number().positive(),
    close: z.number().positive(),
    volume: z.number().nonnegative(),
  })
  .refine(({ open, high, low, close }) => low <= Math.min(open, close) && high >= Math.max(open, close));
const ROW = z
  .object({
    ticker: z.string(),
    yearReport: z.number().int().min(1900).max(9999),
    lengthReport: z.number().int().min(1).max(5),
    publicDate: z.string(),
  })
  .catchall(z.unknown());
const STATEMENT = z.object({
  fields: z.record(z.string(), z.string()),
  quarters: z.array(ROW),
  years: z.array(ROW),
});
const METRIC = z.object({ value: z.unknown(), unit: z.string(), asof: z.string(), status: z.string() });
const BANK_ROW = z.object({
  ticker: z.enum(["BID", "CTG", "VCB", "MBB", "TCB", "ACB"]),
  price_vnd: z.number().positive(),
  pb: z.number().positive().nullable(),
  pe_ttm: z.number().positive().nullable(),
  bvps_vnd: z.number().positive().nullable(),
  valuation_basis: z.string(),
});
const COMPARISON = z.object({
  status: z.literal("available"),
  quote_date: DAY,
  statement_quarter: z.tuple([z.number().int(), z.number().int().min(1).max(4)]),
  target: BANK_ROW,
  peers: z.array(BANK_ROW).min(3).max(5),
});
const SNAPSHOT = z.object({
  ticker: z.string().regex(/^[A-Z0-9]{2,12}\.VN$/),
  company_name: z.string().max(300),
  exchange: z.enum(["HOSE", "HNX", "UPCOM"]),
  currency: z.literal("VND"),
  analysis_date: DAY,
  provider: z.literal("Vietcap public market data"),
  fingerprint: z.string().regex(/^[0-9a-f]{64}$/),
  prices: z.array(BAR).min(1),
  benchmark: z.array(BAR).default([]),
  price_basis: z.object({ description: z.string().max(4000).optional() }),
  statements: z.object({ income: STATEMENT, balance: STATEMENT, cash: STATEMENT }),
  sources: z.array(
    z.object({
      name: z.string(),
      url: z.string().optional(),
      sha256: z.unknown().optional(),
      published: z.unknown().optional(),
      status: z.unknown().optional(),
    }),
  ),
  filings_catalog: z.unknown().optional(),
  filing_excerpts: z.unknown().optional(),
  stock_actions: z.unknown().optional(),
  relative_valuation: z.unknown().optional(),
  issuer_outlook: z.unknown().optional(),
  bank_screen: z.unknown().optional(),
  post_rights_basis_verified: z.boolean().optional(),
  insider_dealings: z.unknown().optional(),
  share_registry: z.unknown().optional(),
  news: z.unknown().optional(),
  news_coverage: z.unknown().optional(),
  market_news: z.unknown().optional(),
  domestic_macro: z.unknown().optional(),
  metrics: z
    .object({
      market_cap_at_canonical_close: METRIC.optional(),
      pe_ttm: METRIC.optional(),
      pb: METRIC.optional(),
      cash_dividend_yield_365d: METRIC.optional(),
    })
    .default({}),
  company_profile: z
    .object({
      ticker: z.string().optional(),
      status: z.string(),
      observed_at: z.string(),
      sector: z.string().nullish(),
      description_en: z.string().optional(),
      description_vi: z.string().optional(),
    })
    .nullish(),
});

type Snapshot = z.infer<typeof SNAPSHOT>;
type Row = z.infer<typeof ROW>;
type Bars = z.infer<typeof BAR>[];
type StatementKind = keyof Snapshot["statements"];

const KINDS = { income_statement: "income", balance_sheet: "balance", cash_flow: "cash" } as const;

export async function loadVietnamSnapshot(path: string) {
  const file = await open(path, "r");
  try {
    const info = await file.stat();
    if (!info.isFile() || info.size < 1 || info.size > WINDOW)
      throw new Error("The Vietnam snapshot must be a regular JSON file of at most 32 MiB.");
    const bytes = await file.readFile();
    return {
      ...vietnamSnapshot(JSON.parse(bytes.toString("utf8"))),
      fileDigest: createHash("sha256").update(bytes).digest("hex"),
    };
  } finally {
    await file.close();
  }
}

function fail(kind: "unsupported" | "no_data" | "invalid" | "unavailable", message: string): never {
  throw new DataError(kind, message, { source: SOURCE });
}

function statementUrl(snapshot: Snapshot, kind: StatementKind) {
  const value = snapshot.sources.find((source) => source.name === kind)?.url;
  if (!value) return undefined;
  try {
    const source = new URL(value);
    if (source.origin === "https://iq.vietcap.com.vn" && !source.username && !source.password)
      return source.toString();
  } catch {
    // An unrecognized receipt is omitted; the dataset still names Vietcap.
  }
  return undefined;
}

function lineUnit(label: string) {
  if (/\beps\b|earnings per share|vnd\s*\/\s*share/i.test(label)) return "VND/share";
  if (/number of (?:outstanding |ordinary |common )?shares|weighted (?:average|mean).*shares/i.test(label))
    return "shares";
  if (/\(%\)|\bpercent(?:age)?\b/i.test(label)) return "%";
  if (/\bratio\b|\bmargin\b|dividend yield/i.test(label)) return null;
  return "VND";
}

function periodEnd(row: Row, annual: boolean) {
  if (annual) return row.lengthReport === 5 ? `${row.yearReport}-12-31` : undefined;
  const suffix = ["03-31", "06-30", "09-30", "12-31"][row.lengthReport - 1];
  if (!suffix) return undefined;
  return `${row.yearReport}-${suffix}`;
}

function periods(snapshot: Snapshot, kind: StatementKind, annual: boolean) {
  const section = snapshot.statements[kind];
  const sourceUrl = statementUrl(snapshot, kind);
  const ticker = snapshot.ticker.slice(0, -3);
  const byEnd = new Map<string, { row: Row; date: string }>();
  for (const row of annual ? section.years : section.quarters) {
    const date = row.publicDate.slice(0, 10);
    const end = periodEnd(row, annual);
    if (
      !(row.ticker === ticker || row.ticker === snapshot.ticker) ||
      !end ||
      !isCalendarDate(date) ||
      date < end ||
      date > snapshot.analysis_date
    )
      continue;
    const prior = byEnd.get(end);
    if (!prior || prior.date < date) byEnd.set(end, { row, date });
    else if (prior.date === date && Object.keys(section.fields).some((key) => prior.row[key] !== row[key]))
      fail("unavailable", `Vietcap has conflicting ${ticker} records for ${end} published on ${date}.`);
  }
  return [...byEnd.entries()]
    .sort(([a], [b]) => b.localeCompare(a))
    .map(([end, { row, date }]) => ({
      period_end: end,
      publication: {
        date,
        ...(sourceUrl ? { source_url: sourceUrl } : {}),
        basis:
          kind === "cash" && !annual
            ? "Cash flow as reported; cumulative versus discrete quarter has not been established."
            : "Provider statement as retained on the analysis date; later restatements are not tracked here.",
      },
      lines: Object.entries(section.fields).map(([key, label]) => ({
        line: label,
        value: typeof row[key] === "number" && Number.isFinite(row[key]) ? (row[key] as number) : null,
        unit: lineUnit(label),
        ...(annual && kind !== "balance" ? { period_start: `${row.yearReport}-01-01` } : {}),
      })),
    }));
}

export function vietnamSnapshot(input: unknown): { provider: DataProvider; asof: string } {
  const parsed = SNAPSHOT.safeParse(input);
  if (!parsed.success) throw new Error("Invalid Vietnamese price/statement snapshot.");
  const snapshot = parsed.data;
  const asof = snapshot.analysis_date;
  for (const bars of [snapshot.prices, snapshot.benchmark]) {
    let prior = "";
    for (const row of bars) {
      if (row.date > asof || row.date <= prior)
        throw new Error("Vietnamese bars must be unique, ordered and on or before the analysis date.");
      prior = row.date;
    }
  }
  const security: Instrument = {
    key: snapshot.ticker,
    name: snapshot.company_name,
    venue: snapshot.exchange,
    currency: snapshot.currency,
    classification: { instrument_type: "stock" },
  };
  const index: Instrument = {
    key: "VNINDEX.VN",
    name: "VN-Index",
    venue: "HOSE",
    classification: { instrument_type: "index" },
  };
  const basis = snapshot.price_basis.description ?? "Vietcap daily bars as retained by the desktop.";
  const noticeSample =
    snapshot.ticker === "BID.VN"
      ? bidNoticeSample(snapshot.insider_dealings, snapshot.share_registry, asof)
      : undefined;

  function instrumentFor(symbol: string): { instrument: Instrument; bars: Bars; price_basis: string } {
    const { kind, id } = parseInstrument(symbol);
    if (kind !== "security") fail("unsupported", `Vietnam archive cannot answer ${symbol}.`);
    if (id === snapshot.ticker || id === `${snapshot.exchange}:${snapshot.ticker.slice(0, -3)}`)
      return { instrument: security, bars: snapshot.prices, price_basis: basis };
    if (id === "VNINDEX.VN" && snapshot.benchmark.length)
      return {
        instrument: index,
        bars: snapshot.benchmark,
        price_basis: "Vietcap VN-Index daily index points.",
      };
    if (/\.VN$|^(?:HOSE|HNX|UPCOM):/.test(id))
      fail("no_data", `No Vietnamese archive for ${symbol} on ${asof}.`);
    return fail("unsupported", `Use the explicit Vietnam symbol ${snapshot.ticker} or VNINDEX.VN.`);
  }

  function daily(symbol: string, { from, to }: { from: string; to: string }): DailyBars {
    const observed = instrumentFor(symbol);
    if (!isCalendarDate(from) || !isCalendarDate(to) || from > to)
      fail("invalid", "The daily price window must have ordered calendar dates.");
    const rows = observed.bars.filter((row) => from <= row.date && row.date <= to);
    const [first] = observed.bars;
    const [start] = rows;
    const last = rows.at(-1);
    if (!first || !start || !last)
      fail("no_data", `No retained completed sessions for ${symbol} in that window.`);
    return {
      instrument: observed.instrument,
      price_basis: observed.price_basis,
      bars: rows.map((row) => ({ ...row, revision: "final" })),
      coverage: {
        from: start.date,
        through: last.date,
        complete: null,
        history_from: first.date,
        missing_sessions: 0,
        ...(to > asof ? { complete_reason: `Archive ends on analysis date ${asof}.` } : {}),
      },
      earlier_end: start.date > first.date ? addDays(start.date, -1) : null,
    };
  }

  function quote(symbol: string): Quote {
    const observed = instrumentFor(symbol);
    const close = observed.bars.at(-1);
    if (!close) fail("no_data", `No retained completed sessions for ${symbol}.`);
    return {
      instrument: observed.instrument,
      quote_kind: "archived daily close",
      price: close.close,
      price_basis: observed.price_basis,
      session_date: close.date,
      day: { open: close.open, low: close.low, high: close.high, volume: close.volume },
    };
  }

  const news = archivedNews(
    snapshot.news,
    snapshot.news_coverage,
    snapshot.market_news,
    asof,
    (symbol) => {
      if (instrumentFor(symbol).instrument !== security)
        fail("no_data", "An index has no issuer headline sample.");
    },
    snapshot.ticker === "BID.VN"
      ? snapshot.sources.map((s) => ({
          url: s.url,
          sha256: String(s.sha256),
          published: String(s.published),
          status: String(s.status),
        }))
      : [],
  );
  const macroSeries = archivedMacro(snapshot.domestic_macro, asof);
  function verifyIssuer(symbol: string) {
    if (instrumentFor(symbol).instrument !== security) fail("no_data", "An index has no issuer disclosures.");
  }
  const filings = archivedFilings(
    snapshot.filings_catalog,
    snapshot.filing_excerpts,
    asof,
    security,
    verifyIssuer,
  );
  const corporateActions = archivedActions(
    snapshot.stock_actions,
    asof,
    security,
    snapshot.prices.at(-1)?.date ?? null,
    verifyIssuer,
  );
  const sample = COMPARISON.safeParse(snapshot.relative_valuation);
  const latest = snapshot.prices.at(-1);
  const comparison =
    sample.success &&
    `${sample.data.target.ticker}.VN` === snapshot.ticker &&
    sample.data.quote_date === latest?.date &&
    sample.data.target.price_vnd === latest.close &&
    new Set([sample.data.target, ...sample.data.peers].map((x) => x.ticker)).size ===
      sample.data.peers.length + 1
      ? sample.data
      : undefined;
  const issuer = z
    .object({
      issuer_result: BID_RESULT.extend({
        research_only: z.object({
          quote_date: DAY,
          close_vnd: z.number().positive(),
          market_cap_vnd: z.number().positive(),
          parent_equity_q3_vnd: z.number().positive(),
          parent_profit_ttm_q3_vnd: z.number().positive(),
        }),
      }),
    })
    .safeParse(snapshot.stock_actions);
  const issued = issuer.success ? issuer.data.issuer_result : undefined;
  const issuerBasis = issued?.research_only;
  const issuerFacts =
    issued &&
    issuerBasis &&
    corporateActions &&
    snapshot.post_rights_basis_verified !== true &&
    snapshot.ticker === "BID.VN" &&
    snapshot.exchange === "HOSE" &&
    comparison?.target.valuation_basis === "issuer_voting_shares_research_only" &&
    comparison.statement_quarter.join("-") === "2026-3" &&
    issuerBasis.quote_date === comparison.quote_date &&
    issuerBasis.quote_date >= issued.published &&
    issuerBasis.close_vnd === comparison.target.price_vnd &&
    issuerBasis.market_cap_vnd === issuerBasis.close_vnd * issued.outstanding &&
    comparison.target.pb === issuerBasis.market_cap_vnd / issuerBasis.parent_equity_q3_vnd &&
    comparison.target.pe_ttm === issuerBasis.market_cap_vnd / issuerBasis.parent_profit_ttm_q3_vnd
      ? {
          price_to_book: comparison.target.pb,
          pe_ratio: comparison.target.pe_ttm,
          market_cap_price_date: issuerBasis.quote_date,
          market_cap_basis:
            "BIDV 11343 voting shares, research only. VSDC balance differs. No settlement inference.",
        }
      : undefined;
  const crossSections = archivedBankScreen(snapshot.bank_screen, snapshot.ticker, asof);
  const provider: DataProvider = {
    name: SOURCE,
    capabilities: {
      instruments: {
        async search(query, kind) {
          const fold = (s: string) =>
            s
              .normalize("NFD")
              .replace(/\p{M}/gu, "")
              .toLowerCase()
              .replaceAll("đ", "d")
              .replace(/[^a-z0-9]+/g, " ")
              .trim();
          const needle = fold(query.replace(/^(security|series):/i, ""));
          const matches: InstrumentMatch[] = [];
          if (!needle) return matches;
          const priceTools = (bars: Bars): Capability[] =>
            bars.length >= 2 ? ["quotes", "priceHistory", "technicals"] : ["quotes", "priceHistory"];
          if (!kind || kind === "security") {
            const symbol = snapshot.ticker.slice(0, -3);
            if (
              [
                symbol,
                snapshot.ticker,
                `${snapshot.exchange}:${symbol}`,
                snapshot.company_name,
                ...(symbol === "BID" ? ["BIDV"] : []),
              ].some((x) => fold(x).includes(needle))
            ) {
              const serves = priceTools(snapshot.prices);
              serves.push("profiles", "statements");
              if (filings) serves.push("filings");
              if (corporateActions) serves.push("corporateActions");
              if (noticeSample) serves.push("ownership");
              matches.push({ key: snapshot.ticker, name: snapshot.company_name, type: "stock", serves });
            }
            if (snapshot.benchmark.length && ["vn index", "vnindex vn"].some((x) => x.includes(needle)))
              matches.push({
                key: "VNINDEX.VN",
                name: "VN-Index",
                type: "index",
                serves: priceTools(snapshot.benchmark),
              });
          }
          if (!kind || kind === "series") {
            for (const meta of (await macroSeries?.search?.("")) ?? []) {
              if (fold(meta.key).includes(needle) || fold(meta.name).includes(needle))
                matches.push({
                  key: `series:${meta.key}`,
                  name: meta.name,
                  type: "economic",
                  serves: ["macroSeries"],
                });
            }
          }
          return matches.sort(
            (a, b) =>
              Number(fold(b.key.replace(/^series:/, "")) === needle) -
              Number(fold(a.key.replace(/^series:/, "")) === needle),
          );
        },
      },
      ...(snapshot.benchmark.length || macroSeries
        ? {
            markets: {
              async view(view) {
                const base = { coverage: null, missing: [], stale: null, more: false };
                if (view === "indices") {
                  const last = snapshot.benchmark.at(-1),
                    prev = snapshot.benchmark.at(-2);
                  if (!last) return fail("no_data", "No VN-Index close retained.");
                  return {
                    ...base,
                    through: last.date,
                    summary: {
                      scope: "VN-Index only. Change from the previous retained close, in points and percent.",
                    },
                    rows: [
                      {
                        instrument: index.key,
                        price: last.close,
                        session: last.date,
                        previous_session: prev?.date ?? null,
                        change: prev
                          ? {
                              absolute: last.close - prev.close,
                              percent: 100 * (last.close / prev.close - 1),
                            }
                          : null,
                      },
                    ],
                  };
                }
                if (view !== "macro")
                  return fail(
                    "unsupported",
                    "Vietnam archives support only indices and macro where available.",
                  );
                const rows = [];
                for (const meta of (await macroSeries?.search?.("")) ?? []) {
                  const series = await macroSeries?.observations?.(meta.key, { limit: 2 });
                  const last = series?.observations.at(-1),
                    prev = series?.observations.at(-2);
                  if (last)
                    rows.push({
                      key: meta.key,
                      name: meta.name,
                      unit: meta.unit,
                      latest: last,
                      previous: prev ?? null,
                      missing: series?.coverage?.missing ?? [],
                    });
                }
                if (!rows.length) return fail("no_data", "No eligible domestic macro series.");
                return {
                  ...base,
                  through: null,
                  summary: {
                    archive_cutoff: asof,
                    scope:
                      "Latest eligible observations by series. Periods and release dates differ. No common observation date.",
                  },
                  rows,
                };
              },
            },
          }
        : {}),
      technicals: {
        async latest(symbol) {
          const { instrument, bars, price_basis } = instrumentFor(symbol);
          const last = bars.at(-1);
          if (!last || bars.length < 2) return fail("no_data", "At least two completed bars are needed.");
          const { columns } = indicatorsOf(
            {
              dates: bars.map((b) => b.date),
              closes: bars.map((b) => b.close),
              highs: bars.map((b) => b.high),
              lows: bars.map((b) => b.low),
            },
            [
              { name: "sma" },
              { name: "ema", periods: [10, 50] },
              { name: "macd" },
              { name: "rsi" },
              { name: "bollinger" },
              { name: "atr" },
              { name: "atr", periods: [5] },
              { name: "adx" },
              { name: "roc", periods: [1] },
            ],
            bars.length - 1,
          );
          const value = (key: string) => columns[key]?.at(-1) ?? null;
          const compare = (a: number | null, b: number | null) =>
            a === null || b === null || a === b ? null : a > b ? "above" : "below";
          const fast = value("sma_50"),
            slow = value("sma_200");
          return {
            instrument,
            through: last.date,
            last_value: { value: last.close, date: last.date },
            window: { bars: bars.length },
            volume_available: bars.some((b) => b.volume > 0),
            price_basis: `${price_basis} TradingAgents indicators on archived daily bars. Uncomputed indicators are omitted.`,
            sma_50: fast,
            sma_200: slow,
            ema_10: value("ema_10"),
            ema_50: value("ema_50"),
            price_vs_sma50: compare(last.close, fast),
            price_vs_sma200: compare(last.close, slow),
            sma50_vs_sma200: compare(fast, slow),
            rsi: value("rsi_14"),
            macd: value("macd_12_26_9"),
            macd_signal: value("macd_signal_12_26_9"),
            macd_histogram: value("macd_histogram_12_26_9"),
            bb_upper: value("bb_upper_20"),
            bb_middle: value("bb_middle_20"),
            bb_lower: value("bb_lower_20"),
            atr: value("atr_14"),
            atr_5: value("atr_5"),
            adx: value("adx_14"),
            roc: value("roc_1"),
          };
        },
      },
      quotes: {
        quote: async (symbol) => quote(symbol),
        async many(symbols) {
          const answer: QuoteBatch = { quotes: [], errors: [] };
          for (const instrument of symbols) {
            try {
              answer.quotes.push({ instrument, quote: quote(instrument) });
            } catch (error) {
              if (!(error instanceof DataError)) throw error;
              answer.errors.push({ instrument, kind: error.kind, message: error.message });
            }
          }
          return answer;
        },
      },
      priceHistory: {
        daily: async (symbol, window) => daily(symbol, window),
        dailyPair: async (symbols, window) => [daily(symbols[0], window), daily(symbols[1], window)],
      },
      ...(news ? { news } : {}),
      ...(macroSeries ? { macroSeries } : {}),
      ...(filings ? { filings } : {}),
      ...(corporateActions ? { corporateActions } : {}),
      ...(crossSections ? { crossSections } : {}),
      profiles: {
        ...(snapshot.ticker === "BID.VN" ? archivedOutlook(snapshot.issuer_outlook, asof, verifyIssuer) : {}),
        async profile(symbol) {
          const parsed = parseInstrument(symbol);
          const peer =
            parsed.kind === "security"
              ? comparison?.peers.find((row) => parsed.id === `${row.ticker}.VN`)
              : undefined;
          if (
            peer &&
            peer.valuation_basis === "verified_current_inputs" &&
            comparison &&
            !(peer.ticker === "BID" && asof >= "2026-12-08") &&
            (peer.pb === null ||
              (peer.bvps_vnd !== null && Math.abs(peer.price_vnd / peer.bvps_vnd - peer.pb) < 1e-7))
          ) {
            return {
              instrument: { key: parsed.id, currency: "VND", venue: "HOSE" },
              country: "Vietnam",
              financial_currency: "VND",
              price_to_book: peer.pb,
              pe_ratio: peer.pe_ttm,
              market_cap_price_date: comparison.quote_date,
              market_cap_basis: `Vietnamese bank comparison only. Statement quarter ${comparison.statement_quarter.join("-Q")}`,
            };
          }
          if (instrumentFor(symbol).instrument !== security)
            fail("no_data", "An index has no issuer profile.");
          const close = quote(symbol).session_date;
          if (!close) fail("no_data", "The issuer has no completed session in this archive.");
          const company = snapshot.company_profile;
          const verifiedCompany =
            company?.ticker === snapshot.ticker &&
            company.status === "available" &&
            company.observed_at.slice(0, 10) === asof;
          const observed = {
            market_cap: ["market_cap_at_canonical_close", "VND"],
            pe_ratio: ["pe_ttm", "ratio"],
            price_to_book: ["pb", "ratio"],
            dividend_yield: ["cash_dividend_yield_365d", "fraction"],
          } as const;
          const facts = Object.fromEntries(
            Object.entries(observed).flatMap(([field, [metric, unit]]) => {
              // Older BID archives can combine a post-dividend quote with the pre-dividend registry.
              if (
                snapshot.ticker === "BID.VN" &&
                asof >= "2026-12-08" &&
                snapshot.post_rights_basis_verified !== true &&
                field !== "dividend_yield"
              )
                return [];
              const entry = snapshot.metrics[metric];
              return entry?.status === "available" &&
                entry.asof === close &&
                entry.unit === unit &&
                typeof entry.value === "number" &&
                Number.isFinite(entry.value)
                ? [[field, entry.value]]
                : [];
            }),
          );
          return {
            instrument: security,
            financial_currency: "VND",
            country: "Vietnam",
            ...(verifiedCompany && company.sector ? { sector: company.sector } : {}),
            ...(verifiedCompany
              ? { description: company.description_en || company.description_vi || null }
              : {}),
            ...(facts.market_cap !== undefined
              ? {
                  market_cap_price_date: close,
                  market_cap_basis: "Canonical closing quote and reconciled share basis.",
                }
              : {}),
            ...facts,
            ...issuerFacts,
          };
        },
      },
      ...(noticeSample
        ? {
            ownership: {
              async transactions(symbol, query) {
                if (instrumentFor(symbol).instrument !== security)
                  fail("no_data", "An index has no issuer insider disclosures.");
                if (query.after || query.codes?.length)
                  fail("unsupported", "A public-disclosure sample has no cursor or SEC transaction codes.");
                if (
                  (query.start && query.start < noticeSample.from) ||
                  (query.end && query.end > asof) ||
                  (query.start ?? noticeSample.from) > (query.end ?? asof)
                )
                  fail(
                    "no_data",
                    `The retained public-disclosure sample covers ${noticeSample.from} to ${asof}.`,
                  );
                return { instrument: security, data: [], filings: [], notice_sample: noticeSample };
              },
            },
          }
        : {}),
      statements: {
        async statement(symbol, query): Promise<Statement> {
          if (instrumentFor(symbol).instrument !== security)
            fail("no_data", "An index has no issuer statements.");
          const records = periods(snapshot, KINDS[query.statement], query.periodType === "annual");
          const end = query.after;
          if (end && !records.some((row) => row.period_end === end))
            fail("invalid", "Use a saved statement cursor.");
          const pending = end ? records.filter((row) => row.period_end < end) : records;
          if (!pending.length)
            fail("no_data", `No eligible ${query.statement} records in the Vietnam archive.`);
          const page = pending.slice(0, query.limit);
          return {
            instrument: security,
            periods: page,
            succession: { registrants: [], stop: null },
            next_cursor: pending.length > page.length ? (page.at(-1)?.period_end ?? null) : null,
          };
        },
      },
    },
  };
  return { provider, asof };
}
