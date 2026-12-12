import { Router } from "express";
import { askRouter } from "./ask.js";
import { documentsRouter } from "./documents.js";
import { healthRouter } from "./health.js";

export const apiRouter = Router();

apiRouter.use("/health", healthRouter);
apiRouter.use("/documents", documentsRouter);
apiRouter.use("/ask", askRouter);
