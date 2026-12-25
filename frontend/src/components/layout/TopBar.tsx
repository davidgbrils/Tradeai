"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Gauge,
  Lock,
  Menu,
  OctagonX,
  Radio,
  Sparkles,
  WifiOff,
} from "lucide-react";
import { findNavItemByPath } from "@/lib/nav";
import type { AccountMode } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useSystemStore } from "@/store/systemStore";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

function getModeBadgeConfig(mode: AccountMode): {
  label: string;
  variant: BadgeVariant;
  locked: boolean;
} {
  switch (mode) {
    case "BACKTEST":
      return { label: "BACKTEST", variant: "blue", locked: false };
    case "DEMO":
      return { label: "DEMO", variant: "teal", locked: false };
    case "CENT":
      return { label: "CENT LOCKED", variant: "amber", locked: true };
    case "STANDARD":
      return { label: "STANDARD LOCKED", variant: "crimson", locked: true };
  }
}

export function TopBar() {
  const pathname = usePathname() || "/";
  const activeNav = findNavItemByPath(pathname);

  const accountMode = useSystemStore((s) => s.accountMode);
  const connectionState = useSystemStore((s) => s.connectionState);
  const backendOnline = useSystemStore((s) => s.backendOnline);
  const mt5Status = useSystemStore((s) => s.mt5Status);
  const llmStatus = useSystemStore((s) => s.llmStatus);
  const lowPerformanceMode = useSystemStore((s) => s.lowPerformanceMode);
  const emergencyPaused = useSystemStore((s) => s.emergencyPaused);
  const toggleLowPerformanceMode = useSystemStore(
    (s) => s.toggleLowPerformanceMode
  );
  const setMobileSidebarOpen = useSystemStore((s) => s.setMobileSidebarOpen);
  const setWizardOpen = useSystemStore((s) => s.setWizardOpen);

  const modeBadge = getModeBadgeConfig(accountMode);

  const wsBadgeVariant: BadgeVariant =
    connectionState === "CONNECTED"
      ? "emerald"
      : connectionState === "CONNECTING"
        ? "amber"
        : "crimson";

  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-[#25334a] bg-[#0e1522] px-3 sm:px-5">
      {/* Left: mobile menu + current route context */}
      <div className="flex min-w-0 items-center gap-3">
        <button
          type="button"
          onClick={() => setMobileSidebarOpen(true)}
          aria-label="Open navigation menu"
          className="inline-flex h-8 w-8 items-center justify-center rounded-md border border-[#25334a] bg-[#111827] text-[#8fa1bb] transition-colors hover:bg-[#172133] hover:text-[#e5edf8] md:hidden"
        >
          <Menu className="h-4 w-4" />
        </button>

        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h1 className="truncate text-sm font-semibold text-[#e5edf8]">
              {activeNav?.label ?? "NEXUS Terminal"}
            </h1>
            <Badge variant={modeBadge.variant} className="hidden sm:inline-flex">
              {modeBadge.locked && <Lock className="h-3 w-3" aria-hidden="true" />}
              {modeBadge.label}
            </Badge>
          </div>
          {activeNav?.description && (
            <p className="hidden truncate text-[11px] text-[#8fa1bb] lg:block">
              {activeNav.description}
            </p>
          )}
        </div>
      </div>

      {/* Right: connectivity, MT5/NineRouter dots, toggles, emergency shortcut */}
      <div className="flex shrink-0 items-center gap-2">
        {/* WS / Backend connection indicator */}
        <Badge
          variant={wsBadgeVariant}
          title={`Backend API: ${backendOnline ? "Online" : "Offline"} | WebSocket: ${connectionState}`}
          className="font-mono-num text-[10px]"
        >
          {connectionState === "CONNECTED" ? (
            <Radio className="h-3 w-3" aria-hidden="true" />
          ) : (
            <WifiOff className="h-3 w-3" aria-hidden="true" />
          )}
          <span className="hidden sm:inline">
            {connectionState === "CONNECTED"
              ? "WS LIVE"
              : connectionState === "CONNECTING"
                ? "WS SYNC"
                : backendOnline
                  ? "API ONLY"
                  : "DISCONNECTED"}
          </span>
        </Badge>

        {/* Compact MT5 & NineRouter status dots */}
        <div className="hidden items-center gap-3 rounded-md border border-[#25334a] bg-[#111827] px-2.5 py-1 text-[11px] text-[#8fa1bb] xl:flex">
          <span
            className="inline-flex items-center gap-1.5"
            title={mt5Status.detail ?? mt5Status.label}
          >
            <span
              className={cn(
                "h-2 w-2 rounded-full",
                mt5Status.online ? "bg-[#10b981]" : "bg-[#f59e0b]"
              )}
              aria-hidden="true"
            />
            MT5
          </span>
          <span className="h-3 w-px bg-[#25334a]" aria-hidden="true" />
          <span
            className="inline-flex items-center gap-1.5"
            title={llmStatus.detail ?? llmStatus.label}
          >
            <span
              className={cn(
                "h-2 w-2 rounded-full",
                llmStatus.online ? "bg-[#10b981]" : "bg-[#f59e0b]"
              )}
              aria-hidden="true"
            />
            NineRouter
          </span>
        </div>

        {/* Low-Performance toggle */}
        <Button
          variant={lowPerformanceMode ? "secondary" : "ghost"}
          size="sm"
          onClick={toggleLowPerformanceMode}
          aria-pressed={lowPerformanceMode}
          title="Toggle Low-Performance Mode (reduces animations and disables office canvas)"
          className={cn(
            "h-8 px-2.5 text-xs",
            lowPerformanceMode && "border-[#f59e0b]/40 text-[#fcd34d]"
          )}
        >
          <Gauge className="h-3.5 w-3.5" aria-hidden="true" />
          <span className="hidden lg:inline">
            {lowPerformanceMode ? "Low-Perf ON" : "Low-Perf"}
          </span>
        </Button>

        {/* First-Run Setup Wizard button */}
        <Button
          variant="outline"
          size="sm"
          onClick={() => setWizardOpen(true)}
          className="h-8 px-2.5 text-xs"
        >
          <Sparkles className="h-3.5 w-3.5 text-[#14b8a6]" aria-hidden="true" />
          <span className="hidden md:inline">Setup Wizard</span>
        </Button>

        {/* Emergency Control shortcut */}
        <Link
          href="/emergency"
          className={cn(
            "inline-flex h-8 items-center gap-1.5 rounded-md border px-2.5 text-xs font-semibold transition-colors",
            "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#ef4444]",
            emergencyPaused
              ? "border-[#ef4444] bg-[#ef4444] text-[#0b111c] hover:bg-[#dc2626]"
              : "border-[#ef4444]/40 bg-[#ef4444]/15 text-[#fca5a5] hover:bg-[#ef4444]/25"
          )}
          title="Open Emergency Control & Kill Switch"
        >
          <OctagonX className="h-3.5 w-3.5" aria-hidden="true" />
          <span className="hidden sm:inline">
            {emergencyPaused ? "PAUSED" : "Emergency"}
          </span>
        </Link>
      </div>
    </header>
  );
}
