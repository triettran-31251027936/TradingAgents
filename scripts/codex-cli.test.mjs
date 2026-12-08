// SPDX-License-Identifier: Apache-2.0

import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { loadSettings } from "../dist/config/index.js";
import { providerOf } from "../dist/models/providers.js";

test("the CLI model uses only permitted tools and reports unknown token counts", async () => {
  const dir = await mkdtemp(join(tmpdir(), "ta-native-codex-test-"));
  try {
    await writeFile(
      join(dir, "config.json"),
      JSON.stringify({
        providers: { "codex-cli": { contextWindow: 131072 } },
      }),
    );
    const bin = join(dir, "fixture");
    // The fixture replaces the interpreter only. The adapter still checks its stdout and environment.
    await writeFile(
      bin,
      `#!/usr/bin/env node
const chunks = [];
process.stdin.on("data", (chunk) => chunks.push(chunk));
process.stdin.on("end", () => {
  if (process.env.DEEPSEEK_API_KEY) throw new Error("Forwarded an unrelated key");
  const { request, model } = JSON.parse(Buffer.concat(chunks));
  if (request.messages.some((row) => row.role === "user" && row.text === "Test native startup.")) {
    console.log(JSON.stringify({ calls: [], text: "Codex CLI route active.", usage: null }));
    return;
  }
  const calls = request.messages.length === 0 ? [{ callId: "1", name: "quote", args: { symbol: "BID.VN" } }] : [];
  const text = calls.length ? "" : request.messages.at(-1).results[0].output;
  console.log(JSON.stringify({ calls, text, usage: model === "fixture" && calls.length
    ? { input_tokens: 50, output_tokens: 10, input_token_details: { cache_read: 12 } } : null }));
});
`,
      { mode: 0o700 },
    );
    const env = {
      TRADINGAGENTS_HOME: dir,
      TRADINGAGENTS_CODEX_PYTHON: bin,
      TRADINGAGENTS_CODEX_WORKER: join(dir, "worker.py"),
    };
    const { model } = await loadSettings(env, { flags: { model: "codex-cli/fixture", reasoning: "medium" } });
    assert.equal(model.provider, "codex-cli");
    assert.equal(model.reasoning, "medium");
    assert.equal(
      (await loadSettings({ TRADINGAGENTS_HOME: dir }, { flags: { model: "codex-cli/fixture" } })).model,
      undefined,
    );
    const client = providerOf(model).client({});
    const request = {
      system: "Use the archived price.",
      messages: [],
      tools: [{ name: "quote", description: "Read the close", inputSchema: { type: "object" } }],
    };
    const first = await Array.fromAsync(client.stream(request));
    assert.deepEqual(
      first.map(({ type }) => type),
      ["tool-call", "finish"],
    );
    assert.deepEqual(first[1].usage, { inputTokens: 50, outputTokens: 10, cacheReadTokens: 12 });
    const blocked = await Array.fromAsync(client.stream({ ...request, toolChoice: "none" }));
    assert.deepEqual(
      blocked.map(({ type }) => type),
      ["error"],
    );
    const final = await Array.fromAsync(
      client.stream({
        ...request,
        messages: [{ role: "tool", results: [{ callId: "1", name: "quote", output: "29350 VND" }] }],
        toolChoice: "none",
      }),
    );
    assert.equal(final[0].text, "29350 VND");
    assert.equal(final[1].usage.unreportedRequests, 1);
    const entry = fileURLToPath(new URL("../dist/cli/main.js", import.meta.url));
    const launched = await promisify(execFile)(
      process.execPath,
      [entry, "--model", "codex-cli/fixture", "-p", "Test native startup."],
      {
        env: {
          ...env,
          PATH: process.env.PATH,
          TRADINGAGENTS_NO_UPDATE_CHECK: "1",
          TRADINGAGENTS_SYNC: "off",
        },
      },
    );
    assert.match(launched.stdout, /Codex CLI route active/);
    assert.match(launched.stderr, /token usage unavailable for 1 request/);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});
