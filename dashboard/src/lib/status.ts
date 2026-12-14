import type { BotStatus } from "./types";

export type Tone = "gain" | "loss" | "hold" | "idle";

/** Plain-language label + tone for each bot state. */
export function describe(s: BotStatus["status"] | undefined): { label: string; tone: Tone; busy: boolean } {
  switch (s) {
    case "running": return { label: "Running", tone: "gain", busy: false };
    case "starting": return { label: "Starting", tone: "hold", busy: true };
    case "stopping": return { label: "Stopping", tone: "hold", busy: true };
    case "paused_risk": return { label: "Paused by a risk limit", tone: "hold", busy: false };
    case "error": return { label: "Needs attention", tone: "loss", busy: false };
    default: return { label: "Stopped", tone: "idle", busy: false };
  }
}
