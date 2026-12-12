import type { Daos } from "../types.js";
import { PostgresDocumentDao } from "./document-dao.js";
import { migrate } from "./migrate.js";
import { pool } from "./pool.js";

export function createPostgresDaos(): Daos {
  return {
    documents: new PostgresDocumentDao(pool),
    init: migrate,
    close: () => pool.end(),
  };
}
