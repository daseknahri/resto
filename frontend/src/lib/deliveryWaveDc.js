// Wave D-C pure helpers: offer-card fee breakdown, landmark lines,
// driver initials avatar, guest tracking link. Kept framework-free so
// they unit-test without mounting components.

const num = (v) => {
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};

/**
 * Fee breakdown rows for the offer card, from existing payload fields
 * (fee_breakdown block, tip_amount from the order summary). Rows with no
 * data are omitted; tip only shows when > 0 (never invent a tip).
 * Returns [{key, amount}] with i18n keys under driver.*.
 */
export const offerFeeRows = (job) => {
  if (!job) return [];
  const fb = job.fee_breakdown || {};
  const rows = [];
  const fee = num(fb.delivery_fee ?? job.delivery_fee);
  const tip = num(job.tip_amount);
  const cut = num(fb.platform_cut ?? job.platform_commission);
  const payout = num(
    fb.driver_payout_effective ?? job.driver_payout_effective
    ?? fb.effective_payout ?? job.effective_payout
    ?? fb.driver_payout ?? job.driver_payout,
  );
  if (fee != null) rows.push({ key: "feeDelivery", amount: fee });
  if (tip != null && tip > 0) rows.push({ key: "feeTip", amount: tip });
  if (cut != null && cut > 0) rows.push({ key: "feePlatformCut", amount: cut });
  if (payout != null) rows.push({ key: "feeYourPayout", amount: payout });
  return rows;
};

/** Payment discriminator for the offer card icon/label. */
export const offerPaymentType = (job) => {
  if (!job) return null;
  if (job.payment_type === "cash" || job.payment_type === "prepaid") {
    return job.payment_type;
  }
  if (job.collect_cash) return "cash";
  if (job.order_total != null && job.order_total !== "") return "prepaid";
  return null;
};

/**
 * Structured dropoff lines (quarter / landmark / floor / instructions /
 * customer note) from either the job snapshot (dropoff_*) or the order
 * summary (delivery_*). Returns [{key, value}] i18n keys under driver.*.
 */
export const dropoffDetailLines = (job) => {
  if (!job) return [];
  const pick = (...vals) => vals.find((v) => typeof v === "string" && v.trim()) || "";
  const lines = [
    ["quarterLabel", pick(job.dropoff_quarter, job.delivery_quarter)],
    ["landmarkLabel", pick(job.dropoff_landmark, job.delivery_landmark)],
    ["floorLabel", pick(job.dropoff_floor, job.delivery_floor)],
    ["instructionsLabel", pick(job.dropoff_instructions, job.delivery_instructions)],
    ["customerNoteLabel", pick(job.customer_note)],
  ];
  return lines
    .filter(([, value]) => value)
    .map(([key, value]) => ({ key, value: value.trim() }));
};

/** Initials avatar text (no driver photo exists on the backend yet). */
export const driverInitials = (name) => {
  const parts = String(name || "").trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return "?";
  return parts.slice(0, 2).map((p) => p[0].toUpperCase()).join("");
};

/**
 * Guest tracking share URL from the owner-minted signed token.
 * Returns "" when there is no token (guest view never mints one).
 */
export const guestTrackingUrl = (delivery, origin) => {
  const token = delivery?.guest_tracking_token;
  const orderNumber = delivery?.order_number;
  const slug = delivery?.restaurant_slug;
  if (!token || !orderNumber || !slug) return "";
  const base = origin || (typeof window !== "undefined" ? window.location.origin : "");
  return `${base}/orders/${encodeURIComponent(orderNumber)}?restaurant=${encodeURIComponent(slug)}&t=${encodeURIComponent(token)}`;
};
