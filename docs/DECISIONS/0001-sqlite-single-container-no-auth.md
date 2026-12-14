# 0001. SQLite, single container, no auth

Status: Accepted · Date: 2026-10-09

## Context
Single user on the LAN; the data volume is small (thousands of rows per year).

## Decision
SQLite in WAL mode under `/data`. One container serves the API and the built UI. No authentication; the LAN boundary is the protection.

## Consequences
Backups are a file copy (`VACUUM INTO`). No multi-writer scaling (not needed). Never expose the port to the internet.
