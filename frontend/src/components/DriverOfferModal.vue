<!--
  DriverOfferModal — full-screen exclusive-offer takeover (Uber Driver / DoorDash
  Dasher parity). When a delivery job is exclusively offered to THIS driver, the
  app must make it unmissable: it takes over the screen, plays a chime + fires a
  haptic buzz, and shows a shrinking countdown ring bound to the offer's deadline.

  Purely additive overlay. It does NOT own any data: the parent (DriverPage) feeds
  it the offer object and the live remaining seconds, and listens for accept/pass —
  reusing the existing accept(id) / decline(id) handlers. The inline pending list
  stays as the fallback for open-pool (non-exclusive) offers.
-->
<template>
  <Teleport to="body">
    <div
      v-if="offer"
      ref="dialogRef"
      class="fixed inset-0 z-[3000] flex flex-col items-center gap-6 overflow-y-auto bg-slate-950/97 px-5 py-8 backdrop-blur-md safe-b" style="--safe-b-pad: 2rem"
      role="dialog"
      aria-modal="true"
      :aria-label="t('driverOffer.title')"
    >
      <!-- Header: new-offer banner -->
      <div class="w-full max-w-md text-center space-y-1.5">
        <p class="ui-kicker text-emerald-300">{{ t('driverOffer.newOffer') }}</p>
        <h2 class="ui-display text-2xl font-bold text-white">{{ t('driverOffer.title') }}</h2>
      </div>

      <!-- Countdown ring + payout in the centre -->
      <div class="flex flex-1 flex-col items-center justify-center gap-5">
        <div class="relative flex h-44 w-44 items-center justify-center">
          <svg viewBox="0 0 120 120" class="h-44 w-44 -rotate-90" aria-hidden="true">
            <circle
              cx="60" cy="60" :r="RADIUS"
              fill="none" stroke="currentColor" stroke-width="8"
              class="text-slate-700/60"
            />
            <circle
              cx="60" cy="60" :r="RADIUS"
              fill="none" stroke="currentColor" stroke-width="8" stroke-linecap="round"
              :stroke-dasharray="CIRCUMFERENCE"
              :stroke-dashoffset="dashOffset"
              :class="ringColorClass"
              style="transition: stroke-dashoffset 0.95s linear, stroke 0.3s"
            />
          </svg>
          <div class="absolute inset-0 flex flex-col items-center justify-center">
            <span class="text-4xl font-bold tabular-nums" :class="secondsLeft <= 5 ? 'text-red-300' : 'text-white'">
              {{ secondsLeft }}
            </span>
            <span class="text-[11px] uppercase tracking-wider text-slate-400">{{ t('driverOffer.secondsUnit') }}</span>
          </div>
        </div>

        <!-- Payout — the number that decides the tap -->
        <p class="text-3xl font-bold tabular-nums text-emerald-300">{{ fmtMoney(amounts.effectivePayout !== null ? amounts.effectivePayout.toFixed(2) : offer.driver_payout) }}</p>

        <!-- Route mini-map: amber pickup → emerald dropoff, straight-line fitBounds -->
        <div
          v-if="hasCoords && !lowBandwidth"
          ref="miniMapEl"
          class="w-full rounded-2xl overflow-hidden border border-slate-700/60"
          style="height: 160px"
          aria-hidden="true"
        />

        <!-- Offer meta chips -->
        <div class="flex flex-wrap items-center justify-center gap-2 text-xs text-slate-300">
          <span v-if="offer.restaurant_name" class="font-semibold text-slate-100">{{ offer.restaurant_name }}</span>
          <span
            v-if="offer.distance_to_pickup_km != null"
            class="inline-flex items-center gap-1 rounded-full bg-sky-500/15 px-2.5 py-0.5 font-semibold text-sky-300"
          >
            <AppIcon name="location" class="h-3 w-3" aria-hidden="true" />{{ t('driver.toPickupKm', { km: offer.distance_to_pickup_km }) }}
          </span>
          <span v-if="offer.distance_km != null" class="inline-flex items-center gap-1">
            <AppIcon name="location" class="h-3 w-3" aria-hidden="true" />{{ t('driver.distanceKm', { km: offer.distance_km }) }}
          </span>
          <span v-if="offer.items_count">{{ offer.items_count === 1 ? t('driver.itemsCount_one', { n: offer.items_count }) : t('driver.itemsCount_other', { n: offer.items_count }) }}</span>
        </div>

        <!-- Wave D-C: pickup + drop-off untruncated, landmark, duration -->
        <div class="w-full max-w-md space-y-1.5 text-start">
          <p v-if="offer.pickup_address" class="text-sm text-amber-200">
            <span class="text-[11px] uppercase tracking-wider text-slate-500">{{ t('driver.pickupAddress') }} · </span>{{ offer.pickup_address }}
          </p>
          <p v-if="offer.delivery_address" class="text-sm text-slate-100">
            <span class="text-[11px] uppercase tracking-wider text-slate-500">{{ t('driver.dropoffAddress') }} · </span>{{ offer.delivery_address }}
            <span v-if="offer.dropoff_landmark" class="block text-xs text-slate-400">{{ t('driver.landmarkLabel') }}: {{ offer.dropoff_landmark }}</span>
          </p>
          <p v-if="offer.estimated_duration_minutes" class="text-xs font-semibold text-slate-300">{{ t('driver.durationEstimate', { minutes: offer.estimated_duration_minutes }) }}</p>
        </div>
        <!-- Fee breakdown: delivery fee / tip / platform cut / your payout -->
        <dl v-if="feeRows.length" class="w-full max-w-md space-y-1 rounded-2xl border border-slate-700/60 bg-slate-900/60 px-4 py-3" data-testid="offer-fee-breakdown">
          <div v-for="row in feeRows" :key="row.key" class="flex items-center justify-between text-sm" :class="row.key === 'feeYourPayout' ? 'font-bold text-emerald-300' : 'text-slate-300'">
            <dt>{{ t(`driver.${row.key}`) }}</dt>
            <dd class="tabular-nums">{{ fmtMoney(row.amount) }}</dd>
          </div>
        </dl>

        <!-- Wave D-D stacked offer: both jobs + combined payout,
             per-job payout preserved -->
        <div
          v-if="stacked"
          class="w-full max-w-md space-y-1 rounded-2xl border border-sky-500/40 bg-sky-900/20 px-4 py-3"
          data-testid="offer-stacked"
        >
          <p class="text-xs font-bold uppercase tracking-wider text-sky-300">
            {{ t('driver.stackedOfferTitle') }}
          </p>
          <div
            v-for="row in stacked.rows"
            :key="row.id"
            class="flex items-center justify-between text-sm"
            :class="row.isCandidate ? 'font-bold text-white' : 'text-slate-300'"
          >
            <span>
              {{ row.restaurantName || ('#' + row.orderNumber) }}
              <span v-if="row.isCandidate" class="text-sky-300">· {{ t('driver.stackedNewJob') }}</span>
              <span v-if="row.sameRestaurant" class="text-emerald-300">· {{ t('driver.stackedSameRestaurant') }}</span>
            </span>
            <span class="tabular-nums">{{ fmtMoney(row.payout) }}</span>
          </div>
          <div class="flex items-center justify-between border-t border-sky-500/30 pt-1 text-sm font-bold text-emerald-300">
            <span>{{ t('driver.stackedTotalPayout') }}</span>
            <span class="tabular-nums">{{ fmtMoney(stacked.totalPayout) }}</span>
          </div>
        </div>

        <!-- COD vs prepaid -->
        <span
          v-if="paymentType === 'cash'"
          class="rounded-full bg-amber-500/15 px-3 py-1 text-sm font-bold text-amber-200"
        ><span aria-hidden="true">💵</span> {{ t('driver.cashShort', { amount: fmtMoney(amounts.amountDue !== null ? amounts.amountDue.toFixed(2) : offer.order_total) }) }}</span>
        <span
          v-else-if="paymentType === 'prepaid'"
          class="rounded-full bg-emerald-500/12 px-3 py-1 text-sm font-bold text-emerald-200"
        ><span aria-hidden="true">💳</span> {{ t('driver.prepaidShort') }}</span>
      </div>

      <!-- Actions: big full-width Accept, small Pass -->
      <!-- The one-time enable-sound prompt has moved to toggleOnline() in DriverPage
           so this modal shows only the core decision: Accept or Pass. -->
      <div class="w-full max-w-md space-y-3">
        <!-- Accept/pass error — rendered INSIDE the opaque overlay (role="alert")
             right above the actions, so a failed accept/decline is visible where
             the driver is looking instead of stranded on the page banner behind
             this full-screen takeover. Mirrors DriverPageActiveJob's error region. -->
        <div v-if="error" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
          <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
          <p class="flex-1 text-sm text-red-300">{{ error }}</p>
        </div>
        <button
          class="ui-btn-primary w-full rounded-2xl py-4 text-lg font-bold shadow-lg shadow-emerald-900/40 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400"
          style="min-height: 64px"
          :disabled="busy"
          :aria-busy="busy"
          @click="$emit('accept', offer.id)"
        >
          <span v-if="busy" class="inline-block h-5 w-5 me-2 align-middle animate-spin rounded-full border-2 border-current border-t-transparent" aria-hidden="true" />{{ t('driverOffer.accept') }}
        </button>
        <button
          class="ui-touch-target w-full rounded-xl py-3 text-sm text-slate-400 hover:text-slate-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-400"
          style="min-height: 48px"
          :disabled="busy"
          @click="$emit('pass', offer.id)"
        >
          {{ t('driverOffer.pass') }}
        </button>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, nextTick, ref, watch, onBeforeUnmount } from 'vue';
import AppIcon from './AppIcon.vue';
import { useI18n } from '../composables/useI18n';
import { offerFeeRows, offerPaymentType } from '../lib/deliveryWaveDc';
import { offerAmounts } from '../lib/dailyReadiness';
import { stackedOfferSummary } from '../lib/deliveryWaveDd';

const props = defineProps({
  // The exclusively-offered delivery job, or null when there's nothing to show.
  offer: { type: Object, default: null },
  // Live remaining seconds for the offer (parent drives this off its shared clock).
  secondsLeft: { type: Number, default: 0 },
  // Total offer window in seconds — sizes the ring's "full" state.
  totalSeconds: { type: Number, default: 30 },
  // Disables the action buttons while an accept/pass request is in flight.
  busy: { type: Boolean, default: false },
  // Accept/pass error message (parent-owned errorMsg). Rendered INSIDE this
  // opaque full-screen overlay so a failed accept/decline is visible to the
  // driver instead of hidden behind the takeover on the page-level banner.
  error: { type: String, default: '' },
  // Per-locale currency formatter from the parent (keeps one source of truth).
  fmtMoney: { type: Function, default: (v) => String(v ?? '') },
  // Wave D-C low-bandwidth: skip the tile map entirely.
  lowBandwidth: { type: Boolean, default: false },
  // Wave D-D: jobs already held — a stacked offer shows both.
  activeJobs: { type: Array, default: () => [] },
});

const feeRows = computed(() => offerFeeRows(props.offer));
// Net COD due + effective (min-floored) payout (BE contract 7).
const amounts = computed(() => offerAmounts(props.offer));
const paymentType = computed(() => offerPaymentType(props.offer));
const stacked = computed(() => stackedOfferSummary(props.activeJobs, props.offer));

const { t } = useI18n();
// Emits are consumed via $emit in the template; no local `emit` binding needed
// (Escape no longer programmatically passes, which was the only script-side use).
defineEmits(['accept', 'pass']);

const dialogRef = ref(null);

const FOCUSABLE = [
  'button:not([disabled])', 'a[href]',
  'input:not([disabled])', 'select:not([disabled])', 'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(', ');

const trapFocus = (e) => {
  if (!dialogRef.value) return;
  // Escape is intentionally inert: a stray Escape must NOT pass (decline) a
  // time-critical exclusive offer — passing is only via the explicit Pass control.
  if (e.key !== 'Tab') return;
  const focusable = Array.from(dialogRef.value.querySelectorAll(FOCUSABLE));
  if (!focusable.length) return;
  const first = focusable[0];
  const last  = focusable[focusable.length - 1];
  if (e.shiftKey) {
    if (document.activeElement === first) { e.preventDefault(); last.focus(); }
  } else {
    if (document.activeElement === last)  { e.preventDefault(); first.focus(); }
  }
};

let _prevFocus = null;
watch(
  () => props.offer?.id,
  async (id) => {
    if (id != null) {
      _prevFocus = document.activeElement;
      await nextTick();
      const focusable = dialogRef.value?.querySelectorAll(FOCUSABLE);
      focusable?.[0]?.focus();
      document.addEventListener('keydown', trapFocus);
    } else {
      document.removeEventListener('keydown', trapFocus);
      _prevFocus?.focus();
      _prevFocus = null;
    }
  },
);

onBeforeUnmount(() => document.removeEventListener('keydown', trapFocus));

const RADIUS = 52;
const CIRCUMFERENCE = 2 * Math.PI * RADIUS;

// Fraction of the window remaining (0..1) → ring fill. Guard against a zero/short
// window so the ring is full at the start rather than NaN.
const fraction = computed(() => {
  const total = props.totalSeconds > 0 ? props.totalSeconds : 30;
  return Math.max(0, Math.min(1, props.secondsLeft / total));
});
const dashOffset = computed(() => CIRCUMFERENCE * (1 - fraction.value));

const ringColorClass = computed(() => {
  if (props.secondsLeft <= 5) return 'text-red-400';
  if (props.secondsLeft <= 10) return 'text-amber-400';
  return 'text-emerald-400';
});

// ── Route mini-map ───────────────────────────────────────────────────────────
// Lazy-loaded Leaflet — only fetches the bundle the first time an offer with
// coordinates arrives. Mirrors the ensureLeaflet pattern from SendPackagePage.
const miniMapEl = ref(null);
let _leaflet = null;
let _miniMap = null;

const hasCoords = computed(() =>
  props.offer?.pickup_lat != null && props.offer?.pickup_lng != null &&
  props.offer?.delivery_lat != null && props.offer?.delivery_lng != null,
);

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
  L.Icon.Default.mergeOptions({
    iconRetinaUrl: m2x.default,
    iconUrl: m.default,
    shadowUrl: shadow.default,
  });
  _leaflet = L;
  return L;
};

const destroyMiniMap = () => {
  if (_miniMap) {
    try { _miniMap.remove(); } catch { /* ignore */ }
    _miniMap = null;
  }
};

const buildMiniMap = async () => {
  if (props.lowBandwidth || !miniMapEl.value || !hasCoords.value) return;
  const { pickup_lat: plat, pickup_lng: plng, delivery_lat: dlat, delivery_lng: dlng } = props.offer;
  try {
    const L = await ensureLeaflet();
    if (!miniMapEl.value) return; // modal may have closed during async init
    destroyMiniMap();
    _miniMap = L.map(miniMapEl.value, {
      zoomControl: false, attributionControl: false,
      dragging: false, scrollWheelZoom: false, doubleClickZoom: false, touchZoom: false,
    });
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', { maxZoom: 18 }).addTo(_miniMap);

    // Amber pickup pin
    const amberIcon = L.divIcon({
      className: '',
      html: '<div style="width:12px;height:12px;border-radius:50%;background:#f59e0b;border:2px solid #fef3c7;box-shadow:0 0 0 1px rgba(0,0,0,.3)"></div>',
      iconSize: [12, 12],
      iconAnchor: [6, 6],
    });
    // Emerald dropoff pin
    const emeraldIcon = L.divIcon({
      className: '',
      html: '<div style="width:12px;height:12px;border-radius:50%;background:#10b981;border:2px solid #d1fae5;box-shadow:0 0 0 1px rgba(0,0,0,.3)"></div>',
      iconSize: [12, 12],
      iconAnchor: [6, 6],
    });

    L.marker([plat, plng], { icon: amberIcon }).addTo(_miniMap);
    L.marker([dlat, dlng], { icon: emeraldIcon }).addTo(_miniMap);
    _miniMap.fitBounds([[plat, plng], [dlat, dlng]], { padding: [24, 24], maxZoom: 15 });
  } catch { /* Leaflet load failure is non-fatal — map just doesn't render */ }
};

// Rebuild the map whenever a new offer arrives (different id or non-null → null transition).
watch(
  () => props.offer?.id,
  async (id) => {
    if (id != null && hasCoords.value) {
      await nextTick(); // let Vue render the map div first
      buildMiniMap();
    } else {
      destroyMiniMap();
    }
  },
);

// ── Sound + haptic ──────────────────────────────────────────────────────────
// Autoplay is blocked until a user gesture, so the chime is gated behind a
// one-time "enable sound" tap (persisted). The haptic buzz needs no gesture.
const SOUND_KEY = 'kepoli.driver.offerSound';
const soundEnabled = ref(false);
try { soundEnabled.value = localStorage.getItem(SOUND_KEY) === '1'; } catch (e) { void e; }

let audioCtx = null;
const playChime = () => {
  if (!soundEnabled.value) return;
  try {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    if (!audioCtx) audioCtx = new AC();
    if (audioCtx.state === 'suspended') audioCtx.resume().catch(() => {});
    // Two short rising beeps — an attention chime, not a long tone.
    [0, 0.18].forEach((startAt, i) => {
      const osc = audioCtx.createOscillator();
      const gain = audioCtx.createGain();
      osc.type = 'sine';
      osc.frequency.value = i === 0 ? 880 : 1175;
      const t0 = audioCtx.currentTime + startAt;
      gain.gain.setValueAtTime(0.0001, t0);
      gain.gain.exponentialRampToValueAtTime(0.25, t0 + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, t0 + 0.14);
      osc.connect(gain).connect(audioCtx.destination);
      osc.start(t0);
      osc.stop(t0 + 0.16);
    });
  } catch (e) { void e; }
};

const buzz = () => {
  try { navigator.vibrate?.([200, 100, 200]); } catch (e) { void e; }
};

const enableSound = () => {
  soundEnabled.value = true;
  try { localStorage.setItem(SOUND_KEY, '1'); } catch (e) { void e; }
  playChime(); // confirm it works (and unlock the audio context within the gesture)
};

// Expose so the parent (DriverPage) can call enableSound() during toggleOnline()
// — a user-gesture context that unlocks the AudioContext before any offer arrives.
defineExpose({ enableSound, soundEnabled });

// Fire the alert each time a NEW offer takes over the screen (id changes).
watch(
  () => props.offer?.id,
  (id, prev) => {
    if (id != null && id !== prev) {
      buzz();
      playChime();
    }
  },
);

onBeforeUnmount(() => {
  try { audioCtx?.close?.(); } catch (e) { void e; }
  destroyMiniMap();
});
</script>
