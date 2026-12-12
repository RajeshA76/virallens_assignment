import { Router } from "express";
import { z } from "zod";
import type { AskResponse } from "@app/shared";
import { requireUser, userId } from "../middleware/auth.js";
import { HttpError } from "../middleware/error-handler.js";
import { daos } from "../dao/index.js";
import * as rag from "../services/rag-client.js";
import { RagError } from "../services/rag-client.js";

/**
 * POST /api/ask {question, documentIds?}
 *
 * This API decides what may be searched: only the user's documents that are `ready`, at their
 * current version. Documents being re-processed, failed, or deleted are simply not in the list,
 * so an answer can never come from an old version or someone else's file.
 */
export const askRouter = Router();
askRouter.use(requireUser);

const AskSchema = z.object({
  question: z.string().trim().min(1).max(2000),
  documentIds: z.array(z.uuid()).max(1000).optional(),
});

const NOT_FOUND_ANSWER = "I couldn't find this in your documents.";

askRouter.post("/", async (req, res) => {
  const parsed = AskSchema.safeParse(req.body);
  if (!parsed.success) throw new HttpError(400, "validation_error", "Invalid question");
  const uid = userId(res);
  const { question, documentIds } = parsed.data;

  const rows = await daos.documents.listReady(uid, documentIds);
  if (documentIds && rows.length !== new Set(documentIds).size) {
    throw new HttpError(404, "not_found", "Some documents don't exist or aren't ready yet");
  }
  if (rows.length === 0) {
    const empty: AskResponse = { status: "not_found", answer: NOT_FOUND_ANSWER, citations: [] };
    res.json(empty);
    return;
  }

  let answer: rag.RagAnswer;
  try {
    answer = await rag.ask(
      uid,
      question,
      rows.map((r) => ({ id: r.id, version: r.version, name: r.name })),
    );
  } catch (err) {
    if (err instanceof RagError && err.status === 503) {
      throw new HttpError(503, "answering_unavailable", "Answering is temporarily unavailable");
    }
    throw err;
  }

  // This API is the source of truth, not the RAG reply: keep only citations of a document version
  // this user asked over, and take the document's name from our own row. (The RAG SQL already
  // limits itself to these versions; this makes the guarantee hold here regardless.)
  const allowed = new Map(rows.map((r) => [r.id, r]));
  const citations = answer.citations.flatMap((c) => {
    const row = allowed.get(c.document_id);
    return row && row.version === c.version ? [{ c, row }] : [];
  });
  if (answer.status === "answered" && citations.length === 0) {
    const refused: AskResponse = { status: "not_found", answer: NOT_FOUND_ANSWER, citations: [] };
    res.json(refused);
    return;
  }

  const body: AskResponse = {
    status: answer.status,
    answer: answer.answer,
    citations: citations.map(({ c, row }) => ({
      marker: c.marker,
      documentId: row.id,
      documentName: row.name,
      version: row.version,
      pageStart: c.page_start,
      pageEnd: c.page_end,
      sectionPath: c.section_path,
      quote: c.quote,
    })),
  };
  res.json(body);
});
