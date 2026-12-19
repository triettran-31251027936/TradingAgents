// SPDX-License-Identifier: Apache-2.0
/** Share a question's DeepSeek budget while reserving a report call for each specialist. */

import type { ModelClient, ModelRoute } from "../contracts/index.js";

import { CALLS } from "../contracts/limits.js";

export type Team = {
  routes: ReadonlyMap<string, ModelRoute>;
  deepseek: { maxRequests: number; maxOutputTokens: number };
};

export function deepSeekBudget({ maxRequests, maxOutputTokens }: Team["deepseek"], specialists = 1) {
  let requested = 0;
  let assigned = 0;
  return (client: ModelClient): ModelClient => {
    let remaining = Math.floor(maxRequests / specialists) + (assigned++ < maxRequests % specialists ? 1 : 0);
    return {
      ...client,
      async *stream(request, signal) {
        if (signal?.aborted) {
          yield {
            type: "error",
            error: { kind: "aborted", message: "Request cancelled.", retryable: false },
          };
          return;
        }
        if (remaining <= 0 || requested >= maxRequests) {
          yield {
            type: "error",
            error: {
              kind: "provider",
              message: "This specialist has reached its share of the question's DeepSeek request limit.",
              retryable: false,
            },
          };
          return;
        }
        // Reserve before awaiting so a fast agent cannot consume another specialist's report call.
        requested++;
        remaining--;
        const final = remaining === 0 && request.toolChoice !== "none";
        const cap = Math.min(request.maxOutputTokens ?? maxOutputTokens, maxOutputTokens);
        const words = Math.max(1, Math.floor(cap / 8));
        for await (const part of client.stream(
          {
            ...request,
            maxOutputTokens: cap,
            system:
              request.system +
              "\n\n" +
              `When you report, write at most ${words} words, including citations and material gaps. ` +
              "Lead with your conclusion and include only decision-relevant evidence.",
            ...(final
              ? {
                  toolChoice: "none" as const,
                  messages: [
                    ...request.messages,
                    {
                      role: "user" as const,
                      text:
                        `Write the finished specialist report now in at most ${words} words using the evidence already available. ` +
                        "Cite the recorded evidence IDs and state material gaps. Do not request more data.",
                    },
                  ],
                }
              : {}),
          },
          signal,
        )) {
          yield part.type === "error" ? { ...part, error: { ...part.error, retryable: false } } : part;
        }
      },
    };
  };
}

export function archiveMacroGuide(keys?: readonly string[]): string {
  if (!keys) return "";
  const available = keys.filter((key) => /^vn\.[a-z0-9_]+$/.test(key));
  return (
    `\nCall at most ${CALLS.perStep} tools per step. Vietnam markets supports only indices (VN-Index) and macro where retained. ` +
    (available.length
      ? "Use markets view macro once for multiple latest observations, then macro_series for history as needed. "
      : "") +
    "Only these macro_series IDs have eligible observations in this archive: " +
    (available.join(", ") || "none") +
    ". Use exact IDs. Report missing series as unavailable without trying aliases or substituting other rates."
  );
}

/** Keep the full evidence chain but reserve the third Macro call for synthesis. */
export function boundedMacro(client: ModelClient, keys?: readonly string[]): ModelClient {
  let steps = 0;
  return {
    ...client,
    async *stream(request, signal) {
      const final = ++steps >= 3 || request.toolChoice === "none";
      const system =
        request.system +
        "\nUse supplied evidence before requesting data. Batch missing series in up to two lookup rounds. " +
        (keys
          ? archiveMacroGuide(keys)
          : "For bank retail FX use vn.fx_usd_transfer_buy and vn.fx_usd_sell.") +
        " Distinguish retail FX, deposit rates and the SBV policy rate. " +
        "Give observation dates, stale data and evidence IDs. Never infer a missing rate.";
      yield* client.stream(
        final
          ? {
              ...request,
              system,
              toolChoice: "none",
              tools: [],
              messages: [
                ...request.messages,
                {
                  role: "user",
                  text: "Deliver your final Macro report now using the supplied results. Cite IDs, disclose missing inputs and do not request more tools.",
                },
              ],
            }
          : { ...request, system },
        signal,
      );
    },
  };
}
