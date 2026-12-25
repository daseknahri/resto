<template>
  <div class="space-y-4">
    <!-- Header -->
    <header class="ui-hero-ribbon ui-reveal space-y-4 px-4 py-4 sm:px-5">
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div class="min-w-0 space-y-1">
          <p class="ui-kicker">{{ t("ownerRatings.kicker") }}</p>
          <h1 class="ui-display text-2xl font-bold tracking-tight text-white sm:text-3xl">{{ t("ownerRatings.title") }}</h1>
          <p class="ui-subtle">{{ t("ownerRatings.description") }}</p>
          <p class="text-[11px] leading-snug text-slate-400">{{ t("ownerRatings.moderationRules") }}</p>
        </div>
        <div class="flex shrink-0 flex-wrap items-center gap-2">
          <button
            type="button"
            class="ui-btn-outline ui-press ui-touch-target inline-flex items-center gap-1.5 px-3 py-1.5 text-sm"
            :disabled="exporting || !ratings.length"
            :aria-busy="exporting"
            :aria-label="exporting ? t('common.loading') : undefined"
            @click="exportCsv"
          >
            <AppIcon name="download" :class="['h-3.5 w-3.5', exporting ? 'animate-bounce' : '']" aria-hidden="true" />
            {{ exporting ? t("ownerRatings.exporting") : t("ownerRatings.exportCsv") }}
          </button>
          <button
            type="button"
            class="ui-btn-outline ui-press ui-touch-target inline-flex items-center gap-1.5 px-3 py-1.5 text-sm"
            :disabled="loading || updating"
            @click="fetchRatings(true)"
          >
            <AppIcon name="refresh" class="h-3.5 w-3.5" :class="updating ? 'animate-spin' : ''" aria-hidden="true" />
            {{ t("ownerRatings.refresh") }}
          </button>
        </div>
      </div>

      <!-- Summary stats skeleton -->
      <div v-if="loading && !summary" class="animate-pulse grid grid-cols-3 gap-px overflow-hidden rounded-xl border border-slate-800 bg-slate-800">
        <div class="flex flex-col items-center gap-2 bg-slate-950/70 px-3 py-4">
          <div class="h-7 w-12 rounded bg-slate-700/50" />
          <div class="h-2.5 w-20 rounded bg-slate-800/50" />
        </div>
        <div class="flex flex-col items-center gap-2 bg-slate-950/70 px-3 py-4">
          <div class="h-7 w-12 rounded bg-slate-700/50" />
          <div class="h-2.5 w-20 rounded bg-slate-800/50" />
        </div>
        <div class="flex flex-col items-center gap-2 bg-slate-950/70 px-3 py-4">
          <div class="h-7 w-12 rounded bg-slate-700/50" />
          <div class="h-2.5 w-20 rounded bg-slate-800/50" />
        </div>
      </div>

      <!-- Summary stats -->
      <div v-if="summary" class="grid grid-cols-3 gap-px overflow-hidden rounded-xl border border-slate-800 bg-slate-800">
        <div class="bg-slate-950/70 px-3 py-4 text-center">
          <p class="text-2xl font-bold leading-none text-white tabular-nums">{{ summary.count }}</p>
          <p class="ui-stat-label mt-1.5">{{ t("ownerRatings.totalRatings") }}</p>
        </div>
        <div class="bg-slate-950/70 px-3 py-4 text-center">
          <p class="text-2xl font-bold leading-none text-amber-400 tabular-nums">
            {{ summary.average !== null ? summary.average.toFixed(1) : "—" }}
          </p>
          <p class="ui-stat-label mt-1.5">{{ t("ownerRatings.averageScore") }}</p>
        </div>
        <div class="bg-slate-950/70 px-3 py-4 text-center">
          <p class="text-2xl font-bold leading-none text-white tabular-nums">{{ summary.comments }}</p>
          <p class="ui-stat-label mt-1.5">{{ t("ownerRatings.withComments") }}</p>
        </div>
      </div>

      <!-- Score distribution bar -->
      <div v-if="ratings.length" class="space-y-2">
        <div v-for="s in [5, 4, 3, 2, 1]" :key="s" class="flex items-center gap-2.5 text-xs">
          <span class="w-4 shrink-0 text-end font-bold text-amber-400 tabular-nums">{{ s }}</span>
          <div class="h-2.5 min-w-0 flex-1 overflow-hidden rounded-full bg-slate-800/80" role="progressbar" :aria-label="t('ownerRatings.starLabel', { n: s })" :aria-valuenow="scorePercent(s)" aria-valuemin="0" aria-valuemax="100">
            <div
              class="h-full rounded-full bg-amber-400/75 transition-all duration-500"
              :style="{ width: `${scorePercent(s)}%` }"
            />
          </div>
          <span class="w-6 shrink-0 text-end tabular-nums text-slate-500">{{ scoreCounts[s] || 0 }}</span>
        </div>
      </div>

      <!-- Distribution basis: the bars above cover only the loaded page. When the
           tenant has more ratings than one page, say so — otherwise the all-time
           headline total would imply the bars span every rating. -->
      <p v-if="sampleTruncated" class="text-[11px] leading-snug text-slate-500">
        {{ t("ownerRatings.distributionNote", { n: ratings.length }) }}
      </p>

      <!-- Score filter pills -->
      <div v-if="ratings.length" class="ui-scroll-row min-w-0 max-w-full" role="group" :aria-label="t('ownerRatings.filterAll')">
        <button
          v-for="f in scoreFilters"
          :key="f.value"
          type="button"
          class="ui-chip ui-press shrink-0"
          :class="activeScore === f.value ? 'owner-ratings-chip-active' : ''"
          :aria-pressed="activeScore === f.value"
          :aria-label="f.value === 'all' ? f.label : t('ownerRatings.starsLabel', { n: f.value })"
          @click="activeScore = f.value"
        >
          {{ f.label }}<span v-if="f.value !== 'all' && scoreCounts[f.value]" class="ms-1 text-[10px] font-normal tabular-nums opacity-60">({{ scoreCounts[f.value] }})</span>
        </button>
      </div>
    </header>

    <!-- Loading: skeleton cards -->
    <div v-if="loading" class="space-y-3" aria-busy="true">
      <div
        v-for="i in 4"
        :key="i"
        class="ui-skeleton h-28"
        :style="{ '--ui-delay': `${(i - 1) * 28}ms` }"
      />
    </div>

    <!-- Error — distinct from the empty state so a failed load isn't mistaken for "no ratings" -->
    <div v-else-if="fetchError" class="flex items-start gap-3 rounded-2xl border border-red-500/30 bg-red-500/8 px-4 py-3" role="alert">
      <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor">
        <path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm-.75-9.25a.75.75 0 011.5 0v3.5a.75.75 0 01-1.5 0v-3.5zm.75 6a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd" />
      </svg>
      <p class="flex-1 text-sm text-red-300">{{ t("ownerRatings.fetchError") }}</p>
      <button
        type="button"
        class="ui-press shrink-0 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 transition hover:bg-red-500/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-400/60"
        @click="fetchRatings(true)"
      >{{ t("common.retry") }}</button>
    </div>

    <!-- Empty -->
    <div v-else-if="!ratings.length" class="ui-empty-state ui-reveal py-12 text-center">
      <AppIcon name="star" class="mx-auto mb-3 h-10 w-10 text-slate-700" aria-hidden="true" />
      <p class="text-sm font-semibold text-slate-100">{{ t("ownerRatings.emptyTitle") }}</p>
      <p class="mt-1 text-xs text-slate-400">{{ t("ownerRatings.emptyBody") }}</p>
    </div>

    <!-- Ratings list -->
    <div v-else class="space-y-3">
      <article
        v-for="(r, index) in filtered"
        :key="r.id"
        class="ui-panel ui-surface-lift ui-reveal space-y-3 p-4"
        :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms` }"
        :aria-label="r.customer_name ? r.customer_name + ', ' + r.score + '/5' : r.score + '/5'"
      >
        <!-- Top row: stars + score · date -->
        <div class="flex flex-wrap items-center justify-between gap-2">
          <!-- Stars + score badge -->
          <div class="flex items-center gap-2.5">
            <span class="text-base leading-none tracking-tight text-amber-400" aria-hidden="true">{{ "★".repeat(r.score) }}<span class="text-slate-700">{{ "★".repeat(5 - r.score) }}</span></span>
            <span
              class="ui-status-pill text-xs font-semibold"
              :class="{
                'border-emerald-500/30 bg-emerald-500/15 text-emerald-300': r.score >= 4,
                'border-amber-500/30 bg-amber-500/15 text-amber-300': r.score === 3,
                'border-red-500/30 bg-red-500/15 text-red-300': r.score <= 2,
              }"
            >{{ r.score }}/5</span>
          </div>
          <span v-if="r.moderation_status === 'reported'" class="ui-status-pill border-amber-500/40 bg-amber-500/15 text-[11px] font-semibold text-amber-300">{{ t("ownerRatings.reportedBadge") }}</span>
          <span v-else-if="r.moderation_status === 'hidden'" class="ui-status-pill border-red-500/40 bg-red-500/15 text-[11px] font-semibold text-red-300">{{ t("ownerRatings.hiddenBadge") }}</span>
          <!-- Date -->
          <time class="text-xs tabular-nums text-slate-500" :datetime="r.created_at">{{ formatDate(r.created_at) }}</time>
        </div>

        <!-- Customer + order info row -->
        <div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-xs">
          <span v-if="r.customer_name" class="flex min-w-0 items-center gap-1.5 font-medium text-slate-300">
            <AppIcon name="user" class="h-3 w-3 shrink-0 text-slate-500" aria-hidden="true" />
            <span class="truncate">{{ r.customer_name }}</span>
          </span>
          <span v-if="r.customer_name && r.order_number" class="text-slate-700" aria-hidden="true">·</span>
          <RouterLink
            :to="{ name: 'owner-orders', query: { q: r.order_number } }"
            class="rounded font-mono text-slate-400 transition hover:text-[var(--color-secondary)] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)]/50"
          >#{{ r.order_number }}</RouterLink>
        </div>

        <!-- Comment -->
        <p v-if="r.comment" class="rounded-lg border-s-2 border-slate-600/60 bg-slate-900/50 py-2.5 ps-3.5 pe-3 text-sm italic leading-relaxed text-slate-300">{{ r.comment }}</p>
        <p v-else class="text-xs italic text-slate-600">{{ t("ownerRatings.noComment") }}</p>

        <!-- Moderation: report (comment suppressed, score still counts) / withdraw -->
        <div class="flex flex-wrap items-center gap-2">
          <template v-if="!r.moderation_status || r.moderation_status === 'visible'">
            <template v-if="reportOpenId === r.id">
              <label class="text-xs text-slate-400" :for="'report-reason-' + r.id">{{ t("ownerRatings.reportReason") }}</label>
              <select :id="'report-reason-' + r.id" v-model="reportReason" class="ui-input w-auto py-1.5 text-xs">
                <option value="abusive">{{ t("ownerRatings.reasonAbusive") }}</option>
                <option value="fake">{{ t("ownerRatings.reasonFake") }}</option>
                <option value="spam">{{ t("ownerRatings.reasonSpam") }}</option>
                <option value="other">{{ t("ownerRatings.reasonOther") }}</option>
              </select>
              <button type="button" class="ui-btn-outline ui-touch-target px-3 py-1.5 text-xs font-semibold disabled:opacity-40" :disabled="moderatingId === r.id" data-testid="rating-report-submit" @click="submitReport(r)">{{ t("ownerRatings.reportSubmit") }}</button>
              <button type="button" class="px-2 py-1.5 text-xs text-slate-400" @click="closeReport">{{ t("common.cancel") }}</button>
            </template>
            <button v-else type="button" class="rounded-lg px-2 py-1 text-xs text-slate-500 transition hover:text-red-300" data-testid="rating-report-open" @click="openReport(r)">{{ t("ownerRatings.report") }}</button>
          </template>
          <button
            v-else-if="r.moderation_status === 'reported'"
            type="button"
            class="ui-btn-outline ui-touch-target px-3 py-1.5 text-xs font-semibold disabled:opacity-40"
            :disabled="moderatingId === r.id"
            data-testid="rating-report-withdraw"
            @click="withdrawReport(r)"
          >{{ t("ownerRatings.withdrawReport") }}</button>
        </div>

        <!-- Owner reply section -->
        <div class="border-t border-slate-800/60 pt-3">
          <!-- Existing reply: show text + edit/delete controls -->
          <template v-if="r.owner_reply && !replyEditing.has(r.id)">
            <div class="flex min-w-0 items-start justify-between gap-2">
              <div class="min-w-0 space-y-1">
                <p class="text-[11px] font-semibold uppercase tracking-wide text-[var(--color-secondary)]/70">{{ t("ownerRatings.replyKicker") }}</p>
                <p class="text-sm leading-relaxed text-slate-300">{{ r.owner_reply }}</p>
                <p v-if="r.owner_reply_at" class="text-[11px] text-slate-500">{{ t("ownerRatings.replyPostedAt", { date: formatDate(r.owner_reply_at) }) }}</p>
              </div>
              <div class="flex shrink-0 items-center gap-1.5">
                <button
                  type="button"
                  class="rounded-lg border border-slate-700/50 px-2.5 py-1 text-[11px] font-medium text-slate-400 transition hover:border-slate-600 hover:text-slate-200 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)]/50"
                  @click="startEdit(r)"
                >{{ t("ownerRatings.replyEdit") }}</button>
                <button
                  type="button"
                  class="rounded-lg border border-red-500/25 px-2.5 py-1 text-[11px] font-medium text-red-400/80 transition hover:border-red-500/50 hover:text-red-300 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-red-500/40 disabled:opacity-40"
                  :disabled="replyDeleting.has(r.id)"
                  @click="deleteReply(r)"
                >{{ replyDeleting.has(r.id) ? t("ownerRatings.replyDeleting") : t("ownerRatings.replyDelete") }}</button>
              </div>
            </div>
          </template>

          <!-- Reply form: composing new or editing existing -->
          <template v-else-if="replyEditing.has(r.id)">
            <div class="space-y-2">
              <p class="text-[11px] font-semibold uppercase tracking-wide text-[var(--color-secondary)]/70">{{ t("ownerRatings.replyKicker") }}</p>
              <textarea
                :ref="el => { if (el) replyTextareaRefs[r.id] = el; }"
                v-model="replyDrafts[r.id]"
                rows="3"
                maxlength="1000"
                :placeholder="t('ownerRatings.replyPlaceholder')"
                :aria-label="t('ownerRatings.replyPlaceholder')"
                class="ui-textarea w-full resize-none text-sm"
              />
              <div class="flex items-center gap-2">
                <button
                  type="button"
                  class="ui-btn-primary inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs disabled:opacity-40"
                  :disabled="replySaving.has(r.id) || !replyDrafts[r.id]?.trim()"
                  @click="saveReply(r)"
                >
                  <svg v-if="replySaving.has(r.id)" aria-hidden="true" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" class="h-3 w-3 animate-spin shrink-0"><path d="M3 8a5 5 0 1 0 1.2-3.2M3 5v3h3"/></svg>
                  {{ replySaving.has(r.id) ? t("ownerRatings.replySaving") : t("ownerRatings.replySave") }}
                </button>
                <button
                  type="button"
                  class="rounded-lg px-2.5 py-1.5 text-xs text-slate-400 transition hover:text-slate-200 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-slate-600"
                  @click="cancelEdit(r)"
                >{{ t("common.cancel") }}</button>
              </div>
            </div>
          </template>

          <!-- No reply yet: collapsed "Add reply" button -->
          <template v-else>
            <button
              type="button"
              class="inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs text-slate-500 transition hover:text-[var(--color-secondary)] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-secondary)]/40"
              @click="startEdit(r)"
            >
              <AppIcon name="plus" class="h-3 w-3 shrink-0" aria-hidden="true" />
              {{ t("ownerRatings.replyAddPrompt") }}
            </button>
          </template>
        </div>
      </article>

      <!-- No matches for current filter -->
      <div v-if="!filtered.length && activeScore !== 'all'" class="ui-empty-state py-10 text-center">
        <AppIcon name="star" class="mx-auto mb-3 h-8 w-8 text-slate-700" aria-hidden="true" />
        <p class="text-sm font-semibold text-slate-100">{{ t("ownerRatings.noMatchFilter") }}</p>
      </div>

      <!-- Pagination footer (B-05): the list endpoint paginates at 50, so say how
           many of the server total are on screen and offer the next page — the
           owner must be able to reach ratings beyond the first page. -->
      <div class="py-2 text-center space-y-2">
        <p class="text-xs text-slate-500">
          {{ t("ownerRatings.showingCount", { loaded: ratings.length, total: serverCount ?? ratings.length }) }}
        </p>
        <button
          v-if="hasMore"
          type="button"
          class="ui-btn-outline ui-press inline-flex items-center gap-2 px-5 py-2 text-sm"
          :disabled="loadingMore"
          :aria-busy="loadingMore"
          @click="loadMoreRatings"
        >
          <span v-if="loadingMore" class="inline-block h-3.5 w-3.5 animate-spin rounded-full border border-current border-t-transparent" aria-hidden="true" />
          {{ loadingMore ? t("ownerRatings.loadingMore") : t("ownerRatings.loadMore") }}
        </button>
        <p v-else-if="serverCount != null && serverCount > 0" class="text-xs text-slate-600">
          {{ t("ownerRatings.allLoaded") }}
        </p>
        <div v-if="loadMoreError" class="mx-auto max-w-sm rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2" role="alert">
          <p class="text-xs text-red-300">{{ t("ownerRatings.loadMoreError") }}</p>
          <button
            type="button"
            class="mt-1.5 rounded-lg border border-red-500/40 px-3 py-1 text-xs font-semibold text-red-300 transition hover:bg-red-500/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-red-400/60"
            @click="loadMoreRatings"
          >{{ t("common.retry") }}</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onActivated, onMounted, reactive, ref } from "vue";
import { RouterLink } from "vue-router";
import AppIcon from "../components/AppIcon.vue";
import { useI18n } from "../composables/useI18n";
import { useConfirmModal } from "../composables/useConfirmModal";
import api from "../lib/api";
import { useToastStore } from "../stores/toast";
import { bustCache, isFresh, readCache, writeCache } from "../lib/staleCache";

const { t, currentLocale } = useI18n();
const { confirm } = useConfirmModal();
const toast = useToastStore();

const RATINGS_CACHE_KEY = "owner.ratings";
const RATINGS_TTL_MS = 5 * 60 * 1000; // 5 min

const ratings = ref([]);
// All-time aggregates come from the server (Count/Avg over the FULL rating set).
// The list endpoint paginates at 50, so the headline total + average must NOT be
// derived from `ratings` (that would cap the total at 50 and average only the
// newest page). Null until the first successful load / cache read.
const serverCount = ref(null);
const serverAverage = ref(null);
// B-05 pagination: the list endpoint paginates (?page=&page_size=, default 50)
// and returns has_more — page 1 alone must never be presented as the whole set.
const RATINGS_PAGE_SIZE = 50;
const currentPage = ref(1);
const hasMore = ref(false);
const loadingMore = ref(false);
const loadMoreError = ref(false);
const loading = ref(false);
const updating = ref(false); // silently revalidating stale cache
const fetchError = ref(false); // first-load failure (no data to show)
const exporting = ref(false);
const activeScore = ref("all");

// ── Reply state ───────────────────────────────────────────────────────────────
// Sets used instead of maps so Vue reactivity works cleanly with has/add/delete.
const replyEditing = ref(new Set());   // rating IDs currently showing the compose form
const replySaving = ref(new Set());    // rating IDs with in-flight POST
const replyDeleting = ref(new Set());  // rating IDs with in-flight DELETE
const replyDrafts = reactive({});      // ratingId → draft string
const replyTextareaRefs = reactive({});

// ── Moderation state ──────────────────────────────────────────────────────────
const reportOpenId = ref(null);
const reportReason = ref("abusive");
const moderatingId = ref(null);
const patchRating = (id, fields) => {
  const idx = ratings.value.findIndex((x) => x.id === id);
  if (idx !== -1) ratings.value[idx] = { ...ratings.value[idx], ...fields };
};
// heavy51-a: shared fetch/loadMore sequence + mutation invalidation — a
// stale fetch landing after a local patch must not undo it.
let ratingsSeq = 0;
const invalidateRatingsFetch = (seqAtStart) => {
  if (ratingsSeq !== seqAtStart) return;
  ratingsSeq += 1;
  loading.value = false;
  updating.value = false;
  loadingMore.value = false;
};
// heavy51-a: single moderatingId — serialize across rows, and the report
// form cannot switch/close while a moderation action is in flight.
const openReport = (r) => {
  if (moderatingId.value !== null) return;
  reportOpenId.value = r.id;
  reportReason.value = "abusive";
};
const closeReport = () => {
  if (moderatingId.value !== null) return;
  reportOpenId.value = null;
};
const submitReport = async (r) => {
  if (moderatingId.value !== null) return;
  const ratingId = r.id;
  const reason = reportReason.value;
  const seqAtStart = ratingsSeq;
  moderatingId.value = ratingId;
  try {
    const res = await api.post(`/owner/ratings/${ratingId}/moderation/`, { reason });
    invalidateRatingsFetch(seqAtStart);
    patchRating(ratingId, { moderation_status: res.data.moderation_status, moderation_reason: reason });
    if (reportOpenId.value === ratingId) reportOpenId.value = null;
    bustCache(RATINGS_CACHE_KEY);
    toast.show(t("ownerRatings.reportDone"), "success");
  } catch {
    toast.show(t("ownerRatings.moderationError"), "error");
    fetchRatings(true);
  } finally { if (moderatingId.value === ratingId) moderatingId.value = null; }
};
const withdrawReport = async (r) => {
  if (moderatingId.value !== null) return;
  const ratingId = r.id;
  const seqAtStart = ratingsSeq;
  moderatingId.value = ratingId;
  try {
    const res = await api.delete(`/owner/ratings/${ratingId}/moderation/`);
    invalidateRatingsFetch(seqAtStart);
    patchRating(ratingId, { moderation_status: res.data.moderation_status, moderation_reason: "" });
    bustCache(RATINGS_CACHE_KEY);
    toast.show(t("ownerRatings.withdrawDone"), "success");
  } catch {
    toast.show(t("ownerRatings.moderationError"), "error");
    fetchRatings(true);
  } finally { if (moderatingId.value === ratingId) moderatingId.value = null; }
}; // ratingId → textarea DOM ref

const startEdit = async (r) => {
  if (replySaving.value.has(r.id) || replyDeleting.value.has(r.id)) return; // heavy51-a
  replyDrafts[r.id] = r.owner_reply || "";
  replyEditing.value = new Set([...replyEditing.value, r.id]);
  await nextTick();
  if (replyTextareaRefs[r.id]) replyTextareaRefs[r.id].focus();
};

const cancelEdit = (r, force = false) => {
  if (!force && replySaving.value.has(r.id)) return; // heavy51-a: busy-close guard
  const next = new Set(replyEditing.value);
  next.delete(r.id);
  replyEditing.value = next;
};

const saveReply = async (r) => {
  if (replySaving.value.has(r.id) || replyDeleting.value.has(r.id)) return; // heavy51-a
  const text = (replyDrafts[r.id] || "").trim();
  if (!text) return;
  const seqAtStart = ratingsSeq;
  replySaving.value = new Set([...replySaving.value, r.id]);
  try {
    const res = await api.post(`/owner/ratings/${r.id}/reply/`, { reply: text });
    invalidateRatingsFetch(seqAtStart);
    // Patch the local rating object so the UI updates without a refetch
    const idx = ratings.value.findIndex((x) => x.id === r.id);
    if (idx !== -1) {
      ratings.value[idx] = { ...ratings.value[idx], owner_reply: res.data.owner_reply, owner_reply_at: res.data.owner_reply_at };
    }
    // Server confirmed the write — bust the stale list cache so a later
    // revisit doesn't show the pre-reply snapshot.
    bustCache(RATINGS_CACHE_KEY);
    cancelEdit(r, true);
    toast.show(t("ownerRatings.replySaved"), "success");
  } catch {
    // Network/server failure: the optimistic patch never happened, but we can't be
    // sure the request didn't land server-side. Re-fetch the list quietly so the
    // UI reconciles with server truth instead of trusting local state.
    fetchRatings(true);
    toast.show(t("ownerRatings.replyError"), "error");
  } finally {
    const next = new Set(replySaving.value);
    next.delete(r.id);
    replySaving.value = next;
  }
};

const deleteReply = async (r) => {
  // heavy51-a: arm the deleting lock BEFORE the confirm (double click
  // opened two confirms / two DELETEs) and serialize against save.
  if (replyDeleting.value.has(r.id) || replySaving.value.has(r.id)) return;
  const seqAtStart = ratingsSeq;
  replyDeleting.value = new Set([...replyDeleting.value, r.id]);
  const ok = await confirm({
    title: t("ownerRatings.deleteReplyConfirmTitle"),
    body: t("ownerRatings.deleteReplyConfirmBody"),
    confirmLabel: t("common.delete"),
    danger: true,
  });
  if (!ok) {
    const next = new Set(replyDeleting.value);
    next.delete(r.id);
    replyDeleting.value = next;
    return;
  }
  try {
    await api.delete(`/owner/ratings/${r.id}/reply/`);
    invalidateRatingsFetch(seqAtStart);
    const idx = ratings.value.findIndex((x) => x.id === r.id);
    if (idx !== -1) {
      ratings.value[idx] = { ...ratings.value[idx], owner_reply: "", owner_reply_at: null };
    }
    bustCache(RATINGS_CACHE_KEY);
    toast.show(t("ownerRatings.replyDeleted"), "success");
  } catch {
    // Same reconciliation as saveReply: don't trust the optimistic local state
    // on failure — the delete may have partially succeeded server-side.
    fetchRatings(true);
    toast.show(t("ownerRatings.replyDeleteError"), "error");
  } finally {
    const next = new Set(replyDeleting.value);
    next.delete(r.id);
    replyDeleting.value = next;
  }
};

const scoreFilters = computed(() => [
  { value: "all", label: t("ownerRatings.filterAll") },
  { value: 5, label: "★★★★★" },
  { value: 4, label: "★★★★" },
  { value: 3, label: "★★★" },
  { value: 2, label: "★★" },
  { value: 1, label: "★" },
]);

const filtered = computed(() =>
  activeScore.value === "all"
    ? ratings.value
    : ratings.value.filter((r) => Number(r.score) === Number(activeScore.value))
);

const scoreCounts = computed(() => {
  const counts = { 1: 0, 2: 0, 3: 0, 4: 0, 5: 0 };
  ratings.value.forEach((r) => { counts[r.score] = (counts[r.score] || 0) + 1; });
  return counts;
});

const scorePercent = (s) => {
  if (!ratings.value.length) return 0;
  return Math.round(((scoreCounts.value[s] || 0) / ratings.value.length) * 100);
};

// The distribution bars + filter-pill counts are derived from the loaded page —
// the list endpoint returns no per-score histogram. When the tenant has more
// ratings than the loaded page, the bars are a recent-sample view, so we caption
// them as such (see distributionNote) and never pass them off as the all-time set.
const sampleTruncated = computed(
  () => serverCount.value != null && serverCount.value > ratings.value.length
);

const summary = computed(() => {
  if (!ratings.value.length) return null;
  // Prefer the server's all-time aggregate (over the FULL set); fall back to the
  // loaded page only if the response omitted count/average — defensive, so a
  // malformed payload renders gracefully instead of throwing at render.
  const count = serverCount.value ?? ratings.value.length;
  const average =
    serverAverage.value ?? (ratings.value.reduce((sum, r) => sum + r.score, 0) / ratings.value.length);
  // No server aggregate exists for "with comments"; this stat reflects the loaded page.
  const comments = ratings.value.filter((r) => r.comment?.trim()).length;
  return { count, average, comments };
});

const formatDate = (iso) => {
  if (!iso) return "";
  try {
    return new Intl.DateTimeFormat(currentLocale.value, { dateStyle: "medium", timeStyle: "short" }).format(new Date(iso));
  } catch {
    return iso;
  }
};

// The cache historically stored a bare ratings array; current writes store
// { ratings, count, average } so the all-time aggregate survives a cache hit.
// (A fresh cache short-circuits the network, so the aggregate MUST be cached too,
// or the headline would silently fall back to the 50-row sample.) Accept both
// shapes so an entry written by the previous build still loads.
const applyPayload = (payload) => {
  if (Array.isArray(payload)) {
    ratings.value = payload;
    serverCount.value = null;
    serverAverage.value = null;
    currentPage.value = 1;
    hasMore.value = false;
  } else {
    ratings.value = payload?.ratings ?? [];
    serverCount.value = payload?.count ?? null;
    serverAverage.value = payload?.average ?? null;
    // Cache entries written before pagination carry no page/has_more: treat
    // them as a single loaded page with unknown remainder (no Load more until
    // the next network fetch reports has_more).
    currentPage.value = payload?.page ?? 1;
    hasMore.value = payload?.has_more ?? false;
  }
};

const fetchRatings = async (force = false) => {
  const seq = ++ratingsSeq; // heavy51-a: invalidate in-flight fetch/loadMore
  loadingMore.value = false;
  if (force) bustCache(RATINGS_CACHE_KEY);
  const cached = readCache(RATINGS_CACHE_KEY);
  if (cached) {
    applyPayload(cached);
    if (isFresh(RATINGS_CACHE_KEY, RATINGS_TTL_MS)) {
      loading.value = false;
      updating.value = false;
      return;
    }
    updating.value = true; // stale — revalidate silently
  } else {
    loading.value = true;
  }
  fetchError.value = false;
  // A (re)load always starts back at page 1 — previously loaded extra pages
  // are replaced by the fresh first page.
  currentPage.value = 1;
  hasMore.value = false;
  loadMoreError.value = false;
  try {
    const res = await api.get("/owner/ratings/", {
      params: { page: 1, page_size: RATINGS_PAGE_SIZE },
    });
    const payload = {
      ratings: res.data?.ratings ?? res.data ?? [],
      count: res.data?.count ?? null,
      average: res.data?.average ?? null,
      page: res.data?.page ?? 1,
      has_more: res.data?.has_more ?? false,
    };
    if (seq !== ratingsSeq) return;
    applyPayload(payload);
    writeCache(RATINGS_CACHE_KEY, payload);
  } catch {
    if (seq !== ratingsSeq) return;
    // First-load failure (nothing on screen) shows a dedicated error state with
    // Retry — otherwise it's indistinguishable from a genuine zero-ratings
    // restaurant. When ratings are already displayed (a failed manual/stale
    // refresh) keep them and only toast on an explicit refresh, so we don't wipe
    // good data off the screen.
    if (!ratings.value.length) {
      fetchError.value = true;
    } else if (force) {
      toast.show(t("ownerRatings.fetchError"), "error");
    }
  } finally {
    if (seq === ratingsSeq) {
      loading.value = false;
      updating.value = false;
    }
  }
};

// B-05: fetch the next page and append it. A failure toasts AND keeps the
// Load more button (plus an inline Retry) — a transient failure must never
// silently drop the button or lose the already-loaded rows.
const loadMoreRatings = async () => {
  if (loadingMore.value || loading.value || updating.value || !hasMore.value) return;
  const seq = ++ratingsSeq; // heavy51-a: a refresh starting after this invalidates it
  loadingMore.value = true;
  loadMoreError.value = false;
  try {
    const nextPage = currentPage.value + 1;
    const res = await api.get("/owner/ratings/", {
      params: { page: nextPage, page_size: RATINGS_PAGE_SIZE },
    });
    if (seq !== ratingsSeq) return;
    const page = res.data?.ratings ?? [];
    const seen = new Set(ratings.value.map((r) => r.id));
    ratings.value = [...ratings.value, ...page.filter((r) => !seen.has(r.id))];
    currentPage.value = res.data?.page ?? nextPage;
    hasMore.value = Boolean(res.data?.has_more);
    if (res.data?.count != null) serverCount.value = res.data.count;
    if (res.data?.average != null) serverAverage.value = res.data.average;
    // Cache the merged list so a revisit within the TTL still shows every
    // page the owner already loaded, not just page 1.
    writeCache(RATINGS_CACHE_KEY, {
      ratings: ratings.value,
      count: serverCount.value,
      average: serverAverage.value,
      page: currentPage.value,
      has_more: hasMore.value,
    });
  } catch {
    if (seq !== ratingsSeq) return;
    loadMoreError.value = true;
    toast.show(t("ownerRatings.loadMoreError"), "error");
  } finally {
    if (seq === ratingsSeq) loadingMore.value = false;
  }
};

const exportCsv = async () => {
  if (exporting.value) return; // heavy51-a: double-tap guard
  exporting.value = true;
  try {
    const res = await api.get("/owner/ratings/?format=csv", { responseType: "blob" });
    const url = URL.createObjectURL(res.data);
    const a = document.createElement("a");
    a.href = url;
    a.download = "ratings.csv";
    a.click();
    // Defer revocation — some mobile browsers start the download asynchronously
    // and revoking immediately can corrupt it.
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast.show(t("ownerRatings.exportSuccess"), "success");
  } catch {
    toast.show(t("ownerRatings.exportError"), "error");
  } finally {
    exporting.value = false;
  }
};

onMounted(() => fetchRatings());

// Kept alive — silently revalidate on revisit (cached view shows instantly).
let _activatedOnce = false;
onActivated(() => {
  if (!_activatedOnce) { _activatedOnce = true; return; }
  fetchRatings();
});
</script>

<style scoped>
/* Score filter pills are plain buttons (not router-links) — style the active
   state on aria-pressed rather than piggybacking on router-link-active. Visual
   treatment matches .ui-chip.router-link-active in tailwind.css. */
.owner-ratings-chip-active,
.ui-chip[aria-pressed="true"] {
  border-color: var(--color-secondary);
  background-color: rgba(245, 158, 11, 0.12);
  color: var(--color-secondary);
}
</style>
