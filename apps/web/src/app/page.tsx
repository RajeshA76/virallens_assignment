import { ApiStatus } from "@/components/api-status";
import { Workspace } from "@/components/workspace";
import { USER_ID } from "@/lib/api";

export default function Home() {
  return (
    <main className="mx-auto flex w-full max-w-6xl flex-1 flex-col gap-8 px-6 py-10">
      <header className="flex flex-wrap items-end justify-between gap-4 border-b border-zinc-200 pb-6 dark:border-zinc-800">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Document Q&amp;A</h1>
          <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
            Upload your documents and ask questions in plain language. Every answer cites the exact passage
            it came from, or says it couldn&apos;t find one.
          </p>
        </div>
        <div className="flex items-center gap-4 text-sm text-zinc-500">
          <span>
            User: <code className="font-mono text-zinc-700 dark:text-zinc-300">{USER_ID}</code>
          </span>
          <ApiStatus />
        </div>
      </header>
      <Workspace />
    </main>
  );
}
