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
const SOURCE = "Vietnam archive official macro series";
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

export function archivedMacro(raw: unknown, asof: string): Implementation<MacroSeries> | undefined {
  const parsed = z.object({ asof: DAY, series: z.record(z.string(), z.unknown()) }).safeParse(raw);
  if (!parsed.success || parsed.data.asof !== asof) return undefined;
  const series = new Map<
    string,
    {
      meta: SeriesMeta;
      observations: SeriesObservation[];
      missing: { start: string; period: { label: string }; reason: string }[];
    }
  >();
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
  if (!series.size) return undefined;
  return {
    async search(query) {
      const term = query.trim().toLowerCase();
      return [...series.values()]
        .map(({ meta }) => meta)
        .filter((meta) => meta.key.includes(term) || meta.name.toLowerCase().includes(term));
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
