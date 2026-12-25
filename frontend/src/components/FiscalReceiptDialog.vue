<template>
  <Teleport to="body">
    <Transition name="ui-fade">
      <div
        v-if="order"
        class="fixed inset-0 z-[2100] flex items-end justify-center bg-black/60 px-4 pb-4 backdrop-blur-sm sm:items-center sm:pb-0"
        @click.self="close"
      >
        <div
          ref="dialogRef"
          role="dialog"
          aria-modal="true"
          aria-labelledby="fiscal-receipt-title"
          class="ui-panel max-h-[90dvh] w-full max-w-md space-y-4 overflow-y-auto p-5 sm:p-6"
        >
          <div class="flex items-start justify-between gap-3">
            <div class="min-w-0">
              <p class="ui-kicker">{{ t("thermal.invoice") }}</p>
              <h2 id="fiscal-receipt-title" class="mt-0.5 text-base font-bold leading-tight text-white">
                {{ receipt ? `${t("thermal.invoice")} N° ${receipt.display_number}` : t("thermal.issueInvoice") }}
              </h2>
              <p class="ui-subtle mt-0.5 text-xs">{{ t("thermal.invoiceHint") }}</p>
            </div>
            <button
              class="ui-press ui-touch-target flex shrink-0 items-center justify-center rounded-xl border border-slate-700/60 bg-slate-800/50 text-slate-400 transition hover:border-slate-600 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400/60"
              :aria-label="t('common.close')"
              @click="close"
            >
              <AppIcon name="close" class="h-4 w-4" aria-hidden="true" />
            </button>
          </div>

          <div v-if="loading" class="py-6 text-center text-sm text-slate-400" aria-busy="true">
            {{ t("common.loading") }}
          </div>

          <div
            v-else-if="error"
            class="rounded-xl border border-red-500/30 bg-red-500/10 px-3 py-2.5 text-xs text-red-300"
            role="alert"
          >
            {{ error }}
          </div>

          <template v-else-if="receipt">
            <dl class="space-y-1 text-xs text-slate-300">
              <div v-if="receipt.legal_name" class="flex justify-between gap-2">
                <dt class="text-slate-500">{{ t("thermal.legalName") }}</dt>
                <dd class="text-end font-medium">{{ receipt.legal_name }}</dd>
              </div>
              <div v-if="receipt.ice" class="flex justify-between gap-2">
                <dt class="text-slate-500">ICE</dt>
                <dd class="font-mono">{{ receipt.ice }}</dd>
              </div>
              <div v-if="receipt.rc_number" class="flex justify-between gap-2">
                <dt class="text-slate-500">RC</dt>
                <dd class="font-mono">{{ receipt.rc_number }}</dd>
              </div>
              <div v-if="receipt.if_number" class="flex justify-between gap-2">
                <dt class="text-slate-500">IF</dt>
                <dd class="font-mono">{{ receipt.if_number }}</dd>
              </div>
              <div
                v-for="b in tvaRows"
                :key="b.rate"
                class="flex justify-between gap-2"
              >
                <dt class="text-slate-500">{{ receipt.vat_label || "TVA" }} {{ b.rate }}% (HT {{ b.net_ht }})</dt>
                <dd>{{ b.tva_amount }} {{ receipt.currency }}</dd>
              </div>
              <div class="flex justify-between gap-2 border-t border-slate-700/60 pt-1.5 text-sm font-bold text-white">
                <dt>TOTAL TTC</dt>
                <dd>{{ receipt.total_ttc }} {{ receipt.currency }}</dd>
              </div>
            </dl>
            <p v-if="!receipt.ice" class="rounded-xl border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-200">
              {{ t("thermal.missingIceHint") }}
            </p>

            <!-- Paper width: 80mm standard, 58mm Bluetooth printers -->
            <div class="flex items-center gap-2" role="group" :aria-label="t('thermal.paperWidth')">
              <span class="text-xs text-slate-400">{{ t("thermal.paperWidth") }}</span>
              <div class="ui-segmented !w-auto">
                <button
                  v-for="w in [58, 80]"
                  :key="w"
                  type="button"
                  class="ui-segmented-button ui-press ui-touch-target"
                  :data-active="widthMm === w ? 'true' : undefined"
                  :aria-pressed="widthMm === w"
                  @click="chooseWidth(w)"
                >
                  {{ w }}mm
                </button>
              </div>
            </div>

            <div class="grid grid-cols-2 gap-2">
              <button class="ui-btn-primary justify-center" @click="printFiscalReceipt(receipt, widthMm)">
                {{ t("thermal.printReceipt") }}
              </button>
              <button class="ui-btn-outline justify-center" :disabled="pdfBusy" @click="downloadPdf">
                {{ t("thermal.downloadPdf") }}
              </button>
              <button class="ui-btn-outline justify-center" @click="downloadEscPos">
                {{ t("thermal.downloadEscPos") }}
              </button>
              <button class="ui-btn-outline justify-center" @click="close">
                {{ t("common.close") }}
              </button>
            </div>
          </template>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup>
import { computed, ref, watch } from "vue";
import AppIcon from "./AppIcon.vue";
import api from "../lib/api";
import { useI18n } from "../composables/useI18n";
import { usePrintTicket } from "../composables/usePrintTicket";
import { useFocusTrap } from "../composables/useFocusTrap";
import { buildEscPosReceipt, getPaperWidth, setPaperWidth } from "../lib/thermal";

const props = defineProps({
  order: { type: Object, default: null },
});
const emit = defineEmits(["close"]);

const { t } = useI18n();
const dialogRef = ref(null);
useFocusTrap(dialogRef, () => props.order, { onEscape: () => close() });
const { printFiscalReceipt } = usePrintTicket();

const receipt = ref(null);
const loading = ref(false);
const error = ref("");
const pdfBusy = ref(false);
const widthMm = ref(getPaperWidth());

const tvaRows = computed(() =>
  (receipt.value?.tva_breakdown || []).filter((b) => Number(b.rate) > 0)
);

const chooseWidth = (w) => {
  widthMm.value = setPaperWidth(w);
};

const close = () => emit("close");

// Opening the dialog issues the facture (idempotent server-side: re-opening
// returns the same sequential number, never a new one).
watch(
  () => props.order,
  async (order) => {
    receipt.value = null;
    error.value = "";
    if (!order) return;
    loading.value = true;
    try {
      const { data } = await api.post(`/owner/orders/${order.id}/fiscal-receipt/`);
      // Heavy42-A: dialog may have closed / switched order mid-flight —
      // a stale receipt must not land under the new order (print/PDF
      // would carry the wrong facture). Same guard as fetchTrack.
      if (props.order?.id !== order.id) return;
      receipt.value = data;
    } catch (e) {
      if (props.order?.id !== order.id) return;
      error.value =
        e?.response?.data?.detail || t("thermal.issueFailed");
    } finally {
      if (props.order?.id === order.id) loading.value = false;
    }
  },
  { immediate: true }
);

const downloadPdf = async () => {
  if (!props.order || pdfBusy.value) return;
  const orderId = props.order.id;
  pdfBusy.value = true;
  try {
    const res = await api.get(
      `/owner/orders/${props.order.id}/fiscal-receipt.pdf`,
      { responseType: "blob" }
    );
    const url = URL.createObjectURL(res.data);
    const a = document.createElement("a");
    a.href = url;
    a.download = `facture-${receipt.value?.display_number || props.order.id}.pdf`;
    a.click();
    URL.revokeObjectURL(url);
  } catch {
    // Heavy42-A: don't paint this order's PDF error over a new order.
    if (props.order?.id === orderId) error.value = t("thermal.issueFailed");
  } finally {
    pdfBusy.value = false;
  }
};

const downloadEscPos = () => {
  if (!receipt.value) return;
  const bytes = buildEscPosReceipt(receipt.value, { widthMm: widthMm.value });
  const url = URL.createObjectURL(
    new Blob([bytes], { type: "application/octet-stream" })
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = `facture-${receipt.value.display_number}.escpos.bin`;
  a.click();
  URL.revokeObjectURL(url);
};
</script>
