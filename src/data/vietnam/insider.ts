// SPDX-License-Identifier: Apache-2.0
/** Adapt the point-in-time public source receipts used by the Vietnamese desktop. */

import { z } from "zod";
import { addDays, isCalendarDate } from "../../contracts/index.js";

const DAY = z.string().refine(isCalendarDate);
const HASH = z.string().regex(/^[a-f0-9]{64}$/);
const DATE_TIME = z.iso.datetime({ offset: true });
const BIDV_INDEX = "https://bidv.com.vn/vn/quan-he-nha-dau-tu/thong-tin-co-dong";
const EMPTY = z.array(z.unknown()).length(0);
const CAFEF = "https://cafef.vn/du-lieu/Lich-su-giao-dich-bid-6.chn";

const INSIDER = z.object({
  ticker: z.literal("BID.VN"),
  asof: DAY,
  status: z.literal("available"),
  source_page: z.literal(CAFEF),
  retrieved_at: DATE_TIME,
  source_total: z.number().int().positive(),
  retrieved_count: z.number().int().positive(),
  warnings: EMPTY,
  records: z.array(z.object({ ticker: z.literal("BID.VN"), source_announcement_date: DAY })),
  issuer_disclosure_index: z.object({
    ticker: z.literal("BID.VN"),
    asof: DAY,
    source_url: z.literal(BIDV_INDEX),
    source_sha256: HASH,
    status: z.literal("observed"),
    observed_at: DATE_TIME,
    window_start: DAY,
    window_end: DAY,
    oldest_index_publication: DAY,
    window_record_count: z.number().int().positive(),
    window_publications: z.array(z.object({ published: DAY })),
    candidate_notice_count: z.literal(0),
    candidate_notices: EMPTY,
  }),
  vsdc_transfers: z.object({
    source_url: z.url(),
    status: z.literal("available"),
    observed_at: DATE_TIME,
    published_window_start: DAY,
    records: EMPTY,
    warnings: EMPTY,
  }),
  issuer_period_reports: z.array(z.unknown()).default([]),
});

const REGISTRY = z.object({
  ticker: z.literal("BID.VN"),
  source_url: z.url(),
  status: z.literal("available"),
});

const GOVERNANCE = z.object({
  status: z.literal("verified"),
  reported_transactions: z.literal(0),
  published: DAY,
  period_start: DAY,
  period_end: DAY,
  url: z.url(),
  sha256: HASH,
});

function observedOn(timestamp: string, day: string) {
  return timestamp.startsWith(`${day}T`) && timestamp.endsWith("+07:00");
}

function fromHost(value: string, host: string) {
  const url = new URL(value);
  return url.origin === `https://${host}` && !url.username && !url.password;
}

export function bidNoticeSample(raw: unknown, rawRegistry: unknown, asof: string) {
  const parsed = INSIDER.safeParse(raw);
  const registry = REGISTRY.safeParse(rawRegistry);
  if (!parsed.success || !registry.success) return undefined;
  const data = parsed.data;
  const index = data.issuer_disclosure_index;
  const transfers = data.vsdc_transfers;
  const start = addDays(asof, -365);
  if (
    data.asof !== asof ||
    !observedOn(data.retrieved_at, asof) ||
    data.retrieved_count !== data.source_total ||
    data.records.length !== data.retrieved_count ||
    data.records.some(({ source_announcement_date: day }) => day >= start) ||
    index.asof !== asof ||
    index.window_start !== start ||
    index.window_end !== asof ||
    index.oldest_index_publication > start ||
    !observedOn(index.observed_at, asof) ||
    index.window_record_count !== index.window_publications.length ||
    index.window_publications.some(({ published }) => published < start || published > asof) ||
    transfers.source_url !== registry.data.source_url ||
    !fromHost(transfers.source_url, "vsdc.vn") ||
    !observedOn(transfers.observed_at, asof) ||
    transfers.published_window_start !== start
  )
    return undefined;

  const reports = data.issuer_period_reports
    .flatMap((row) => {
      const report = GOVERNANCE.safeParse(row);
      if (!report.success) return [];
      const { period_start, period_end, published, url } = report.data;
      return period_start <= period_end &&
        period_end <= published &&
        published <= asof &&
        period_end >= start &&
        fromHost(url, "bidv.com.vn")
        ? [report.data]
        : [];
    })
    .sort((a, b) => a.period_end.localeCompare(b.period_end));
  return {
    from: start,
    through: asof,
    reviewed_titles: index.window_record_count,
    aggregator_rows: data.retrieved_count,
    sources: [
      index.source_url,
      transfers.source_url,
      data.source_page,
      ...reports.slice(-2).map(({ url }) => url),
    ],
    governance_through: reports.at(-1)?.period_end ?? null,
  };
}
