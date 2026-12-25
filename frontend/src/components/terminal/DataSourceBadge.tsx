"use client";

import * as React from "react";
import { AlertTriangle, Database, Radio, WifiOff } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";

export interface DataSourceBadgeProps {
  source?: string | null;
  compact?: boolean;
  className?: string;
}

export function DataSourceBadge({
  source,
  compact = false,
  className,
}: DataSourceBadgeProps) {
  const normalized = (source ?? "UNKNOWN").trim().toUpperCase();

  if (normalized.includes("SYNTHETIC")) {
    return (
      <Badge
        variant="amber"
        title="Candles and derived signals are generated from local deterministic synthetic seed data — not live broker quotes."
        className={cn("font-mono-num uppercase tracking-wider", className)}
      >
        <AlertTriangle className="h-3 w-3 shrink-0" aria-hidden="true" />
        <span>{compact ? "SYNTHETIC SEED" : "SYNTHETIC_SEED_DATA"}</span>
      </Badge>
    );
  }

  if (normalized === "BROKER_LIVE") {
    return (
      <Badge
        variant="emerald"
        title="Live broker market data stream"
        className={cn("font-mono-num uppercase tracking-wider", className)}
      >
        <Radio className="h-3 w-3 shrink-0" aria-hidden="true" />
        <span>BROKER_LIVE</span>
      </Badge>
    );
  }

  if (
    normalized === "BROKER_HISTORICAL" ||
    normalized === "CSV_IMPORT" ||
    normalized === "PARQUET_IMPORT"
  ) {
    return (
      <Badge
        variant="blue"
        title="Imported or historical broker dataset"
        className={cn("font-mono-num uppercase tracking-wider", className)}
      >
        <Database className="h-3 w-3 shrink-0" aria-hidden="true" />
        <span>{normalized}</span>
      </Badge>
    );
  }

  return (
    <Badge
      variant="outline"
      title="Data source unavailable or backend disconnected"
      className={cn("font-mono-num uppercase tracking-wider", className)}
    >
      <WifiOff className="h-3 w-3 shrink-0" aria-hidden="true" />
      <span>{normalized === "UNKNOWN" ? "NO SOURCE" : normalized}</span>
    </Badge>
  );
}
