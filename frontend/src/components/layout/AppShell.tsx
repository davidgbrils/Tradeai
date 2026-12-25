"use client";

import * as React from "react";
import Link from "next/link";
import { OctagonX } from "lucide-react";
import { useSystemStore } from "@/store/systemStore";
import { FirstRunWizard } from "./FirstRunWizard";
import { Sidebar } from "./Sidebar";
import { TopBar } from "./TopBar";

export function AppShell({ children }: { children: React.ReactNode }) {
  const emergencyPaused = useSystemStore((s) => s.emergencyPaused);

  return (
    <div className="flex h-screen w-full overflow-hidden bg-[#0b111c] text-[#e5edf8]">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <TopBar />
        {emergencyPaused && (
          <div
            role="alert"
            className="flex shrink-0 items-center justify-between gap-3 border-b border-[#ef4444]/50 bg-[#ef4444]/15 px-4 py-2 text-xs text-[#fecaca]"
          >
            <span className="flex items-center gap-2 font-medium">
              <OctagonX className="h-4 w-4 text-[#ef4444]" aria-hidden="true" />
              Emergency Pause is ACTIVE — all new automated entries are blocked.
            </span>
            <Link
              href="/emergency"
              className="rounded border border-[#ef4444]/50 bg-[#ef4444]/20 px-2.5 py-0.5 text-[11px] font-semibold hover:bg-[#ef4444]/30"
            >
              Manage
            </Link>
          </div>
        )}
        <main className="flex-1 overflow-y-auto overflow-x-hidden p-4 sm:p-5">
          {children}
        </main>
      </div>
      <FirstRunWizard />
    </div>
  );
}
