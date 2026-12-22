/**
 * Names for the API types the frontend uses.
 *
 * Every type here is an alias into `api-schema.gen.ts`, which is generated
 * from the backend's committed OpenAPI schema (`apps/api/openapi.json`). Do not
 * hand-write response shapes: change the Pydantic model, then run
 * `python scripts/export_openapi.py` in apps/api and `npm run gen:api` here.
 * Backend tests and frontend CI both fail if either file is stale.
 */

import type { components } from "./api-schema.gen";

type Schemas = components["schemas"];

/* --------------------------------- Auth ----------------------------------- */

export type UserRole = Schemas["UserRole"];
export type UserRead = Schemas["UserRead"];
export type TokenResponse = Schemas["TokenResponse"];
export type TokenPair = Schemas["TokenPair"];
export type UserCreate = Schemas["UserCreate"];
export type UserLogin = Schemas["UserLogin"];

/* -------------------------------- Agents ---------------------------------- */

export type ChatTurn = Schemas["ChatTurn"];
export type AgentQueryRequest = Schemas["AgentQueryRequest"];
export type AgentQueryResponse = Schemas["AgentQueryResponse"];

/* ------------------------------- Documents -------------------------------- */

export type ChunkRead = Schemas["ChunkRead"];
export type DocumentRead = Schemas["DocumentRead"];
export type DocumentUploadResponse = Schemas["DocumentUploadResponse"];
export type DocumentSearchRequest = Schemas["DocumentSearchRequest"];
export type DocumentSearchResult = Schemas["DocumentSearchResult"];
export type DocumentSearchResponse = Schemas["DocumentSearchResponse"];

/* --------------------------------- Admin ---------------------------------- */

export type AdminUserExport = Schemas["UserExportResponse"];
export type AdminHardDeleteResult = Schemas["UserHardDeleteResponse"];
