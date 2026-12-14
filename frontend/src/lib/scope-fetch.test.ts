import { describe, expect, it, vi } from "vitest";

const GET = vi.fn();
vi.mock("../api/client", () => ({ api: { GET: (...a: unknown[]) => GET(...a) } }));
vi.stubGlobal("window", new EventTarget()); // node test environment

describe("groups fetch", () => {
  it("recovers after a failed request instead of waiting forever", async () => {
    const { defaultGroupId } = await import("./scope");
    GET.mockRejectedValueOnce(new Error("offline"));
    expect(await defaultGroupId()).toBeUndefined(); // falls back to All accounts
    const { groupsFailed } = await import("./scope");
    expect(groupsFailed()).toBe(true); // and says so
    GET.mockResolvedValueOnce({ data: [{ id: 4, name: "Joint", is_default: true, sort: 0, account_ids: [] }] });
    const { notifyGroupsChanged } = await import("./scope");
    notifyGroupsChanged();
    expect(await defaultGroupId()).toBe(4);
    expect(groupsFailed()).toBe(false);
  });
});
