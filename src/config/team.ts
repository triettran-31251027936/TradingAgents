// SPDX-License-Identifier: Apache-2.0
/** Resolve a local team profile without storing its model credentials in the session. */

import { createHash } from "node:crypto";
import { open } from "node:fs/promises";
import { z } from "zod";
import type { ModelRoute } from "../contracts/index.js";
import type { Team } from "../models/team.js";
import type { Paths } from "./paths.js";
import { loadSettings } from "./settings.js";

const CONFIG = z.strictObject({
  agents: z.record(
    z.string().regex(/^[a-z][a-z0-9_-]{0,39}$/),
    z.strictObject({
      model: z.string().regex(/^(codex-cli|agy-cli|deepseek)\/[a-zA-Z0-9_.-]{1,100}$/),
      reasoning: z.enum(["none", "low", "medium", "high", "xhigh", "max", "provider-default"]).optional(),
    }),
  ),
  deepseek: z.strictObject({
    maxRequests: z.number().int().min(0).max(100),
    maxOutputTokens: z.number().int().min(1).max(32768),
  }),
});

export async function readTeam(path: string, names: readonly string[]) {
  const file = await open(path);
  let input: unknown;
  try {
    const info = await file.stat();
    if (!info.isFile() || info.size < 1 || info.size > 16384)
      throw new Error("The team profile must be a regular JSON file of at most 16 KiB.");
    const raw = await file.readFile("utf8");
    try {
      input = JSON.parse(raw);
    } catch {
      throw new Error("The team profile is not valid JSON.");
    }
  } finally {
    await file.close();
  }
  const parsed = CONFIG.safeParse(input);
  if (!parsed.success)
    throw new Error(
      "The team profile must name Codex CLI, Antigravity CLI or DeepSeek models and set DeepSeek request and output-token limits.",
    );
  const entries = Object.entries(parsed.data.agents).sort(([a], [b]) => a.localeCompare(b));
  if (!entries.length || entries.some(([name]) => !names.includes(name)))
    throw new Error("The team profile must configure existing specialist names.");
  const { deepseek } = parsed.data;
  const signature = createHash("sha256")
    .update(JSON.stringify([entries, deepseek]))
    .digest("hex");
  return { entries, deepseek, signature };
}

export async function resolveTeam(
  plan: Awaited<ReturnType<typeof readTeam>>,
  env: NodeJS.ProcessEnv,
  paths: Paths,
  windowOf: (route: ModelRoute) => Promise<number>,
): Promise<Team> {
  const routes = await Promise.all(
    plan.entries.map(async ([name, choice]): Promise<[string, ModelRoute]> => {
      const { model } = await loadSettings(env, {
        paths,
        flags: { model: choice.model, reasoning: choice.reasoning ?? "provider-default" },
      });
      if (!model)
        throw new Error(
          `Team model for ${name} is unavailable. Check the Codex CLI paths or DeepSeek credential.`,
        );
      return [name, { ...model, contextWindow: await windowOf(model) }];
    }),
  );
  return { routes: new Map(routes), deepseek: plan.deepseek };
}
