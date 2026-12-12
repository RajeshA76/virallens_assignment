import { env } from "../config/env.js";
import { createPostgresDaos } from "./postgres/index.js";
import type { Daos } from "./types.js";

export type { Daos, Document, DocumentDao } from "./types.js";

/**
 * The single place that picks a database. To add one: implement the interfaces in ./types.ts
 * under ./<driver>/, add the driver to DB_DRIVER in config/env.ts, and add a case here.
 */
function createDaos(): Daos {
  switch (env.DB_DRIVER) {
    case "postgres":
      return createPostgresDaos();
  }
}

export const daos: Daos = createDaos();
