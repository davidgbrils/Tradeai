"use client";

import dynamic from "next/dynamic";
import { Skeleton } from "@/components/ui/skeleton";

const WorkflowEditor = dynamic(
  () => import("@/components/workflow/WorkflowEditor"),
  {
    ssr: false,
    loading: () => (
      <div className="flex h-[calc(100vh-5.5rem)] min-h-[640px] flex-col gap-3 rounded-lg border border-[#25334a] bg-[#0b111c] p-4">
        <Skeleton className="h-10 w-full bg-[#111827]" />
        <div className="flex flex-1 gap-3">
          <Skeleton className="h-full w-64 bg-[#111827]" />
          <Skeleton className="h-full flex-1 bg-[#111827]" />
          <Skeleton className="h-full w-80 bg-[#111827]" />
        </div>
        <Skeleton className="h-9 w-full bg-[#111827]" />
      </div>
    ),
  }
);

export default function WorkflowsPage() {
  return <WorkflowEditor />;
}
