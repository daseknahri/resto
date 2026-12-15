/**
 * lib/phone toWaPhone — mirrors backend accounts.phone.whatsapp_digits.
 * Menu polish 15 Dec: Moroccan numbers must be 212 + 9 national digits;
 * a short local typo must refuse instead of building a dead wa.me link.
 */
import { describe, it, expect } from "vitest";
import { toWaPhone, toWhatsappUrl } from "../phone";

describe("toWaPhone", () => {
  it("resolves international, trunk and bare-country-code forms", () => {
    expect(toWaPhone("+212612345678")).toBe("212612345678");
    expect(toWaPhone("00212612345678")).toBe("212612345678");
    expect(toWaPhone("0612345678")).toBe("212612345678");
    expect(toWaPhone("212612345678")).toBe("212612345678");
    expect(toWhatsappUrl("06 12 34 56 78")).toBe("https://wa.me/212612345678");
  });

  it("refuses bare national, short typo and garbage", () => {
    expect(toWaPhone("612345678")).toBe("");
    expect(toWaPhone("061234")).toBe("");
    expect(toWaPhone("+21261234")).toBe("");
    expect(toWaPhone("")).toBe("");
    expect(toWaPhone("not-a-phone")).toBe("");
  });
});
