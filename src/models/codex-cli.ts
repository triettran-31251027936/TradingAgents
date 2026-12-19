// SPDX-License-Identifier: Apache-2.0
/** Codex sign-in transport. Only the native engine may execute its data tools. */

import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { z } from "zod";
import type { JsonValue, ModelClient, ModelRequest, ModelRoute, Usage } from "../contracts/index.js";

type Route = Extract<ModelRoute, { provider: "codex-cli" | "agy-cli" }>;

const counter = z.number().int().nonnegative();
const reply = z.union([
  z.object({ error: z.enum(["timeout", "provider"]) }),
  z.object({
    text: z.string(),
    calls: z.array(
      z.object({
        callId: z.string().min(1),
        name: z.string().min(1),
        args: z.record(z.string(), z.unknown()),
      }),
    ),
    usage: z
      .object({
        input_tokens: counter,
        output_tokens: counter,
        input_token_details: z.object({ cache_read: counter.optional() }).optional(),
        output_token_details: z.object({ reasoning: counter.optional() }).optional(),
      })
      .nullish(),
  }),
]);

const FORWARD_ENV = [
  "PATH",
  "HOME",
  "CODEX_HOME",
  "TMPDIR",
  "LANG",
  "LC_ALL",
  "TRADINGAGENTS_CODEX_BIN",
] as const;

export function codexCLIReplayKey(route: Route) {
  const transport = createHash("sha256").update(route.worker).digest("hex");
  return `${route.provider}:${transport}:${route.model}`;
}

async function callWorker(
  route: Route,
  request: ModelRequest,
  signal?: AbortSignal,
): Promise<z.infer<typeof reply>> {
  const env = Object.fromEntries(FORWARD_ENV.map((name) => [name, process.env[name]]));
  const input = JSON.stringify({
    provider: route.provider,
    model: route.model,
    reasoning: route.reasoning,
    request,
  });
  const stdout = await new Promise<string>((resolve, reject) => {
    const child = execFile(
      route.python,
      ["-B", route.worker],
      { env, signal, timeout: 315_000, maxBuffer: 16 * 1024 * 1024, encoding: "utf8" },
      (error, output) => (error ? reject(error) : resolve(output)),
    );
    child.stdin?.on("error", reject);
    child.stdin?.end(input);
  });
  return reply.parse(JSON.parse(stdout));
}

export function codexCLIClient(route: Route): ModelClient {
  return {
    model: route.model,
    replayKey: codexCLIReplayKey(route),
    async *stream(request, signal) {
      try {
        const output = await callWorker(route, request, signal);
        if ("error" in output) {
          yield {
            type: "error",
            error: {
              kind: "provider",
              message:
                output.error === "timeout"
                  ? "CLI did not return before the time limit."
                  : "CLI inference failed. Check the local CLI sign-in and model access.",
              retryable: false,
            },
          };
          return;
        }
        const names = new Set(
          request.toolChoice === "none" || request.responseFormat
            ? []
            : request.tools.map(({ name }) => name),
        );
        const callIds = new Set(output.calls.map(({ callId }) => callId));
        if (output.calls.some(({ name }) => !names.has(name)) || callIds.size !== output.calls.length)
          throw new Error("Unexpected Codex CLI tool call");
        if (output.text) yield { type: "text", text: output.text };
        for (const call of output.calls) yield { ...call, args: call.args as JsonValue, type: "tool-call" };
        const usage: Usage = output.usage
          ? {
              inputTokens: output.usage.input_tokens,
              outputTokens: output.usage.output_tokens,
              ...(output.usage.input_token_details?.cache_read !== undefined
                ? { cacheReadTokens: output.usage.input_token_details.cache_read }
                : {}),
              ...(output.usage.output_token_details?.reasoning !== undefined
                ? { reasoningTokens: output.usage.output_token_details.reasoning }
                : {}),
            }
          : { inputTokens: 0, outputTokens: 0, unreportedRequests: 1 };
        yield { type: "finish", reason: output.calls.length ? "tool-calls" : "stop", usage };
      } catch {
        yield {
          type: "error",
          error: signal?.aborted
            ? { kind: "aborted", message: "Codex CLI request cancelled.", retryable: false }
            : {
                kind: "provider",
                message: "Codex CLI worker failed or returned an invalid model response.",
                retryable: false,
              },
        };
      }
    },
  };
}
