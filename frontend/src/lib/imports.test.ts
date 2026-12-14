import { describe, expect, it } from "vitest";
import type { FilePreview } from "../api/client";
import { batchOverlap, committable, previewStatus } from "./imports";

const base: FilePreview = {
  token: "t", filename: "f.csv", sha256: "x", parser: "chase_bank", last4: "0001",
  account_id: 1, suggested_kind: "checking", already_imported: false, min_date: "2026-03-01",
  max_date: "2026-03-05", rows_total: 6, rows_new: 6, rows_duplicate: 0,
  rows_pending_updated: 0, rows_pending_unmatched: 0, error: null, notices: [],
};

describe("committable", () => {
  it("requires an account, no error, not already imported", () => {
    expect(committable(base)).toBe(true);
    expect(committable({ ...base, account_id: null })).toBe(false);
    expect(committable({ ...base, error: "bad" })).toBe(false);
    expect(committable({ ...base, already_imported: true })).toBe(false);
  });
});

describe("previewStatus", () => {
  it("explains why a file cannot be committed", () => {
    expect(previewStatus({ ...base, error: "Unrecognized file format" })).toBe("Unrecognized file format");
    expect(previewStatus({ ...base, already_imported: true })).toBe("Already imported");
    expect(previewStatus({ ...base, account_id: null })).toBe("Choose or create an account");
    expect(previewStatus({ ...base, rows_new: 0 })).toBe("Nothing new");
    expect(previewStatus(base)).toBe("Ready");
  });
});

describe("batchOverlap (FEAT-0011)", () => {
  it("is true when two ready files go to the same account", () => {
    expect(batchOverlap([base, { ...base, token: "u" }])).toBe(true);
    expect(batchOverlap([base, { ...base, token: "u", account_id: 2 }])).toBe(false);
    expect(batchOverlap([base, { ...base, token: "u", error: "bad" }])).toBe(false);
  });
});
