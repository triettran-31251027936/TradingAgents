// SPDX-License-Identifier: Apache-2.0
/** One shared DeepSeek request budget for all specialists in a question. */

import type { ModelClient, ModelRoute } from "../contracts/index.js";

export type Team = {
  routes: ReadonlyMap<string, ModelRoute>;
  deepseek: { maxRequests: number; maxOutputTokens: number };
};

export function deepSeekBudget({ maxRequests, maxOutputTokens }: Team["deepseek"]) {
  let requested = 0;
  return (client: ModelClient): ModelClient => ({
    ...client,
    async *stream(request, signal) {
      if (signal?.aborted) {
        yield { type: "error", error: { kind: "aborted", message: "Request cancelled.", retryable: false } };
        return;
      }
      if (requested >= maxRequests) {
        yield {
          type: "error",
          error: {
            kind: "provider",
            message: "The question's DeepSeek request limit has been reached.",
            retryable: false,
          },
        };
        return;
      }
      // Reserve before any await so concurrent agents cannot spend the same slot.
      requested++;
      for await (const part of client.stream(
        {
          ...request,
          maxOutputTokens: Math.min(request.maxOutputTokens ?? maxOutputTokens, maxOutputTokens),
        },
        signal,
      )) {
        yield part.type === "error" ? { ...part, error: { ...part.error, retryable: false } } : part;
      }
    },
  });
}
