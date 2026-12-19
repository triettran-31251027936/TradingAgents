// SPDX-License-Identifier: Apache-2.0
/** Verified issuer documents and exchange notices retained by the desktop. */
import { z } from "zod";
import { isCalendarDate } from "../../contracts/index.js";
import type { CorporateActions, Filings, Implementation, Instrument } from "../capabilities.js";
import { DataError } from "../errors.js";

const SOURCE = "Vietnam verified issuer and exchange disclosures";
const DAY = z.string().refine(isCalendarDate);
const HTTPS = z.url({ protocol: /^https$/ }).refine((value) => {
  const url = new URL(value);
  return !url.username && !url.password;
});
const HASH = z.string().regex(/^[0-9a-f]{64}$/);
const PAGE = z.number().int().positive();
const FILING = z.object({
  accession: z.string().regex(/^[a-z0-9-]{1,90}$/),
  form: z.string().regex(/^[a-z][a-z0-9_]{0,39}$/),
  published: DAY,
  period_end: DAY,
  url: HTTPS,
  sha256: HASH,
  sections: z
    .array(
      z.object({
        section: z.string().regex(/^[a-z][a-z0-9_]{0,63}$/),
        pdf_pages: z.array(PAGE).min(1).max(20),
      }),
    )
    .max(30),
});
const INDEX = z.object({
  ticker: z.string(),
  asof: DAY,
  status: z.enum(["available", "partial"]),
  filings: z.array(FILING).min(1).max(50),
});
const EXTRACT = z.object({
  sha256: HASH,
  page: PAGE,
  method: z.enum([
    "embedded_pdf_text",
    "ocr_vi",
    "pdf_image_only",
    "source_unavailable",
    "extraction_unavailable",
  ]),
  text: z.string().max(20000),
});
// Pin the same page and balance as the desktop's verified 11343/TB-BIDV attachment.
export const BID_RESULT = z.object({
  url: z.literal(
    "https://bidv.com.vn/wps/wcm/connect/5a3d164f-d24f-4aa3-b39d-5fc19fc6f91a/20261215%2B-%2BBID%2B-%2BCBTT%2BBC11344%2Bket%2Bqua%2Bphat%2Bhanh%2BCP%2Bde%2Btra%2Bco%2Btuc%2Bva%2BTB11343%2Bthay%2Bdoi%2BSL%2BCP.pdf?MOD=AJPERES",
  ),
  sha256: z.literal("1eeee1789aeb83fcf1bc23ed41f70a3b6fc24b277061829220eb85fb6898ab5f"),
  published: z.literal("2026-12-15"),
  page: z.literal(7),
  before: z.literal(7778229473),
  distributed: z.literal(1397211246),
  outstanding: z.literal(9175440719),
  treasury: z.literal(0),
  charter_vnd: z.literal(91754407190000),
});
const ACTIONS = z.object({
  issuer_result: z.unknown().optional(),
  status: z.literal("available"),
  records: z
    .array(
      z.object({
        ticker: z.string(),
        exchange: z.string(),
        published_at: z.iso.datetime({ offset: true }),
        url: HTTPS,
        sha256: HASH,
        ex_date: DAY,
        record_date: DAY,
        action_type: z.literal("stock_dividend"),
        existing_shares: z.number().int().positive(),
        new_shares: z.number().int().positive(),
      }),
    )
    .min(1),
});

function fail(kind: "no_data" | "invalid", reason: string): never {
  throw new DataError(kind, reason, { source: SOURCE });
}

export function archivedFilings(
  raw: unknown,
  excerpts: unknown,
  asof: string,
  instrument: Instrument,
  verifyIssuer: (symbol: string) => void,
): Implementation<Filings> | undefined {
  const index = INDEX.safeParse(raw);
  if (!index.success || index.data.ticker !== instrument.key || index.data.asof !== asof) return undefined;
  const entries = index.data.filings
    .filter((row) => row.period_end <= row.published && row.published <= asof)
    .sort((a, b) => b.published.localeCompare(a.published) || a.accession.localeCompare(b.accession));
  if (!entries.length || new Set(entries.map((row) => row.accession)).size !== entries.length)
    return undefined;

  const extracts = z.array(EXTRACT).max(100).safeParse(excerpts);
  const pages = new Map(
    (extracts.success ? extracts.data : []).map((part) => [`${part.sha256}/${part.page}`, part]),
  );
  return {
    async list(symbol, { forms, limit, after }) {
      verifyIssuer(symbol);
      const matching = entries.filter((row) => !forms?.length || forms.includes(row.form.toUpperCase()));
      const start = after ? matching.findIndex((row) => `vn-${row.accession}` === after) + 1 : 0;
      if (after && !start) fail("invalid", "Use the cursor from filings with the same filters.");
      const page = matching.slice(start, start + limit);
      return {
        instrument,
        succession: { registrants: [], stop: null },
        scope: "Selected dated issuer PDFs with indexed pages. Coverage of all issuer filings is unverified.",
        next_cursor: matching.length > start + limit ? `vn-${page[page.length - 1]?.accession}` : null,
        data: page.map((row) => ({
          form: row.form.toUpperCase(),
          accession: `vn-${row.accession}`,
          cik: "",
          predecessor: false,
          filed: row.published,
          accepted_at: row.published,
          report_date: row.period_end,
          url: row.url,
          sections: row.sections.map(({ section, pdf_pages }) => {
            const count = pdf_pages.filter((n) => pages.get(`${row.sha256}/${n}`)?.text.trim()).length;
            return {
              section,
              state: count === pdf_pages.length ? "available" : count ? "partial" : "by_reference",
            };
          }),
        })),
      };
    },
    async section({ symbol, accession, section }, { after }) {
      verifyIssuer(symbol);
      const filing = entries.find((row) => `vn-${row.accession}` === accession);
      const selected = filing?.sections.find((row) => row.section === section);
      if (!filing || !selected) fail("no_data", "Use an accession and section from filings.");
      const position = after ? selected.pdf_pages.indexOf(Number(after)) : 0;
      const page = selected.pdf_pages[position];
      if (!page || (after && after !== String(page)))
        fail("invalid", "Use the continuation from filing_section.");
      const next = selected.pdf_pages[position + 1];
      const extract = pages.get(`${filing.sha256}/${page}`);
      const content = extract?.text || null;
      const url = new URL(filing.url);
      url.hash = `page=${page}`;
      return {
        form: filing.form.toUpperCase(),
        accession,
        accepted_at: filing.published,
        section,
        state: content ? "available" : "unavailable",
        content,
        chars: content?.length ?? null,
        next_cursor: next ? String(next) : null,
        source_url: url.href,
        text_basis: content
          ? `${extract?.method === "ocr_vi" ? "OCR" : "PDF text layer"}, page ${page}. Check table alignment in the linked PDF.`
          : `No text extracted for page ${page}. Read the linked PDF.`,
      };
    },
  };
}

export function archivedActions(
  raw: unknown,
  asof: string,
  instrument: Instrument,
  through: string | null,
  verifyIssuer: (symbol: string) => void,
): Implementation<CorporateActions> | undefined {
  const parsed = ACTIONS.safeParse(raw);
  if (!parsed.success) return undefined;
  // An announced future ex-date is evidence; a notice published after the snapshot is not.
  const cutoff = Date.parse(`${asof}T23:59:59.999+07:00`);
  const actions = parsed.data.records.filter(
    (row) =>
      row.ticker === instrument.key &&
      row.exchange === instrument.venue &&
      Date.parse(row.published_at) <= cutoff &&
      row.ex_date <= row.record_date,
  );
  if (!actions.length) return undefined;
  const result = BID_RESULT.safeParse(parsed.data.issuer_result);
  const issuer =
    result.success &&
    result.data.published <= asof &&
    instrument.key === "BID.VN" &&
    instrument.venue === "HOSE" &&
    actions.some(
      (a) =>
        a.ex_date === "2026-12-08" &&
        a.record_date === "2026-12-09" &&
        a.existing_shares === 1000000 &&
        a.new_shares === 179636,
    )
      ? result.data
      : undefined;
  const outcome = issuer
    ? ` BIDV notice 11343 published ${issuer.published}: ${issuer.before} prior shares plus ${issuer.distributed} actually distributed = ${issuer.outstanding} voting shares, zero treasury shares. This is not proof of VSDC registration or tradability. ${issuer.url}#page=${issuer.page}`
    : "";
  return {
    async list(symbol) {
      verifyIssuer(symbol);
      return {
        instrument,
        actions: actions.map((row) => ({
          action_type: row.action_type,
          ex_date: row.ex_date,
          record_date: row.record_date,
          published: row.published_at,
          value: row.new_shares / row.existing_shares,
          unit: "new shares per existing share",
          revised: false,
          source_url: row.url,
        })),
        through,
        stale: null,
        scope:
          `Selected stock-dividend notices known by ${asof}. Scheduled dates and entitlement ratios do not establish credited shares, cash distributions or adjusted prices.` +
          outcome,
      };
    },
  };
}
