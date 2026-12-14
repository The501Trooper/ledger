# 0006. FastAPI + React with a generated API client

Status: Accepted · Date: 2026-10-09

## Context
Typed API contracts keep backend and frontend in sync when several agents change them.

## Decision
FastAPI with Pydantic v2 schemas; the OpenAPI schema generates `frontend/src/api/schema.d.ts` (openapi-typescript), consumed via openapi-fetch.

## Consequences
After any API change, run `scripts/dev.py openapi`. The generated file is never hand-edited.
