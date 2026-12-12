import pg from "pg";
import { env } from "../../config/env.js";

export const pool = new pg.Pool({ connectionString: env.DATABASE_URL, max: 10 });

// bigint (size_bytes) as number: files are far below 2^53 bytes.
pg.types.setTypeParser(pg.types.builtins.INT8, (v) => Number(v));

/** Run `fn` in a transaction on one client. */
export async function withTransaction<T>(fn: (client: pg.PoolClient) => Promise<T>): Promise<T> {
  const client = await pool.connect();
  try {
    await client.query("BEGIN");
    const result = await fn(client);
    await client.query("COMMIT");
    return result;
  } catch (err) {
    await client.query("ROLLBACK");
    throw err;
  } finally {
    client.release();
  }
}
