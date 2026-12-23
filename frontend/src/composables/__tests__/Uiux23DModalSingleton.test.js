/**
 * Uiux23 Track D: singleton confirm/prompt — opening a second dialog
 * while one is pending must settle the first promise (cancelled),
 * never leave the first caller hanging forever.
 */
import { describe, it, expect } from "vitest";
import { useConfirmModal } from "../useConfirmModal";
import { usePromptModal } from "../usePromptModal";

describe("Uiux23D modal singletons", () => {
  it("second confirm settles the first as cancelled", async () => {
    const m = useConfirmModal();
    const first = m.confirm({ title: "one" });
    const second = m.confirm({ title: "two" });
    await expect(first).resolves.toBe(false);
    m._settle(true);
    await expect(second).resolves.toBe(true);
  });

  it("second prompt settles the first as cancelled (null)", async () => {
    const m = usePromptModal();
    const first = m.prompt({ title: "one" });
    const second = m.prompt({ title: "two" });
    await expect(first).resolves.toBeNull();
    m._settle("value");
    await expect(second).resolves.toBe("value");
  });
});
