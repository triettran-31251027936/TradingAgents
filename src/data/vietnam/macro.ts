// SPDX-License-Identifier: Apache-2.0
/** Dated official Vietnamese observations already validated in the desktop archive. */

import { z } from "zod";
import { addDays, isCalendarDate } from "../../contracts/index.js";
import type { Implementation, MacroSeries, SeriesMeta, SeriesObservation } from "../capabilities.js";
import { DataError } from "../errors.js";

const DAY = z.string().refine(isCalendarDate);
const STAMP = z.union([DAY, z.iso.datetime({ offset: true })]);
const ROW = z.object({
  period: z.string(),
  period_end: DAY,
  value: z.number(),
  published: STAMP.optional(),
  source_url: z.url().optional(),
  attributes: z.object({ preliminary: z.boolean().optional() }).optional(),
});
const SERIES = z.object({
  title: z.string().min(1),
  unit: z.string().min(1),
  frequency: z.enum(["M", "Q"]),
  status: z.enum(["available", "partial"]),
  source_url: z.url(),
  source_basis: z.enum(["observed_by_analysis_date", "verified_official_release"]),
  first_observed_at: STAMP.optional(),
  observations: z.array(z.unknown()),
  withheld_observations: z.array(z.object({ period: z.string(), reason: z.string() })).default([]),
});
const SOURCE = "Vietnam archive macro observations";
const MONETARY = {
  vn_credit_stock: { label: "Vietnam banking system credit outstanding", unit: "VND" },
  vn_credit_ytd: { label: "Vietnam banking system credit growth since previous year-end", unit: "fraction" },
  vn_credit_yoy: { label: "Vietnam banking system credit growth year over year", unit: "fraction" },
  vn_new_deposit_rate: {
    label: "Vietnam average interest rate on new deposit transactions (annualized)",
    unit: "fraction/year",
  },
} as const;
const SHA256 = z.string().regex(/^[a-f0-9]{64}$/);
const BRIEFING_METRIC = z.object({
  value: z.number(),
  unit: z.string(),
  asof: DAY,
  published: DAY,
  observed_at: STAMP,
  status: z.literal("available"),
  source: z.url(),
  source_sha256: SHA256,
  corroborating_source: z.url().optional(),
  corroborating_sha256: SHA256.optional(),
});
const BRIEFINGS = z.object({
  asof: DAY,
  releases: z.array(z.object({ metrics: z.record(z.string(), z.unknown()) })).max(100),
});
type ArchivedSeries = {
  meta: SeriesMeta;
  observations: SeriesObservation[];
  missing: { start: string; period: { label: string }; reason: string }[];
};

function trustedHost(value: string) {
  const url = new URL(value);
  return url.protocol === "https:" && !url.username && !url.password && !url.search && !url.hash
    ? url.hostname
    : "";
}

function monetaryBriefings(raw: unknown, asof: string): ArchivedSeries[] {
  const parsed = BRIEFINGS.safeParse(raw);
  if (!parsed.success || parsed.data.asof !== asof) return [];
  const { releases } = parsed.data;
  return Object.entries(MONETARY).flatMap(([name, { label, unit }]) => {
    const byDate = new Map<string, SeriesObservation>();
    const conflicts = new Set<string>();
    for (const release of releases) {
      const metric = BRIEFING_METRIC.safeParse(release.metrics[name]);
      if (!metric.success) continue;
      const row = metric.data;
      const observed = vietnamDate(row.observed_at);
      const origin = trustedHost(row.source);
      const official = origin === "div.gov.vn";
      const paired =
        origin === "baophapluat.vn" &&
        row.corroborating_source &&
        row.corroborating_sha256 &&
        trustedHost(row.corroborating_source) === "tapchikinhtetaichinh.vn";
      if (
        (!official && !paired) ||
        row.unit !== unit ||
        row.asof > row.published ||
        row.published > asof ||
        observed < row.published ||
        observed > asof
      )
        continue;
      const value = unit === "VND" ? row.value : Number((row.value * 100).toPrecision(12));
      const existing = byDate.get(row.asof);
      if (existing && existing.value !== value) conflicts.add(row.asof);
      if (!existing || (existing.known_from ?? "") > row.published) {
        byDate.set(row.asof, {
          period: { kind: "observation", start: row.asof, label: row.asof },
          value,
          status: "retained briefing",
          known_from: row.published,
          evidence: official
            ? `NHNN briefing published by DIV: ${row.source}`
            : `Dated reports of the NHNN briefing, matched by the desktop archive: ${row.source} and ${row.corroborating_source}`,
        });
      }
    }
    const observations = [...byDate.values()]
      .filter(({ period }) => !conflicts.has(period.start))
      .sort((a, b) => a.period.start.localeCompare(b.period.start));
    if (!observations.length) return [];
    const key = `vn.${name.slice(3)}`;
    const frequency = "selected dated briefings";
    return [
      {
        meta: {
          key,
          name: label,
          frequency,
          unit: { kind: unit === "VND" ? "VND" : "percent" },
          as_published: {
            unit: unit === "fraction/year" ? "percent per year" : unit === "fraction" ? "percent" : "VND",
            frequency,
          },
        },
        observations,
        missing: [...conflicts].map((date) => ({
          start: date,
          period: { label: date },
          reason: "Conflicting retained reports.",
        })),
      },
    ];
  });
}
const LABELS: Record<string, string> = {
  vn_cpi_yoy: "Vietnam CPI inflation year over year",
  vn_cpi_mom: "Vietnam CPI change month over month",
  vn_iip_yoy: "Vietnam industrial production growth year over year",
  vn_iip_mom: "Vietnam industrial production change month over month",
  vn_real_gdp_yoy: "Vietnam real GDP growth year over year",
};

function vietnamDate(stamp: string) {
  if (stamp.length === 10) return stamp;
  return new Date(Date.parse(stamp) + 7 * 60 * 60 * 1000).toISOString().slice(0, 10);
}

function periodOf(label: string, frequency: "M" | "Q") {
  const date = /^(\d{4})-(?:(0[1-9]|1[0-2])|Q([1-4]))$/.exec(label);
  if (!date || (frequency === "Q") !== Boolean(date[3])) return undefined;
  const month = date[3] ? (Number(date[3]) - 1) * 3 + 1 : Number(date[2]);
  const start = `${date[1]}-${String(month).padStart(2, "0")}-01`;
  if (!isCalendarDate(start)) return undefined;
  const next = new Date(`${start}T00:00:00Z`);
  next.setUTCMonth(next.getUTCMonth() + (frequency === "Q" ? 3 : 1));
  return {
    start,
    kind: frequency === "Q" ? "quarter" : "month",
    label,
    end: addDays(next.toISOString().slice(0, 10), -1),
  };
}

function officialUrl(value: string) {
  const url = new URL(value);
  return (
    url.protocol === "https:" &&
    !url.username &&
    !url.password &&
    /(^|\.)(nso|gso)\.gov\.vn$/.test(url.hostname)
  );
}

function retailFx(raw: unknown, asof: string): ArchivedSeries[] {
  const stamp = z.iso.datetime({ offset: true });
  const parsed = z
    .object({
      source_url: z.literal("https://portal.vietcombank.com.vn/Usercontrols/TVPortal.TyGia/pXML.aspx"),
      sha256: SHA256,
      status: z.literal("available"),
      quote_time: stamp,
      first_observed_at: stamp,
      age_seconds: z.number().int().min(0).max(86400),
      currencies: z.object({
        USD: z.object({
          cash_buy: z.number().positive(),
          transfer_buy: z.number().positive(),
          sell: z.number().positive(),
        }),
      }),
    })
    .safeParse(raw);
  if (!parsed.success) return [];
  const quote = parsed.data;
  const date = vietnamDate(quote.quote_time);
  const known = vietnamDate(quote.first_observed_at);
  const usd = quote.currencies.USD;
  if (
    date > asof ||
    date < addDays(asof, -1) ||
    known > asof ||
    Date.parse(quote.first_observed_at) < Date.parse(quote.quote_time) ||
    Math.max(usd.cash_buy, usd.transfer_buy) > usd.sell
  )
    return [];
  return (["cash_buy", "transfer_buy", "sell"] as const).map((side) => ({
    meta: {
      key: `vn.fx_usd_${side}`,
      name: `Vietcombank retail USD/VND exchange rate ${side.replaceAll("_", " ")}`,
      frequency: "archived quote",
      unit: { kind: "VND per USD" },
      as_published: { unit: "VND per USD", frequency: "archived quote" },
    },
    observations: [
      {
        period: { kind: "observation", start: date, label: quote.quote_time },
        value: usd[side],
        known_from: known,
        status: "retail reference",
        evidence: `Vietcombank at ${quote.quote_time}. Not an SBV central rate or interbank price. ${quote.source_url}`,
      },
    ],
    missing: [],
  }));
}

export function archivedMacro(raw: unknown, asof: string): Implementation<MacroSeries> | undefined {
  const parsed = z
    .object({
      asof: DAY,
      series: z.record(z.string(), z.unknown()).optional().default({}),
      monetary_releases: z.unknown().optional(),
      bank_fx: z.unknown().optional(),
    })
    .safeParse(raw);
  if (!parsed.success || parsed.data.asof !== asof) return undefined;
  const series = new Map<string, ArchivedSeries>();
  for (const [name, rawSeries] of Object.entries(parsed.data.series)) {
    const verified = SERIES.safeParse(rawSeries);
    if (!verified.success || !/^vn_[a-z0-9_]+$/.test(name)) continue;
    const item = verified.data;
    if (!officialUrl(item.source_url)) continue;
    const observed = item.first_observed_at ? vietnamDate(item.first_observed_at) : undefined;
    const published = item.source_basis === "verified_official_release";
    if (!published && (!observed || observed > asof)) continue;
    const observations = item.observations
      .flatMap((input): SeriesObservation[] => {
        const result = ROW.safeParse(input);
        if (!result.success || result.data.period_end > asof) return [];
        const row = result.data;
        const period = periodOf(row.period, item.frequency);
        const released = row.published ? vietnamDate(row.published) : undefined;
        if (
          !period ||
          period.end !== row.period_end ||
          (released && (released < row.period_end || released > asof)) ||
          (published && !released)
        )
          return [];
        const url = row.source_url ?? item.source_url;
        if (!officialUrl(url)) return [];
        return [
          {
            period,
            value: row.value,
            status: row.attributes?.preliminary ? "preliminary" : item.status,
            known_from: released ?? null,
            evidence: released ? url : `Retained by ${observed}; original release date unverified. ${url}`,
          },
        ];
      })
      .sort((a, b) => a.period.start.localeCompare(b.period.start));
    if (
      !observations.length ||
      new Set(observations.map(({ period }) => period.start)).size !== observations.length
    )
      continue;
    const key = `vn.${name.slice(3)}`;
    const frequency = item.frequency === "M" ? "monthly" : "quarterly";
    series.set(key, {
      meta: {
        key,
        name: LABELS[name] ?? item.title,
        frequency,
        unit: { kind: item.unit === "index" ? "index_points" : item.unit },
        as_published: { unit: item.unit, frequency },
      },
      observations,
      missing: item.withheld_observations.flatMap(({ period, reason }) => {
        const dates = periodOf(period, item.frequency);
        return dates && dates.end <= asof ? [{ start: dates.start, period: { label: period }, reason }] : [];
      }),
    });
  }
  for (const entry of monetaryBriefings(parsed.data.monetary_releases, asof)) {
    series.set(entry.meta.key, entry);
  }
  for (const entry of retailFx(parsed.data.bank_fx, asof)) series.set(entry.meta.key, entry);
  if (!series.size) return undefined;
  return {
    async search(query) {
      const terms = query.toLowerCase().match(/[\p{L}\d]+/gu) ?? [];
      return [...series.values()]
        .map(({ meta }) => meta)
        .filter((meta) => {
          const words = `${meta.key} ${meta.name}`.toLowerCase();
          return terms.every((term) => words.includes(term));
        });
    },
    async observations(key, { limit, end }) {
      const entry = series.get(key);
      if (!entry)
        throw new DataError(
          "no_data",
          "The Vietnamese archive has no eligible observations for this series.",
          { source: SOURCE },
        );
      const eligible = end
        ? entry.observations.filter(({ period }) => period.start <= end)
        : entry.observations;
      const page = eligible.slice(-limit);
      const earliest = page[0]?.period.start;
      return {
        series: entry.meta,
        observations: page,
        coverage: {
          missing: entry.missing.filter(
            ({ start }) => (!earliest || start >= earliest) && (!end || start <= end),
          ),
          ...(earliest && eligible.length > page.length ? { continue_end: addDays(earliest, -1) } : {}),
          ...(!page.length ? { complete_reason: `no retained period on or before ${end ?? asof}` } : {}),
        },
      };
    },
  };
}
