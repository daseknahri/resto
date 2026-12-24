import api, { extractApiErrorMessage, mapApiErrorCode } from "../lib/api";
import { slugify } from "../lib/slug";
import { translate } from "../i18n/translate";
import { bustCache } from "../lib/staleCache";

// Cache names — must match the constants in the stores.
const META_CACHE = "meta";
const MENU_CACHE = "menu.categories";

const MAX_IMAGE_BYTES = 8 * 1024 * 1024;

const extractApiMessage = extractApiErrorMessage;  // shared canonical extractor (lib/api)

const extractFieldErrors = (err) => {
  const data = err?.response?.data;
  if (!data || typeof data !== "object" || Array.isArray(data)) return {};
  // Carried P2 (16 Dec): prefer the localized message for the field's
  // backend error code (field_codes from config.exceptions) over the raw
  // English serializer string, which stays only as the last resort for
  // uncoded errors.
  const fieldCodes =
    data.field_codes && typeof data.field_codes === "object" ? data.field_codes : {};
  const entries = Object.entries(data).filter(([key, value]) => key !== "detail" && Array.isArray(value) && value.length);
  return Object.fromEntries(
    entries.map(([key, value]) => {
      const i18nKey = mapApiErrorCode(fieldCodes[key]);
      return [key, i18nKey ? translate(i18nKey) : String(value[0])];
    })
  );
};

const asValidationError = (err, fallback) => {
  const wrapped = new Error(extractApiMessage(err, fallback));
  wrapped.fieldErrors = extractFieldErrors(err);
  wrapped.status = err?.response?.status;
  wrapped.raw = err;
  return wrapped;
};

const normalizeI18nMap = (value) => {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const out = {};
  Object.entries(value).forEach(([rawLocale, rawText]) => {
    const locale = String(rawLocale || "").trim().toLowerCase();
    const text = String(rawText || "").trim();
    if (!locale || !text) return;
    out[locale] = text;
  });
  return out;
};

const localValidationError = (message, field = "image") => {
  const wrapped = new Error(message);
  wrapped.fieldErrors = { [field]: message };
  wrapped.status = 400;
  wrapped.raw = null;
  return wrapped;
};

const normalizeOptionalUrl = (value) => {
  const raw = String(value || "").trim();
  if (!raw) return "";
  if (raw.startsWith("/")) return raw;
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(raw)) return raw;
  if (raw.startsWith("//")) return `https:${raw}`;
  return `https://${raw}`;
};

const sanitizeProfilePayload = (payload) => {
  const next = { ...(payload || {}) };

  const trimString = (key) => {
    if (typeof next[key] === "string") next[key] = next[key].trim();
  };

  [
    "tagline",
    "description",
    "business_hours",
    "phone",
    "whatsapp",
    "address",
    "menu_disabled_note",
    "language",
    "primary_color",
    "secondary_color",
  ].forEach(trimString);

  // Only normalize keys the caller actually SENT. profileApi.save() does a PUT
  // (full update), so injecting an empty {}/"" for an absent key would WIPE that
  // column: a partial save (e.g. OwnerProfile.saveOrderHandling / saveSchedule,
  // StepPublish.saveDirectory — which each send only their own 2-7 fields) would
  // erase the logo, hero, social/map links, translations, and weekly schedule on
  // the live storefront. `key in next` keeps a partial payload partial; the
  // full-profile savers (StepBrand/StepTheme, which send every key) are unaffected.
  ["tagline_i18n", "description_i18n", "address_i18n", "business_hours_i18n"].forEach((key) => {
    if (key in next) next[key] = normalizeI18nMap(next[key]);
  });

  if (
    "business_hours_schedule" in next &&
    (!next.business_hours_schedule ||
      typeof next.business_hours_schedule !== "object" ||
      Array.isArray(next.business_hours_schedule))
  ) {
    next.business_hours_schedule = {};
  }

  [
    "google_maps_url",
    "reservation_url",
    "facebook_url",
    "instagram_url",
    "tiktok_url",
    "logo_url",
    "hero_url",
  ].forEach((key) => {
    if (key in next) next[key] = normalizeOptionalUrl(next[key]);
  });

  if (typeof next.language === "string" && next.language) {
    next.language = next.language.toLowerCase().split("-")[0];
  }

  return next;
};

const isSlugConflict = (err) =>
  err?.response?.status === 400 &&
  Array.isArray(err?.response?.data?.slug) &&
  err.response.data.slug.length > 0;

const normalizeCurrency = (value) => {
  const cleaned = String(value || "MAD").trim().toUpperCase();
  if (/^[A-Z]{3}$/.test(cleaned)) return cleaned;
  return "MAD";
};

const withSlugRetry = async ({ requestFn, baseSlug, maxLen }) => {
  const cleanBase = (baseSlug || "item").replace(/^-+|-+$/g, "") || "item";
  let lastErr = null;
  for (let attempt = 0; attempt < 6; attempt += 1) {
    const suffix = attempt === 0 ? "" : `-${attempt + 1}`;
    const slug = `${cleanBase}${suffix}`.slice(0, maxLen);
    try {
      return await requestFn(slug);
    } catch (err) {
      lastErr = err;
      if (!isSlugConflict(err)) throw err;
    }
  }
  throw lastErr;
};

export const profileApi = {
  async get() {
    const { data } = await api.get("/profile/");
    return data;
  },
  async save(payload) {
    try {
      const { data } = await api.put("/profile/", sanitizeProfilePayload(payload));
      // Profile is part of tenant meta — bust so next customer load gets fresh data.
      bustCache(META_CACHE);
      return data;
    } catch (err) {
      throw asValidationError(err, translate("onboardingApi.saveProfileFailed"));
    }
  },
};

export const superCategoryApi = {
  async list() {
    const { data } = await api.get("/super-categories/");
    return data;
  },
  async upsert(group) {
    const baseSlug = slugify(group.name || group.slug || "menu");
    const payload = {
      name: group.name || "",
      name_i18n: normalizeI18nMap(group.name_i18n),
      // A3-04: description / description_i18n / image_url are editable in the
      // StepSuperCategories editor and accepted by the backend, but this
      // whitelist dropped them — edits were silently discarded on save and
      // reverted on reload. (Mirrors categoryApi.upsert, which includes all
      // three.)
      description: group.description || "",
      description_i18n: normalizeI18nMap(group.description_i18n),
      image_url: normalizeOptionalUrl(group.image_url),
      position: Number(group.position) || 0,
      is_published: group.is_published ?? true,
      is_temporarily_disabled: group.is_temporarily_disabled === true,
      disabled_note: String(group.disabled_note || "").trim(),
    };
    try {
      let result;
      if (group.id) {
        const slug = String(group.slug || baseSlug || "").trim();
        const updatePayload = slug ? { ...payload, slug } : payload;
        const { data } = await api.put(`/super-categories/${group.id}/`, updatePayload);
        result = data;
      } else {
        result = await withSlugRetry({
          baseSlug,
          maxLen: 160,
          requestFn: async (slug) => {
            const { data } = await api.post("/super-categories/", { ...payload, slug });
            return data;
          },
        });
      }
      // Bust the menu cache so the customer-facing menu reflects the change.
      // (Previously this ran after the try/catch and was unreachable — the
      // early returns inside try meant the cache was never invalidated.)
      bustCache(MENU_CACHE);
      return result;
    } catch (err) {
      throw asValidationError(err, translate("onboardingApi.saveSuperCategoryFailed"));
    }
  },
  async remove(id) {
    await api.delete(`/super-categories/${id}/`);
    bustCache(MENU_CACHE);
  },
};

export const categoryApi = {
  async list() {
    const { data } = await api.get("/categories/");
    return data;
  },
  async upsert(cat) {
    const baseSlug = slugify(cat.name || cat.slug || "category");
    const payload = {
      name: cat.name || "",
      name_i18n: normalizeI18nMap(cat.name_i18n),
      description: cat.description || "",
      description_i18n: normalizeI18nMap(cat.description_i18n),
      image_url: normalizeOptionalUrl(cat.image_url),
      super_category: Number(cat.super_category) || cat.super_category || null,
      position: Number(cat.position) || 0,
      is_published: cat.is_published ?? true,
      course: Number(cat.course) || 0,
      // Prep station (kitchen-screen filter) — free text, capped like the model (40).
      station: String(cat.station || "").trim().slice(0, 40),
      // Per-category TVA % for the fiscal receipt; blank/null = profile default.
      tva_rate: cat.tva_rate === "" || cat.tva_rate == null ? null : Number(cat.tva_rate),
    };
    try {
      let result;
      if (cat.id) {
        const slug = String(cat.slug || baseSlug || "").trim();
        const updatePayload = slug ? { ...payload, slug } : payload;
        const { data } = await api.put(`/categories/${cat.id}/`, updatePayload);
        result = data;
      } else {
        result = await withSlugRetry({
          baseSlug,
          maxLen: 160,
          requestFn: async (slug) => {
            const { data } = await api.post("/categories/", { ...payload, slug });
            return data;
          },
        });
      }
      bustCache(MENU_CACHE); // was unreachable after the early returns above
      return result;
    } catch (err) {
      throw asValidationError(err, translate("onboardingApi.saveCategoryFailed"));
    }
  },
  async remove(id) {
    await api.delete(`/categories/${id}/`);
    bustCache(MENU_CACHE);
  },
};

// null/"" = unlimited stock; otherwise a non-negative integer (mirrors the editor input).
const normalizeStockQty = (value) => {
  if (value === null || value === undefined || value === "") return null;
  return Math.max(0, Number.parseInt(value, 10) || 0);
};

// {days, time_start, time_end} or null (= always available). The server validates and
// normalizes the rest (day tokens, HH:MM, both-or-neither times).
const normalizeAvailabilitySchedule = (value) => {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  return {
    days: Array.isArray(value.days) ? value.days.map((day) => String(day).trim().toLowerCase()).filter(Boolean) : [],
    time_start: String(value.time_start || "").trim(),
    time_end: String(value.time_end || "").trim(),
  };
};

export const dishApi = {
  async list() {
    const { data } = await api.get("/dishes/");
    return data;
  },
  /**
   * Create or (full-PUT) update a dish.
   *
   * `baselineStockQty` is the stock_qty last loaded from / saved to the server for this
   * dish (`undefined` = unknown). stock_qty is a LIVE counter — every order decrements it
   * server-side — so echoing the editor's load-time value on every re-save would silently
   * undo those decrements. It is therefore sent only when CREATING the dish, or when the
   * owner changed it in this edit session (value differs from the known baseline). An
   * unknown baseline on an update never sends it (fail safe: keep the live stock).
   *
   * `baselineIsAvailable` is the same discipline for is_available (A3-03, reconciled
   * with the pre-existing contract in src/lib/__tests__/onboardingApi.test.js): sending
   * it on every re-save would let a stale editor value flip availability the owner never
   * touched, and would force availability when only the stock changed (to null / 0).
   * Sent on create (default true), or on update when it differs from the known baseline;
   * an unknown baseline on an update never sends it. The restock rule below still
   * re-enables a sold-out dish (it spreads after this one, so it wins on a restock).
   */
  async upsert(dish, { baselineStockQty, baselineIsAvailable } = {}) {
    const baseSlug = slugify(dish.name || dish.slug || "dish");
    const categoryId = Number(dish.category);
    const stockQty = normalizeStockQty(dish.stock_qty);
    const sendStock = !dish.id
      || (baselineStockQty !== undefined && stockQty !== normalizeStockQty(baselineStockQty));
    const isAvailable = dish.is_available ?? true;
    const sendAvailable = !dish.id
      || (baselineIsAvailable !== undefined && isAvailable !== baselineIsAvailable);
    const payload = {
      category: Number.isFinite(categoryId) && categoryId > 0 ? categoryId : dish.category,
      name: String(dish.name || "").trim(),
      name_i18n: normalizeI18nMap(dish.name_i18n),
      description: String(dish.description || "").trim(),
      description_i18n: normalizeI18nMap(dish.description_i18n),
      price: Number(dish.price) || 0,
      currency: normalizeCurrency(dish.currency),
      image_url: normalizeOptionalUrl(dish.image_url),
      tags: Array.isArray(dish.tags) ? dish.tags : [],
      allergens: Array.isArray(dish.allergens) ? dish.allergens : [],
      position: Number(dish.position) || 0,
      is_published: dish.is_published ?? true,
      attributes: dish.attributes && typeof dish.attributes === 'object' ? dish.attributes : {},
      // Heavy29 C R1 (+ heavy24 shop depth): these editor fields were
      // silently dropped from the payload, so selling mode / gallery /
      // pack / price-visibility never reached the server.
      selling_mode: dish.selling_mode || "piece",
      unit_step: dish.unit_step ?? null,
      min_qty: dish.min_qty ?? null,
      weight_tolerance_pct: dish.weight_tolerance_pct ?? null,
      gallery_urls: Array.isArray(dish.gallery_urls) ? dish.gallery_urls : [],
      price_visibility: dish.price_visibility || "public",
      pack_min_qty: dish.pack_min_qty ?? null,
      pack_step_qty: dish.pack_step_qty ?? null,
      stock_on_confirmation: dish.stock_on_confirmation === true,
      is_demo: dish.is_demo === true,
      availability_schedule: normalizeAvailabilitySchedule(dish.availability_schedule),
      ...(sendStock && { stock_qty: stockQty }),
      // A3-03: availability is an explicit owner choice (bulk mark
      // available/unavailable, sold-out badge) — always send it, including
      // `false`. It used to appear only in the restock branch below, so "mark
      // unavailable" never reached the server and the badge could not survive
      // a reload (normalize() also dropped it — fixed in StepDishes.vue).
      ...(sendAvailable && { is_available: isAvailable }),
      // A restock re-enables a dish the checkout auto-zeroed to "sold out" (same rule as
      // OwnerInventory) — otherwise it would keep stock yet stay unorderable.
      ...(sendStock && stockQty !== null && stockQty > 0 && { is_available: true }),
      ...(dish.low_stock_threshold !== undefined && { low_stock_threshold: dish.low_stock_threshold }),
      ...(Array.isArray(dish.combo_components) && { combo_components: dish.combo_components.map(c => ({ component_id: Number(c.component_id), qty: Math.max(1, Number(c.qty) || 1) })) }),
    };
    try {
      let result;
      if (dish.id) {
        const slug = String(dish.slug || baseSlug || "").trim();
        const updatePayload = slug ? { ...payload, slug } : payload;
        const { data } = await api.put(`/dishes/${dish.id}/`, updatePayload);
        result = data;
      } else {
        result = await withSlugRetry({
          baseSlug,
          maxLen: 210,
          requestFn: async (slug) => {
            const { data } = await api.post("/dishes/", { ...payload, slug });
            return data;
          },
        });
      }
      bustCache(MENU_CACHE); // was unreachable after the early returns above
      return result;
    } catch (err) {
      throw asValidationError(err, translate("onboardingApi.saveDishFailed"));
    }
  },
  async remove(id) {
    try {
      await api.delete(`/dishes/${id}/`);
      bustCache(MENU_CACHE);
    } catch (err) {
      throw asValidationError(err, translate("onboardingApi.saveDishFailed"));
    }
  },
};

export const dishOptionApi = {
  async list(dishId = null) {
    const params = {};
    if (dishId) params.dish = dishId;
    const { data } = await api.get("/dish-options/", { params });
    return Array.isArray(data) ? data : [];
  },

  async upsert(option) {
    const payload = {
      dish: Number(option.dish),
      group: option.group != null ? Number(option.group) : null,
      name: String(option.name || "").trim(),
      name_i18n: normalizeI18nMap(option.name_i18n),
      price_delta: Number(option.price_delta) || 0,
      is_required: option.is_required === true,
      max_select: Math.max(1, Number(option.max_select) || 1),
      position: Number(option.position) || 0,
      // Heavy29 C R1 variant depth (sku/stock were dropped too).
      sku: String(option.sku || "").trim(),
      barcode: String(option.barcode || "").trim(),
      // Heavy32 C: clearing the number inputs yields "" — the server
      // rejects "" for integer/decimal fields, so send null (unlimited
      // stock / delta pricing), like normalizeStockQty for dishes.
      stock_qty: option.stock_qty === "" || option.stock_qty == null
        ? null : Number(option.stock_qty),
      image_url: option.image_url || "",
      is_available: option.is_available ?? true,
      price_absolute: option.price_absolute === ""
        || option.price_absolute == null
        ? null : Number(option.price_absolute),
      brand: String(option.brand || "").trim(),
      unit_label: String(option.unit_label || "").trim(),
    };
    try {
      if (option.id) {
        const { data } = await api.put(`/dish-options/${option.id}/`, payload);
        return data;
      }
      const { data } = await api.post("/dish-options/", payload);
      return data;
    } catch (err) {
      throw asValidationError(err, translate("onboardingApi.saveDishOptionFailed"));
    }
  },

  async remove(id) {
    await api.delete(`/dish-options/${id}/`);
  },

  async syncForDish(dishId, desiredOptions = []) {
    const remoteOptions = await this.list(dishId);
    const keepIds = new Set();
    const sanitizedDesired = Array.isArray(desiredOptions)
      ? desiredOptions.filter((opt) => String(opt?.name || "").trim())
      : [];

    const savedOptions = [];
    for (const [optIdx, option] of sanitizedDesired.entries()) {
      const saved = await this.upsert({
        id: option.id,
        dish: dishId,
        name: option.name,
        name_i18n: option.name_i18n || {},
        price_delta: option.price_delta,
        is_required: option.is_required,
        max_select: option.max_select,
        position: option.position ?? optIdx,
        sku: option.sku, barcode: option.barcode,
        stock_qty: option.stock_qty, image_url: option.image_url,
        is_available: option.is_available,
        price_absolute: option.price_absolute,
        brand: option.brand, unit_label: option.unit_label,
      });
      if (saved?.id) keepIds.add(saved.id);
      savedOptions.push(saved);
    }

    for (const remote of remoteOptions) {
      if (remote?.id && !keepIds.has(remote.id)) {
        await this.remove(remote.id);
      }
    }

    return savedOptions;
  },
};

export const optionGroupApi = {
  async list(dishId = null) {
    const params = dishId ? { dish: dishId } : {};
    const { data } = await api.get("/option-groups/", { params });
    return Array.isArray(data) ? data : [];
  },

  async upsert(group) {
    const payload = {
      dish: Number(group.dish),
      name: String(group.name || "").trim(),
      name_i18n: normalizeI18nMap(group.name_i18n),
      min_select: Math.max(0, Number(group.min_select ?? 1)),
      max_select: Math.max(1, Number(group.max_select ?? 1)),
      position: Number(group.position) || 0,
    };
    try {
      if (group.id) {
        const { data } = await api.put(`/option-groups/${group.id}/`, payload);
        return data;
      }
      const { data } = await api.post("/option-groups/", payload);
      return data;
    } catch (err) {
      throw asValidationError(err, translate("onboardingApi.saveOptionGroupFailed"));
    }
  },

  async remove(id) {
    await api.delete(`/option-groups/${id}/`);
  },

  async syncForDish(dishId, desiredGroups = []) {
    const remoteGroups = await this.list(dishId);
    const keepGroupIds = new Set();
    const savedGroups = [];

    for (const [idx, group] of desiredGroups.entries()) {
      const name = String(group.name || "").trim();
      if (!name) continue;
      const saved = await this.upsert({ ...group, dish: dishId, position: idx });
      keepGroupIds.add(saved.id);

      const remoteGroup = remoteGroups.find((g) => g.id === group.id);
      const remoteOptions = remoteGroup?.options || [];
      const desiredOptions = (group.options || []).filter((o) => String(o.name || "").trim());
      const keepOptionIds = new Set();
      const savedOptions = [];

      for (const [optIdx, opt] of desiredOptions.entries()) {
        const savedOpt = await dishOptionApi.upsert({
          id: opt.id,
          dish: dishId,
          group: saved.id,
          name: opt.name,
          name_i18n: opt.name_i18n || {},
          price_delta: opt.price_delta || 0,
          is_required: false,
          max_select: 1,
          position: optIdx,
          sku: opt.sku, barcode: opt.barcode,
          stock_qty: opt.stock_qty, image_url: opt.image_url,
          is_available: opt.is_available,
          price_absolute: opt.price_absolute,
          brand: opt.brand, unit_label: opt.unit_label,
        });
        if (savedOpt?.id) keepOptionIds.add(savedOpt.id);
        savedOptions.push(savedOpt);
      }
      for (const remote of remoteOptions) {
        if (remote?.id && !keepOptionIds.has(remote.id)) {
          await dishOptionApi.remove(remote.id);
        }
      }
      savedGroups.push({ ...saved, options: savedOptions });
    }

    for (const remote of remoteGroups) {
      if (remote?.id && !keepGroupIds.has(remote.id)) {
        for (const opt of remote.options || []) {
          if (opt?.id) await dishOptionApi.remove(opt.id);
        }
        await this.remove(remote.id);
      }
    }
    return savedGroups;
  },
};

export const uploadApi = {
  async image(file, options = {}) {
    if (!file) throw localValidationError(translate("onboardingApi.imageRequired"));
    if (!String(file.type || "").startsWith("image/")) {
      throw localValidationError(translate("onboardingApi.imageTypeInvalid"));
    }
    if (Number(file.size || 0) > MAX_IMAGE_BYTES) {
      throw localValidationError(translate("onboardingApi.imageTooLarge"));
    }

    const form = new FormData();
    form.append("image", file);

    const variant = typeof options.variant === "string" ? options.variant.trim().toLowerCase() : "";
    if (variant) form.append("variant", variant);

    const onProgress = typeof options.onProgress === "function" ? options.onProgress : null;
    try {
      const { data } = await api.post("/uploads/image/", form, {
        headers: { "Content-Type": "multipart/form-data" },
        onUploadProgress: (event) => {
          if (!onProgress || !event?.total) return;
          const pct = Math.max(0, Math.min(100, Math.round((event.loaded * 100) / event.total)));
          onProgress(pct);
        },
      });
      if (onProgress) onProgress(100);
      return data;
    } catch (err) {
      throw asValidationError(err, translate("onboardingApi.uploadImageFailed"));
    }
  },

  async removeImage(value) {
    if (!value) return { deleted: false };
    try {
      const { data } = await api.post("/uploads/image-delete/", { value });
      return data;
    } catch (err) {
      throw asValidationError(err, translate("onboardingApi.removeImageFailed"));
    }
  },
};

