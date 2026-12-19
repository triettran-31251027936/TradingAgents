// SPDX-License-Identifier: Apache-2.0

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtemp, readdir, rm, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { route } from "../dist/data/router.js";
import { vietnamSnapshot } from "../dist/data/vietnam/provider.js";
import { DATA_TOOLS } from "../dist/tools/catalog.js";

const date = "2026-12-04";
const official = "https://www.nso.gov.vn/fixture-cpi";
const macro = () => ({
  asof: date,
  series: {
    vn_cpi_yoy: {
      title: "Vietnam CPI change",
      unit: "percent",
      frequency: "M",
      status: "available",
      source_url: official,
      source_basis: "verified_official_release",
      observations: [
        { period: "2026-09", period_end: "2026-09-30", value: 3.12, published: "2026-10-04" },
        { period: "2026-10", period_end: "2026-10-31", value: 3.14, published: "2026-12-03T02:00:43+00:00" },
        { period: "2026-11", period_end: "2026-11-30", value: 99, published: "2026-12-04T17:30:00Z" },
      ],
    },
    vn_real_gdp: {
      title: "Vietnam real GDP, quarterly",
      unit: "VND at 2020 prices",
      frequency: "Q",
      status: "partial",
      source_url: "https://nsdp.nso.gov.vn/fixture",
      source_basis: "observed_by_analysis_date",
      first_observed_at: "2026-12-04T08:30:00+07:00",
      observations: [{ period: "2026-Q2", period_end: "2026-06-30", value: 123456 }],
      withheld_observations: [{ period: "2026-Q3", reason: "Unverified price basis" }],
    },
  },
});
const news = () => [
  {
    id: 1234,
    published: "2026-12-03T11:23:00",
    headline: "BID announces stock dividend",
    summary: "Archive excerpt.",
  },
  { id: 1233, published: "2026-12-01T15:09:00", headline: "BID discloses branch update" },
];
const marketHeadlines = () => ({
  asof: date,
  status: "available",
  window_start: "2026-11-27T00:00:00+07:00",
  window_end: `${date}T19:41:00+07:00`,
  article_limit: 2,
  eligible_unique_count: 8,
  omitted_count: 6,
  records: [
    {
      id: `market:${"9".repeat(24)}`,
      title: "Banking sector rates headline",
      url: "https://vneconomy.vn/rates-fixture.htm",
      published: `${date}T08:00:00+07:00`,
      first_observed_at: `${date}T19:42:00+07:00`,
      excerpt: "Market headline fixture excerpt.",
    },
    {
      id: `market:${"8".repeat(24)}`,
      title: "December market brief",
      url: "https://vneconomy.vn/market-fixture.htm",
      published: "2026-12-02T10:00:00+07:00",
      first_observed_at: `${date}T19:42:00+07:00`,
      excerpt: "",
    },
  ],
});
const windowStart = "2025-12-04";
const observed = `${date}T08:28:54.631888+07:00`;
const registryUrl = "https://vsdc.vn/vi/s-detail/2015";
const insider = () => ({
  ticker: "BID.VN",
  asof: date,
  status: "available",
  retrieved_at: observed,
  source_page: "https://cafef.vn/du-lieu/Lich-su-giao-dich-bid-6.chn",
  source_total: 1,
  retrieved_count: 1,
  warnings: [],
  records: [{ ticker: "BID.VN", source_announcement_date: "2024-01-10" }],
  issuer_disclosure_index: {
    ticker: "BID.VN",
    asof: date,
    source_url: "https://bidv.com.vn/vn/quan-he-nha-dau-tu/thong-tin-co-dong",
    source_sha256: "a".repeat(64),
    status: "observed",
    observed_at: observed,
    window_start: windowStart,
    window_end: date,
    oldest_index_publication: windowStart,
    window_record_count: 1,
    window_publications: [{ published: "2026-12-03" }],
    candidate_notice_count: 0,
    candidate_notices: [],
  },
  vsdc_transfers: {
    source_url: registryUrl,
    status: "available",
    observed_at: observed,
    published_window_start: windowStart,
    warnings: [],
    records: [],
  },
  issuer_period_reports: [
    {
      status: "verified",
      reported_transactions: 0,
      published: "2026-07-30",
      period_start: "2026-01-01",
      period_end: "2026-06-30",
      url: "https://bidv.com.vn/fixture.pdf",
      sha256: "b".repeat(64),
    },
  ],
});
const bar = (date, close) => ({
  date,
  close,
  open: close - 50,
  high: close + 100,
  low: close - 150,
  volume: 1000,
});
const row = (quarter, date, values = {}) => ({
  ticker: "BID",
  yearReport: 2026,
  lengthReport: quarter,
  publicDate: `${date}T00:00:00`,
  net: 8350000000000,
  eps: 500,
  ...values,
});
const statements = () => ({
  fields: { net: "Net income", eps: "EPS basic (VND)", absent: "Unavailable line" },
  quarters: [row(2, "2026-08-04"), row(3, "2026-10-30"), row(3, "2026-12-12", { net: -1 })],
  years: [row(5, "2026-03-31", { yearReport: 2025 })],
});
const filing = {
  accession: "bidv-fixture",
  form: "interim_consolidated",
  published: "2026-11-11",
  period_end: "2026-09-30",
  url: "https://bidv.com.vn/fixture.pdf",
  sha256: "c".repeat(64),
  sections: [{ section: "customer_loans", pdf_pages: [21, 22] }],
};
const stockDividend = {
  ticker: "BID.VN",
  exchange: "HOSE",
  published_at: "2026-12-03T11:23:37+07:00",
  url: "https://example.com/fixture-notice.pdf",
  sha256: "d".repeat(64),
  ex_date: "2026-12-08",
  record_date: "2026-12-09",
  action_type: "stock_dividend",
  existing_shares: 1000000,
  new_shares: 179636,
};
const snapshot = () => ({
  ticker: "BID.VN",
  company_name: "BID test fixture",
  exchange: "HOSE",
  currency: "VND",
  analysis_date: date,
  provider: "Vietcap public market data",
  fingerprint: "a".repeat(64),
  prices: [bar("2026-12-03", 29600), bar(date, 29900)],
  benchmark: [bar("2026-12-03", 1600), bar(date, 1659.55)],
  price_basis: { description: "Unadjusted close from the fixture" },
  statements: { income: statements(), balance: statements(), cash: statements() },
  sources: [{ name: "income", url: "https://iq.vietcap.com.vn/statements/income" }],
  insider_dealings: insider(),
  share_registry: { ticker: "BID.VN", status: "available", source_url: registryUrl },
  domestic_macro: macro(),
  filings_catalog: {
    ticker: "BID.VN",
    asof: date,
    status: "available",
    filings: [filing, { ...filing, accession: "future", published: "2026-12-05" }],
  },
  filing_excerpts: [
    { sha256: filing.sha256, page: 22, method: "ocr_vi", text: "OCR loan schedule fixture." },
  ],
  stock_actions: {
    status: "available",
    records: [
      stockDividend,
      {
        ...stockDividend,
        ex_date: "2026-12-18",
        record_date: "2026-12-19",
        published_at: "2026-12-04T18:00:00Z",
      },
    ],
  },
  news: news(),
  news_coverage: {
    status: "available",
    start_date: "2026-11-27",
    end_date: date,
    pages_received: 1,
    items_retained: 2,
    provider_last_page_reached: true,
  },
  metrics: {
    pe_ttm: { value: 6.72, unit: "ratio", status: "available", asof: date },
    pb: { value: 1.18, unit: "ratio", status: "available", asof: date },
    cash_dividend_yield_365d: { value: 10, unit: "fraction", status: "available", asof: "2026-12-05" },
  },
});

test("archive respects publication cutoff, preserves units and pages distinct periods", async () => {
  const { provider } = vietnamSnapshot(snapshot());
  const read = provider.capabilities.statements.statement;
  const request = { statement: "income_statement", periodType: "quarterly", limit: 1 };
  const page = await read("HOSE:BID", request);
  assert.equal(page.periods[0].period_end, "2026-09-30");
  assert.equal(page.periods[0].publication.date, "2026-10-30");
  assert.deepEqual(
    page.periods[0].lines.map(({ value, unit }) => [value, unit]),
    [
      [8350000000000, "VND"],
      [500, "VND/share"],
      [null, "VND"],
    ],
  );
  assert.equal(
    (await read("security:BID.VN", { ...request, after: page.next_cursor })).periods[0].period_end,
    "2026-06-30",
  );
  await assert.rejects(read("VCB.VN", request), { kind: "no_data" });
  await assert.rejects(read("BID.VN", { ...request, after: "2026-10-30" }), { kind: "invalid" });
  const cash = await read("BID.VN", { ...request, statement: "cash_flow" });
  assert.match(cash.periods[0].publication.basis, /cumulative versus discrete/);
});

test("archive keeps BID and VN-Index separate and rejects future or duplicate bars", async () => {
  const { provider } = vietnamSnapshot(snapshot());
  const [bid, index] = await provider.capabilities.priceHistory.dailyPair(["BID.VN", "VNINDEX.VN"], {
    from: "2026-12-03",
    to: date,
  });
  assert.equal(bid.bars.at(-1).close, 29900);
  assert.equal(index.bars.at(-1).close, 1659.55);
  assert.equal(index.instrument.currency, undefined);
  const profile = await provider.capabilities.profiles.profile("BID.VN");
  assert.equal(profile.pe_ratio, 6.72);
  assert.equal(profile.price_to_book, 1.18);
  assert.equal(profile.dividend_yield, undefined);
  const quotes = await provider.capabilities.quotes.many(["BID.VN", "VNINDEX.VN", "VCB.VN"]);
  assert.deepEqual(
    quotes.quotes.map(({ quote }) => quote.price),
    [29900, 1659.55],
  );
  assert.deepEqual(
    quotes.errors.map(({ instrument, kind }) => [instrument, kind]),
    [["VCB.VN", "no_data"]],
  );
  const newer = snapshot();
  newer.prices.push(bar("2026-12-07", 99999));
  assert.throws(() => vietnamSnapshot(newer), /on or before the analysis date/);
  const duplicate = snapshot();
  duplicate.prices.push(bar(date, 40100));
  assert.throws(() => vietnamSnapshot(duplicate), /must be unique/);
});

function cli(args, env) {
  const entry = fileURLToPath(new URL("../dist/cli/main.js", import.meta.url));
  const child = spawn(process.execPath, [entry, ...args], { env, stdio: ["ignore", "pipe", "pipe"] });
  let stdout = "",
    stderr = "";
  child.stdout.setEncoding("utf8").on("data", (value) => {
    stdout += value;
  });
  child.stderr.setEncoding("utf8").on("data", (value) => {
    stderr += value;
  });
  return once(child, "close").then(([code]) => ({ code, stdout, stderr }));
}

test("ownership publishes bounded notice coverage and withholds amended or incomplete sources", async () => {
  const input = snapshot();
  const { provider } = vietnamSnapshot(input);
  const transactions = provider.capabilities.ownership.transactions;
  const result = await transactions("BID.VN", { limit: 5 });
  assert.deepEqual(result.data, []);
  assert.equal(result.coverage, undefined);
  assert.equal(result.notice_sample.governance_through, "2026-06-30");
  await assert.rejects(transactions("BID.VN", { limit: 5, start: "2025-12-01" }), { kind: "no_data" });
  await assert.rejects(transactions("BID.VN", { limit: 5, codes: ["P"] }), { kind: "unsupported" });
  const withNotice = snapshot();
  withNotice.insider_dealings.issuer_disclosure_index.candidate_notice_count = 1;
  assert.equal(vietnamSnapshot(withNotice).provider.capabilities.ownership, undefined);
  const lateSource = snapshot();
  lateSource.insider_dealings.vsdc_transfers.observed_at = "2026-12-05T08:28:54.631888+07:00";
  assert.equal(vietnamSnapshot(lateSource).provider.capabilities.ownership, undefined);
  const futureReport = snapshot();
  futureReport.insider_dealings.issuer_period_reports[0].published = "2026-12-05";
  const future = await vietnamSnapshot(futureReport).provider.capabilities.ownership.transactions("BID.VN", {
    limit: 1,
  });
  assert.equal(future.notice_sample.governance_through, null);
});

test("headline sample preserves time boundaries, coverage and provenance without offering full text", async () => {
  const fixture = snapshot();
  const feed = vietnamSnapshot(fixture).provider.capabilities.news;
  const first = await feed.articles({ symbol: "BID.VN", limit: 1 });
  assert.equal(first.articles[0].published_at, "2026-12-03");
  assert.equal(first.headline_sample.from, "2026-11-27");
  const next = await feed.articles({ symbol: "BID.VN", limit: 1, after: first.next_cursor });
  assert.equal(next.articles[0].title, "BID discloses branch update");
  await assert.rejects(
    feed.articles({ symbol: "BID.VN", limit: 1, after: first.next_cursor, since: "2026-11-28" }),
    { kind: "invalid" },
  );
  await assert.rejects(feed.articles({ symbol: "BID.VN", limit: 1, since: "2026-12-05" }), {
    kind: "no_data",
  });
  await assert.rejects(feed.articles({ symbol: "BID.VN", limit: 1, sentiment: "bullish" }), {
    kind: "unsupported",
  });
  assert.equal(feed.article, undefined);
  fixture.news[0].published = "2026-12-05T00:00:00";
  assert.equal(vietnamSnapshot(fixture).provider.capabilities.news, undefined);
});

test("market headlines distinguish the publisher sample from issuer or unavailable articles", async () => {
  const fixture = { ...snapshot(), market_news: marketHeadlines() };
  const feed = vietnamSnapshot(fixture).provider.capabilities.news;
  const market = await feed.articles({ limit: 1 });
  assert.equal(market.articles[0].first_observed_at, `${date}T19:42:00+07:00`);
  assert.equal(market.articles[0].publisher, "VnEconomy / Tạp chí Kinh tế Việt Nam");
  assert.equal(market.market_headline_sample.omitted, 6);
  assert.equal(market.headline_sample, undefined);
  assert.equal(
    (await feed.articles({ limit: 1, after: market.next_cursor })).articles[0].title,
    "December market brief",
  );
  assert.equal(
    (await feed.articles({ limit: 1, query: "rates" })).articles[0].title,
    "Banking sector rates headline",
  );
  assert.equal((await feed.articles({ limit: 2, until: "2026-12-03T23:40:00Z" })).articles.length, 0);
  await assert.rejects(feed.articles({ limit: 1, symbol: "BID.VN", after: market.next_cursor }), {
    kind: "invalid",
  });
  await assert.rejects(feed.articles({ limit: 1, since: "2026-12-05" }), { kind: "no_data" });
  await assert.rejects(feed.articles({ limit: 1, sentiment: "bearish" }), { kind: "unsupported" });
  fixture.market_news.records[0].first_observed_at = "2026-12-04T17:00:01Z";
  const invalidMarket = vietnamSnapshot(fixture).provider.capabilities.news;
  await assert.rejects(invalidMarket.articles({ limit: 1 }), { kind: "unsupported" });
  assert.equal((await invalidMarket.articles({ limit: 1, symbol: "BID.VN" })).articles.length, 1);
});

test("macro distinguishes published observations, retained data and withheld periods", async () => {
  const feed = vietnamSnapshot(snapshot()).provider.capabilities.macroSeries;
  assert.equal((await feed.search("CPI"))[0].key, "vn.cpi_yoy");
  const page = await feed.observations("vn.cpi_yoy", { limit: 1 });
  assert.equal(page.observations[0].period.start, "2026-10-01");
  assert.equal(page.observations[0].known_from, "2026-12-03");
  assert.equal(page.observations[0].evidence, official);
  assert.equal(
    (await feed.observations("vn.cpi_yoy", { limit: 1, end: page.coverage.continue_end })).observations[0]
      .period.label,
    "2026-09",
  );
  const gdp = await feed.observations("vn.real_gdp", { limit: 1 });
  assert.equal(gdp.observations[0].known_from, null);
  assert.match(gdp.observations[0].evidence, /original release date unverified/);
  assert.equal(gdp.coverage.missing[0].period.label, "2026-Q3");
});

test("Vietnam monetary briefing metrics keep publication and observation dates distinct from policy rates", async () => {
  const fixture = snapshot();
  const observation = {
    value: 0.0644,
    unit: "fraction/year",
    asof: "2026-10-10",
    published: "2026-10-31",
    observed_at: `${date}T09:00:00+07:00`,
    status: "available",
    source: "https://baophapluat.vn/source-fixture.html",
    source_sha256: "a".repeat(64),
    corroborating_source: "https://tapchikinhtetaichinh.vn/source-fixture.html",
    corroborating_sha256: "b".repeat(64),
  };
  fixture.domestic_macro.monetary_releases = {
    asof: date,
    releases: [
      { metrics: { vn_new_deposit_rate: observation } },
      { metrics: { vn_new_deposit_rate: { ...observation, asof: "2026-11-04", published: "2026-12-05" } } },
      {
        metrics: {
          vn_new_deposit_rate: { ...observation, asof: "2026-10-11", observed_at: "2026-12-04T18:00:00Z" },
        },
      },
    ],
  };
  const series = vietnamSnapshot(fixture).provider.capabilities.macroSeries;
  assert.deepEqual(await series.search("Vietnam policy rate"), []);
  const [key] = await series.search("Vietnam new deposit rate");
  assert.equal(key.key, "vn.new_deposit_rate");
  assert.equal(key.as_published.unit, "percent per year");
  const { observations } = await series.observations(key.key, { limit: 10 });
  assert.equal(observations.length, 1);
  assert.equal(observations[0].period.start, "2026-10-10");
  assert.equal(observations[0].known_from, "2026-10-31");
  assert.equal(observations[0].value, 6.44);
  assert.match(observations[0].evidence, /baophapluat.*tapchikinhtetaichinh/);
});

test("archived PDFs and ex-dates preserve the publication cutoff, issuer and original source", async () => {
  const { provider } = vietnamSnapshot(snapshot());
  const { filings, corporateActions } = provider.capabilities;
  const results = await filings.list("HOSE:BID", { limit: 10, forms: ["INTERIM_CONSOLIDATED"] });
  assert.deepEqual(
    results.data.map((row) => row.accession),
    ["vn-bidv-fixture"],
  );
  assert.equal(results.data[0].sections[0].state, "partial");
  const empty = snapshot();
  empty.filing_excerpts = [];
  const catalogue = await vietnamSnapshot(empty).provider.capabilities.filings.list("BID.VN", { limit: 10 });
  assert.equal(catalogue.data[0].sections[0].state, "by_reference");
  const target = { symbol: "BID.VN", accession: "vn-bidv-fixture", section: "customer_loans" };
  const first = await filings.section(target, {});
  assert.equal(first.content, null);
  assert.equal(first.source_url, `${filing.url}#page=21`);
  assert.equal(first.next_cursor, "22");
  const second = await filings.section(target, { after: first.next_cursor });
  assert.equal(second.content, "OCR loan schedule fixture.");
  assert.match(second.text_basis, /OCR/);
  await assert.rejects(filings.section({ ...target, symbol: "VCB.VN" }, {}), { kind: "no_data" });
  await assert.rejects(filings.section(target, { after: "23" }), { kind: "invalid" });
  const rights = await corporateActions.list("BID.VN");
  assert.equal(rights.actions.length, 1);
  assert.equal(rights.actions[0].ex_date, "2026-12-08");
  assert.equal(rights.actions[0].record_date, "2026-12-09");
  assert.equal(rights.actions[0].value, 0.179636);
  assert.equal(rights.actions[0].source_url, stockDividend.url);
  await assert.rejects(corporateActions.list("VNINDEX.VN"), { kind: "no_data" });
});

test("original headless CLI returns BID price, BCTC, news, insider, macro and disclosure citations", async () => {
  const dir = await mkdtemp(join(tmpdir(), "ta-vietnam-smoke-"));
  const file = join(dir, "snapshot.json");
  const second = join(dir, "other-snapshot.json");
  const received = [];
  const server = createServer(async (req, res) => {
    const frames = [];
    for await (const frame of req) frames.push(frame);
    const request = JSON.parse(Buffer.concat(frames).toString("utf8"));
    const tools = request.messages.filter((message) => message.role === "tool");
    received.push(tools);
    const call = (index, name, args) => ({
      index,
      id: `fixture-${index}`,
      type: "function",
      function: { name, arguments: JSON.stringify(args) },
    });
    const delta = tools.length
      ? {
          role: "assistant",
          content:
            "BID closed at VND 29,900 [e1]. Q3 figures were published October 30 [e2]. P/B is 1.18 [e3]. No matching insider notice in the sample [e4]. The archive includes a dividend headline [e5] and CPI reports [e6]. Issuer filings [e7] and their text [e8] accompany the stock notice [e9]. Market headlines [e10] are from one publisher. Technicals [e11], instrument search [e12], VN-Index [e13] and the macro overview [e14] are archived.",
        }
      : {
          role: "assistant",
          tool_calls: [
            call(0, "price_history", { symbol: "BID.VN", period: "5d", end: date }),
            call(1, "statements", { symbol: "BID.VN", statement: "income_statement", periods: 1 }),
            call(2, "profile", { symbol: "BID.VN" }),
            call(3, "ownership", { symbol: "BID.VN" }),
            call(4, "news", { symbol: "BID.VN", since: "2026-11-27", until: date }),
            call(5, "macro_series", { series: "vn.cpi_yoy", periods: 2 }),
            call(6, "filings", { symbol: "BID.VN", forms: ["INTERIM_CONSOLIDATED"] }),
            call(7, "filing_section", {
              symbol: "BID.VN",
              accession: "vn-bidv-fixture",
              section: "customer_loans",
              from: "22:0",
            }),
            call(8, "corporate_actions", { symbol: "BID.VN" }),
            call(9, "news", { limit: 2 }),
            call(10, "technicals", { symbol: "BID.VN" }),
            call(11, "find_instrument", { query: "BIDV" }),
            call(12, "markets", { view: "indices" }),
            call(13, "markets", { view: "macro" }),
          ],
        };
    const chunk = (delta, finish_reason = null, usage) => ({
      id: "fixture",
      object: "chat.completion.chunk",
      created: 0,
      model: "fixture",
      choices: [{ index: 0, delta, finish_reason }],
      usage,
    });
    const parts = [
      chunk(delta),
      chunk({}, tools.length ? "stop" : "tool_calls", {
        prompt_tokens: 10,
        completion_tokens: 10,
        total_tokens: 20,
      }),
    ];
    res.writeHead(200, { "content-type": "text/event-stream" });
    res.end(`${parts.map((part) => `data: ${JSON.stringify(part)}\n\n`).join("")}data: [DONE]\n\n`);
  });
  try {
    await writeFile(file, JSON.stringify({ ...snapshot(), market_news: marketHeadlines() }));
    await writeFile(second, JSON.stringify({ ...snapshot(), company_name: "Other archive" }));
    await writeFile(
      join(dir, "config.json"),
      JSON.stringify({ providers: { "openai-compatible": { contextWindow: 131072 } } }),
    );
    server.listen(0, "127.0.0.1");
    await once(server, "listening");
    const env = {
      PATH: process.env.PATH,
      TRADINGAGENTS_HOME: dir,
      TRADINGAGENTS_VN_SNAPSHOT: file,
      TRADINGAGENTS_BASE_URL: `http://127.0.0.1:${server.address().port}/v1`,
      TRADINGAGENTS_MODEL: "fixture",
      TRADINGAGENTS_SYNC: "off",
      TRADINGAGENTS_NO_UPDATE_CHECK: "1",
    };
    const result = await cli(["-p", "Summarize BID's price and income statement.", "--json"], env);
    assert.equal(result.code, 0, result.stderr);
    const events = result.stdout
      .trim()
      .split("\n")
      .map((line) => JSON.parse(line).event);
    const completed = events.find(({ type }) => type === "turn.completed");
    assert.deepEqual(completed.sources.map(({ tool }) => tool).sort(), [
      "corporate_actions",
      "filing_section",
      "filings",
      "find_instrument",
      "macro_series",
      "markets",
      "markets",
      "news",
      "news",
      "ownership",
      "price_history",
      "profile",
      "statements",
      "technicals",
    ]);
    assert.ok(completed.sources.every(({ source }) => /Trading Agents Vietnam archive/.test(source)));
    const context = JSON.stringify(received.flat());
    assert.match(context, /VN-Index only/);
    assert.match(context, /Latest eligible observations by series/);
    assert.match(context, /RSI\(14, Wilder\)/);
    assert.match(context, /29,900|29900/);
    assert.match(context, /2026-10-30/);
    assert.match(context, /8,350,000,000,000|8350000000000|8.35T/);
    assert.match(context, /VND/);
    assert.match(context, /1\.18/);
    assert.match(context, /No matching transaction notice found in this sample/);
    assert.match(context, /latest verified issuer governance period .* ends on 2026-06-30/);
    assert.match(context, /Retained issuer headline and excerpt sample/);
    assert.match(context, /Retained market headline sample from VnEconomy/);
    assert.match(context, /2 retained, 6 omitted/);
    assert.match(context, /Market headline fixture excerpt/);
    assert.match(context, /BID announces stock dividend/);
    assert.match(context, /3\.14.*known from 2026-12-03/);
    assert.match(context, /OCR loan schedule fixture/);
    assert.match(context, /fixture\.pdf#page=22/);
    assert.match(
      context,
      /2026-12-08: stock_dividend 0.179636 new shares per existing share; record date 2026-12-09/,
    );
    const archives = join(dir, "vietnam-snapshots");
    const [scope] = await readdir(archives);
    const bySession = await readdir(join(archives, scope, "sessions"));
    const [sessionFile] = bySession.filter((name) => name.endsWith(".jsonl"));
    const id = sessionFile.replace(/\.jsonl$/, "");
    const continued = await cli(["--resume", id, "-p", "Resume BID", "--json"], env);
    assert.equal(continued.code, 0, continued.stderr);
    assert.match(continued.stdout, /"session.resumed"/);
    const requests = received.length;
    const mismatch = await cli(["--resume", id, "-p", "Resume BID", "--json"], {
      ...env,
      TRADINGAGENTS_VN_SNAPSHOT: second,
    });
    assert.notEqual(mismatch.code, 0);
    assert.equal(received.length, requests);
  } finally {
    server.close();
    await rm(dir, { recursive: true, force: true });
  }
});

test("BID archives must reconcile the post-dividend share count before exposing multiples", async () => {
  const input = snapshot();
  input.analysis_date = "2026-12-08";
  input.prices.push(bar(input.analysis_date, 24500));
  input.metrics.pe_ttm.asof = input.metrics.pb.asof = input.analysis_date;
  const profile = () => vietnamSnapshot(input).provider.capabilities.profiles.profile("BID.VN");
  assert.equal((await profile()).pe_ratio, undefined);
  assert.equal((await profile()).price_to_book, undefined);
  input.post_rights_basis_verified = true;
  assert.equal((await profile()).price_to_book, 1.18);
});

test("Macro exposes dated bank FX by side, never as an SBV policy rate", async () => {
  const fixture = snapshot();
  const fx = {
    status: "available",
    quote_time: `${date}T11:00:00+07:00`,
    first_observed_at: `${date}T11:10:00+07:00`,
    source_url: "https://portal.vietcombank.com.vn/Usercontrols/TVPortal.TyGia/pXML.aspx",
    sha256: "a".repeat(64),
    currencies: { USD: { cash_buy: 25840, transfer_buy: 25870, sell: 26250 } },
    age_seconds: 600,
  };
  function feed(extra) {
    fixture.domestic_macro.bank_fx = { ...fx, ...extra };
    return vietnamSnapshot(fixture).provider.capabilities.macroSeries;
  }
  assert.equal((await feed().search("exchange")).length, 3);
  const page = await feed().observations("vn.fx_usd_transfer_buy", { limit: 1 });
  assert.equal(page.observations[0].value, 25870);
  assert.match(page.observations[0].evidence, /Not an SBV/);
  for (const fault of [
    { age_seconds: 86401 },
    { first_observed_at: "2026-12-05T00:00:00+07:00" },
    { status: "stale" },
    { source_url: official },
  ]) {
    assert.equal((await feed(fault).search("exchange")).length, 0);
  }
});

test("technical snapshots use full issuer history, preserve warmup and isolate VN-Index", async () => {
  const fixture = snapshot();
  fixture.prices = Array.from({ length: 201 }, (_, i) =>
    bar(new Date(Date.parse(date) - (200 - i) * 86400000).toISOString().slice(0, 10), 10000 + i * 10),
  );
  const { technicals } = vietnamSnapshot(fixture).provider.capabilities;
  const stock = await technicals.latest("BID.VN");
  assert.equal(stock.through, date);
  assert.equal(stock.window.bars, 201);
  assert.equal(stock.sma_50, 11755);
  assert.equal(stock.sma_200, 11005);
  assert.equal(stock.price_vs_sma200, "above");
  assert.equal(stock.macd, 70);
  assert.equal(stock.macd_histogram, 0);
  assert.equal(stock.rsi, 100);
  const benchmark = await technicals.latest("VNINDEX.VN");
  assert.equal(benchmark.sma_50, null);
  assert.equal(benchmark.rsi, null);
  assert.equal(benchmark.last_value.value, 1659.55);
  assert.ok(Math.abs(benchmark.roc - (1659.55 / 1600 - 1) * 100) < 1e-9);
  await assert.rejects(technicals.latest("VIC.VN"), { kind: "no_data" });
});

test("routing exposes only archived instruments, dated macro and indices to the data tools", async () => {
  const q = snapshot();
  const r = route({ vietnam: vietnamSnapshot(q).provider });
  const tools = DATA_TOOLS.filter(
    (t) =>
      r.available.has(t.capability) &&
      (!t.anyMethod || t.anyMethod.some((m) => r.offersMethod(t.capability, m))),
  );
  assert.deepEqual(
    DATA_TOOLS.filter((t) => !tools.includes(t)).map((t) => t.name),
    ["article", "estimates", "tauric_view", "screen", "prediction_markets"],
  );
  const c = r.capabilities;
  assert.deepEqual((await c.instruments.search("CPI", "security")).data, []);
  assert.equal((await c.instruments.search("CPI", "series")).data[0].key, "series:vn.cpi_yoy");
  assert.deepEqual((await c.instruments.search("VIC", "security")).data, []);
  assert.equal((await c.instruments.search("VN-Index", "security")).data[0].key, "VNINDEX.VN");
  assert.equal((await c.technicals.latest("BID.VN")).data.last_value.value, 29900);
  const macro = (await c.markets.view("macro")).data;
  assert.equal(macro.through, null);
  const cpi = macro.rows.find((row) => row.key === "vn.cpi_yoy");
  assert.equal(cpi.latest.value, 3.14);
  assert.equal(cpi.previous.value, 3.12);
  assert.equal(cpi.latest.known_from, "2026-12-03");
  assert.equal((await c.markets.view("indices")).data.rows[0].price, 1659.55);
  await assert.rejects(c.markets.view("central_banks"), { kind: "unsupported" });
  q.benchmark = [];
  delete q.domestic_macro;
  const missing = route({ vietnam: vietnamSnapshot(q).provider });
  assert.equal(missing.available.has("markets"), false);
  assert.deepEqual((await missing.capabilities.instruments.search("VNINDEX", "security")).data, []);
});

test("the routed stock notice discloses only the matching issuer outcome after publication", async () => {
  const q = snapshot();
  q.stock_actions.issuer_result = {
    url: "https://bidv.com.vn/wps/wcm/connect/5a3d164f-d24f-4aa3-b39d-5fc19fc6f91a/20261215%2B-%2BBID%2B-%2BCBTT%2BBC11344%2Bket%2Bqua%2Bphat%2Bhanh%2BCP%2Bde%2Btra%2Bco%2Btuc%2Bva%2BTB11343%2Bthay%2Bdoi%2BSL%2BCP.pdf?MOD=AJPERES",
    sha256: "1eeee1789aeb83fcf1bc23ed41f70a3b6fc24b277061829220eb85fb6898ab5f",
    published: "2026-12-15",
    page: 7,
    before: 7778229473,
    distributed: 1397211246,
    outstanding: 9175440719,
    treasury: 0,
    charter_vnd: 91754407190000,
  };
  const read = async () =>
    (await route({ vietnam: vietnamSnapshot(q).provider }).capabilities.corporateActions.list("BID.VN")).data
      .scope;
  assert.doesNotMatch(await read(), /9175440719/);
  q.analysis_date = "2026-12-15";
  assert.match(await read(), /1397211246.*9175440719.*#page=7/);
  q.stock_actions.issuer_result.outstanding++;
  assert.doesNotMatch(await read(), /11343/);
});

test("native comps uses same-session bank profiles and never fabricates their quotes", async () => {
  const q = snapshot();
  const bank = (ticker, pb) => ({
    ticker,
    pb,
    pe_ttm: 8,
    price_vnd: 29900,
    bvps_vnd: 29900 / pb,
    valuation_basis: "verified_current_inputs",
  });
  q.relative_valuation = {
    status: "available",
    quote_date: date,
    statement_quarter: [2026, 3],
    target: bank("BID", 1.18),
    peers: [bank("CTG", 1.2), bank("TCB", 1.3), bank("VCB", 1.6)],
  };
  const read = () => route({ vietnam: vietnamSnapshot(q).provider }).capabilities;
  const c = read();
  const tool = DATA_TOOLS.find((t) => t.name === "comps").make(c);
  const { payload } = await tool.run(
    { symbol: "BID.VN", peers: ["CTG.VN", "TCB.VN", "VCB.VN"] },
    { signal: new AbortController().signal },
  );
  assert.equal(payload.rows.find((row) => row.multiple === "price to book").median, 1.3);
  await assert.rejects(c.quotes.quote("CTG.VN"), { kind: "no_data" });
  q.relative_valuation.quote_date = "2026-12-03";
  await assert.rejects(read().profiles.profile("TCB.VN"), { kind: "no_data" });
  q.relative_valuation.quote_date = date;
  q.relative_valuation.peers[1].bvps_vnd = 1;
  await assert.rejects(read().profiles.profile("TCB.VN"), { kind: "no_data" });
});

test("estimates keeps the scheduled release separate, checks receipts, and suppresses stale per-share data", async () => {
  const q = snapshot();
  const published = "2026-12-02",
    sha256 = "a".repeat(64),
    url = "https://example.com/report.pdf";
  const entry = {
    firm: "Sample",
    published,
    report_date: published,
    url,
    sha256,
    rating: "Hold",
    target_vnd: 30000,
    target_page: 1,
    table_page: 2,
    annual: { 2026: { eps_vnd: 100, pretax_profit_vnd: 1000 } },
    notes: "Sample",
  };
  const calendar = {
    source_url: "https://bidv.com.vn/vn/quan-he-nha-dau-tu/lich-su-kien/",
    status: "observed",
    observed_at: `${date}T10:00:00+07:00`,
    asof: date,
    sha256,
    events: [
      {
        type: "financial_statements_release",
        status: "scheduled",
        scheduled_date: "2027-01-29",
        fiscal_period: "2026-Q4",
      },
    ],
  };
  q.issuer_outlook = {
    calendar,
    analyst_sample: { status: "available", records: [entry] },
    sources: [
      { url, published, sha256, status: "verified" },
      { url: calendar.source_url, sha256, status: calendar.status, observed_at: calendar.observed_at },
    ],
  };
  const read = () => route({ vietnam: vietnamSnapshot(q).provider });
  const c = read().capabilities.profiles;
  assert.equal((await c.analyst("BID.VN")).data.records[0].original_target_vnd, 30000);
  assert.equal((await c.calendar("BID.VN")).data.earnings.earnings_date, "2027-01-29");
  await assert.rejects(c.analyst("VIC.VN"), { kind: "no_data" });
  q.analysis_date = "2026-12-18";
  assert.equal(read().offersMethod("profiles", "calendar"), false);
  const row = (await read().capabilities.profiles.analyst("BID.VN")).data.records[0];
  assert.equal(row.original_target_vnd, undefined);
  assert.equal(row.annual["2026"].eps_vnd, undefined);
  assert.equal(row.annual["2026"].pretax_profit_vnd, 1000);
  entry.published = q.issuer_outlook.sources[0].published = "2026-12-20";
  assert.equal(read().offersMethod("profiles", "analyst"), false);
  entry.published = q.issuer_outlook.sources[0].published = published;
  entry.sha256 = "b".repeat(64);
  assert.equal(read().offersMethod("profiles", "analyst"), false);
});

test("financial screen joins bank years, rejects future revisions and never claims whole-sector coverage", async () => {
  const q = snapshot();
  const make = (ticker, value) => ({
    value,
    period_end: null,
    unit: "VND",
    published: "2026-03-31",
    provider_update: "2026-03-31",
    source_url: `https://iq.vietcap.com.vn/api/iq-insight-service/v1/company/${ticker}/financial-statement?section=INCOME_STATEMENT`,
  });
  const members = {
    BID: { values: { pretax_profit: { 2025: make("BID", 120), 2024: make("BID", 100) } } },
    VCB: { values: { pretax_profit: { 2025: { ...make("VCB", 500), provider_update: "2026-12-05" } } } },
  };
  q.bank_screen = {
    asof: date,
    observed_at: `${date}T09:15:00+07:00`,
    members,
    universe: {
      members: "ACB BID CTG EIB HDB LPB MBB MSB NAB OCB SHB SSB STB TCB TPB VAB VCB VIB VPB".split(" "),
      sha256: "d55e85721576689a3d21c8c996b3849a157a3081a86d554cf5d6a5e0ff794e71",
    },
  };
  const read = () => route({ vietnam: vietnamSnapshot(q).provider });
  const tool = DATA_TOOLS.find((t) => t.name === "screen").make(read().capabilities, () => new Date(date));
  const { payload } = await tool.run(
    {
      sector: "financials",
      line: "Pretax Profit",
      fiscal_year: 2025,
      rank_by: "change",
      top: 19,
      order: "desc",
    },
    { signal: new AbortController().signal },
  );
  assert.equal(payload.complete, false);
  assert.equal(payload.screen.with_value, 1);
  assert.equal(payload.screen.ranked[0].change_pct, 20);
  assert.equal(payload.screen.ranked[0].period_end, null);
  await assert.rejects(
    read().capabilities.crossSections.financials({
      sector: "energy",
      line: "Pretax Profit",
      fiscalYear: 2025,
    }),
    { kind: "unsupported" },
  );
  q.bank_screen.universe.members.pop();
  assert.equal(read().available.has("crossSections"), false);
});

test("article requires a dated BIDV receipt and a retained issuer news ID", async () => {
  const q = snapshot();
  const url = "https://bidv.com.vn/wps/wcm/connect/test.pdf",
    sha256 = "c".repeat(64);
  const d = {
    url,
    sha256,
    page: 3,
    headline_prefix: "BID: Test",
    event_date: "2026-12-01",
    published: "2026-12-02",
    feed_date: "2026-12-03",
    summary: "Matched PDF",
    event_type: "regulation",
    figures: { Shares: 12 },
  };
  Object.assign(q.news[0], { headline: "BID: Test", issuer_detail: d, url: `${url}#page=3` });
  const read = () => route({ vietnam: vietnamSnapshot(q).provider });
  assert.equal(read().offersMethod("news", "article"), false);
  q.sources.push({ name: "BIDV", status: "verified", url, sha256, published: d.published });
  const feed = read().capabilities.news;
  const rows = (await feed.articles({ symbol: "BID.VN", limit: 2 })).data.articles;
  const detail = (await feed.article(rows[0].id)).data;
  assert.equal(detail.available_at, "2026-12-03");
  assert.equal(detail.published_at, "2026-12-02");
  assert.equal(detail.figures[0].value_stated, "12");
  await assert.rejects(feed.article(rows[1].id), { kind: "no_data" });
  d.published = "2026-12-05";
  assert.equal(read().offersMethod("news", "article"), false);
});
