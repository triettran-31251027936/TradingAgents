// SPDX-License-Identifier: Apache-2.0
/** Dated bank disclosures and the fixed VNFIN SELECT bank subset exported by the desktop. */
import { z } from "zod";
import { isCalendarDate } from "../../contracts/index.js";
import type { CrossSections, Implementation, Profiles } from "../capabilities.js";
import { DataError } from "../errors.js";

const day = z.string().refine(isCalendarDate);
const stamp = z.iso.datetime({ offset: true });
const sha = z.string().regex(/^[0-9a-f]{64}$/);
const url = z.url({ protocol: /^https$/ });
function localDay(s: string) {
  return new Date(Date.parse(s) + 7 * 3600000).toISOString().slice(0, 10);
}
const forecast = z.object({
  firm: z.string().min(1).max(60),
  report_date: day,
  published: day,
  url,
  sha256: sha,
  rating: z.string().max(100),
  target_vnd: z.number().positive(),
  target_page: z.number().int().positive(),
  table_page: z.number().int().positive(),
  annual: z.record(
    z.string().regex(/^20\d\d$/),
    z.partialRecord(
      z.enum(["pretax_profit_vnd", "parent_net_profit_vnd", "operating_income_vnd", "eps_vnd", "nim"]),
      z.number().nullable(),
    ),
  ),
  notes: z.string().max(1200),
});
const calendar = z.object({
  status: z.literal("observed"),
  asof: day,
  observed_at: stamp,
  source_url: z.literal("https://bidv.com.vn/vn/quan-he-nha-dau-tu/lich-su-kien/"),
  sha256: sha,
  events: z.array(
    z.object({
      type: z.literal("financial_statements_release"),
      status: z.literal("scheduled"),
      scheduled_date: day,
      fiscal_period: z.string().regex(/^20\d\d-Q[1-4]$/),
    }),
  ),
});
const source = z.object({
  url,
  sha256: sha,
  status: z.string(),
  published: day.optional(),
  observed_at: stamp.optional(),
});

export function archivedOutlook(
  raw: unknown,
  asof: string,
  verifyIssuer: (symbol: string) => void,
): Implementation<Profiles> {
  const outer = z
    .object({
      sources: z.array(z.unknown()),
      analyst_sample: z.unknown().optional(),
      calendar: z.unknown().optional(),
    })
    .safeParse(raw);
  if (!outer.success) return {};
  const receipts = outer.data.sources.flatMap((s) => {
    const r = source.safeParse(s);
    return r.success ? [r.data] : [];
  });
  const sample = z
    .object({ status: z.literal("available"), records: z.array(z.unknown()).max(30) })
    .safeParse(outer.data.analyst_sample);
  const records = sample.success
    ? sample.data.records.flatMap((item) => {
        const row = forecast.safeParse(item);
        if (!row.success) return [];
        const r = row.data;
        if (
          r.report_date > r.published ||
          r.published > asof ||
          !receipts.some(
            (s) =>
              s.status === "verified" &&
              s.url === r.url &&
              s.sha256 === r.sha256 &&
              s.published === r.published,
          )
        )
          return [];
        // Preserve annual aggregates, but never expose old targets or EPS as current after ex-date.
        const crossed = r.report_date < "2026-12-08" && asof >= "2026-12-08";
        const annual = Object.fromEntries(
          Object.entries(r.annual).map(([year, values]) => {
            const data = { ...values };
            if (crossed) delete data.eps_vnd;
            return [year, data];
          }),
        );
        return [
          {
            firm: r.firm,
            report_date: r.report_date,
            published: r.published,
            rating_at_publication: r.rating,
            annual,
            ...(crossed
              ? { per_share: "EPS and price target withheld after 2026-12-08 stock dividend ex-date." }
              : { original_target_vnd: r.target_vnd, target_source: `${r.url}#page=${r.target_page}` }),
            table_source: `${r.url}#page=${r.table_page}`,
            notes: r.notes,
          },
        ];
      })
    : [];
  const result: Implementation<Profiles> = {};
  if (records.length)
    result.analyst = async (symbol) => {
      verifyIssuer(symbol);
      return {
        scope:
          "Individual BIDV broker forecasts in VND. NIM is a fraction. No market consensus verified. Ratings are historical.",
        records,
      };
    };
  const event = calendar.safeParse(outer.data.calendar);
  if (event.success) {
    const c = event.data;
    const next = c.events
      .filter((e) => e.scheduled_date >= asof)
      .sort((a, b) => a.scheduled_date.localeCompare(b.scheduled_date))[0];
    if (
      next &&
      c.asof === asof &&
      localDay(c.observed_at) === asof &&
      receipts.some(
        (s) =>
          s.url === c.source_url &&
          s.sha256 === c.sha256 &&
          s.observed_at === c.observed_at &&
          s.status === "observed",
      )
    ) {
      result.calendar = async (symbol) => {
        verifyIssuer(symbol);
        return {
          earnings: {
            earnings_date: next.scheduled_date,
            fiscal_period: next.fiscal_period,
            status: "scheduled, subject to change",
          },
          source: c.source_url,
          observed_at: c.observed_at,
        };
      };
    }
  }
  return result;
}

const banks = "ACB BID CTG EIB HDB LPB MBB MSB NAB OCB SHB SSB STB TCB TPB VAB VCB VIB VPB".split(" ");
const data = z.object({
  asof: day,
  observed_at: stamp,
  universe: z.object({
    members: z.array(z.string()),
    sha256: z.literal("d55e85721576689a3d21c8c996b3849a157a3081a86d554cf5d6a5e0ff794e71"),
  }),
  members: z.record(
    z.string(),
    z.object({ values: z.record(z.string(), z.record(z.string(), z.unknown())) }),
  ),
});
const cell = z.object({
  unit: z.literal("VND"),
  value: z.number(),
  published: day,
  provider_update: day.nullable(),
  period_end: day.nullable(),
  source_url: url,
});
const aliases = new Map([
  ["total assets", "total_assets"],
  ["pretax profit", "pretax_profit"],
  ["net accounting profit/(loss) before tax", "pretax_profit"],
  ["net income (loss)", "net_profit"],
  ["net profit", "net_profit"],
  ["net profit/(loss) after tax", "net_profit"],
  ["net interest income", "net_interest_income"],
]);
export function archivedBankScreen(
  raw: unknown,
  ticker: string,
  asof: string,
): Implementation<CrossSections> | undefined {
  const parsed = data.safeParse(raw);
  if (
    !parsed.success ||
    asof < "2026-11-03" ||
    parsed.data.asof !== asof ||
    !banks.includes(ticker.slice(0, -3)) ||
    parsed.data.universe.members.join() !== banks.join()
  )
    return undefined;
  const d = parsed.data;
  const observed = localDay(d.observed_at);
  if (observed < asof || !Object.keys(d.members).some((k) => banks.includes(k))) return undefined;
  return {
    async financials({ sector, line, fiscalYear, knownAt }) {
      const term = aliases.get(line.toLowerCase().trim().replaceAll("_", " "));
      if (sector !== "financials" || !term)
        throw new DataError(
          "unsupported",
          "Use financials with Total Assets, Pretax Profit, Net Profit or Net Interest Income.",
          { source: "VNFIN SELECT" },
        );
      const year = Number(asof.slice(0, 4));
      if (fiscalYear >= year || fiscalYear < year - 3 || (knownAt && localDay(knownAt) < asof))
        throw new DataError("no_data", "Fiscal year or cutoff outside VNFIN SELECT archive.", {
          source: "VNFIN SELECT",
        });
      const rows = banks.map((code) => {
        const parsed = cell.safeParse(d.members[code]?.values[term]?.[String(fiscalYear)]);
        const r = parsed.success ? parsed.data : null;
        const endpoint = `https://iq.vietcap.com.vn/api/iq-insight-service/v1/company/${code}/financial-statement?section=${term === "total_assets" ? "BALANCE_SHEET" : "INCOME_STATEMENT"}`;
        const valid =
          r &&
          r.source_url === endpoint &&
          r.published <= asof &&
          r.published >= `${fiscalYear}-01-01` &&
          (r.provider_update ? r.provider_update <= asof : observed === asof) &&
          (!r.period_end || (r.period_end.startsWith(`${fiscalYear}-`) && r.period_end <= r.published)) &&
          (term !== "total_assets" || r.value > 0);
        // The upstream ranker joins years by this internal identifier. These are not SEC CIKs.
        return {
          ciks: [`vn:${code}`],
          name: code,
          symbols: [`${code}.VN`],
          value: valid ? r.value : null,
          unit: "VND",
          unit_group: "VND",
          period_start: null,
          period_end: valid ? r.period_end : null,
          derivation: null,
          missing_because: valid ? null : "no_eligible_annual_value",
          form: null,
          accession: null,
        };
      });
      if (!rows.some((row) => row.value !== null))
        throw new DataError("no_data", "No eligible annual observations for that line.", {
          source: "VNFIN SELECT",
        });
      return {
        rows,
        pages: 1,
        complete: false,
        incomplete_because:
          "HOSE VNFIN SELECT October 2026 bank subset only. Vietcap fiscal year labels, missing period dates and later revisions possible.",
        known_at: asof,
      };
    },
  };
}
