<template>
  <div v-if="delivery" class="ui-panel ui-reveal space-y-3 p-4">
    <!-- Header: kicker + title + status pill -->
    <div class="flex items-start justify-between gap-3">
      <div class="min-w-0">
        <p class="ui-kicker">{{ t('deliveryTracker.kicker') }}</p>
        <h2 class="ui-display flex items-center gap-1.5 text-sm font-semibold text-white">
          <AppIcon name="truck" class="h-4 w-4 shrink-0 text-[var(--color-secondary)]" aria-hidden="true" />
          {{ t('deliveryTracker.title') }}
        </h2>
      </div>
      <span
        class="ui-status-pill shrink-0"
        :class="{
          'border-amber-500/30 bg-amber-500/12 text-amber-300': delivery.status === 'searching',
          'border-sky-500/30 bg-sky-500/12 text-sky-300': delivery.status === 'assigned' || delivery.status === 'at_restaurant',
          'border-violet-500/30 bg-violet-500/12 text-violet-300': delivery.status === 'picked_up',
          'border-emerald-500/30 bg-emerald-500/12 text-emerald-300': delivery.status === 'delivered',
          'border-red-500/30 bg-red-500/12 text-red-300': delivery.status === 'failed' || delivery.status === 'cancelled',
        }"
        aria-live="polite"
        aria-atomic="true"
        :aria-label="t('deliveryTracker.statusAriaLabel', { status: statusLabel })"
      >
        {{ statusLabel }}
      </span>
    </div>

    <!-- ETA (shown while the driver is on the way) -->
    <p v-if="etaMinutes" class="flex items-center gap-1.5 text-sm font-semibold text-emerald-300" aria-live="polite" aria-atomic="true">
      <AppIcon name="info" class="h-4 w-4 shrink-0" aria-hidden="true" />
      {{ t('deliveryTracker.etaEstimate', { min: etaMinutes }) }}
    </p>

    <!-- Driver identity + contact -->
    <section v-if="delivery.driver" :aria-label="t('deliveryTracker.driverSection')" class="flex items-center gap-3">
      <div
        class="flex h-11 w-11 shrink-0 items-center justify-center overflow-hidden rounded-full bg-emerald-600/25 text-sm font-bold text-emerald-200"
        aria-hidden="true"
      >
        <img v-if="delivery.driver.photo_url" :src="delivery.driver.photo_url" alt="" class="h-full w-full object-cover" loading="lazy" />
        <span v-else>{{ driverInitials(delivery.driver.name) }}</span>
      </div>
      <div class="min-w-0 flex-1">
        <p class="truncate text-sm font-medium text-slate-200">
          {{ delivery.driver.name || t('deliveryTracker.driverUnnamed') }}
        </p>
        <div class="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px]">
          <span v-if="ratingText" class="inline-flex items-center gap-0.5 text-amber-300 tabular-nums">
            <AppIcon name="star" class="h-3 w-3 shrink-0" aria-hidden="true" />
            {{ ratingText }}
          </span>
          <span v-if="delivery.driver.vehicle" class="text-slate-400">{{ delivery.driver.vehicle }}</span>
          <span v-if="delivery.driver.is_online" class="inline-flex items-center gap-1 text-emerald-400">
            <span class="ui-live-dot bg-emerald-400" aria-hidden="true"></span>
            {{ t('deliveryTracker.online') }}
          </span>
        </div>
      </div>
      <a
        v-if="delivery.driver.phone"
        :href="`tel:${delivery.driver.phone}`"
        class="ui-btn-outline ui-touch-target ui-press shrink-0 gap-1.5 px-3 py-2 text-xs"
      >
        <AppIcon name="phone" class="h-4 w-4" aria-hidden="true" />
        {{ t('deliveryTracker.call') }}
      </a>
    </section>
    <!-- Wave D-C: WhatsApp driver / restaurant + guest share link -->
    <div v-if="delivery.driver?.whatsapp_url || delivery.restaurant_whatsapp_url" class="flex flex-wrap gap-2">
      <a
        v-if="delivery.driver?.whatsapp_url"
        :href="delivery.driver.whatsapp_url" target="_blank" rel="noopener noreferrer"
        class="ui-btn-outline ui-touch-target ui-press min-h-[48px] flex-1 justify-center px-3 text-xs font-semibold"
      >{{ t('deliveryTracker.whatsappDriver') }}</a>
      <a
        v-if="delivery.restaurant_whatsapp_url"
        :href="delivery.restaurant_whatsapp_url" target="_blank" rel="noopener noreferrer"
        class="ui-btn-outline ui-touch-target ui-press min-h-[48px] flex-1 justify-center px-3 text-xs font-semibold"
      >{{ t(whatsappLabelKey(delivery.business_type, 'deliveryTracker.whatsappRestaurant')) }}</a>
    </div>
    <div v-if="guestUrl" class="rounded-xl border border-slate-700/60 bg-slate-900/40 px-3 py-2.5">
      <p class="text-xs font-semibold text-slate-200">{{ t('deliveryTracker.guestLinkTitle') }}</p>
      <p class="mt-0.5 text-[11px] text-slate-400">{{ t('deliveryTracker.guestLinkHint') }}</p>
      <button type="button" class="ui-btn-outline ui-press mt-2 min-h-[48px] w-full px-3 text-xs font-semibold" @click="copyGuestLink">
        {{ guestCopied ? t('deliveryTracker.guestLinkCopied') : t('deliveryTracker.guestLinkCopy') }}
      </button>
    </div>
    <!-- No driver on a job that has ENDED (cancelled / failed before anyone accepted):
         say so plainly — the "Finding a driver…" live dot below contradicted the pill. -->
    <p
      v-else-if="endedWithoutDriverText"
      class="ui-subtle text-xs"
      data-test="ended-without-driver"
    >{{ endedWithoutDriverText }}</p>
    <template v-else-if="isSearching">
      <p class="ui-subtle flex items-center gap-1.5 text-xs" aria-live="polite" aria-atomic="true">
        <span class="ui-live-dot bg-amber-400" aria-hidden="true"></span>
        {{ t('deliveryTracker.searching') }}
        <span v-if="searchElapsedText" class="text-slate-500 tabular-nums">· {{ searchElapsedText }}</span>
      </p>
      <!-- Gentle reassurance once the search runs long — no driver has declined, just still looking -->
      <div
        v-if="searchTakingLong"
        class="flex items-start gap-2.5 rounded-xl border border-amber-500/30 bg-amber-500/8 px-4 py-2.5"
        role="status"
      >
        <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-amber-400" aria-hidden="true" />
        <p class="text-xs text-amber-200">{{ t('deliveryTracker.searchTakingLong') }}</p>
      </div>
    </template>

    <!-- Addresses -->
    <dl
      v-if="delivery.pickup_address || delivery.delivery_address"
      class="ui-admin-subcard space-y-1 px-3 py-2"
    >
      <div v-if="delivery.pickup_address" class="flex items-baseline gap-1.5 text-xs">
        <dt class="shrink-0 text-slate-500">{{ t('deliveryTracker.from') }}</dt>
        <dd class="min-w-0 truncate text-slate-300">{{ delivery.pickup_address }}</dd>
      </div>
      <div v-if="delivery.delivery_address" class="flex items-baseline gap-1.5 text-xs">
        <dt class="shrink-0 text-slate-500">{{ t('deliveryTracker.to') }}</dt>
        <dd class="min-w-0 truncate text-slate-300">{{ delivery.delivery_address }}</dd>
      </div>
    </dl>

    <!-- Live map: driver + pickup + destination -->
    <div
      v-show="hasDriverPos"
      ref="mapEl"
      class="h-64 w-full overflow-hidden rounded-xl border border-slate-800"
      role="img"
      :aria-label="t('deliveryTracker.mapAriaLabel')"
    ></div>

    <!-- Position freshness — a frozen pin shouldn't look live -->
    <p
      v-if="hasDriverPos && positionAgeText"
      class="flex items-center gap-1 text-[11px]"
      :class="positionStale ? 'text-amber-400' : 'text-slate-500'"
    >
      <AppIcon
        v-if="positionStale"
        name="info"
        class="h-3.5 w-3.5 shrink-0"
        aria-hidden="true"
      />
      {{ positionAgeText }}
    </p>

    <!-- Maps link when driver position known -->
    <a
      v-if="hasDriverPos"
      :href="`https://www.google.com/maps/search/?api=1&query=${delivery.driver.lat},${delivery.driver.lng}`"
      target="_blank"
      rel="noopener noreferrer"
      class="inline-flex items-center gap-1.5 rounded text-xs text-sky-400 transition-colors hover:text-sky-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-secondary)]/60"
    >
      <AppIcon name="location" class="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
      {{ t('deliveryTracker.viewMap') }}
      <span class="sr-only">{{ t('common.opensInNewTab') }}</span>
    </a>

    <!-- Delivery success banner -->
    <div
      v-if="delivery.status === 'delivered'"
      class="flex items-center gap-2.5 rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-4 py-2.5"
      role="status"
    >
      <svg viewBox="0 0 20 20" fill="currentColor" class="h-4 w-4 shrink-0 text-emerald-400" aria-hidden="true"><path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm3.857-9.809a.75.75 0 00-1.214-.882l-3.483 4.79-1.88-1.88a.75.75 0 10-1.06 1.061l2.5 2.5a.75.75 0 001.137-.089l4-5.5z" clip-rule="evenodd"/></svg>
      <p class="text-sm font-semibold text-emerald-200">{{ t('deliveryTracker.deliveredSuccess') }}</p>
    </div>

    <!-- Rate your driver (after delivery) -->
    <div v-if="showRating" class="space-y-2 border-t border-slate-800 pt-3">
      <p class="ui-kicker mb-1">{{ t('deliveryTracker.rateKicker') }}</p>
      <p class="text-xs font-semibold text-slate-300">{{ t('deliveryTracker.rateDriver') }}</p>
      <div class="flex gap-1" role="radiogroup" :aria-label="t('deliveryTracker.rateDriver')">
        <button
          v-for="n in 5"
          :key="n"
          type="button"
          role="radio"
          class="ui-touch-target ui-press flex items-center justify-center rounded-lg transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400/60"
          :class="ratingScore >= n ? 'text-amber-400' : 'text-slate-600 hover:text-slate-400'"
          :aria-label="t('common.rateNStars', { n })"
          :aria-checked="ratingScore === n"
          @click="ratingScore = n"
        >
          <AppIcon name="star" class="h-6 w-6" aria-hidden="true" />
        </button>
      </div>
      <label for="rating-note" class="text-[11px] text-slate-400">{{ t('deliveryTracker.ratingNote') }}</label>
      <textarea
        id="rating-note"
        v-model="ratingNote"
        rows="2"
        class="ui-textarea text-xs"
        :placeholder="t('deliveryTracker.ratingNote')"
      />
      <span id="rating-hint" class="sr-only">{{ t('deliveryTracker.ratingHint') }}</span>
      <button
        type="button"
        class="ui-btn-primary ui-press px-4 py-2 text-xs disabled:opacity-50"
        :disabled="!ratingScore || submittingRating"
        :aria-describedby="!ratingScore ? 'rating-hint' : undefined"
        @click="submitRating"
      >
        {{ submittingRating ? t('common.saving') : t('deliveryTracker.submitRating') }}
      </button>
    </div>
    <p
      v-else-if="ratingDone"
      role="status"
      class="flex items-center justify-center gap-1.5 border-t border-slate-800 pt-3 text-xs text-emerald-300"
    >
      <AppIcon name="check" class="h-4 w-4 shrink-0" aria-hidden="true" />
      {{ t('deliveryTracker.ratingThanks') }}
    </p>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useI18n } from '../composables/useI18n';
import { useToastStore } from '../stores/toast';
import api from '../lib/api';
import { addTileLayer } from '../lib/mapTiles';
import AppIcon from './AppIcon.vue';
import { pickupLabelKey, whatsappLabelKey } from '../lib/deliveryVocab';
import { driverInitials, guestTrackingUrl } from '../lib/deliveryWaveDc';

const props = defineProps({
  delivery: { type: Object, default: null },
});

const { t } = useI18n();
const toast = useToastStore();
const guestUrl = computed(() => guestTrackingUrl(props.delivery));
const guestCopied = ref(false);
const copyGuestLink = async () => {
  try {
    await navigator.clipboard.writeText(guestUrl.value);
    guestCopied.value = true;
  } catch {
    toast.show(guestUrl.value, 'info', 6000);
  }
};

// Straight-line km between two points (rough ETA only).
function haversineKm(lat1, lng1, lat2, lng2) {
  const toNum = (v) => (v === null || v === undefined || v === '' ? NaN : Number(v));
  const a1 = toNum(lat1), o1 = toNum(lng1), a2 = toNum(lat2), o2 = toNum(lng2);
  if (![a1, o1, a2, o2].every((n) => Number.isFinite(n))) return null;
  const R = 6371.0088;
  const rad = (d) => (d * Math.PI) / 180;
  const dLat = rad(a2 - a1), dLng = rad(o2 - o1);
  const s = Math.sin(dLat / 2) ** 2 + Math.cos(rad(a1)) * Math.cos(rad(a2)) * Math.sin(dLng / 2) ** 2;
  return R * 2 * Math.asin(Math.min(1, Math.sqrt(s)));
}

// Rough ETA in minutes — only while the driver is en route to the customer.
// Straight-line distance ÷ ~22 km/h urban speed; clamped to a sane floor.
const etaMinutes = computed(() => {
  const d = props.delivery;
  if (!d || d.status !== 'picked_up') return null;
  // Prefer the server's route ETA (real road time when a routing engine is on);
  // fall back to the straight-line estimate.
  const serverEta = Number(d.eta_minutes);
  if (Number.isFinite(serverEta) && serverEta > 0) return Math.max(1, Math.round(serverEta));
  const km = haversineKm(d.driver?.lat, d.driver?.lng, d.delivery_lat, d.delivery_lng);
  if (km == null) return null;
  return Math.max(3, Math.round((km / 22) * 60));
});

const hasDriverPos = computed(
  () => props.delivery?.driver?.lat != null && props.delivery?.driver?.lng != null,
);

const statusLabel = computed(() => {
  const s = props.delivery?.status;
  if (!s) return '';
  const bt = props.delivery?.business_type;
  if (s === 'at_restaurant') return t(pickupLabelKey(bt, 'at'));
  return t(`deliveryTracker.status_${s}`);
});

const ratingText = computed(() => {
  const r = props.delivery?.driver?.rating;
  if (r == null) return '';
  const n = props.delivery?.driver?.rating_count || 0;
  return n > 0 ? `${r} (${n})` : `${r}`;
});

// Position freshness (recomputed each poll, when the parent passes a fresh delivery object).
const _positionMs = computed(() => {
  const ts = props.delivery?.driver?.position_updated_at;
  if (!ts) return null;
  const t = new Date(ts).getTime();
  return Number.isNaN(t) ? null : t;
});
const positionStale = computed(
  () => _positionMs.value != null && Date.now() - _positionMs.value > 3 * 60 * 1000,
);
const positionAgeText = computed(() => {
  if (_positionMs.value == null) return '';
  const mins = Math.max(0, Math.round((Date.now() - _positionMs.value) / 60000));
  return mins <= 0 ? t('deliveryTracker.updatedJustNow') : t('deliveryTracker.updatedAgo', { min: mins });
});

// ── "Still finding a driver" reassurance while searching ─────────────────────────
// A self-driven clock (the parent poll may be slow) so the elapsed time keeps
// ticking and a gentle banner appears once the search runs long. Presentational
// only — dispatch keeps trying regardless.
const isSearching = computed(() => props.delivery?.status === 'searching');
// Terminal job with no driver attached: the body must agree with the "Cancelled" /
// "Delivery failed" pill instead of still claiming we're looking for a driver.
const endedWithoutDriverText = computed(() => {
  const d = props.delivery;
  if (!d || d.driver) return '';
  if (d.status === 'cancelled') return t('deliveryTracker.endedCancelled');
  if (d.status === 'failed') return t('deliveryTracker.endedFailed');
  return '';
});
const nowMs = ref(Date.now());
const searchStartedMs = ref(null);
let _searchTimer = null;

watch(
  isSearching,
  (searching) => {
    if (searching) {
      if (searchStartedMs.value == null) searchStartedMs.value = Date.now();
      nowMs.value = Date.now();
      if (!_searchTimer) _searchTimer = setInterval(() => { nowMs.value = Date.now(); }, 15_000);
    } else {
      searchStartedMs.value = null;
      if (_searchTimer) { clearInterval(_searchTimer); _searchTimer = null; }
    }
  },
  { immediate: true },
);

const searchElapsedMin = computed(() => {
  if (!isSearching.value || searchStartedMs.value == null) return 0;
  return Math.max(0, Math.floor((nowMs.value - searchStartedMs.value) / 60000));
});
const searchElapsedText = computed(() =>
  searchElapsedMin.value >= 1 ? t('deliveryTracker.searchElapsed', { min: searchElapsedMin.value }) : '',
);
// Escalate to a reassurance banner after a couple of minutes of searching.
const searchTakingLong = computed(() => searchElapsedMin.value >= 2);

// ── Rate your driver (after delivery) ───────────────────────────────────────────
const ratingScore = ref(0);
const ratingNote = ref('');
const submittingRating = ref(false);
const justRated = ref(false);

const alreadyRated = computed(() => props.delivery?.ratings?.customer_driver_rating != null);
const ratingDone = computed(() => justRated.value || alreadyRated.value);
const showRating = computed(() => props.delivery?.status === 'delivered' && !ratingDone.value);

// Map backend rating-rejection codes to distinct, localized messages instead
// of silently swallowing the error (B5) — already_rated is the new B14 gate;
// not_order_owner covers the ownership check on the same endpoint.
const trackerRatingErrorMessage = (err) => {
  const code = err?.response?.data?.code;
  if (code === 'already_rated') return t('deliveryTracker.rateErrorAlreadyRated');
  if (code === 'not_order_owner') return t('deliveryTracker.rateErrorNotOwner');
  return t('deliveryTracker.rateError');
};

const submitRating = async () => {
  if (!ratingScore.value || submittingRating.value) return;
  const d = props.delivery;
  if (!d?.order_number || !d?.restaurant_slug) return;
  submittingRating.value = true;
  try {
    await api.post(
      `/marketplace/track/${d.order_number}/rate/`,
      { role: 'customer', score: ratingScore.value, note: ratingNote.value },
      { params: { restaurant: d.restaurant_slug } },
    );
    justRated.value = true;
  } catch (err) {
    // leave the form open so the customer can retry
    toast.show(trackerRatingErrorMessage(err), 'error');
  } finally {
    submittingRating.value = false;
  }
};

// ── Live driver map (Leaflet, lazy-loaded) ──────────────────────────────────────
const mapEl = ref(null);
let _map = null, _driverMarker = null, _destMarker = null, _pickupMarker = null, _routeLine = null, _leaflet = null;

// Inline divIcon HTML helpers — no external image deps.
const _driverIconHtml = () =>
  `<div style="width:28px;height:28px;border-radius:50%;background:#34d399;border:2px solid #fff;display:flex;align-items:center;justify-content:center;box-shadow:0 2px 6px rgba(0,0,0,.5)"><svg viewBox="0 0 16 16" fill="#fff" style="width:14px;height:14px"><path d="M10.5 5.5H13l1.5 3H15v2h-1a1.5 1.5 0 0 1-3 0H5a1.5 1.5 0 0 1-3 0H1V7l2-1.5h7.5zm-1 1H4L2.5 7.5V9h.56A1.5 1.5 0 0 1 5 8.5a1.5 1.5 0 0 1 1.5 1.5h3A1.5 1.5 0 0 1 11 8.5a1.5 1.5 0 0 1 1.5 1.5h1V9h-.5L11.5 7H9.5v-.5z"/></svg></div>`;
const _pickupIconHtml = () =>
  `<div style="width:26px;height:26px;border-radius:50%;background:#f59e0b;border:2px solid #fff;display:flex;align-items:center;justify-content:center;box-shadow:0 2px 6px rgba(0,0,0,.5)"><svg viewBox="0 0 16 16" fill="#fff" style="width:13px;height:13px"><path d="M8 1a4.5 4.5 0 0 0-4.5 4.5c0 3.375 4.5 9.5 4.5 9.5s4.5-6.125 4.5-9.5A4.5 4.5 0 0 0 8 1zm0 6a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3z"/></svg></div>`;
const _destIconHtml = () =>
  `<div style="width:22px;height:22px;border-radius:50%;background:#6366f1;border:2px solid #fff;display:flex;align-items:center;justify-content:center;box-shadow:0 2px 5px rgba(0,0,0,.4)"><svg viewBox="0 0 16 16" fill="#fff" style="width:11px;height:11px"><path d="M8 1a4.5 4.5 0 0 0-4.5 4.5c0 3.375 4.5 9.5 4.5 9.5s4.5-6.125 4.5-9.5A4.5 4.5 0 0 0 8 1zm0 6a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3z"/></svg></div>`;

const ensureLeaflet = async () => {
  if (_leaflet) return _leaflet;
  const [{ default: L }, m2x, m, shadow] = await Promise.all([
    import('leaflet'),
    import('leaflet/dist/images/marker-icon-2x.png'),
    import('leaflet/dist/images/marker-icon.png'),
    import('leaflet/dist/images/marker-shadow.png'),
  ]);
  await import('leaflet/dist/leaflet.css');
  delete L.Icon.Default.prototype._getIconUrl;
  L.Icon.Default.mergeOptions({ iconRetinaUrl: m2x.default, iconUrl: m.default, shadowUrl: shadow.default });
  _leaflet = L;
  return L;
};

const renderMap = async () => {
  const d = props.delivery?.driver;
  if (!d || d.lat == null || d.lng == null || !mapEl.value) return;
  const L = await ensureLeaflet();
  const driverPos = [Number(d.lat), Number(d.lng)];
  // Distinct divIcons: driver (green truck), pickup (amber pin), dest (indigo pin).
  const _mkIcon = (html) => L.divIcon({ html, className: '', iconSize: null, iconAnchor: [14, 14] });
  if (!_map) {
    _map = L.map(mapEl.value, { zoomControl: false, attributionControl: false }).setView(driverPos, 14);
    addTileLayer(L, _map);
  }
  if (!_driverMarker) {
    _driverMarker = L.marker(driverPos, { icon: _mkIcon(_driverIconHtml()) }).addTo(_map);
    if (_driverMarker.bindPopup) _driverMarker.bindPopup(t('deliveryTracker.title'));
  } else {
    _driverMarker.setLatLng(driverPos);
  }

  // Pickup (restaurant) marker — shown when pickup coords are available on the job.
  const pickupLat = props.delivery?.pickup_lat, pickupLng = props.delivery?.pickup_lng;
  const points = [driverPos];
  if (pickupLat != null && pickupLng != null) {
    const pickupPos = [Number(pickupLat), Number(pickupLng)];
    if (!_pickupMarker) {
      _pickupMarker = L.marker(pickupPos, { icon: _mkIcon(_pickupIconHtml()) }).addTo(_map);
      if (_pickupMarker.bindPopup) _pickupMarker.bindPopup(t('deliveryTracker.from'));
    } else {
      _pickupMarker.setLatLng(pickupPos);
    }
    points.push(pickupPos);
  } else if (_pickupMarker) {
    _map.removeLayer(_pickupMarker);
    _pickupMarker = null;
  }

  const destLat = props.delivery?.delivery_lat, destLng = props.delivery?.delivery_lng;
  if (destLat != null && destLng != null) {
    const destPos = [Number(destLat), Number(destLng)];
    if (!_destMarker) _destMarker = L.marker(destPos, { icon: _mkIcon(_destIconHtml()) }).addTo(_map);
    else _destMarker.setLatLng(destPos);
    points.push(destPos);
  } else if (_destMarker) {
    _map.removeLayer(_destMarker);
    _destMarker = null;
  }
  // Route line: the real street route from the server (OSRM) when present, else a
  // straight line driver → destination. This is the "short road to the point".
  const serverRoute = Array.isArray(props.delivery?.route) ? props.delivery.route : null;
  let linePts = null;
  if (serverRoute && serverRoute.length >= 2) {
    linePts = serverRoute
      .map((p) => [Number(p[0]), Number(p[1])])
      .filter((p) => Number.isFinite(p[0]) && Number.isFinite(p[1]));
  } else if (points.length > 1) {
    linePts = points;
  }
  if (linePts && linePts.length >= 2) {
    if (!_routeLine) _routeLine = L.polyline(linePts, { color: '#34d399', weight: 4, opacity: 0.75 }).addTo(_map);
    else _routeLine.setLatLngs(linePts);
  } else if (_routeLine) {
    _map.removeLayer(_routeLine);
    _routeLine = null;
  }
  const boundsPts = (linePts && linePts.length >= 2) ? linePts : points;
  if (boundsPts.length > 1) _map.fitBounds(boundsPts, { padding: [30, 30], maxZoom: 16 });
  else _map.setView(driverPos, 14);
  setTimeout(() => _map && _map.invalidateSize(), 0); // container just became visible
};

// Re-render whenever the driver position changes (poll-driven).
watch(
  () => [props.delivery?.driver?.lat, props.delivery?.driver?.lng],
  () => {
    if (hasDriverPos.value) nextTick(renderMap);
  },
  { immediate: true },
);

// The watch's immediate run fires before the DOM ref exists (renderMap bails when
// mapEl is null). Render once after mount so the map appears even if the driver
// position doesn't change afterwards (e.g. the owner opening the tracking modal).
onMounted(() => {
  if (hasDriverPos.value) nextTick(renderMap);
});

onBeforeUnmount(() => {
  if (_searchTimer) { clearInterval(_searchTimer); _searchTimer = null; }
  if (_map) {
    _map.remove();
    _map = null;
    _driverMarker = null;
    _pickupMarker = null;
    _destMarker = null;
    _routeLine = null;
  }
});
</script>
