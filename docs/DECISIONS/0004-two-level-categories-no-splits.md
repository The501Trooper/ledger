# 0004. Two-level categories, no split transactions

Status: Accepted · Date: 2026-10-09

## Context
The owner wants group → category breakdowns; splits add a lot of complexity for rare cases.

## Decision
Categories have exactly two levels (group › category). A transaction has at most one category. Splits are backlog (FEAT-0007).

## Consequences
Simple analytics queries. A mixed purchase is labeled by its dominant category.
