// SPDX-License-Identifier: Apache-2.0

import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { mkdtemp, readdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { loadSettings, resolvePaths } from "../dist/config/index.js";
import { readTeam, resolveTeam } from "../dist/config/team.js";
import { createEngine } from "../dist/engine/index.js";
import { archiveMacroGuide, boundedMacro, deepSeekBudget } from "../dist/models/team.js";

test("BID evidence reaches the assigned Codex, Neon and DeepSeek specialists", async () => {
  const dir = await mkdtemp(join(tmpdir(), "ta-local-team-"));
  try {
    const worker = join(dir, "codex-fixture");
    await writeFile(
      worker,
      `#!/usr/bin/env node
const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const { request, model, provider, reasoning } = JSON.parse(Buffer.concat(chunks));
const names = new Set(request.tools.map(({ name }) => name));
const results = request.messages.filter(({role}) => role === "tool").flatMap((message) => message.results);
const call = (callId, name, args) => ({ callId, name, args });
let calls = [];
let text = "";
if (names.has("run_agent")) {
  if (request.messages.some(({text}) => text === "Verify the team profile.")) {
    text = "The team profile is active.";
  } else if (!results.length) {
    calls = [call("quote", "quote", { symbols: ["BID.VN"] })];
  } else if (results.at(-1).name === "quote") {
    calls = ["equity", "macro", "quant", "risk"].map((agent) => call(agent, "run_agent", {
      agent, title: agent + " BID read", brief: "Use the handed-off BID close.", evidence: ["e1"]
    }));
  } else {
    if (results.filter((item) => item.name === "run_agent" && !item.isError).length !== 4) {
      throw new Error("Main did not receive four specialist reports");
    }
    text = "BID's archived close is 29,350 VND [e1].";
  }
} else {
  if (model === "gemini-4-neon-high" && (provider !== "agy-cli" || reasoning !== "high")) throw new Error("wrong Neon route");
  if (!["codex-specialist", "gemini-4-neon-high"].includes(model) || !request.system.includes("dated archive cannot supply")) throw new Error("wrong route");
  if (!/29350|29,350/.test(JSON.stringify(request.messages))) throw new Error("no handoff");
  text = "The handed-off close is 29,350 VND [e1].";
}
console.log(JSON.stringify({ calls, text, usage: { input_tokens: 80, output_tokens: 15 } }));
`,
      { mode: 0o700 },
    );
    const planFile = join(dir, "team.json");
    await writeFile(
      planFile,
      JSON.stringify({
        agents: {
          equity: { model: "deepseek/deepseek-flash", reasoning: "none" },
          macro: { model: "agy-cli/gemini-4-neon-high", reasoning: "high" },
          quant: { model: "codex-cli/codex-specialist", reasoning: "low" },
          risk: { model: "deepseek/deepseek-flash", reasoning: "none" },
        },
        deepseek: { maxRequests: 2, maxOutputTokens: 2048 },
      }),
    );
    const env = {
      TRADINGAGENTS_HOME: dir,
      TRADINGAGENTS_CODEX_PYTHON: worker,
      TRADINGAGENTS_CODEX_WORKER: join(dir, "fixture.py"),
      DEEPSEEK_API_KEY: "fixture-only-deepseek-key",
    };
    const paths = resolvePaths(env);
    const plan = await readTeam(planFile, ["equity", "macro", "quant", "risk"]);
    await writeFile(
      join(dir, "config.json"),
      JSON.stringify({ providers: { "agy-cli": { contextWindow: 65536 } } }),
    );
    const team = await resolveTeam(plan, env, paths, async (route) => route.contextWindow ?? 131072);
    assert.equal(team.routes.get("macro").contextWindow, 65536);
    const { model } = await loadSettings(env, { paths, flags: { model: "codex-cli/codex-main" } });
    const requests = [];
    const engine = createEngine({
      model,
      team,
      partialArchiveAgents: true,
      version: "1.0.2",
      contextWindow: 131072,
      today: new Date("2026-12-08T05:00:00Z"),
      providers: {
        vietnam: {
          name: "BID archive fixture",
          capabilities: {
            quotes: {
              quote: async (symbol) => ({
                instrument: { key: symbol, currency: "VND" },
                price: 29350,
                session_date: "2026-12-07",
              }),
            },
          },
        },
      },
      async fetch(url, options) {
        assert.match(String(url), /^https:\/\/api\.deepseek\.com\//);
        const body = JSON.parse(options.body);
        requests.push(body);
        const lines = [
          {
            delta: { role: "assistant", content: "Observed close is 29,350 VND [e1]." },
            finish_reason: null,
          },
          { delta: {}, finish_reason: "stop" },
        ].map(
          (choice, index) =>
            `data: ${JSON.stringify({
              id: "fixture",
              object: "chat.completion.chunk",
              created: 0,
              model: "deepseek-flash",
              choices: [{ index: 0, ...choice }],
              ...(index === 1
                ? { usage: { prompt_tokens: 40, completion_tokens: 10, total_tokens: 50 } }
                : {}),
            })}\n\n`,
        );
        return new Response(`${lines.join("")}data: [DONE]\n\n`, {
          headers: { "content-type": "text/event-stream" },
        });
      },
    });
    const turn = engine.ask("Verify the BID close across the four native research roles.");
    const events = [];
    for await (const { event } of turn.events) events.push(event);
    const outcome = await turn.outcome;
    assert.equal(
      outcome.status,
      "completed",
      JSON.stringify(events.filter(({ type }) => type.endsWith(".failed"))),
    );
    assert.equal(outcome.runs.length, 4);
    assert.ok(outcome.runs.every(({ status }) => status === "completed"));
    assert.deepEqual(
      Object.fromEntries(
        events
          .filter(({ type }) => type === "agent.started")
          .map(({ agent, provider, model }) => [agent, [provider, model]]),
      ),
      {
        main: ["codex-cli", "codex-main"],
        equity: ["deepseek", "deepseek-flash"],
        risk: ["deepseek", "deepseek-flash"],
        macro: ["agy-cli", "gemini-4-neon-high"],
        quant: ["codex-cli", "codex-specialist"],
      },
    );
    assert.equal(requests.length, 2);
    assert.ok(requests.every((request) => request.max_tokens <= 2048));
    assert.ok(requests.every((request) => request.thinking?.type === "disabled"));
    assert.ok(requests.every((request) => request.tool_choice === "none"));
    assert.ok(requests.every((request) => /29350|29,350/.test(JSON.stringify(request.messages))));
    assert.ok(outcome.evidence.some(({ tool }) => tool === "quote"));
    assert.match(outcome.answer, /29,350/);

    const archive = join(dir, "BID.json");
    const empty = { fields: {}, quarters: [], years: [] };
    await writeFile(
      archive,
      JSON.stringify({
        ticker: "BID.VN",
        company_name: "BID fixture",
        currency: "VND",
        exchange: "HOSE",
        analysis_date: "2026-12-08",
        provider: "Vietcap public market data",
        fingerprint: "a".repeat(64),
        prices: [{ date: "2026-12-07", open: 29100, high: 29400, low: 29000, close: 29350, volume: 2500 }],
        price_basis: {},
        statements: { income: empty, balance: empty, cash: empty },
        sources: [],
      }),
    );
    await writeFile(
      join(dir, "config.json"),
      JSON.stringify({ providers: { "codex-cli": { contextWindow: 131072 } } }),
    );
    const entry = fileURLToPath(new URL("../dist/cli/main.js", import.meta.url));
    const launched = await promisify(execFile)(
      process.execPath,
      [entry, "-p", "Verify the team profile.", "--model", "codex-cli/codex-main"],
      {
        env: {
          ...env,
          PATH: process.env.PATH,
          TRADINGAGENTS_VN_SNAPSHOT: archive,
          TRADINGAGENTS_TEAM: planFile,
          TRADINGAGENTS_NO_UPDATE_CHECK: "1",
        },
      },
    );
    assert.match(launched.stdout, /The team profile is active/);
    const snapshots = join(dir, "vietnam-snapshots");
    const [snapshotDir] = await readdir(snapshots);
    const sessions = join(snapshots, snapshotDir, "teams", plan.signature, "sessions");
    assert.ok((await readdir(sessions)).some((name) => name.endsWith(".jsonl")));
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("parallel DeepSeek calls share one cap and failures cannot bypass it", async () => {
  let calls = 0;
  const budget = deepSeekBudget({ maxRequests: 1, maxOutputTokens: 100 });
  const fixture = {
    model: "fixture",
    async *stream(request) {
      calls++;
      assert.equal(request.maxOutputTokens, 100);
      yield { type: "error", error: { kind: "rate_limited", message: "try again", retryable: true } };
    },
  };
  const request = { system: "", messages: [], tools: [], maxOutputTokens: 999 };
  const [left, right] = await Promise.all([
    Array.fromAsync(budget(fixture).stream(request)),
    Array.fromAsync(budget(fixture).stream(request)),
  ]);
  assert.equal(calls, 1);
  assert.equal(left[0].error.retryable, false);
  assert.match(right[0].error.message, /request limit/);
});

test("each DeepSeek specialist saves its last budgeted request for a report", async () => {
  const budget = deepSeekBudget({ maxRequests: 6, maxOutputTokens: 2048 }, 2);
  const seen = [];
  const fixture = {
    model: "fixture",
    async *stream(request) {
      seen.push(request);
      yield { type: "text", text: "reported" };
    },
  };
  const equity = budget(fixture);
  const risk = budget(fixture);
  const request = {
    system: "",
    messages: [{ role: "user", text: "BID report" }],
    tools: [],
    maxOutputTokens: 4096,
  };
  for (let step = 0; step < 3; step++) {
    await Array.fromAsync(equity.stream(request));
  }
  const exceeded = await Array.fromAsync(equity.stream(request));
  assert.match(exceeded[0].error.message, /request limit/);
  for (let step = 0; step < 3; step++) {
    await Array.fromAsync(risk.stream(request));
  }
  assert.deepEqual(
    seen.map((call) => call.toolChoice),
    [undefined, undefined, "none", undefined, undefined, "none"],
  );
  assert.ok(seen.every((call) => call.maxOutputTokens === 2048));
  assert.match(seen[2].messages.at(-1).text, /finished specialist report now in at most 256 words/);
  assert.ok(seen.every((call) => call.system.includes("at most 256 words")));
  assert.equal(request.messages.length, 1);
});

test("Neon Macro retains evidence but stops requesting more data after two lookup rounds", async () => {
  const seen = [];
  const client = boundedMacro({
    model: "fixture",
    async *stream(request) {
      seen.push(request);
      yield { type: "text", text: "report" };
    },
  });
  const request = {
    system: "original",
    messages: [{ role: "user", text: "BID CPI [e3]" }],
    tools: [{ name: "macro_series" }],
  };
  for (let i = 0; i < 3; i++) await Array.fromAsync(client.stream(request));
  assert.deepEqual(
    seen.map((x) => x.toolChoice),
    [undefined, undefined, "none"],
  );
  assert.deepEqual(seen[2].tools, []);
  assert.equal(seen[2].messages[0].text, "BID CPI [e3]");
  assert.match(seen[2].system, /vn.fx_usd_transfer_buy/);
  assert.equal(request.messages.length, 1);
});

test("archive guide distinguishes absent feeds from unrestricted providers and omits unsafe IDs", () => {
  assert.equal(archiveMacroGuide(undefined), "");
  assert.match(archiveMacroGuide([]), /none/);
  const guide = archiveMacroGuide(["vn.credit_yoy", "vn.fake rate"]);
  assert.match(guide, /vn\.credit_yoy/);
  assert.doesNotMatch(guide, /fake|vn\.policy_rate/);
});
