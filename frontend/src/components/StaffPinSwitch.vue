<template>
  <!-- Shared-tablet PIN quick-switch: pick a staff member, enter their PIN.
       The server only allows switching INTO same-tenant staff (never owner),
       with per-staff lockout. Errors stay generic. -->
  <button
    type="button"
    class="ui-press ui-touch-target inline-flex shrink-0 items-center gap-1.5 rounded-xl border border-slate-700/50 bg-slate-800/50 px-2.5 text-xs font-medium text-slate-300 transition-colors hover:border-amber-500/40 hover:text-amber-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-400/60"
    data-testid="pin-switch-open"
    @click="open"
  >
    {{ t("pinSwitch.button") }}
  </button>

  <Teleport to="body">
    <div
      v-if="visible"
      ref="dialogRef"
      class="fixed inset-0 z-[3000] flex items-end justify-center bg-slate-950/70 p-3 sm:items-center"
      role="dialog"
      aria-modal="true"
      :aria-busy="submitting"
      :aria-label="t('pinSwitch.title')"
      @click.self="close"
    >
      <div class="max-h-[calc(100dvh-1.5rem)] w-full max-w-sm overflow-y-auto rounded-2xl border border-slate-700/60 bg-slate-900 p-4 shadow-xl">
        <div class="flex items-start justify-between gap-3">
          <div>
            <h2 class="text-base font-semibold text-slate-100">{{ t("pinSwitch.title") }}</h2>
            <p class="mt-0.5 text-xs text-slate-400">{{ t("pinSwitch.subtitle") }}</p>
          </div>
          <button
            type="button"
            class="ui-touch-target shrink-0 rounded-lg px-2 text-sm text-slate-400 hover:text-slate-100"
            :aria-label="t('common.close')"
            :disabled="submitting"
            @click="close"
          >✕</button>
        </div>

        <p v-if="loading" class="py-6 text-center text-sm text-slate-400">{{ t("common.loading") }}</p>
        <p v-else-if="loadError" class="py-6 text-center text-sm text-red-300" role="alert">{{ t("pinSwitch.loadError") }}</p>
        <p v-else-if="!candidates.length" class="py-6 text-center text-sm text-slate-400">{{ t("pinSwitch.noCandidates") }}</p>

        <template v-else-if="!selected">
          <ul class="mt-3 space-y-2">
            <li v-for="c in candidates" :key="c.id">
              <button
                type="button"
                class="ui-press flex min-h-[52px] w-full items-center gap-3 rounded-xl border border-slate-700/60 bg-slate-800/50 px-3.5 text-start text-sm font-medium text-slate-100 hover:border-amber-500/50"
                data-testid="pin-switch-candidate"
                @click="select(c)"
              >
                <span class="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-amber-500/15 font-bold text-amber-300" aria-hidden="true">{{ initials(c.name) }}</span>
                <span class="min-w-0 truncate">{{ c.name }}</span>
              </button>
            </li>
          </ul>
        </template>

        <template v-else>
          <p class="mt-3 text-sm text-slate-200">{{ t("pinSwitch.enterPin", { name: selected.name }) }}</p>
          <div class="mt-2 flex items-center justify-center gap-2" role="group" :aria-label="t('pinSwitch.enterPin', { name: selected.name })" :aria-invalid="error ? 'true' : undefined" :aria-describedby="error ? 'staff-pin-switch-error' : undefined">
            <span
              v-for="i in 6"
              :key="i"
              class="h-3 w-3 rounded-full border border-slate-600"
              :class="pin.length >= i ? 'bg-amber-400 border-amber-400' : ''"
            />
          </div>
          <p v-if="error" id="staff-pin-switch-error" class="mt-2 text-center text-sm text-red-300" role="alert">{{ error }}</p>
          <div class="mt-3 grid grid-cols-3 gap-2">
            <button
              v-for="d in ['1','2','3','4','5','6','7','8','9']"
              :key="d"
              type="button"
              class="ui-press min-h-[56px] rounded-xl border border-slate-700/60 bg-slate-800/60 text-xl font-semibold text-slate-100 hover:border-amber-500/50 disabled:opacity-40"
              :disabled="submitting"
              @click="press(d)"
            >{{ d }}</button>
            <button
              type="button"
              class="ui-press min-h-[56px] rounded-xl border border-slate-700/60 bg-slate-800/60 text-sm text-slate-300 disabled:opacity-40"
              :disabled="submitting"
              @click="backToList"
            >{{ t("common.back") }}</button>
            <button
              type="button"
              class="ui-press min-h-[56px] rounded-xl border border-slate-700/60 bg-slate-800/60 text-xl font-semibold text-slate-100 hover:border-amber-500/50 disabled:opacity-40"
              :disabled="submitting"
              @click="press('0')"
            >0</button>
            <button
              type="button"
              class="ui-press min-h-[56px] rounded-xl border border-slate-700/60 bg-slate-800/60 text-lg text-slate-300 disabled:opacity-40"
              :aria-label="t('pinSwitch.deleteDigit')"
              :disabled="submitting || !pin"
              @click="pin = pin.slice(0, -1)"
            >⌫</button>
          </div>
          <button
            type="button"
            class="ui-btn-primary ui-press mt-3 min-h-[52px] w-full disabled:opacity-40"
            data-testid="pin-switch-submit"
            :disabled="submitting || pin.length < 4"
            @click="submit"
          >{{ submitting ? t("common.loading") : t("pinSwitch.confirm") }}</button>
        </template>
      </div>
    </div>
  </Teleport>
</template>

<script setup>
import { ref } from "vue";
import { useRouter } from "vue-router";
import { useI18n } from "../composables/useI18n";
import api from "../lib/api";
import { clearPrivateCaches } from "../lib/staleCache";
import { useSessionStore } from "../stores/session";
import { useToastStore } from "../stores/toast";
import { useFocusTrap } from "../composables/useFocusTrap";

const { t } = useI18n();
const router = useRouter();
const session = useSessionStore();
const toast = useToastStore();

const visible = ref(false);
const dialogRef = ref(null);
useFocusTrap(dialogRef, visible, { onEscape: () => close() });
const loading = ref(false);
const loadError = ref(false);
const candidates = ref([]);
const selected = ref(null);
const pin = ref("");
const error = ref("");
const submitting = ref(false);

const initials = (name) =>
  String(name || "?").trim().split(/\s+/).slice(0, 2).map((w) => w[0]?.toUpperCase()).join("") || "?";

// Heavy56-A: sequence-guard the candidates fetch — close/reopen
// raced two loads and the slow earlier one overwrote the newer
// list (or its finally cleared loading mid-flight).
let candidatesSeq = 0;
const open = async () => {
  const seq = ++candidatesSeq;
  visible.value = true;
  selected.value = null;
  pin.value = "";
  error.value = "";
  loading.value = true;
  loadError.value = false;
  try {
    const res = await api.get("/staff/pin-switch/candidates/");
    if (seq !== candidatesSeq) return;
    candidates.value = res.data?.results ?? [];
  } catch {
    if (seq !== candidatesSeq) return;
    loadError.value = true;
  } finally {
    if (seq === candidatesSeq) loading.value = false;
  }
};

const close = () => {
  if (submitting.value) return;
  candidatesSeq += 1; // a load landing after close must not seed the next open
  visible.value = false;
  pin.value = "";
  selected.value = null;
};

const select = (c) => {
  if (submitting.value) return;
  selected.value = c;
  pin.value = "";
  error.value = "";
};

const backToList = () => {
  if (submitting.value) return;
  selected.value = null;
  pin.value = "";
  error.value = "";
};

const press = (d) => {
  if (submitting.value) return;
  if (pin.value.length < 6) pin.value += d;
};

const submit = async () => {
  if (!selected.value || pin.value.length < 4 || submitting.value) return;
  submitting.value = true;
  error.value = "";
  // Heavy56-A: capture the identity being switched to — the toast
  // re-read selected.value after the POST, so a forced back/select
  // during flight renamed the completed switch.
  const selectedSnap = selected.value;
  const pinSnap = pin.value;
  try {
    const res = await api.post("/staff/pin-switch/", { staff_id: selectedSnap.id, pin: pinSnap });
    // Heavy31-D: the signed-in staffer just changed in place on a
    // shared tablet -- the previous user's owner.* caches (guest
    // phone/email, staff, billing) must not carry over. Sign-out
    // already purges (heavy30-D); a PIN switch never signs out.
    // Only on success: a failed switch keeps the same user.
    clearPrivateCaches();
    pin.value = "";
    visible.value = false;
    await session.fetchSession(true);
    toast.show(t("pinSwitch.switched", { name: selectedSnap.name }), "success");
    const perms = res.data?.user?.permissions || {};
    // Kitchen-only staff land on the KDS; everyone else on the waiter floor.
    if (perms.kitchen && !perms.manage_orders) {
      await router.push({ name: "owner-kitchen" }).catch(() => {});
    } else if (router.currentRoute.value.name !== "waiter") {
      await router.push({ name: "waiter" }).catch(() => {});
    }
  } catch (err) {
    pin.value = "";
    const code = err?.response?.data?.code;
    error.value =
      code === "pin_locked" ? t("pinSwitch.locked")
      : code === "pin_not_allowed" ? t("pinSwitch.notAllowed")
      : t("pinSwitch.invalid");
  } finally {
    submitting.value = false;
  }
};
</script>
