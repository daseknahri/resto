/**
 * Product 1 (menu-only) reservation handoff (19 Dec 2026 ruling):
 * reservations go to the owner's WhatsApp, never into the POS/reservation
 * board (that is Product 2/3). Pure builder so the message is unit-tested;
 * the page supplies localized labels via `message` template placeholders.
 */
import { toWaPhone } from "./phone";

/**
 * Build the wa.me URL for a menu-only reservation, or "" when the owner
 * number cannot be resolved (caller shows an error, never a dead link).
 * `template` is the localized message with {tenant} {name} {phone}
 * {party} {date} {time} {note} placeholders; empty optional lines
 * (note) are dropped by the caller passing note="" and the template
 * line collapsing here.
 */
export function buildReservationWhatsappUrl({ ownerWhatsapp, ownerPhone, template, fields }) {
  const digits = toWaPhone(ownerWhatsapp || "") || toWaPhone(ownerPhone || "");
  if (!digits || !template) return "";
  let message = String(template);
  for (const [key, value] of Object.entries(fields || {})) {
    message = message.split(`{${key}}`).join(String(value ?? ""));
  }
  message = message
    .split("\n")
    .filter((line) => line.trim() && !/[:\uFF1A]\s*$/.test(line.trim()))
    .join("\n");
  return `https://wa.me/${digits}?text=${encodeURIComponent(message)}`;
}
