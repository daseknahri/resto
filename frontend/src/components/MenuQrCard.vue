<template>
  <section
    class="ui-panel flex flex-col gap-4 p-4 sm:flex-row sm:items-center sm:p-5"
    data-testid="menu-qr-card"
    :aria-label="t('ownerMenuBuilder.qrTitle')"
  >
    <div class="shrink-0 self-center rounded-2xl bg-white p-2">
      <img
        v-if="qrSrc"
        :src="qrSrc"
        :alt="t('ownerMenuBuilder.qrAlt')"
        class="h-36 w-36"
        width="144"
        height="144"
      />
      <div v-else class="grid h-36 w-36 place-items-center text-center text-xs text-slate-500" role="status">
        {{ qrFailed ? t('ownerMenuBuilder.qrFailed') : t('common.loading') }}
      </div>
    </div>
    <div class="min-w-0 flex-1 space-y-2">
      <h3 class="ui-display text-base font-semibold text-white">{{ t('ownerMenuBuilder.qrTitle') }}</h3>
      <p class="text-sm leading-relaxed text-slate-400">{{ t('ownerMenuBuilder.qrBody') }}</p>
      <p
        v-if="unpublished"
        role="alert"
        class="rounded-xl border border-amber-500/30 bg-amber-500/8 px-3 py-2 text-xs leading-relaxed text-amber-200"
      >{{ t('ownerMenuBuilder.qrUnpublished') }}</p>
      <p class="break-all rounded-xl border border-slate-700/60 bg-slate-900/60 px-3 py-2 text-sm font-medium text-slate-200" dir="ltr">
        {{ menuUrl }}
      </p>
      <!-- Unpublished (or unknown) menu: publishing is the primary
           action; copy/download/print stay possible only behind a
           named confirm, so a printed QR never silently opens an
           invisible menu. Open-menu preview stays unguarded — the
           owner checking their own draft is legitimate. -->
      <div class="flex flex-wrap gap-2 pt-1">
        <RouterLink
          v-if="unpublished"
          to="/owner/profile?tab=publish"
          class="ui-touch-target ui-btn-primary ui-press inline-flex items-center gap-1.5 px-3.5 text-xs font-semibold"
          data-testid="qr-publish-first"
        >
          {{ t('ownerMenuBuilder.qrPublishFirst') }}
        </RouterLink>
        <button
          type="button"
          class="ui-touch-target ui-btn-outline ui-press inline-flex items-center gap-1.5 px-3.5 text-xs font-semibold"
          @click="copyLink"
        >
          <AppIcon name="copy" class="h-3.5 w-3.5" aria-hidden="true" />
          {{ copied ? t('ownerMenuBuilder.qrCopied') : t('ownerMenuBuilder.qrCopyLink') }}
        </button>
        <button
          v-if="qrSrc"
          type="button"
          class="ui-touch-target ui-btn-outline ui-press inline-flex items-center gap-1.5 px-3.5 text-xs font-semibold"
          data-testid="qr-download"
          @click="downloadQr"
        >
          <AppIcon name="download" class="h-3.5 w-3.5" aria-hidden="true" />
          {{ t('ownerMenuBuilder.qrDownload') }}
        </button>
        <button
          v-if="qrSrc"
          type="button"
          class="ui-touch-target ui-btn-outline ui-press inline-flex items-center gap-1.5 px-3.5 text-xs font-semibold"
          data-testid="qr-print"
          @click="printQr"
        >
          <AppIcon name="download" class="h-3.5 w-3.5" aria-hidden="true" />
          {{ t('ownerMenuBuilder.qrPrint') }}
        </button>
        <a
          :href="menuUrl"
          target="_blank"
          rel="noopener noreferrer"
          class="ui-touch-target ui-btn-outline ui-press inline-flex items-center gap-1.5 px-3.5 text-xs font-semibold"
        >
          <AppIcon name="eye" class="h-3.5 w-3.5" aria-hidden="true" />
          {{ t('ownerMenuBuilder.qrOpen') }}
        </a>
      </div>
    </div>
  </section>
</template>

<script setup>
// The public menu QR (bottom layer, 14 Dec): menu-only clients keep their
// own POS and have no tables, so the table-QR surface never reaches them —
// this card is how they get the code to print for the door/counter/tables
// and the link for Google/Instagram/WhatsApp profiles. Points at /browse
// (dishes; auto-redirects when there is a single menu), NOT /menu (the
// Infos/lead page — a scan must land on food, not a contact form).
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { RouterLink } from 'vue-router';
import AppIcon from './AppIcon.vue';
import { useConfirmModal } from '../composables/useConfirmModal';
import { useI18n } from '../composables/useI18n';
import { useToastStore } from '../stores/toast';
import { useTenantStore } from '../stores/tenant';

const { t } = useI18n();
const toast = useToastStore();
const tenant = useTenantStore();
const { confirm } = useConfirmModal();
// Printing/sharing the QR before publishing sends scanners to an
// unpublished menu — warn on the card itself and guard copy/download/
// print behind a named confirm (29 Dec). Unknown meta counts as
// unpublished: silence on missing state was the hole (stale/unloaded
// meta showed a fully usable QR for an invisible menu).
const unpublished = computed(
  () => tenant.meta?.profile?.is_menu_published !== true
);

// True = proceed. Published menus never see the confirm.
const confirmShareIfUnpublished = async (confirmLabel) => {
  if (!unpublished.value) return true;
  return confirm({
    title: t('ownerMenuBuilder.qrShareConfirmTitle'),
    body: t('ownerMenuBuilder.qrShareConfirmBody'),
    confirmLabel,
  });
};

const menuUrl = computed(
  () => `${typeof window === 'undefined' ? '' : window.location.origin}/browse`
);
const qrSrc = ref('');
const qrFailed = ref(false);
const copied = ref(false);

onMounted(async () => {
  try {
    const QRCode = (await import('qrcode')).default; // lazy, as OwnerTables
    qrSrc.value = await QRCode.toDataURL(menuUrl.value, {
      width: 512,
      margin: 1,
      errorCorrectionLevel: 'M',
      color: { dark: '#0f172a', light: '#ffffff' },
    });
  } catch {
    qrFailed.value = true;
  }
});

let copiedTimer = null;
onBeforeUnmount(() => clearTimeout(copiedTimer));

// Print sheet (menu-owner panel, 16 Dec): one clean page - name, big QR,
// scan hint, URL - for the door/counter. Popup-blocked falls back to toast
// pointing at the PNG download, never a silent no-op.
const downloadQr = async () => {
  if (!(await confirmShareIfUnpublished(t('ownerMenuBuilder.qrDownload')))) return;
  const a = document.createElement('a');
  a.href = qrSrc.value;
  a.download = 'menu-qr.png';
  a.click();
};

const printQr = async () => {
  if (!(await confirmShareIfUnpublished(t('ownerMenuBuilder.qrPrint')))) return;
  const name = tenant.meta?.name || "";
  const esc = (v) => String(v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const w = window.open("", "_blank", "width=520,height=720");
  if (!w) { toast.show(t('ownerMenuBuilder.qrPrintFailed'), "error"); return; }
  w.document.write(
    "<!doctype html><html><head><title>" + esc(name) + "</title>" +
    "<style>body{font-family:system-ui,sans-serif;text-align:center;padding:48px 24px;color:#0f172a}" +
    "h1{font-size:28px;margin:0 0 8px}p{font-size:16px;color:#475569;margin:8px 0}" +
    "img{width:320px;height:320px;margin:16px 0}.url{font-size:14px;word-break:break-all}</style></head><body>" +
    "<h1>" + esc(name) + "</h1><p>" + esc(t('ownerMenuBuilder.qrPrintScan')) + "</p>" +
    '<img src="' + qrSrc.value + '" alt="">' +
    '<p class="url">' + esc(menuUrl.value) + "</p>" +
    "<script>window.onload=function(){window.print()}<" + "/script></body></html>"
  );
  w.document.close();
};

const copyLink = async () => {
  if (!(await confirmShareIfUnpublished(t('ownerMenuBuilder.qrCopyLink')))) return;
  let ok;
  try {
    await navigator.clipboard.writeText(menuUrl.value);
    ok = true;
  } catch {
    // Clipboard API needs a secure context + permission; fall back to a
    // temporary textarea so the button still works on plain-http LANs.
    try {
      const ta = document.createElement('textarea');
      ta.value = menuUrl.value;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      ok = document.execCommand('copy');
      ta.remove();
    } catch { ok = false; }
  }
  if (ok) {
    copied.value = true;
    clearTimeout(copiedTimer);
    copiedTimer = setTimeout(() => { copied.value = false; }, 2500);
    toast.show(t('ownerMenuBuilder.qrCopied'), 'success');
  } else {
    toast.show(t('ownerMenuBuilder.qrCopyFailed'), 'error');
  }
};
</script>
