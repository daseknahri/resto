<template>
  <!-- ── Order summary breakdown ── -->
  <div class="border-t border-slate-800/50 pt-3 space-y-2 text-xs">
    <!-- Show the subtotal whenever it differs from the grand total (a delivery
         fee, tip, promo, or loyalty discount is applied) so the total always reconciles.
         Mirrors orderGrandTotal in Cart.vue, which only adds the delivery fee for
         delivery orders. Hidden only when subtotal == total. -->
    <div
      v-if="(fulfillmentType === 'delivery' && deliveryFeeAmount > 0) || tipAmount > 0 || loyaltyDiscount > 0 || promoDiscount > 0"
      class="flex items-center justify-between text-slate-400"
    >
      <span>{{ t('cartPage.subtotal') }}</span>
      <span class="tabular-nums font-medium">{{ formatPrice(subtotal) }}</span>
    </div>
    <div v-if="promoDiscount > 0" class="flex items-center justify-between text-emerald-300">
      <span>
        {{ t('cartPage.promoDiscount') }}
        <span v-if="promoLabel" class="text-[11px] text-slate-500">· {{ promoLabel }}</span>
      </span>
      <span class="tabular-nums font-semibold">-{{ formatPrice(promoDiscount) }}</span>
    </div>
    <div v-if="loyaltyDiscount > 0" class="flex items-center justify-between text-amber-300">
      <span>{{ t('cartPage.loyaltyDiscount') }}</span>
      <span class="tabular-nums font-semibold">-{{ formatPrice(loyaltyDiscount) }}</span>
    </div>
    <div v-if="fulfillmentType === 'delivery' && deliveryFeeAmount > 0" class="flex items-center justify-between text-slate-300">
      <span>
        {{ t('cartPage.deliveryFee') }}
        <span v-if="deliveryFeeIsDistance" class="text-[11px] text-slate-500">· {{ deliveryDistanceKm }} km</span>
      </span>
      <span class="tabular-nums font-medium">{{ formatPrice(deliveryFeeAmount) }}</span>
    </div>
    <div v-if="fulfillmentType === 'delivery' && deliveryFeePending" class="flex items-center justify-between text-slate-400">
      <span>{{ t('cartPage.deliveryFee') }}</span>
      <span class="text-[11px]">{{ t('cartPage.deliveryFeeByDistanceShort') }}</span>
    </div>
    <div v-else-if="fulfillmentType === 'delivery' && !deliveryOutOfRange && deliveryFeeAmount === 0" class="flex items-center justify-between text-emerald-400">
      <span>{{ t('cartPage.deliveryFee') }}</span>
      <span class="font-semibold">{{ t('cartPage.free') }}</span>
    </div>
    <div v-if="tipAmount > 0" class="flex items-center justify-between text-[var(--color-secondary)]/75">
      <span>{{ t('cartPage.tipLabel') }}</span>
      <span class="tabular-nums font-medium">+{{ formatPrice(tipAmount) }}</span>
    </div>
    <div v-if="walletApplied && walletDeduction > 0" class="flex items-center justify-between text-emerald-400">
      <span>{{ t('cartPage.payWithCredits') }}</span>
      <span class="tabular-nums font-semibold">-{{ formatPrice(walletDeduction) }}</span>
    </div>
    <div class="flex items-center justify-between pt-2 border-t border-slate-700/50">
      <span class="text-sm font-bold text-slate-200 tracking-tight">{{ t('cartPage.total') }}</span>
      <span class="text-xl font-bold tabular-nums text-[var(--color-secondary)]">{{ formatPrice(grandTotal) }}</span>
    </div>
    <!-- Pre-order ETA: a time estimate shown BEFORE the customer pays -->
    <!-- While closed: hidden for an immediate order, relabelled as prep duration for a scheduled order (R11-03). -->
    <div
      v-if="checkoutEta && !deliveryOutOfRange && (isOpen || isScheduled)"
      class="flex items-center gap-1.5 pt-1 text-sky-300"
    >
      <AppIcon name="clock" class="h-3.5 w-3.5 shrink-0" />
      <span class="font-medium">
        {{ !isOpen
          ? t('menu.prepTakes', { min: checkoutEta.min, max: checkoutEta.max })
          : checkoutEta.type === 'delivery'
            ? t('cartPage.etaDelivery', { min: checkoutEta.min, max: checkoutEta.max })
            : t('menu.etaReadyIn', { min: checkoutEta.min, max: checkoutEta.max }) }}
      </span>
    </div>
  </div>
</template>

<script setup>
// Order-summary breakdown of Cart.vue's checkout panel, extracted as a standalone
// presentational child (RISK FE-2). DISPLAY ONLY: it renders the subtotal / promo
// discount / loyalty discount / delivery-fee (distance/pending/free/flat) / tip / wallet-credit rows,
// the grand total, and the pre-order ETA. It computes NOTHING and mutates NOTHING —
// every pricing value is computed in the parent (Cart.vue owns the whole pricing +
// place-order flow) and passed in as a prop; `formatPrice` is a function prop so
// currency formatting stays single-sourced. No payment, no order placement here.
import AppIcon from './AppIcon.vue';
import { useI18n } from '../composables/useI18n';

const { t } = useI18n();

defineProps({
  /** 'delivery' | 'pickup' | 'table' — gates the delivery-fee rows. */
  fulfillmentType: { type: String, default: '' },
  /** Cart subtotal (cart.total) — shown when a delivery fee applies. */
  subtotal: { type: [Number, String], default: 0 },
  /** Delivery fee amount (0 = free). */
  deliveryFeeAmount: { type: Number, default: 0 },
  /** Whether the delivery fee is distance-based (shows the km hint). */
  deliveryFeeIsDistance: { type: Boolean, default: false },
  /** Delivery distance in km (for the distance hint). */
  deliveryDistanceKm: { type: [Number, String], default: 0 },
  /** Whether the delivery fee is still pending (distance not yet known). */
  deliveryFeePending: { type: Boolean, default: false },
  /** Whether the delivery address is out of range. */
  deliveryOutOfRange: { type: Boolean, default: false },
  /** Promo discount applied — the typed code's, else the auto-applied promotion's (0 = none). */
  promoDiscount: { type: Number, default: 0 },
  /** Applied promo's name/label, shown beside the promo discount row. */
  promoLabel: { type: String, default: '' },
  /** Loyalty discount applied (0 = none). */
  loyaltyDiscount: { type: Number, default: 0 },
  /** Tip amount (0 = none). */
  tipAmount: { type: Number, default: 0 },
  /** Whether wallet credit is being applied. */
  walletApplied: { type: Boolean, default: false },
  /** Wallet credit deducted from the total. */
  walletDeduction: { type: Number, default: 0 },
  /** The grand total to charge (orderGrandTotal). */
  grandTotal: { type: [Number, String], default: 0 },
  /** Pre-order ETA ({ type, min, max }) or null. */
  checkoutEta: { type: Object, default: null },
  /** Whether the restaurant is open now (isRestaurantOpenNow). The ETA chip hides
   *  while closed for an immediate order (R11-03). Defaults true so mounts that
   *  do not pass it keep the old behaviour. */
  isOpen: { type: Boolean, default: true },
  /** Whether the order is scheduled for later. While closed, a scheduled order
   *  still shows the chip, relabelled as a prep duration (R11-03). */
  isScheduled: { type: Boolean, default: false },
  /** Currency formatter (amount) => string, owned by the parent. */
  formatPrice: { type: Function, required: true },
});
</script>
