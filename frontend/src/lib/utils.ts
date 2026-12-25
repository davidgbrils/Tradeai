import { type ClassValue, clsx } from "clsx";
import { twMerge } from "tailwind-merge";

/**
 * Merge conditional Tailwind CSS class names cleanly.
 */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}

/**
 * Format an instrument price with configurable decimal digits (default 5 for FX, 2 for metals/indices).
 */
export function formatPrice(value: number | null | undefined, digits = 5): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  return value.toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

/**
 * Format a USD monetary value with optional explicit sign for PnL displays.
 */
export function formatUSD(
  value: number | null | undefined,
  options?: { signed?: boolean; decimals?: number }
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  const decimals = options?.decimals ?? 2;
  const abs = Math.abs(value).toLocaleString("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
  if (value < 0) return `-$${abs}`;
  if (options?.signed && value > 0) return `+$${abs}`;
  return `$${abs}`;
}

/**
 * Format a percentage value. By default expects percentage points (e.g. 2.5 -> "2.50%").
 * Set `isRatio: true` to convert 0.025 -> "2.50%".
 */
export function formatPct(
  value: number | null | undefined,
  options?: { signed?: boolean; decimals?: number; isRatio?: boolean }
): string {
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return "—";
  }
  const decimals = options?.decimals ?? 2;
  const scaled = options?.isRatio ? value * 100 : value;
  const formatted = scaled.toFixed(decimals);
  if (options?.signed && scaled > 0) return `+${formatted}%`;
  return `${formatted}%`;
}

/**
 * Format a duration in milliseconds or seconds into a compact human-readable label.
 */
export function formatDuration(
  ms: number | null | undefined,
  unit: "ms" | "s" = "ms"
): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms) || ms < 0) {
    return "—";
  }
  const totalMs = unit === "s" ? ms * 1000 : ms;
  if (totalMs < 1000) return `${Math.round(totalMs)}ms`;
  const totalSec = totalMs / 1000;
  if (totalSec < 60) return `${totalSec.toFixed(totalSec < 10 ? 1 : 0)}s`;
  const mins = Math.floor(totalSec / 60);
  const secs = Math.floor(totalSec % 60);
  if (mins < 60) return secs > 0 ? `${mins}m ${secs}s` : `${mins}m`;
  const hours = Math.floor(mins / 60);
  const remMins = mins % 60;
  if (hours < 24) return remMins > 0 ? `${hours}h ${remMins}m` : `${hours}h`;
  const days = Math.floor(hours / 24);
  const remHours = hours % 24;
  return remHours > 0 ? `${days}d ${remHours}h` : `${days}d`;
}

/**
 * Format an ISO timestamp, epoch ms, or Date in UTC (`YYYY-MM-DD HH:MM:SS UTC`).
 */
export function formatUTC(
  input: string | number | Date | null | undefined,
  options?: { includeDate?: boolean; includeSeconds?: boolean }
): string {
  if (input === null || input === undefined) return "—";
  const date = input instanceof Date ? input : new Date(input);
  if (Number.isNaN(date.getTime())) return "—";
  const includeDate = options?.includeDate ?? true;
  const includeSeconds = options?.includeSeconds ?? true;
  const iso = date.toISOString();
  const datePart = iso.slice(0, 10);
  const timePart = includeSeconds ? iso.slice(11, 19) : iso.slice(11, 16);
  return includeDate ? `${datePart} ${timePart} UTC` : `${timePart} UTC`;
}
