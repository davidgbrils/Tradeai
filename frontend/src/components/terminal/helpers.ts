import type { BadgeVariant } from "@/components/ui/badge";
import type { ChartOverlayDTO } from "./types";

/**
 * Institutional price decimal precision per instrument.
 */
export function getSymbolDigits(symbol: string): number {
  const s = symbol.trim().toUpperCase();
  if (s.includes("JPY")) return 3;
  if (s.includes("XAU") || s.includes("GOLD")) return 2;
  if (s.includes("XAG")) return 3;
  if (s.includes("BTC") || s.includes("ETH")) return 2;
  return 5;
}

/**
 * Parse an ISO timestamp string into UTC epoch seconds.
 */
export function toEpochSeconds(iso: string | null | undefined): number | null {
  if (!iso) return null;
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return null;
  return Math.floor(ms / 1000);
}

/**
 * Binary-search the sorted ascending array of candle UTC epoch seconds
 * and return the closest timestamp <= targetSec (falling back to nearest).
 */
export function snapToNearestCandleTime(
  targetSec: number,
  sortedTimes: number[]
): number | null {
  if (sortedTimes.length === 0) return null;
  const first = sortedTimes[0]!;
  const last = sortedTimes[sortedTimes.length - 1]!;
  if (targetSec <= first) return first;
  if (targetSec >= last) return last;

  let lo = 0;
  let hi = sortedTimes.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const val = sortedTimes[mid]!;
    if (val === targetSec) return val;
    if (val < targetSec) {
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  const before = sortedTimes[Math.max(0, hi)]!;
  return before;
}

export function extractOverlayConcept(overlay: ChartOverlayDTO): string {
  const raw = overlay.metadata?.concept;
  if (typeof raw === "string" && raw.trim().length > 0) {
    return raw.trim().toUpperCase();
  }
  const ind = overlay.metadata?.indicator;
  if (typeof ind === "string" && ind.trim().length > 0) {
    return ind.trim().toUpperCase();
  }
  if (overlay.metadata?.zone_id) {
    return "SR_ZONE";
  }
  return overlay.overlay_type;
}

/**
 * Strictly enforce the institutional dark palette (no purple/violet/pink on dark).
 */
export function resolveInstitutionalOverlayColor(
  overlay: ChartOverlayDTO
): string {
  const concept = extractOverlayConcept(overlay);
  const dir = overlay.direction;

  switch (concept) {
    case "BULLISH_FVG":
      return "#10b981";
    case "BEARISH_FVG":
      return "#ef4444";
    case "IFVG":
      return dir === "BULLISH" ? "#14b8a6" : "#f59e0b";
    case "ORDER_BLOCK":
      return dir === "BULLISH" ? "#10b981" : "#e11d48";
    case "BREAKER_BLOCK":
      return dir === "BULLISH" ? "#3b82f6" : "#f59e0b";
    case "MITIGATION_BLOCK":
      return dir === "BULLISH" ? "#0ea5e9" : "#c28e5c";
    case "BOS":
      return dir === "BULLISH" ? "#14b8a6" : "#ef4444";
    case "CHOCH":
    case "MSS":
      return dir === "BULLISH" ? "#3b82f6" : "#f59e0b";
    case "LIQUIDITY_SWEEP":
      return "#f59e0b";
    case "EQH":
    case "EQL":
      return "#d97706";
    case "PDH_PDL":
    case "PWH_PWL":
      return "#94a3b8";
    case "SESSION_HIGH_LOW": {
      const name = String(overlay.metadata?.session_name ?? "").toUpperCase();
      if (name === "LONDON") return "#3b82f6";
      if (name === "NEW_YORK") return "#c28e5c";
      return "#64748b";
    }
    case "PREMIUM_DISCOUNT":
      return "#14b8a6";
    case "OTE":
      return "#f59e0b";
    case "POWER_OF_THREE": {
      const phase = String(overlay.metadata?.phase ?? "").toUpperCase();
      if (phase === "MANIPULATION") return "#f59e0b";
      if (phase === "DISTRIBUTION") return "#14b8a6";
      return "#64748b";
    }
    case "EMA_9":
      return "#64748b";
    case "EMA_20":
      return "#14b8a6";
    case "EMA_50":
      return "#3b82f6";
    case "EMA_200":
      return "#f59e0b";
    case "VWAP":
      return "#0ea5e9";
    default:
      if (dir === "BULLISH") return "#10b981";
      if (dir === "BEARISH") return "#ef4444";
      return "#8fa1bb";
  }
}

export function hexToRgba(hex: string, alpha: number): string {
  const clean = hex.replace("#", "");
  if (clean.length !== 6) return `rgba(20, 184, 166, ${alpha})`;
  const r = Number.parseInt(clean.slice(0, 2), 16);
  const g = Number.parseInt(clean.slice(2, 4), 16);
  const b = Number.parseInt(clean.slice(4, 6), 16);
  if ([r, g, b].some((n) => Number.isNaN(n))) {
    return `rgba(20, 184, 166, ${alpha})`;
  }
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

export function getRegimeBadgeVariant(
  regime: string | null | undefined
): BadgeVariant {
  if (!regime) return "outline";
  const r = regime.toUpperCase();
  if (r.includes("BULL") || r.includes("UPTREND")) return "emerald";
  if (r.includes("BEAR") || r.includes("DOWNTREND")) return "crimson";
  if (r.includes("VOLATIL") || r.includes("EXPANSION")) return "amber";
  if (r.includes("RANG") || r.includes("SIDEWAYS") || r.includes("CONSOLID"))
    return "blue";
  return "default";
}

export function getDirectionBadgeVariant(
  direction: string | null | undefined
): BadgeVariant {
  const d = (direction ?? "").toUpperCase();
  if (d === "BULLISH" || d === "BUY") return "emerald";
  if (d === "BEARISH" || d === "SELL") return "crimson";
  return "default";
}

export function getApprovalBadgeVariant(
  status: string | null | undefined
): BadgeVariant {
  const s = (status ?? "").toUpperCase();
  if (s === "APPROVED" || s === "FILLED" || s === "COMPLETED" || s === "OK") {
    return "emerald";
  }
  if (s === "REJECTED" || s === "FAILED" || s === "ERROR") return "crimson";
  if (s === "PENDING" || s === "EXPIRED" || s === "DEGRADED") return "amber";
  return "default";
}

export function getEventBadgeVariant(
  eventType: string,
  status?: string
): BadgeVariant {
  const s = (status ?? "").toUpperCase();
  if (
    s === "ERROR" ||
    s === "FAILED" ||
    eventType.includes("failed") ||
    eventType.includes("rejected")
  ) {
    return "crimson";
  }
  if (
    s === "DEGRADED" ||
    eventType.includes("degraded") ||
    eventType.includes("warning")
  ) {
    return "amber";
  }
  if (
    eventType.includes("approved") ||
    eventType.includes("filled") ||
    eventType.includes("verified") ||
    eventType.includes("recovered") ||
    eventType.includes("completed")
  ) {
    return "emerald";
  }
  if (eventType.includes("signal") || eventType.includes("order")) {
    return "teal";
  }
  return "blue";
}

export function readNumber(
  obj: Record<string, unknown> | null | undefined,
  key: string
): number | null {
  if (!obj) return null;
  const val = obj[key];
  if (typeof val === "number" && Number.isFinite(val)) return val;
  return null;
}

export function readString(
  obj: Record<string, unknown> | null | undefined,
  key: string
): string | null {
  if (!obj) return null;
  const val = obj[key];
  if (typeof val === "string" && val.trim().length > 0) return val;
  return null;
}

export function isSyntheticSource(source: string | null | undefined): boolean {
  if (!source) return false;
  return source.toUpperCase().includes("SYNTHETIC");
}

export function formatShortTimeUTC(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toISOString().slice(5, 16).replace("T", " ") + " UTC";
}

export function formatTimestampDiff(
  formedIso: string | null | undefined,
  availIso: string | null | undefined
): string {
  const f = toEpochSeconds(formedIso);
  const a = toEpochSeconds(availIso);
  if (f === null || a === null) return "—";
  const diff = a - f;
  if (diff <= 0) return "0m";
  if (diff < 3600) return `+${Math.round(diff / 60)}m`;
  if (diff < 86400) return `+${(diff / 3600).toFixed(1)}h`;
  return `+${(diff / 86400).toFixed(1)}d`;
}
