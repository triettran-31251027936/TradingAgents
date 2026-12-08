// SPDX-License-Identifier: Apache-2.0
/** Retained issuer headlines used by the desktop, with their sampling limits. */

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

export function archivedNews(
  raw: unknown,
  rawCoverage: unknown,
  asof: string,
  verifyIssuer: (symbol: string) => void,
): Implementation<News> | undefined {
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

  const items = rows.data
    .map(({ id, published, headline, summary, url }) => ({
      id: `vn-${createHash("sha256").update(String(id)).digest("hex").slice(0, 24)}`,
      published_at: published.slice(0, 10),
      time_kind: "published",
      title: headline,
      url: urlOf(url),
      annotations: { summary: summary?.slice(0, 1200) ?? null },
    }))
    .sort((a, b) => b.published_at.localeCompare(a.published_at));
  if (new Set(items.map(({ id }) => id)).size !== items.length) return undefined;
  const source = "Vietnam archive issuer headline sample";

  return {
    async articles({ symbol, query, since, until, limit, after, topic, eventType, sentiment, impact }) {
      if (!symbol || topic || eventType || sentiment || impact)
        throw new DataError(
          "unsupported",
          "This archive serves ticker-specific headlines and excerpts without topic or sentiment classifications.",
          { source },
        );
      verifyIssuer(symbol);
      if (
        (since && since.length > 10 && !since.endsWith("T00:00:00Z")) ||
        (until && until.length > 10 && !until.endsWith("T23:59:59.999Z"))
      )
        throw new DataError(
          "unsupported",
          "Use whole days for the Vietnamese archive; publication times lack verified time-zone metadata.",
          { source },
        );
      const first = since?.slice(0, 10) ?? start_date;
      const last = until?.slice(0, 10) ?? end_date;
      if (since && until && first > last)
        throw new DataError("invalid", "The headline date window is reversed.", { source });
      if (last < start_date || first > end_date)
        throw new DataError("no_data", `The retained headline feed covers ${start_date} to ${end_date}.`, {
          source,
        });
      const term = query?.toLocaleLowerCase("vi");
      const matches = items.filter(
        (item) =>
          first <= item.published_at &&
          item.published_at <= last &&
          (!term || `${item.title} ${item.annotations.summary ?? ""}`.toLocaleLowerCase("vi").includes(term)),
      );
      const selection = createHash("sha256")
        .update(JSON.stringify([asof, first, last, term, matches.map(({ id }) => id)]))
        .digest("hex")
        .slice(0, 16);
      const cursorFor = (id: string) => `${selection}.${id}`;
      const offset = after ? matches.findIndex(({ id }) => cursorFor(id) === after) + 1 : 0;
      if (after && (!offset || offset >= matches.length))
        throw new DataError("invalid", "Use the headline cursor from the same filters.", { source });
      const articles = matches.slice(offset, offset + limit);
      const tail = articles.at(-1);
      return {
        articles,
        headline_sample: {
          from: start_date,
          through: end_date,
          retained: items_retained,
          provider_last_page_reached,
        },
        next_cursor: tail && offset + articles.length < matches.length ? cursorFor(tail.id) : null,
      };
    },
  };
}
