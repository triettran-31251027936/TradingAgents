// Copyright 2026 Tauric Research
// SPDX-License-Identifier: Apache-2.0
/**
 * The one place that says which providers serve each capability, in order: Tauric first, then Yahoo
 * where Yahoo serves it (quotes and daily price history); prediction-market odds come from Polymarket.
 * A provider that is not configured, or does not implement the method asked, is skipped.
 */
import type { Capability } from "./capabilities.js";

export type ProviderName = "tauric" | "yahoo" | "polymarket" | "vietnam";

export const ROUTES: { readonly [Name in Capability]: readonly ProviderName[] } = {
  quotes: ["vietnam", "tauric", "yahoo"],
  priceHistory: ["vietnam", "tauric", "yahoo"],
  statements: ["vietnam", "tauric"],
  filings: ["vietnam", "tauric"],
  news: ["vietnam", "tauric"],
  profiles: ["vietnam", "tauric"],
  ownership: ["vietnam", "tauric"],
  corporateActions: ["vietnam", "tauric"],
  technicals: ["vietnam", "tauric"],
  macroSeries: ["vietnam", "tauric"],
  instruments: ["vietnam", "tauric"],
  syntheses: ["tauric"],
  crossSections: ["vietnam", "tauric"],
  markets: ["vietnam", "tauric"],
  predictionMarkets: ["polymarket"],
};
