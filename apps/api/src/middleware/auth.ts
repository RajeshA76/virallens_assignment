import type { RequestHandler, Response } from "express";
import { env } from "../config/env.js";
import { HttpError } from "./error-handler.js";

const USER_ID = /^[A-Za-z0-9_-]{1,64}$/;

/**
 * DEVELOPMENT STUB: identifies the user from an `X-User-Id` header.
 * Replace with real authentication (session/JWT) before any deployment; it refuses to run in
 * production. Everything downstream only relies on `userId(res)`, so swapping it is local.
 */
export const requireUser: RequestHandler = (req, res, next) => {
  if (env.NODE_ENV === "production") {
    return next(new HttpError(500, "auth_not_configured", "Authentication is not configured"));
  }
  const id = req.get("x-user-id");
  // Strict charset: the id is also a folder name under MEDIA_ROOT.
  if (!id || !USER_ID.test(id)) {
    return next(new HttpError(401, "unauthorized", "Missing or invalid X-User-Id"));
  }
  res.locals.userId = id;
  next();
};

export function userId(res: Response): string {
  const id: unknown = res.locals.userId;
  if (typeof id !== "string") throw new Error("requireUser middleware not applied");
  return id;
}
