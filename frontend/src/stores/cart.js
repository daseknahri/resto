import { defineStore } from "pinia";
import { TABLE_CONTEXT_TTL_MS, CART_TTL_MS, isStaleTimestamp } from "../lib/dailyReadiness";
import { safeImageUrl } from "../lib/shopCatalog";

const clampQty = (value) => {
  const parsed = Number(value);
  if (!Number.isFinite(parsed) || parsed < 1) return 1;
  if (parsed > 99) return 99;
  return Math.floor(parsed);
};

// Heavy35 C Magic R1: pack lines (B2B cartons) keep their pack
// min/step through normalize/persist and step in packs, capped at
// the largest on-step qty <= 999 like shopCatalog.stepLineQty --
// the old normalize dropped the knobs, so the Cart stepper moved
// pack lines by 1 (below floor/off-step) and merge clamped at 99.
const wholePackKnob = (raw) => {
  const value = Number(raw);
  return Number.isInteger(value) && value > 0 ? value : null;
};
const normalizePack = (item) => {
  if (item?.selling_mode === "weight") {
    return { pack_min_qty: null, pack_step_qty: null };
  }
  const step = wholePackKnob(item?.pack_step_qty);
  const min = wholePackKnob(item?.pack_min_qty);
  if (!step && !min) return { pack_min_qty: null, pack_step_qty: null };
  return { pack_min_qty: min || step || 1, pack_step_qty: step || 1 };
};
const packCap = (line) => {
  const step = wholePackKnob(line?.pack_step_qty) || 1;
  return Math.max(wholePackKnob(line?.pack_min_qty) || step,
    Math.floor(999 / step) * step);
};
const clampLineQty = (line, value) => {
  const pack = normalizePack(line);
  if (!pack.pack_step_qty) return clampQty(value);
  const step = pack.pack_step_qty;
  const min = pack.pack_min_qty;
  const parsed = Number(value);
  const raw = Number.isFinite(parsed) && parsed > 0 ? parsed : min;
  const snapped = Math.round(raw / step) * step;
  return Math.min(packCap(line), Math.max(min, snapped));
};
// Quote-request lines (price-on-request / quote / service) are
// never cart-priced: price forced to 0 at normalize so no stored
// price can leak into totals or the summary.
const isQuoteItem = (item) =>
  String(item?.price_visibility || "").trim().toLowerCase() === "on_request"
  || ["quote", "service"].includes(
    String(item?.selling_mode || "").trim().toLowerCase());

const normalizeOptionIds = (value) =>
  Array.isArray(value)
    ? [...new Set(value.map((v) => Number(v)).filter((v) => Number.isInteger(v) && v > 0))].sort((a, b) => a - b)
    : [];

const normalizedLineKey = (item) => {
  if (typeof item?.key === "string" && item.key.trim()) return item.key.trim();
  const slug = (item?.slug || "").trim() || "item";
  const optionSig = normalizeOptionIds(item?.option_ids).join(",");
  const noteSig = typeof item?.note === "string" ? item.note.trim().toLowerCase() : "";
  return `${slug}::${optionSig}::${noteSig}`;
};

// Heavy26 C: by-weight lines keep qty=1 (legacy line count, mirroring
// the backend OrderItem) and carry the real kg in qty_decimal, plus
// the step/min snapshot so the cart stepper moves in sellable steps
// even after a reload (dish definition may not be loaded).
const normalizeWeight = (item) => {
  const qtyDecimal = Number(item?.qty_decimal);
  if (item?.selling_mode !== "weight" || !Number.isFinite(qtyDecimal) || qtyDecimal <= 0) {
    return { selling_mode: "piece", qty_decimal: null, unit_step: null, min_qty: null };
  }
  const step = Number(item?.unit_step) > 0 ? Number(item.unit_step) : 0.25;
  const min = Number(item?.min_qty) > 0 ? Number(item.min_qty) : step;
  return {
    selling_mode: "weight",
    qty_decimal: Math.round(Math.min(qtyDecimal, 999) * 1000) / 1000,
    unit_step: step,
    min_qty: min,
  };
};

const normalizeCartItem = (item) => ({
  key: normalizedLineKey(item),
  slug: String(item?.slug || "").trim(),
  name: String(item?.name || "").trim() || "Item",
  // Heavy36 C: cart thumbnail (variant photo when the add site had
  // one, else the product cover). Unsafe URLs never persist.
  image_url: safeImageUrl(item?.image_url),
  price: isQuoteItem(item) ? 0 : Number(item?.price || 0),
  price_visibility: String(item?.price_visibility || "").trim().toLowerCase() === "on_request"
    ? "on_request" : "public",
  currency: String(item?.currency || "MAD").trim().toUpperCase() || "MAD",
  qty: normalizeWeight(item).selling_mode === "weight"
    ? 1 : clampLineQty(item, item?.qty ?? 1),
  ...normalizeWeight(item),
  ...normalizePack(item),
  note: typeof item?.note === "string" ? item.note.trim() : "",
  option_ids: normalizeOptionIds(item?.option_ids),
  option_labels: Array.isArray(item?.option_labels) ? item.option_labels.map((x) => String(x)).filter(Boolean) : [],
  // "HH:MM" end-of-window if this line was priced during a happy hour, null otherwise.
  // Used at checkout to detect stale happy-hour prices after the window closes.
  happy_hour_ends_at: typeof item?.happy_hour_ends_at === "string" ? item.happy_hour_ends_at : null,
  // "HH:MM" start-of-window — stored so the stale-price guard can distinguish
  // overnight windows (starts_at > ends_at) from normal windows (starts_at < ends_at).
  happy_hour_starts_at: typeof item?.happy_hour_starts_at === "string" ? item.happy_hour_starts_at : null,
});

const loadStoredCartItems = () => {
  if (typeof window === "undefined" || typeof localStorage === "undefined") return [];
  try {
    const raw = JSON.parse(localStorage.getItem(cartStorageKey()) || "[]");
    if (!Array.isArray(raw)) return [];
    return raw.map(normalizeCartItem).filter((item) => item.slug);
  } catch {
    return [];
  }
};

const tableLabelStorageKey = () =>
  typeof window === "undefined" ? "cart:table" : `cart:table:${window.location.hostname}`;
const tableSlugStorageKey = () =>
  typeof window === "undefined" ? "cart:table-slug" : `cart:table-slug:${window.location.hostname}`;
const customerNameStorageKey = () =>
  typeof window === "undefined" ? "cart:customer-name" : `cart:customer-name:${window.location.hostname}`;
const customerPhoneStorageKey = () =>
  typeof window === "undefined" ? "cart:customer-phone" : `cart:customer-phone:${window.location.hostname}`;

const cartStorageKey = () => (typeof window === "undefined" ? "cart" : `cart:${window.location.hostname}`);
const tableContextAtStorageKey = () =>
  typeof window === "undefined" ? "cart:table-at" : `cart:table-at:${window.location.hostname}`;
const cartSavedAtStorageKey = () =>
  typeof window === "undefined" ? "cart:saved-at" : `cart:saved-at:${window.location.hostname}`;
const loadStoredTimestamp = (keyFn) => {
  if (typeof window === "undefined" || typeof localStorage === "undefined") return null;
  try {
    const n = Number(localStorage.getItem(keyFn()));
    return Number.isFinite(n) && n > 0 ? n : null;
  } catch {
    return null;
  }
};
const writeStoredTimestamp = (keyFn, value) => {
  try {
    if (value) localStorage.setItem(keyFn(), String(value));
    else localStorage.removeItem(keyFn());
  } catch { /* best-effort */ }
};
const recentOrdersStorageKey = () => (typeof window === "undefined" ? "cart:recent-orders" : `cart:recent-orders:${window.location.hostname}`);
const participantStorageKey = () =>
  typeof window === "undefined" ? "cart:participant" : `cart:participant:${window.location.hostname}`;

// Guest table participant token (21 Dec 2026 P1): minted client-side
// (>=128-bit), bound to ONE table slug, sent only as the
// X-Participant-Token header -- never in a URL or request body. The
// server stores only its sha256 hash on the session participant row,
// so this token is the unsigned guest's proof for the redacted bill,
// ask-bill and pay-wallet. It lives and dies with the table context
// (same TTL; cleared on table change/expiry/clear).
const mintParticipantToken = () => {
  try {
    const bytes = new Uint8Array(32);
    crypto.getRandomValues(bytes);
    return [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
  } catch {
    try { return `${crypto.randomUUID()}${crypto.randomUUID()}`.replace(/-/g, ""); }
    catch { return ""; }
  }
};
const loadStoredParticipant = () => {
  if (typeof window === "undefined" || typeof localStorage === "undefined") {
    return { slug: "", token: "" };
  }
  try {
    const parsed = JSON.parse(localStorage.getItem(participantStorageKey()) || "null");
    if (parsed && typeof parsed === "object") {
      return {
        slug: sanitizeTableSlug(parsed.slug),
        token: typeof parsed.token === "string" ? parsed.token.slice(0, 128) : "",
      };
    }
  } catch { /* best-effort */ }
  return { slug: "", token: "" };
};

const loadRecentOrders = () => {
  if (typeof window === "undefined" || typeof localStorage === "undefined") return [];
  try {
    const raw = JSON.parse(localStorage.getItem(recentOrdersStorageKey()) || "[]");
    return Array.isArray(raw) ? raw : [];
  } catch {
    return [];
  }
};

// Unicode letters/marks/numbers: an owner-named Arabic or accented-French
// table ("طاولة 1", "Terrasse été") must survive the QR scan — the old
// ASCII \w class stripped it to bare digits in the banner/cart/WhatsApp
// message (same bug class as the guest-name sanitizer).
const sanitizeTableLabel = (value) =>
  String(value || "")
    .replace(/[^\p{L}\p{M}\p{N}\s\-_#]/gu, "")
    .trim()
    .slice(0, 40);
const sanitizeTableSlug = (value) =>
  String(value || "")
    .toLowerCase()
    .replace(/[^a-z0-9-]/g, "")
    .replace(/-+/g, "-")
    .replace(/^-|-$/g, "")
    .slice(0, 55);

// Unicode letters/marks: an Arabic or accented-French guest must be able
// to type their own name (required for guest COD + menu-only WhatsApp).
// The old ASCII-only class ate every such keystroke in the input setter.
// Backend validate_customer_name already allows Unicode.
const sanitizeCustomerName = (value) =>
  String(value || "")
    .replace(/[^\p{L}\p{M}0-9\s\-'.\u2019]/gu, "")
    .trim()
    .slice(0, 80);

const sanitizeCustomerPhone = (value) =>
  String(value || "")
    .replace(/[^0-9+\-\s()]/g, "")
    .trim()
    .slice(0, 30);

const loadStoredTableLabel = () => {
  if (typeof window === "undefined" || typeof localStorage === "undefined") return "";
  try {
    return sanitizeTableLabel(localStorage.getItem(tableLabelStorageKey()) || "");
  } catch {
    return "";
  }
};
const loadStoredTableSlug = () => {
  if (typeof window === "undefined" || typeof localStorage === "undefined") return "";
  try {
    return sanitizeTableSlug(localStorage.getItem(tableSlugStorageKey()) || "");
  } catch {
    return "";
  }
};

const loadStoredCustomerName = () => {
  if (typeof window === "undefined" || typeof localStorage === "undefined") return "";
  try {
    return sanitizeCustomerName(localStorage.getItem(customerNameStorageKey()) || "");
  } catch {
    return "";
  }
};

const loadStoredCustomerPhone = () => {
  if (typeof window === "undefined" || typeof localStorage === "undefined") return "";
  try {
    return sanitizeCustomerPhone(localStorage.getItem(customerPhoneStorageKey()) || "");
  } catch {
    return "";
  }
};

// QR table context TTL (daily readiness P1-3): a scanned table expires
// after TABLE_CONTEXT_TTL_MS; cart items after CART_TTL_MS. Legacy stored
// table context with no timestamp (pre-TTL) gets one grace window stamped
// now rather than dropping a possibly-live QR claim mid-visit; a
// known-expired table clears table + cart together.
const initialCartState = () => {
  const now = Date.now();
  let items = loadStoredCartItems();
  let tableLabel = loadStoredTableLabel();
  let tableSlug = loadStoredTableSlug();
  let tableContextAt = loadStoredTimestamp(tableContextAtStorageKey);
  let cartSavedAt = loadStoredTimestamp(cartSavedAtStorageKey);
  let tableContextExpired = false;
  let cartExpired = false;
  if ((tableLabel || tableSlug) && tableContextAt === null) {
    tableContextAt = now;
    writeStoredTimestamp(tableContextAtStorageKey, now);
  }
  if ((tableLabel || tableSlug) && tableContextAt !== null
      && isStaleTimestamp(tableContextAt, TABLE_CONTEXT_TTL_MS, now)) {
    const knownAge = true;
    tableLabel = "";
    tableSlug = "";
    tableContextAt = null;
    tableContextExpired = true;
    writeStoredTimestamp(tableContextAtStorageKey, null);
    try {
      localStorage.setItem(tableLabelStorageKey(), "");
      localStorage.setItem(tableSlugStorageKey(), "");
    } catch { /* best-effort */ }
    if (knownAge && items.length) {
      items = [];
      cartExpired = true;
      cartSavedAt = null;
      writeStoredTimestamp(cartSavedAtStorageKey, null);
      try { localStorage.setItem(cartStorageKey(), "[]"); } catch { /* best-effort */ }
    }
  }
  if (items.length && cartSavedAt !== null && isStaleTimestamp(cartSavedAt, CART_TTL_MS, now)) {
    items = [];
    cartExpired = true;
    cartSavedAt = null;
    writeStoredTimestamp(cartSavedAtStorageKey, null);
    try { localStorage.setItem(cartStorageKey(), "[]"); } catch { /* best-effort */ }
  }
  if (items.length && cartSavedAt === null) {
    cartSavedAt = now;
    writeStoredTimestamp(cartSavedAtStorageKey, now);
  }
  let participant = loadStoredParticipant();
  if (!tableSlug || participant.slug !== tableSlug) {
    participant = { slug: "", token: "" };
    try { localStorage.removeItem(participantStorageKey()); } catch { /* best-effort */ }
  }
  return {
    items,
    tableLabel,
    tableSlug,
    participantSlug: participant.slug,
    participantToken: participant.token,
    tableContextAt,
    cartSavedAt,
    tableContextExpired,
    cartExpired,
    customerName: loadStoredCustomerName(),
    customerPhone: loadStoredCustomerPhone(),
    canCheckout: false,
    canWhatsapp: false,
    recentOrders: loadRecentOrders(),
  };
};

export const useCartStore = defineStore("cart", {
  state: initialCartState,
  getters: {
    total(state) {
      return state.items.reduce(
        (sum, item) => sum + (isQuoteItem(item)
          ? 0 : item.price * (item.qty_decimal ?? item.qty)), 0);
    },
    count(state) {
      return state.items.reduce((sum, item) => sum + item.qty, 0);
    },
  },
  actions: {
    setCanCheckout(value) {
      this.canCheckout = value;
    },
    setCanWhatsapp(value) {
      this.canWhatsapp = value;
    },
    persist() {
      // Heavy33-A: storage can throw (quota/private mode) — the cart must
      // keep working in-memory instead of breaking add/remove.
      this.cartSavedAt = this.items.length ? Date.now() : null;
      try { localStorage.setItem(cartStorageKey(), JSON.stringify(this.items)); } catch { /* best-effort */ }
      writeStoredTimestamp(cartSavedAtStorageKey, this.cartSavedAt);
    },
    dismissExpiryNotice() {
      this.tableContextExpired = false;
      this.cartExpired = false;
    },
    // Re-check TTL in a long-lived SPA session (Menu/Cart mount).
    expireStaleContext(now = Date.now()) {
      if ((this.tableLabel || this.tableSlug)
        && this.tableContextAt !== null
        && isStaleTimestamp(this.tableContextAt, TABLE_CONTEXT_TTL_MS, now)) {
        this.clearTableContext();
        this.tableContextExpired = true;
        if (this.items.length) {
          this.items = [];
          this.cartExpired = true;
          this.persist();
        }
        return true;
      }
      if (this.items.length && this.cartSavedAt !== null
        && isStaleTimestamp(this.cartSavedAt, CART_TTL_MS, now)) {
        this.items = [];
        this.cartExpired = true;
        this.persist();
        return true;
      }
      return false;
    },
    persistTableLabel() {
      const normalized = sanitizeTableLabel(this.tableLabel);
      this.tableLabel = normalized;
      try { localStorage.setItem(tableLabelStorageKey(), normalized); } catch { /* best-effort */ }
    },
    persistTableSlug() {
      const normalized = sanitizeTableSlug(this.tableSlug);
      this.tableSlug = normalized;
      try { localStorage.setItem(tableSlugStorageKey(), normalized); } catch { /* best-effort */ }
    },
    setTableLabel(value) {
      this.tableLabel = sanitizeTableLabel(value);
      this.tableSlug = "";
      this.clearParticipantToken();
      this.tableContextAt = this.tableLabel ? Date.now() : null;
      writeStoredTimestamp(tableContextAtStorageKey, this.tableContextAt);
      this.persistTableLabel();
      this.persistTableSlug();
    },
    setTableSlug(value) {
      const next = sanitizeTableSlug(value);
      if (next !== this.tableSlug) this.clearParticipantToken();
      this.tableSlug = next;
      if (this.tableSlug) {
        this.tableContextAt = Date.now();
        writeStoredTimestamp(tableContextAtStorageKey, this.tableContextAt);
      }
      this.persistTableSlug();
    },
    setTableContext(label, slug = "") {
      this.tableLabel = sanitizeTableLabel(label);
      const nextSlug = sanitizeTableSlug(slug);
      if (nextSlug !== this.tableSlug) this.clearParticipantToken();
      this.tableSlug = nextSlug;
      this.tableContextAt = this.tableLabel || this.tableSlug ? Date.now() : null;
      this.tableContextExpired = false;
      writeStoredTimestamp(tableContextAtStorageKey, this.tableContextAt);
      this.persistTableLabel();
      this.persistTableSlug();
    },
    clearTableLabel() {
      this.tableLabel = "";
      this.tableSlug = "";
      this.clearParticipantToken();
      this.tableContextAt = null;
      writeStoredTimestamp(tableContextAtStorageKey, null);
      this.persistTableLabel();
      this.persistTableSlug();
    },
    clearTableContext() {
      this.tableLabel = "";
      this.tableSlug = "";
      this.clearParticipantToken();
      this.tableContextAt = null;
      writeStoredTimestamp(tableContextAtStorageKey, null);
      this.persistTableLabel();
      this.persistTableSlug();
    },
    // Participant token for `slug`: reuse the stored one for the same
    // table, mint+persist a fresh one on table change. Returns "" when
    // no slug / no crypto (signed guests still work via their account).
    ensureParticipantToken(slug) {
      const normalized = sanitizeTableSlug(slug || this.tableSlug);
      if (!normalized) return "";
      if (this.participantSlug === normalized && this.participantToken) {
        return this.participantToken;
      }
      const token = mintParticipantToken();
      if (!token) return "";
      this.participantSlug = normalized;
      this.participantToken = token;
      try {
        localStorage.setItem(
          participantStorageKey(),
          JSON.stringify({ slug: normalized, token }),
        );
      } catch { /* best-effort */ }
      return token;
    },
    participantTokenFor(slug) {
      const normalized = sanitizeTableSlug(slug || this.tableSlug);
      return normalized && this.participantSlug === normalized
        ? this.participantToken
        : "";
    },
    clearParticipantToken() {
      this.participantSlug = "";
      this.participantToken = "";
      try { localStorage.removeItem(participantStorageKey()); } catch { /* best-effort */ }
    },
    persistCustomer() {
      this.customerName = sanitizeCustomerName(this.customerName);
      this.customerPhone = sanitizeCustomerPhone(this.customerPhone);
      try { localStorage.setItem(customerNameStorageKey(), this.customerName); } catch { /* best-effort */ }
      try { localStorage.setItem(customerPhoneStorageKey(), this.customerPhone); } catch { /* best-effort */ }
    },
    setCustomerName(value) {
      this.customerName = sanitizeCustomerName(value);
      this.persistCustomer();
    },
    setCustomerPhone(value) {
      this.customerPhone = sanitizeCustomerPhone(value);
      this.persistCustomer();
    },
    clearCustomer() {
      this.customerName = "";
      this.customerPhone = "";
      this.persistCustomer();
    },
    add(item) {
      const normalized = normalizeCartItem(item);
      if (!normalized.slug) return;
      const existing = this.items.find((i) => i.key === normalized.key);
      if (existing) {
        if (normalized.qty_decimal != null && existing.qty_decimal != null) {
          existing.qty_decimal = Math.round(
            Math.min(existing.qty_decimal + normalized.qty_decimal, 999) * 1000) / 1000;
          existing.unit_step = normalized.unit_step;
          existing.min_qty = normalized.min_qty;
        } else {
          existing.qty = clampLineQty(normalized,
            existing.qty + normalized.qty);
        }
        if (normalized.note) existing.note = normalized.note;
        if (normalized.image_url) existing.image_url = normalized.image_url;
        if (normalized.option_ids.length) existing.option_ids = normalized.option_ids;
        if (normalized.option_labels.length) existing.option_labels = normalized.option_labels;
        existing.price = normalized.price;
        existing.price_visibility = normalized.price_visibility;
        existing.pack_min_qty = normalized.pack_min_qty;
        existing.pack_step_qty = normalized.pack_step_qty;
        existing.currency = normalized.currency;
      } else {
        this.items.push(normalized);
      }
      this.persist();
    },
    setQty(lineKey, qty) {
      const existing = this.items.find((i) => i.key === lineKey);
      if (!existing) return;
      existing.qty = clampLineQty(existing, qty);
      this.persist();
    },
    increment(lineKey) {
      const existing = this.items.find((i) => i.key === lineKey);
      if (!existing) return;
      if (existing.qty_decimal != null) {
        const step = Number(existing.unit_step) > 0 ? Number(existing.unit_step) : 0.25;
        existing.qty_decimal = Math.round(
          Math.min(existing.qty_decimal + step, 999) * 1000) / 1000;
      } else {
        const step = wholePackKnob(existing.pack_step_qty) || 1;
        existing.qty = clampLineQty(existing, existing.qty + step);
      }
      this.persist();
    },
    decrement(lineKey) {
      const existing = this.items.find((i) => i.key === lineKey);
      if (!existing) return;
      if (existing.qty_decimal != null) {
        const step = Number(existing.unit_step) > 0 ? Number(existing.unit_step) : 0.25;
        const min = Number(existing.min_qty) > 0 ? Number(existing.min_qty) : step;
        // At (or below) the sellable minimum, one more tap removes the
        // line - same contract as qty<=1 for piece lines.
        if (existing.qty_decimal <= min + 1e-9) {
          this.remove(lineKey);
          return;
        }
        existing.qty_decimal = Math.round(
          Math.max(existing.qty_decimal - step, min) * 1000) / 1000;
        this.persist();
        return;
      }
      const packMin = wholePackKnob(existing.pack_min_qty) || 1;
      if (existing.qty <= packMin) {
        this.remove(lineKey);
        return;
      }
      const step = wholePackKnob(existing.pack_step_qty) || 1;
      existing.qty = clampLineQty(existing, existing.qty - step);
      this.persist();
    },
    remove(lineKey) {
      this.items = this.items.filter((i) => i.key !== lineKey);
      this.persist();
    },
    // Replace an existing cart line (identified by oldKey) with a fully
    // re-customized line. Used by the "edit a cart line in place" flow: the
    // QuickAddSheet re-opens seeded with the line's current options/qty/note,
    // and on save we swap the old line for the new one. If the edited line's
    // computed key collides with another existing line (same slug+options+note),
    // the quantities merge — exactly like add() — so editing never produces two
    // identical lines. The replacement preserves the line's position when the
    // key is unchanged; otherwise it lands where add() would put it.
    replaceLine(oldKey, newItem) {
      const normalized = normalizeCartItem(newItem);
      if (!normalized.slug) return;
      const oldIndex = this.items.findIndex((i) => i.key === oldKey);
      if (oldIndex === -1) {
        // Old line vanished (e.g. cleared in another tab) — fall back to add().
        this.add(newItem);
        return;
      }
      // Does the edited line collide with a DIFFERENT existing line?
      const collisionIndex = this.items.findIndex(
        (i, idx) => idx !== oldIndex && i.key === normalized.key,
      );
      if (collisionIndex !== -1) {
        // Merge qty into the colliding line, drop the old line.
        const target = this.items[collisionIndex];
        if (normalized.qty_decimal != null && target.qty_decimal != null) {
          target.qty_decimal = Math.round(
            Math.min(target.qty_decimal + normalized.qty_decimal, 999) * 1000) / 1000;
          target.unit_step = normalized.unit_step;
          target.min_qty = normalized.min_qty;
        } else {
          target.qty = clampLineQty(normalized, target.qty + normalized.qty);
        }
        target.note = normalized.note;
        if (normalized.image_url) target.image_url = normalized.image_url;
        target.option_ids = normalized.option_ids;
        target.option_labels = normalized.option_labels;
        target.price = normalized.price;
        target.currency = normalized.currency;
        this.items.splice(oldIndex, 1);
      } else {
        // No collision — replace in place, keeping the line's position.
        this.items.splice(oldIndex, 1, normalized);
      }
      this.persist();
    },
    clear() {
      this.items = [];
      this.persist();
    },
    // Restore fulfillment context from a previous order (used by reorder flow).
    // Consumers (Cart.vue) read fulfillment_type / delivery* from their own refs;
    // this stores it in localStorage so Cart.vue can re-hydrate on mount.
    persistFulfillmentContext({ fulfillment_type, delivery_address, delivery_lat, delivery_lng }) {
      try {
        const key = typeof window === "undefined" ? "cart:fulfillment" : `cart:fulfillment:${window.location.hostname}`;
        localStorage.setItem(key, JSON.stringify({
          fulfillment_type: String(fulfillment_type || ""),
          delivery_address: String(delivery_address || ""),
          delivery_lat: Number.isFinite(Number(delivery_lat)) ? Number(delivery_lat) : null,
          delivery_lng: Number.isFinite(Number(delivery_lng)) ? Number(delivery_lng) : null,
        }));
      } catch { /* best-effort */ }
    },
    loadFulfillmentContext() {
      try {
        const key = typeof window === "undefined" ? "cart:fulfillment" : `cart:fulfillment:${window.location.hostname}`;
        const raw = localStorage.getItem(key);
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        if (!parsed || typeof parsed !== "object") return null;
        return {
          fulfillment_type: String(parsed.fulfillment_type || ""),
          delivery_address: String(parsed.delivery_address || ""),
          delivery_lat: Number.isFinite(Number(parsed.delivery_lat)) ? Number(parsed.delivery_lat) : null,
          delivery_lng: Number.isFinite(Number(parsed.delivery_lng)) ? Number(parsed.delivery_lng) : null,
        };
      } catch { return null; }
    },
    // ── Express checkout (remember last fulfillment + address + payment) ────────
    // Opt-in, per-host, localStorage-only. When the customer enables express
    // checkout, the last successful order's fulfillment type, delivery address,
    // and payment choice are remembered and pre-applied on the next cart mount
    // so a repeat order is near-1-tap (always fully overridable in the form).
    //
    // BEHAVIOR-PRESERVING: this is DEFAULT OFF. loadExpressCheckout() returns
    // null unless the customer has explicitly turned the toggle on, so an
    // existing customer who never opts in sees exactly today's behavior.
    expressCheckoutStorageKey() {
      return typeof window === "undefined"
        ? "cart:express"
        : `cart:express:${window.location.hostname}`;
    },
    // Read the persisted preference + remembered context.
    // Returns { enabled, fulfillment_type, delivery_address, delivery_lat,
    // delivery_lng, payment_method } or null when storage is empty/unreadable.
    // NOTE: this does NOT gate on `enabled` — callers decide. `enabled` is the
    // source of truth for the toggle's checked state; the apply path checks it.
    readExpressCheckout() {
      try {
        const raw = localStorage.getItem(this.expressCheckoutStorageKey());
        if (!raw) return null;
        const parsed = JSON.parse(raw);
        if (!parsed || typeof parsed !== "object") return null;
        const ft = String(parsed.fulfillment_type || "");
        const pm = String(parsed.payment_method || "");
        // Guard against Number(null) === 0 — a stored null coord must stay null.
        const num = (v) => (v === null || v === undefined || v === "" ? null
          : Number.isFinite(Number(v)) ? Number(v) : null);
        return {
          enabled: parsed.enabled === true,
          fulfillment_type: ft === "delivery" || ft === "pickup" ? ft : "",
          delivery_address: String(parsed.delivery_address || ""),
          delivery_lat: num(parsed.delivery_lat),
          delivery_lng: num(parsed.delivery_lng),
          payment_method: pm === "wallet" || pm === "cash" ? pm : "",
        };
      } catch {
        return null;
      }
    },
    // Returns the remembered context ONLY when express checkout is enabled,
    // otherwise null. Cart.vue calls this on mount to decide whether to
    // pre-apply — null means "do nothing, preserve today's behavior".
    loadExpressCheckout() {
      const data = this.readExpressCheckout();
      if (!data || !data.enabled) return null;
      return data;
    },
    // Whether the customer has opted into express checkout (toggle state).
    // Returns true when:
    //   (a) the customer explicitly opted in (enabled === true in express store), OR
    //   (b) the customer is returning and has saved fulfillment context in either
    //       the express store or the reorder/fulfillment store — auto-enable so a
    //       repeat order is near-1-tap by default.
    // Returns false only for a true first-ever visitor (no saved context anywhere)
    // so their form stays blank, preserving existing behavior.
    isExpressCheckoutEnabled() {
      const data = this.readExpressCheckout();
      if (data?.enabled === true) return true; // explicit opt-in
      // Check whether there is any saved fulfillment context to auto-apply.
      const hasSavedExpressContext = Boolean(data?.fulfillment_type);
      const hasFulfillmentContext = Boolean(this.loadFulfillmentContext()?.fulfillment_type);
      return hasSavedExpressContext || hasFulfillmentContext;
    },
    // Flip the opt-in toggle, preserving any already-remembered context.
    setExpressCheckoutEnabled(enabled) {
      try {
        const existing = this.readExpressCheckout() || {};
        localStorage.setItem(
          this.expressCheckoutStorageKey(),
          JSON.stringify({
            enabled: enabled === true,
            fulfillment_type: String(existing.fulfillment_type || ""),
            delivery_address: String(existing.delivery_address || ""),
            delivery_lat: existing.delivery_lat === null || existing.delivery_lat === undefined ? null : Number(existing.delivery_lat),
            delivery_lng: existing.delivery_lng === null || existing.delivery_lng === undefined ? null : Number(existing.delivery_lng),
            payment_method: String(existing.payment_method || ""),
          }),
        );
      } catch { /* best-effort */ }
    },
    // Remember the just-placed order's context. Only writes the fulfillment/
    // address/payment fields when express checkout is enabled; if disabled this
    // is a no-op so a non-opted-in customer never accumulates remembered state.
    persistExpressCheckout({ fulfillment_type, delivery_address, delivery_lat, delivery_lng, payment_method }) {
      try {
        const existing = this.readExpressCheckout();
        if (!existing || !existing.enabled) return; // opt-in only
        const ft = String(fulfillment_type || "");
        const pm = String(payment_method || "");
        localStorage.setItem(
          this.expressCheckoutStorageKey(),
          JSON.stringify({
            enabled: true,
            fulfillment_type: ft === "delivery" || ft === "pickup" ? ft : "",
            delivery_address: ft === "delivery" ? String(delivery_address || "") : "",
            delivery_lat: ft === "delivery" && Number.isFinite(Number(delivery_lat)) ? Number(delivery_lat) : null,
            delivery_lng: ft === "delivery" && Number.isFinite(Number(delivery_lng)) ? Number(delivery_lng) : null,
            payment_method: pm === "wallet" || pm === "cash" ? pm : "",
          }),
        );
      } catch { /* best-effort */ }
    },
    // ── Availability-safe reorder (unified code path) ──────────────────────────
    // Given a past order's lines, re-resolve each against the CURRENT menu via
    // POST /api/reorder-resolve/ and add only the still-available lines at their
    // current price (dropping stale options). This is the single source of truth
    // for reorder — both Menu.vue and OrderStatus.vue call it through useReorder.
    //
    // `lines` is an array of past order items in any of the shapes the app stores
    // them (recentOrders entries, server-history items, OrderStatus items):
    //   { slug | dish_slug, name | dish_name, qty, note, option_ids[] | options[] }
    //
    // Returns { added, skipped, priceChanged, ok } so the caller can toast.
    // Network/availability failures degrade gracefully (returns ok:false, adds nothing).
    async reorderFromOrder(lines, apiClient) {
      const normalizedLines = (Array.isArray(lines) ? lines : [])
        .map((raw) => {
          const slug = String(raw?.slug || raw?.dish_slug || "").trim();
          if (!slug) return null;
          // option_ids may be a flat array, or derived from an options snapshot [{id,...}]
          let optionIds = Array.isArray(raw?.option_ids) ? raw.option_ids : [];
          if (!optionIds.length && Array.isArray(raw?.options)) {
            optionIds = raw.options.map((o) => o?.id).filter((v) => v != null);
          }
          // Original snapshot unit price (recentOrders uses `price`, server/OrderStatus
          // history uses `unit_price`) — used only to detect a price change vs. today.
          const origPriceRaw = raw?.price ?? raw?.unit_price;
          const origPrice = Number(origPriceRaw);
          return {
            slug,
            name: String(raw?.name || raw?.dish_name || "").trim(),
            qty: clampQty(raw?.qty ?? 1),
            // Heavy44 C: keep the kg amount of a past weight line;
            // dropping it re-seeded 1 piece at the per-kg price.
            qty_decimal: Number(raw?.qty_decimal) > 0
              ? Number(raw.qty_decimal) : null,
            note: typeof raw?.note === "string" ? raw.note : "",
            orig_price: Number.isFinite(origPrice) ? origPrice : null,
            option_ids: normalizeOptionIds(optionIds),
            // Keep the original option labels so an available line keeps readable
            // option text even though the server only returns price + validity.
            option_labels: Array.isArray(raw?.option_labels)
              ? raw.option_labels
              : (Array.isArray(raw?.options) ? raw.options.map((o) => o?.name).filter(Boolean) : []),
          };
        })
        .filter(Boolean);

      if (!normalizedLines.length) {
        return { added: 0, skipped: [], priceChanged: false, ok: true };
      }

      let resolvedMap = {};
      let anyOptionsDropped;
      try {
        const payload = {
          items: normalizedLines.map((l) => ({ slug: l.slug, option_ids: l.option_ids })),
        };
        const { data } = await apiClient.post("/reorder-resolve/", payload);
        anyOptionsDropped = Boolean(data?.any_options_dropped);
        // Build a slug→resolution map. If the same slug appears twice, the
        // resolution is identical (availability + base price are per-dish), so a
        // last-wins map is correct; option validity is recomputed per line below.
        for (const r of Array.isArray(data?.items) ? data.items : []) {
          if (r?.slug) resolvedMap[r.slug] = r;
        }
      } catch {
        // Resolver unreachable — fail safe: add nothing rather than adding stale items.
        return { added: 0, skipped: [], priceChanged: false, ok: false };
      }

      let added = 0;
      let priceChanged = false;
      const skipped = [];
      for (const line of normalizedLines) {
        const res = resolvedMap[line.slug];
        if (!res || !res.available) {
          skipped.push(line.name || line.slug);
          continue;
        }
        const currentPrice = Number(res.current_price);
        const validOptionIds = Array.isArray(res.current_option_ids) ? res.current_option_ids : line.option_ids;
        if (Number.isFinite(currentPrice)) {
          this.add({
            slug: line.slug,
            name: line.name || res.name || line.slug,
            price: currentPrice,
            currency: res.currency || "MAD",
            qty: line.qty,
            // Heavy44 C: resolver shop knobs -- weight lines keep
            // their kg, pack lines snap to min/step in normalize.
            selling_mode: res.selling_mode || "piece",
            qty_decimal: line.qty_decimal,
            unit_step: res.unit_step,
            min_qty: res.min_qty,
            pack_min_qty: res.pack_min_qty,
            pack_step_qty: res.pack_step_qty,
            note: line.note,
            option_ids: validOptionIds,
            option_labels: line.option_labels,
          });
          added += 1;
          // Detect a price drift vs. the order snapshot (ignores option-only deltas
          // since orig_price already included the original options' price_delta).
          if (line.orig_price != null && Math.abs(line.orig_price - currentPrice) > 0.001) {
            priceChanged = true;
          }
        } else {
          skipped.push(line.name || line.slug);
        }
      }
      if (anyOptionsDropped) priceChanged = true;
      return { added, skipped, priceChanged, ok: true };
    },
    // Save a completed order to the recent-orders list (max 5, deduplicated by order_number).
    // Call this BEFORE clearing the cart, passing the API response + current cart items.
    pushRecentOrder({ order_number, total, currency, created_at, items, fulfillment_type, delivery_address, delivery_lat, delivery_lng }) {
      const entry = {
        order_number: String(order_number || ""),
        total: Number(total || 0),
        currency: String(currency || "MAD"),
        created_at: created_at || new Date().toISOString(),
        fulfillment_type: typeof fulfillment_type === "string" ? fulfillment_type : "",
        delivery_address: typeof delivery_address === "string" ? delivery_address.trim() : "",
        delivery_lat: Number.isFinite(Number(delivery_lat)) ? Number(delivery_lat) : null,
        delivery_lng: Number.isFinite(Number(delivery_lng)) ? Number(delivery_lng) : null,
        items: Array.isArray(items)
          ? items.map((item) => ({
              key: item.key || `${item.slug}::`,
              slug: String(item.slug || ""),
              name: String(item.name || ""),
              price: Number(item.price || 0),
              currency: String(item.currency || currency || "MAD"),
              qty: Number(item.qty || 1),
              // Heavy44 C: reorder from recent orders needs the
              // weight/pack shape, not just piece qty.
              qty_decimal: Number(item.qty_decimal) > 0
                ? Number(item.qty_decimal) : null,
              selling_mode: typeof item.selling_mode === "string"
                ? item.selling_mode : "piece",
              unit_step: item.unit_step ?? null,
              min_qty: item.min_qty ?? null,
              pack_min_qty: item.pack_min_qty ?? null,
              pack_step_qty: item.pack_step_qty ?? null,
              note: String(item.note || ""),
              option_ids: Array.isArray(item.option_ids) ? item.option_ids : [],
              option_labels: Array.isArray(item.option_labels) ? item.option_labels : [],
            }))
          : [],
      };
      // Remove duplicate if same order was already saved, then prepend
      this.recentOrders = [entry, ...this.recentOrders.filter((r) => r.order_number !== entry.order_number)].slice(0, 5);
      try {
        localStorage.setItem(recentOrdersStorageKey(), JSON.stringify(this.recentOrders));
      } catch { /* storage full — ignore */ }
    },
  },
});
