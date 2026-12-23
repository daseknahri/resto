/**
 * Thermal printing (16 Dec 2026): 58mm / 80mm browser-print layouts for the
 * kitchen ticket and the fiscal receipt, plus ESC/POS byte generation for
 * direct-to-printer paths (WebUSB/WebSerial where available, .bin download
 * otherwise). Pure builders — no Vue, no store — so they are unit-tested.
 *
 * Moroccan POS reality: 80mm is the standard ticket printer, 58mm is the
 * cheap Bluetooth one. Both must render without clipping: printable width
 * is ~72mm on 80mm paper and ~48mm on 58mm paper.
 */
import { escapeHtml } from "./escape";

export const PAPER_WIDTHS = {
  58: { mm: 58, printablePx: 220, fontPx: 11, chars: 32 },
  80: { mm: 80, printablePx: 300, fontPx: 13, chars: 48 },
};

const WIDTH_KEY = "kepoli.printWidthMm";

export function normalizePaperWidth(value) {
  return Number(value) === 58 ? 58 : 80;
}

export function getPaperWidth() {
  try {
    return normalizePaperWidth(window.localStorage.getItem(WIDTH_KEY));
  } catch {
    return 80;
  }
}

export function setPaperWidth(value) {
  const width = normalizePaperWidth(value);
  try {
    window.localStorage.setItem(WIDTH_KEY, String(width));
  } catch {
    /* private mode — preference just won't persist */
  }
  return width;
}

const money = (v) => `${(Number(v) || 0).toFixed(2)}`;

// Harden24-D facture reconciliation: snapshot paid_ttc lines already
// net the discount, so printing them AND a Remise row subtracted the
// discount twice (rows summed below TOTAL TTC). Print gross_ttc
// lines + Remise + delivery + tip + adjustment == TOTAL TTC.
// Legacy snapshots without gross_ttc keep paid lines and suppress
// the Remise row; the adjustment is then the residual to total.
export function receiptRowMath(receipt) {
  const lines = receipt.lines || [];
  const grossMode = lines.some((l) => l.gross_ttc != null);
  const lineAmount = (l) => (grossMode ? l.gross_ttc ?? l.paid_ttc : l.paid_ttc);
  const linesSum = lines.reduce((a, l) => a + (Number(lineAmount(l)) || 0), 0);
  const discount = Number(receipt.discount) || 0;
  const delivery = Number(receipt.delivery_fee) || 0;
  const tip = Number(receipt.tip_amount) || 0;
  const total = Number(receipt.total_ttc) || 0;
  const adjustment = receipt.other_adjustment != null
    ? Number(receipt.other_adjustment) || 0
    : Math.round((total - (linesSum - (grossMode ? discount : 0)
        + delivery + tip)) * 100) / 100;
  return { grossMode, lineAmount, showDiscount: grossMode && discount > 0,
           adjustment };
}

function ticketShell({ title, widthMm, locale = "fr", body }) {
  const paper = PAPER_WIDTHS[normalizePaperWidth(widthMm)];
  const rtl = locale === "ar" || locale === "ary";
  return `<!DOCTYPE html><html lang="${escapeHtml(locale)}" dir="${rtl ? "rtl" : "ltr"}"><head>
<meta charset="utf-8"><title>${escapeHtml(title)}</title>
<style>
  * { margin:0; padding:0; box-sizing:border-box; }
  body { font-family:'Courier New',monospace; font-size:${paper.fontPx}px; width:${paper.printablePx}px; padding:8px; color:#000; }
  h1 { font-size:${paper.fontPx + 5}px; text-align:center; letter-spacing:1px; }
  .center { text-align:center; }
  .small { font-size:${paper.fontPx - 2}px; }
  .bold { font-weight:bold; }
  .divider { border-top:1px dashed #000; margin:6px 0; }
  table { width:100%; border-collapse:collapse; }
  td { padding:2px 0; vertical-align:top; }
  .r { text-align:right; white-space:nowrap; }
  .total td { font-weight:bold; font-size:${paper.fontPx + 2}px; border-top:2px dashed #000; padding-top:4px; }
  @media print { @page { margin:0; size:${paper.mm}mm auto; } }
</style></head><body>${body}</body></html>`;
}

/**
 * Kitchen ticket: NO prices (kitchen doesn't need them and they leak margin
 * info), big quantities, grouped by prep station, held courses flagged.
 * `labels` carries already-localized strings from the caller.
 */
export function buildKitchenTicketHtml(order, { widthMm = 80, locale = "fr", labels = {} } = {}) {
  const items = (order.items || []).filter((i) => !i.is_voided);
  const firedCourse = order.fired_course ?? 1;
  const byStation = new Map();
  for (const item of items) {
    const station = (item.station || "").trim() || labels.kitchen || "Cuisine";
    if (!byStation.has(station)) byStation.set(station, []);
    byStation.get(station).push(item);
  }
  const stationHtml = [...byStation.entries()].map(([station, stationItems]) => {
    const rows = stationItems.map((item) => {
      const opts = item.options?.length
        ? `<div class="small">&nbsp;&nbsp;+ ${item.options.map((x) => escapeHtml(x.name)).join(", ")}</div>`
        : "";
      const note = item.note
        ? `<div class="small bold">&nbsp;&nbsp;! ${escapeHtml(item.note)}</div>`
        : "";
      const combo = Array.isArray(item.combo_components) && item.combo_components.length
        ? item.combo_components.map((c) =>
            `<div class="small">&nbsp;&nbsp;- ${escapeHtml(c.name)} x${c.qty * item.qty}</div>`).join("")
        : "";
      const held = (item.course ?? 0) > 0 && item.course > firedCourse
        ? ` <span class="bold">[${escapeHtml(labels.held || "EN ATTENTE")}]</span>`
        : "";
      return `<tr><td><span class="bold" style="font-size:1.3em">${item.qty}x</span> ${escapeHtml(item.dish_name)}${held}${opts}${note}${combo}</td></tr>`;
    }).join("");
    return `<div class="divider"></div><div class="bold">${escapeHtml(station.toUpperCase())}</div><table>${rows}</table>`;
  }).join("");

  const meta = [
    order.table_label ? `${labels.table || "Table"}: ${escapeHtml(order.table_label)}` : "",
    order.fulfillment_type ? escapeHtml(order.fulfillment_type) : "",
    order.customer_name ? escapeHtml(order.customer_name) : "",
    order.created_at ? new Date(order.created_at).toLocaleString(locale) : "",
  ].filter(Boolean).join(" · ");
  const note = order.customer_note
    ? `<div class="divider"></div><div class="bold">${escapeHtml(labels.note || "Note")}: ${escapeHtml(order.customer_note)}</div>`
    : "";
  const body = `
    <h1>${escapeHtml(labels.kitchenTicket || "CUISINE")} #${escapeHtml(order.order_number || "")}</h1>
    <div class="center small">${meta}</div>
    ${stationHtml}
    ${note}
    <div class="divider"></div>
    <div class="center small">${escapeHtml(labels.printedAt || "")} ${new Date().toLocaleTimeString(locale)}</div>`;
  return ticketShell({ title: `Cuisine ${order.order_number || ""}`, widthMm, locale, body });
}

/**
 * Fiscal receipt (facture) thermal layout from the issued-receipt payload:
 * legal identity (ICE/RC/IF/patente), sequential number, per-rate TVA
 * HT/TVA/TTC breakdown. This is the customer copy of the BE snapshot.
 */
export function buildFiscalReceiptHtml(receipt, { widthMm = 80, locale = "fr", labels = {} } = {}) {
  const cur = receipt.currency || "MAD";
  const identity = [
    receipt.address ? `<div class="center small">${escapeHtml(receipt.address)}</div>` : "",
    receipt.phone ? `<div class="center small">Tel: ${escapeHtml(receipt.phone)}</div>` : "",
    receipt.ice ? `<div class="center small">ICE: ${escapeHtml(receipt.ice)}</div>` : "",
    [
      receipt.rc_number ? `RC: ${escapeHtml(receipt.rc_number)}` : "",
      receipt.if_number ? `IF: ${escapeHtml(receipt.if_number)}` : "",
      receipt.patente_number ? `Patente: ${escapeHtml(receipt.patente_number)}` : "",
    ].filter(Boolean).length
      ? `<div class="center small">${[
          receipt.rc_number ? `RC: ${escapeHtml(receipt.rc_number)}` : "",
          receipt.if_number ? `IF: ${escapeHtml(receipt.if_number)}` : "",
          receipt.patente_number ? `Patente: ${escapeHtml(receipt.patente_number)}` : "",
        ].filter(Boolean).join(" · ")}</div>`
      : "",
  ].join("");

  const rowMath = receiptRowMath(receipt);
  const rows = (receipt.lines || []).map((line) => `
    <tr>
      <td>${line.qty}x ${escapeHtml(line.name)}${line.comped ? ` (${escapeHtml(labels.comped || "offert")})` : ""}</td>
      <td class="r">${money(rowMath.lineAmount(line))}</td>
    </tr>`).join("");

  const label = receipt.vat_label || "TVA";
  const tvaRows = (receipt.tva_breakdown || [])
    .filter((b) => Number(b.rate) > 0)
    .map((b) => `
      <tr><td class="small">${escapeHtml(label)} ${escapeHtml(b.rate)}% — HT ${money(b.net_ht)}</td>
      <td class="r small">${money(b.tva_amount)}</td></tr>`)
    .join("");

  const extra = [
    rowMath.showDiscount
      ? `<tr><td>${escapeHtml(labels.discount || "Remise")}</td><td class="r">-${money(receipt.discount)}</td></tr>` : "",
    rowMath.adjustment !== 0
      ? `<tr><td>${escapeHtml(labels.adjustment || "Ajustement")}</td><td class="r">${money(rowMath.adjustment)}</td></tr>` : "",
    Number(receipt.delivery_fee) > 0
      ? `<tr><td>${escapeHtml(labels.delivery || "Livraison")}</td><td class="r">${money(receipt.delivery_fee)}</td></tr>` : "",
    Number(receipt.tip_amount) > 0
      ? `<tr><td>${escapeHtml(labels.tip || "Pourboire")}</td><td class="r">${money(receipt.tip_amount)}</td></tr>` : "",
  ].join("");

  const payments = (receipt.payments || []).map((p) =>
    `<tr><td class="small">${escapeHtml(labels.payment || "Paiement")} ${escapeHtml(p.method)}</td><td class="r small">${money(p.amount)}</td></tr>`
  ).join("");

  const issued = receipt.issued_at
    ? new Date(receipt.issued_at).toLocaleString(locale)
    : new Date().toLocaleString(locale);

  const body = `
    <h1>${escapeHtml(receipt.legal_name || receipt.tenant_name || "")}</h1>
    ${identity}
    <div class="divider"></div>
    <div class="center bold">${escapeHtml(labels.invoice || "Facture")} N° ${escapeHtml(receipt.display_number || "")}</div>
    <div class="center small">${escapeHtml(issued)} · ${escapeHtml(labels.order || "Commande")} ${escapeHtml(receipt.order_number || "")}${receipt.table_label ? ` · ${escapeHtml(labels.table || "Table")} ${escapeHtml(receipt.table_label)}` : ""}</div>
    ${receipt.customer_name ? `<div class="small">${escapeHtml(labels.customer || "Client")}: ${escapeHtml(receipt.customer_name)}</div>` : ""}
    <div class="divider"></div>
    <table>${rows}${extra}</table>
    <div class="divider"></div>
    <table>
      ${tvaRows}
      <tr><td>Total HT</td><td class="r">${money(receipt.total_ht)} ${escapeHtml(cur)}</td></tr>
      <tr><td>Total ${escapeHtml(label)}</td><td class="r">${money(receipt.total_tva)} ${escapeHtml(cur)}</td></tr>
      <tr class="total"><td>TOTAL TTC</td><td class="r">${money(receipt.total_ttc)} ${escapeHtml(cur)}</td></tr>
      ${payments}
    </table>
    ${receipt.receipt_message ? `<div class="divider"></div><div class="center small">${escapeHtml(receipt.receipt_message)}</div>` : ""}`;
  return ticketShell({
    title: `Facture ${receipt.display_number || ""}`, widthMm, locale, body,
  });
}

/**
 * ESC/POS bytes for a fiscal receipt: init, centered bold header, lines,
 * TVA block, feed + partial cut, optional cash-drawer kick (pin 2).
 * Text is encoded latin-1 with accents stripped (thermal codepages vary;
 * CP437-safe output beats mojibake). Arabic script cannot render on most
 * ESC/POS printers — the browser-print layout above is the RTL path.
 */
export function buildEscPosReceipt(receipt, { widthMm = 80, drawerKick = false } = {}) {
  const chars = PAPER_WIDTHS[normalizePaperWidth(widthMm)].chars;
  const bytes = [];
  const push = (...b) => bytes.push(...b);
  const text = (s) => {
    const ascii = String(s ?? "")
      .normalize("NFD").replace(/[\u0300-\u036f]/g, "")
      .replace(/[^\x20-\x7e]/g, "?");
    for (const ch of ascii) push(ch.charCodeAt(0));
  };
  const line = (s = "") => { text(s.slice(0, chars)); push(0x0a); };
  const row = (left, right) => {
    const l = String(left).slice(0, chars - String(right).length - 1);
    line(l + " ".repeat(Math.max(1, chars - l.length - String(right).length)) + right);
  };
  const center = () => push(0x1b, 0x61, 0x01);
  const left = () => push(0x1b, 0x61, 0x00);
  const bold = (on) => push(0x1b, 0x45, on ? 1 : 0);

  push(0x1b, 0x40); // ESC @ init
  center(); bold(true);
  line(receipt.legal_name || receipt.tenant_name || "");
  bold(false);
  if (receipt.address) line(receipt.address);
  if (receipt.phone) line(`Tel: ${receipt.phone}`);
  if (receipt.ice) line(`ICE: ${receipt.ice}`);
  const ids = [
    receipt.rc_number ? `RC: ${receipt.rc_number}` : "",
    receipt.if_number ? `IF: ${receipt.if_number}` : "",
    receipt.patente_number ? `Patente: ${receipt.patente_number}` : "",
  ].filter(Boolean).join(" ");
  if (ids) line(ids);
  line("-".repeat(chars));
  bold(true);
  line(`Facture N ${receipt.display_number || ""}`);
  bold(false);
  left();
  const issued = receipt.issued_at
    ? new Date(receipt.issued_at).toLocaleString("fr-FR")
    : "";
  line(`Commande: ${receipt.order_number || ""}` +
    (receipt.table_label ? `  Table: ${receipt.table_label}` : ""));
  if (issued) line(issued);
  if (receipt.customer_name) line(`Client: ${receipt.customer_name}`);
  line("-".repeat(chars));
  const rowMath = receiptRowMath(receipt);
  for (const item of receipt.lines || []) {
    row(`${item.qty}x ${item.name}`, money(rowMath.lineAmount(item)));
  }
  // Reconciling rows (harden23-B): without these the ESC/POS lines
  // do not add up to TOTAL TTC whenever a discount, delivery fee or
  // tip is present -- the HTML facture already prints them.
  if (rowMath.showDiscount) row("Remise", `-${money(receipt.discount)}`);
  if (rowMath.adjustment !== 0) row("Ajustement", money(rowMath.adjustment));
  if (Number(receipt.delivery_fee) > 0) row("Livraison", money(receipt.delivery_fee));
  if (Number(receipt.tip_amount) > 0) row("Pourboire", money(receipt.tip_amount));
  line("-".repeat(chars));
  const label = receipt.vat_label || "TVA";
  for (const b of receipt.tva_breakdown || []) {
    if (Number(b.rate) > 0) row(`${label} ${b.rate}% HT ${money(b.net_ht)}`, money(b.tva_amount));
  }
  row("Total HT", money(receipt.total_ht));
  row(`Total ${label}`, money(receipt.total_tva));
  bold(true);
  row("TOTAL TTC", `${money(receipt.total_ttc)} ${receipt.currency || "MAD"}`);
  bold(false);
  for (const p of receipt.payments || []) {
    row(`Paiement ${p.method}`, money(p.amount));
  }
  if (receipt.receipt_message) { center(); line(receipt.receipt_message); left(); }
  push(0x0a, 0x0a, 0x0a);
  if (drawerKick) push(0x1b, 0x70, 0x00, 0x19, 0xfa); // ESC p drawer kick
  push(0x1d, 0x56, 0x42, 0x00); // GS V partial cut
  return new Uint8Array(bytes);
}

/** Open a print window with pre-built ticket HTML (user-gesture path). */
export function printHtml(html) {
  const win = window.open("", "_blank", "width=420,height=680");
  if (!win) return false;
  win.document.write(html);
  win.document.close();
  win.focus();
  setTimeout(() => { win.print(); win.close(); }, 300);
  return true;
}
