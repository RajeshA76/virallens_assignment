import type { ErrorRequestHandler, RequestHandler } from "express";
import type { ApiError } from "@app/shared";

export class HttpError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

export const notFound: RequestHandler = (req, _res, next) => {
  next(new HttpError(404, "not_found", `Route ${req.method} ${req.path} not found`));
};

export const errorHandler: ErrorRequestHandler = (err, _req, res, _next) => {
  const status = err instanceof HttpError ? err.status : 500;
  const code = err instanceof HttpError ? err.code : "internal_error";
  // Never leak internals (or document contents) in 500 responses.
  const message = err instanceof HttpError ? err.message : "Internal server error";
  if (status >= 500) console.error(err);
  const body: ApiError = { error: { code, message } };
  res.status(status).json(body);
};
