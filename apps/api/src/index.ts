import { env } from "./config/env.js";
import { createApp } from "./app.js";
import { daos } from "./dao/index.js";
import { resumePending } from "./services/indexing.js";
import { ensureMediaDirs, sweepOrphans } from "./services/media.js";

async function main() {
  await daos.init();
  await ensureMediaDirs();
  const swept = await sweepOrphans(await daos.documents.allIds());
  if (swept) console.log(`removed ${swept} orphaned media folder(s)`);

  const app = createApp();
  app.listen(env.PORT, () => {
    console.log(`API listening on http://localhost:${env.PORT} (${env.NODE_ENV})`);
  });

  const resumed = await resumePending();
  if (resumed) console.log(`resumed indexing for ${resumed} document(s)`);
}

main().catch((err: unknown) => {
  console.error("startup failed:", err);
  process.exit(1);
});
