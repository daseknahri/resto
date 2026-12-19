import { describe, it, expect } from "vitest";
import { buildReservationWhatsappUrl } from "../reservationWhatsapp";

const template =
  "Reservation at {tenant}\nName: {name}\nPhone: {phone}\nGuests: {party}\nDate: {date}\nTime: {time}\nNote: {note}";
const fields = {
  tenant: "Chez Test", name: "Sara", phone: "0612345678",
  party: 4, date: "2026-12-20", time: "20:00", note: "Window seat",
};

describe("buildReservationWhatsappUrl (P1 reservation -> owner WhatsApp)", () => {
  it("builds a complete wa.me message to the owner number", () => {
    const url = buildReservationWhatsappUrl({
      ownerWhatsapp: "0618201196", ownerPhone: "", template, fields,
    });
    expect(url.startsWith("https://wa.me/212618201196?text=")).toBe(true);
    const text = decodeURIComponent(url.split("?text=")[1]);
    for (const part of ["Chez Test", "Sara", "0612345678", "4", "2026-12-20", "20:00", "Window seat"]) {
      expect(text).toContain(part);
    }
  });

  it("drops the empty note line and falls back to owner phone", () => {
    const url = buildReservationWhatsappUrl({
      ownerWhatsapp: "", ownerPhone: "+212612345678", template,
      fields: { ...fields, note: "" },
    });
    const text = decodeURIComponent(url.split("?text=")[1]);
    expect(url.startsWith("https://wa.me/212612345678")).toBe(true);
    expect(text).not.toContain("Note:");
  });

  it("refuses an unresolvable owner number instead of a dead link", () => {
    expect(buildReservationWhatsappUrl({
      ownerWhatsapp: "061234", ownerPhone: "", template, fields,
    })).toBe("");
  });
});
