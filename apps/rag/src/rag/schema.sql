-- RAG index schema. Idempotent; applied on RAG API startup.
--
-- The document resource (name, file, status, version) is owned by the Express API in
-- public.documents. This schema holds only the derived index: chunks and their vectors.
-- Every chunk references its document with ON DELETE CASCADE, so deleting the document row in
-- Express deletes its embeddings in the same transaction: no orphaned vectors, no extra call.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA IF NOT EXISTS rag;

CREATE TABLE IF NOT EXISTS rag.chunks (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  document_id   uuid NOT NULL REFERENCES public.documents(id) ON DELETE CASCADE,
  user_id       text NOT NULL,
  version       int  NOT NULL,
  chunk_index   int  NOT NULL,
  kind          text NOT NULL CHECK (kind IN ('text', 'table')),
  section_path  text NOT NULL DEFAULT '',
  page_start    int,
  page_end      int,
  content       text NOT NULL,
  embedding     vector(384) NOT NULL,
  tsv           tsvector GENERATED ALWAYS AS
                  (to_tsvector('english', section_path || ' ' || content)) STORED
);
CREATE INDEX IF NOT EXISTS chunks_user_idx ON rag.chunks (user_id);
CREATE INDEX IF NOT EXISTS chunks_document_idx ON rag.chunks (document_id, version);
CREATE INDEX IF NOT EXISTS chunks_tsv_idx ON rag.chunks USING gin (tsv);
CREATE INDEX IF NOT EXISTS chunks_embedding_idx
  ON rag.chunks USING hnsw (embedding vector_cosine_ops);
