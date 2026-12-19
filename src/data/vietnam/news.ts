// SPDX-License-Identifier: Apache-2.0
/** Retained issuer and market headlines used by the desktop, with their sampling limits. */

import { createHash } from "node:crypto";
import { z } from "zod";
import { isCalendarDate } from "../../contracts/index.js";
import type { Implementation, News } from "../capabilities.js";
import { DataError } from "../errors.js";

const DAY = z.string().refine(isCalendarDate);
const FEED = z.object({
  status: z.enum(["available", "partial", "empty_sample"]),
  start_date: DAY,
  end_date: DAY,
  pages_received: z.number().int().positive(),
  items_retained: z.number().int().nonnegative(),
  provider_last_page_reached: z.boolean(),
});
const ROW = z.object({
  id: z.union([z.string().min(1), z.number().int()]),
  published: z.union([DAY, z.iso.datetime({ offset: true, local: true })]),
  headline: z.string().min(1).max(1000),
  issuer_detail: z.unknown().optional(),
  summary: z.string().nullish(),
  url: z.string().nullish(),
});

function urlOf(raw: string | null | undefined) {
  if (!raw) return null;
  try {
    const url = new URL(raw);
    return ["https:", "http:"].includes(url.protocol) && !url.username && !url.password ? url.href : null;
  } catch {
    return null;
  }
}

const disclosure = z.object({
  url: z.url().refine((s) => s.startsWith("https://bidv.com.vn/wps/wcm/connect/")),
  sha256: z.string().regex(/^[0-9a-f]{64}$/),
  page: z.number().int().positive(),
  feed_date: DAY,
  published: DAY,
  event_date: DAY,
  headline_prefix: z.string().startsWith("BID: "),
  event_type: z.enum(["dividend", "regulation", "related_party_transaction"]),
  summary: z.string().min(1).max(900),
  figures: z.record(z.string().max(150), z.number().nonnegative()),
});
type Receipt = {
  url?: string | undefined;
  sha256?: string | undefined;
  published?: string | undefined;
  status?: string | undefined;
};
function issuerNews(raw: unknown, rawCoverage: unknown, asof: string, receipts: Receipt[]) {
  const feed = FEED.safeParse(rawCoverage);
  const rows = z.array(ROW).safeParse(raw);
  if (!feed.success || !rows.success) return undefined;
  const { start_date, end_date, provider_last_page_reached, items_retained, status } = feed.data;
  const isEmpty = status === "empty_sample";
  if (
    end_date !== asof ||
    start_date > end_date ||
    rows.data.length !== items_retained ||
    isEmpty !== (items_retained === 0) ||
    (isEmpty && !provider_last_page_reached) ||
    rows.data.some(
      ({ published }) => published.slice(0, 10) < start_date || published.slice(0, 10) > end_date,
    )
  )
    return undefined;

  const details = new Map<string, z.infer<typeof disclosure>>();
  const items = rows.data
    .map(({ id, published, headline, summary, url, issuer_detail }) => {
      const key = `vn-${createHash("sha256").update(String(id)).digest("hex").slice(0, 24)}`;
      const parsed = disclosure.safeParse(issuer_detail);
      if (parsed.success) {
        const d = parsed.data;
        if (
          headline.startsWith(d.headline_prefix) &&
          d.feed_date === published.slice(0, 10) &&
          d.event_date <= d.published &&
          d.published <= d.feed_date &&
          url === `${d.url}#page=${d.page}` &&
          receipts.some(
            (r) =>
              r.status === "verified" &&
              r.url === d.url &&
              r.sha256 === d.sha256 &&
              r.published === d.published,
          )
        )
          details.set(key, d);
      }
      const detail = details.get(key);
      return {
        id: key,
        ...(detail ? { publisher: "BIDV (Vietcap feed date)" } : {}),
        published_at: published.slice(0, 10),
        time_kind: "published",
        title: headline,
        url: issuer_detail && !detail ? null : urlOf(url),
        annotations: {
          summary: issuer_detail ? (detail?.summary ?? null) : (summary?.slice(0, 1200) ?? null),
        },
      };
    })
    .sort((a, b) => b.published_at.localeCompare(a.published_at));
  if (new Set(items.map(({ id }) => id)).size !== items.length) return undefined;
  const source = "Vietnam archive issuer headline sample";

  return {
    items,
    details,
    source,
    start_date,
    end_date,
    coverage: { from: start_date, through: end_date, retained: items_retained, provider_last_page_reached },
  };
}

const STAMP = z.iso.datetime({ offset: true });
const MARKET_ROW = z.object({
  id: z.string().regex(/^market:[0-9a-f]{24}$/),
  title: z.string().min(1).max(1000),
  url: z.url().refine((raw) => {
    const url = new URL(raw);
    return (
      url.origin === "https://vneconomy.vn" &&
      !url.username &&
      !url.password &&
      url.pathname.endsWith(".htm") &&
      !url.search &&
      !url.hash
    );
  }),
  published: STAMP,
  first_observed_at: STAMP,
  excerpt: z.string().max(2000),
});
const MARKET = z.object({
  asof: DAY,
  status: z.enum(["available", "partial", "empty_sample"]),
  window_start: STAMP,
  window_end: STAMP,
  records: z.array(MARKET_ROW).max(1000),
  article_limit: z.number().int().positive(),
  eligible_unique_count: z.number().int().nonnegative(),
  omitted_count: z.number().int().nonnegative(),
});
const MARKET_PUBLISHER = "VnEconomy / Tạp chí Kinh tế Việt Nam";

function marketNews(raw: unknown, asof: string) {
  const parsed = MARKET.safeParse(raw);
  if (!parsed.success) return undefined;
  const {
    records,
    asof: dated,
    status,
    window_start,
    window_end,
    article_limit,
    eligible_unique_count,
    omitted_count,
  } = parsed.data;
  const from = Date.parse(window_start);
  const through = Date.parse(window_end);
  const cutoff = Date.parse(`${asof}T23:59:59.999+07:00`);
  if (
    dated !== asof ||
    !Number.isFinite(from) ||
    !Number.isFinite(through) ||
    from > through ||
    through > cutoff ||
    through < Date.parse(`${asof}T00:00:00+07:00`) ||
    records.length > article_limit ||
    eligible_unique_count - records.length !== omitted_count ||
    (status === "empty_sample" && eligible_unique_count !== 0) ||
    (status === "available" && records.length === 0) ||
    new Set(records.map(({ id }) => id)).size !== records.length ||
    new Set(records.map(({ url }) => url)).size !== records.length ||
    records.some(({ published, first_observed_at }) => {
      const p = Date.parse(published);
      const seen = Date.parse(first_observed_at);
      return (
        !Number.isFinite(p) || !Number.isFinite(seen) || p < from || p > through || seen < p || seen > cutoff
      );
    })
  )
    return undefined;

  const items = records
    .map(({ id, title, url, published, first_observed_at, excerpt }) => ({
      id,
      title,
      url,
      publisher: MARKET_PUBLISHER,
      published_at: published,
      first_observed_at,
      time_kind: "published",
      annotations: { summary: excerpt || null },
    }))
    .sort((a, b) => Date.parse(b.published_at) - Date.parse(a.published_at) || a.id.localeCompare(b.id));
  return {
    items,
    source: MARKET_PUBLISHER,
    from,
    through,
    coverage: {
      publisher: MARKET_PUBLISHER,
      from: window_start,
      through: window_end,
      retained: records.length,
      omitted: omitted_count,
      status,
    },
  };
}

function page<Row extends { id: string; title: string; annotations: { summary: string | null } }>(
  items: Row[],
  filter: (row: Row) => boolean,
  query: string | undefined,
  limit: number,
  after: string | undefined,
  scope: string[],
  source: string,
) {
  const term = query?.toLocaleLowerCase("vi");
  const matches = items.filter(
    (row) =>
      filter(row) &&
      (!term || `${row.title} ${row.annotations.summary ?? ""}`.toLocaleLowerCase("vi").includes(term)),
  );
  const selection = createHash("sha256")
    .update(JSON.stringify([scope, term, matches.map(({ id }) => id)]))
    .digest("hex")
    .slice(0, 16);
  const cursorFor = (id: string) => `${selection}.${id}`;
  const offset = after ? matches.findIndex(({ id }) => cursorFor(id) === after) + 1 : 0;
  if (after && (!offset || offset >= matches.length))
    throw new DataError("invalid", "Use the headline cursor from the same filters.", { source });
  const articles = matches.slice(offset, offset + limit);
  const last = articles.at(-1);
  return {
    articles,
    next_cursor: last && offset + articles.length < matches.length ? cursorFor(last.id) : null,
  };
}

function marketTime(value: string | undefined, edge: "start" | "end", fallback: number) {
  if (!value) return fallback;
  const suffix = edge === "start" ? "T00:00:00" : "T23:59:59.999";
  return Date.parse(
    value.length === 10 || value.endsWith(`${suffix}Z`) ? `${value.slice(0, 10)}${suffix}+07:00` : value,
  );
}

export function archivedNews(
  raw: unknown,
  rawCoverage: unknown,
  rawMarket: unknown,
  asof: string,
  verifyIssuer: (symbol: string) => void,
  receipts: Receipt[] = [],
): Implementation<News> | undefined {
  const issuer = issuerNews(raw, rawCoverage, asof, receipts);
  const market = marketNews(rawMarket, asof);
  if (!issuer && !market) return undefined;

  return {
    ...(issuer?.details.size
      ? {
          async article(id: string) {
            const doc = issuer.details.get(id),
              item = issuer.items.find((x) => x.id === id);
            if (!doc || !item)
              throw new DataError("no_data", "No verified issuer attachment for this headline ID.", {
                source: issuer.source,
              });
            verifyIssuer("BID.VN");
            const instruments = ["BID.VN"];
            return {
              ...item,
              publisher: "BIDV",
              published_at: doc.published,
              available_at: doc.feed_date,
              annotations: {
                summary: `Issuer PDF, page ${doc.page}. Vietcap feed date ${doc.feed_date}. ${doc.summary}`,
              },
              instruments,
              topics: [doc.event_type],
              events: [
                {
                  event_type: doc.event_type,
                  headline: item.title,
                  date_stated: doc.event_date,
                  instruments,
                },
              ],
              figures: Object.entries(doc.figures).map(([metric, value]) => ({
                metric,
                value_stated: String(value),
                period_stated: doc.event_date,
                instruments,
              })),
              quotations: [],
            };
          },
        }
      : {}),
    async articles({ symbol, query, since, until, limit, after, topic, eventType, sentiment, impact }) {
      const source = symbol ? issuer?.source : market?.source;
      if (!source || topic || eventType || sentiment || impact)
        throw new DataError(
          "unsupported",
          "Only retained issuer or market headline samples are available without topic or sentiment classifications.",
          { source: source ?? "Vietnam archive headline samples" },
        );
      if (symbol && issuer) {
        verifyIssuer(symbol);
        if (
          (since && since.length > 10 && !since.endsWith("T00:00:00Z")) ||
          (until && until.length > 10 && !until.endsWith("T23:59:59.999Z"))
        )
          throw new DataError(
            "unsupported",
            "Use whole days for issuer headlines; publication times lack verified time-zone metadata.",
            { source },
          );
        const first = since?.slice(0, 10) ?? issuer.start_date;
        const last = until?.slice(0, 10) ?? issuer.end_date;
        if (since && until && first > last)
          throw new DataError("invalid", "The headline date window is reversed.", { source });
        if (last < issuer.start_date || first > issuer.end_date)
          throw new DataError(
            "no_data",
            `The retained headline feed covers ${issuer.start_date} to ${issuer.end_date}.`,
            { source },
          );
        return {
          ...page(
            issuer.items,
            (row) => first <= row.published_at && row.published_at <= last,
            query,
            limit,
            after,
            [asof, symbol, first, last],
            source,
          ),
          headline_sample: issuer.coverage,
        };
      }
      if (!market)
        throw new DataError("unsupported", "The market headline sample is unavailable.", { source });
      const start = marketTime(since, "start", market.from);
      const end = marketTime(until, "end", Date.parse(`${asof}T23:59:59.999+07:00`));
      if (!Number.isFinite(start) || !Number.isFinite(end) || (since && until && start > end))
        throw new DataError("invalid", "The market headline date window is invalid.", { source });
      if (end < market.from || start > market.through)
        throw new DataError(
          "no_data",
          "The requested range is outside the retained market headline window.",
          { source },
        );
      return {
        ...page(
          market.items,
          (row) =>
            start <= Date.parse(row.published_at) &&
            Date.parse(row.published_at) <= end &&
            Date.parse(row.first_observed_at) <= end,
          query,
          limit,
          after,
          [asof, "market", String(start), String(end)],
          source,
        ),
        market_headline_sample: market.coverage,
      };
    },
  };
}
