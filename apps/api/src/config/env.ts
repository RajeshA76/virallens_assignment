import path from "node:path";
import { z } from "zod";

const EnvSchema = z.object({
  NODE_ENV: z.enum(["development", "test", "production"]).default("development"),
  PORT: z.coerce.number().int().positive().default(4000),
  /** Web app origin(s) allowed to call the API, comma-separated. */
  CORS_ORIGIN: z
    .string()
    .default("http://localhost:3000")
    .transform((s) => s.split(",").map((o) => o.trim()).filter(Boolean)),

  /** Which DAO implementation to use (see src/dao). */
  DB_DRIVER: z.enum(["postgres"]).default("postgres"),
  DATABASE_URL: z.string().default("postgresql://app:app@localhost:5433/app"),
  /** Uploaded originals: <MEDIA_ROOT>/<userId>/<documentId>/v<version><ext> */
  MEDIA_ROOT: z
    .string()
    .default("media")
    .transform((p) => path.resolve(p)),
  MAX_UPLOAD_MB: z.coerce.number().int().positive().default(100),

  /** Internal RAG service (apps/rag). */
  RAG_URL: z.url().default("http://127.0.0.1:8001"),
  RAG_SERVICE_TOKEN: z.string().default(""),
  /** Parsing a long scanned PDF can take minutes. */
  RAG_INDEX_TIMEOUT_MS: z.coerce.number().int().positive().default(15 * 60 * 1000),
});

const parsed = EnvSchema.safeParse(process.env);
if (!parsed.success) {
  console.error("Invalid environment variables:", z.treeifyError(parsed.error));
  process.exit(1);
}
if (parsed.data.NODE_ENV === "production" && !parsed.data.RAG_SERVICE_TOKEN) {
  console.error("RAG_SERVICE_TOKEN must be set in production");
  process.exit(1);
}

export const env = parsed.data;
