"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";

type Status = "checking" | "online" | "offline";

export function ApiStatus() {
  const [status, setStatus] = useState<Status>("checking");

  useEffect(() => {
    api
      .health()
      .then(() => setStatus("online"))
      .catch(() => setStatus("offline"));
  }, []);

  const color = {
    checking: "bg-zinc-400",
    online: "bg-emerald-500",
    offline: "bg-red-500",
  }[status];

  return (
    <span className="inline-flex items-center gap-2 text-sm text-zinc-600 dark:text-zinc-400">
      <span className={`h-2 w-2 rounded-full ${color}`} />
      API {status}
    </span>
  );
}
