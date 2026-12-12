import { withTransaction } from "./pool.js";

/**
 * Ordered, append-only migrations. Never edit an applied one; add a new entry.
 * The RAG service creates its own `rag` schema, whose chunks reference documents(id)
 * ON DELETE CASCADE: deleting a document here deletes its embeddings in the same transaction.
 */
const migrations: { id: string; sql: string }[] = [
  {
    id: "001_documents",
    sql: `
      CREATE TABLE documents (
        id            uuid PRIMARY KEY,
        user_id       text NOT NULL,
        name          text NOT NULL,
        mime_type     text NOT NULL,
        size_bytes    bigint NOT NULL,
        sha256        text NOT NULL,
        version       int  NOT NULL DEFAULT 1,
        storage_path  text NOT NULL,   -- relative to MEDIA_ROOT
        status        text NOT NULL CHECK (status IN ('processing', 'ready', 'failed')),
        error         text,
        page_count    int,
        chunk_count   int,
        created_at    timestamptz NOT NULL DEFAULT now(),
        updated_at    timestamptz NOT NULL DEFAULT now(),
        UNIQUE (user_id, name)
      );
      CREATE INDEX documents_user_created_idx ON documents (user_id, created_at DESC);
    `,
  },
];

export async function migrate(): Promise<void> {
  await withTransaction(async (client) => {
    // One migrator at a time (several API instances may start together).
    await client.query("SELECT pg_advisory_xact_lock(hashtext('app_migrations'))");
    await client.query(
      "CREATE TABLE IF NOT EXISTS schema_migrations (id text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())",
    );
    const { rows } = await client.query<{ id: string }>("SELECT id FROM schema_migrations");
    const applied = new Set(rows.map((r) => r.id));
    for (const m of migrations) {
      if (applied.has(m.id)) continue;
      await client.query(m.sql);
      await client.query("INSERT INTO schema_migrations (id) VALUES ($1)", [m.id]);
      console.log(`migration applied: ${m.id}`);
    }
  });
}
