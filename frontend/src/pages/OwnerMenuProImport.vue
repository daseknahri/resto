<template>
  <div class="space-y-3">
    <!-- Menu Pro S2 import doors + review (28 Dec 2026). Four doors, one
         review screen: template pack (sample content seeds as draft),
         CSV (draft=1, rows land unpublished), manual rapide (created
         unpublished). Nothing publishes itself; the owner checks names
         and prices in review, then publishes. Full editor stays one tap
         away in the menu builder — this page never forks it. -->
    <section class="ui-toolbar-band space-y-1.5 p-4 sm:p-5" aria-labelledby="menu-pro-import-heading">
      <p class="ui-kicker">{{ t("menuPro.kicker") }}</p>
      <h2 id="menu-pro-import-heading" class="ui-display text-lg font-semibold text-white sm:text-xl">
        {{ t("menuProImport.title") }}
      </h2>
      <p class="max-w-2xl text-sm leading-relaxed text-slate-400">{{ t("menuProImport.body") }}</p>
      <RouterLink to="/owner/menu-pro" class="inline-block text-xs font-semibold text-slate-300 underline">
        {{ t("menuProImport.backHub") }}
      </RouterLink>
    </section>

    <!-- Two ways first (29 Dec, user ruling): batch ZIP for the whole
         menu, or one item at a time for daily adds. First time (empty
         menu) batch is preselected; with items already there the page
         opens on one-item so a daily add takes seconds. Photo / CSV /
         template stay available below, collapsed - not deleted. -->
    <div class="grid grid-cols-2 gap-2" role="tablist" :aria-label="t('menuProImport.doorsLabel')">
      <button
        type="button"
        role="tab"
        :aria-selected="activeMode === 'batch'"
        class="ui-touch-target ui-press rounded-2xl border p-3 text-left"
        :class="activeMode === 'batch'
          ? 'border-brand-secondary bg-brand-secondary/10'
          : 'border-slate-700'"
        data-testid="menu-pro-mode-batch"
        @click="chooseMode('batch')"
      >
        <span class="block text-sm font-bold text-white">{{ t("menuProImport.modeBatchTitle") }}</span>
        <span class="mt-0.5 block text-xs leading-relaxed text-slate-400">{{ t("menuProImport.modeBatchBody") }}</span>
      </button>
      <button
        type="button"
        role="tab"
        :aria-selected="activeMode === 'one'"
        class="ui-touch-target ui-press rounded-2xl border p-3 text-left"
        :class="activeMode === 'one'
          ? 'border-brand-secondary bg-brand-secondary/10'
          : 'border-slate-700'"
        data-testid="menu-pro-mode-one"
        @click="chooseMode('one')"
      >
        <span class="block text-sm font-bold text-white">{{ t("menuProImport.modeOneTitle") }}</span>
        <span class="mt-0.5 block text-xs leading-relaxed text-slate-400">{{ t("menuProImport.modeOneBody") }}</span>
      </button>
    </div>

    <!-- Batch: download the app-given ZIP form, fill it (or give it to
         an AI - the README inside explains the form), upload it back.
         Rows + photos land as drafts in the review below. -->
    <section v-if="activeMode === 'batch'" class="ui-panel space-y-3 p-4 sm:p-5" data-testid="menu-pro-door-zip">
      <div>
        <h3 class="text-sm font-semibold text-white">{{ t("menuProImport.zipTitle") }}</h3>
        <p class="mt-0.5 text-[13px] leading-relaxed text-slate-400">{{ t("menuProImport.zipBody") }}</p>
      </div>
      <ol class="list-none space-y-2 p-0 text-[13px] leading-relaxed text-slate-300">
        <li class="flex flex-wrap items-center gap-2">
          <span class="font-bold text-brand-secondary">1.</span>
          <span class="min-w-0 flex-1">{{ t("menuProImport.zipStep1") }}</span>
          <button type="button" class="ui-btn-outline ui-touch-target ui-press px-4 text-xs font-semibold" data-testid="menu-pro-zip-download" @click="downloadZipForm">
            {{ t("menuProImport.zipDownload") }}
          </button>
        </li>
        <li class="flex gap-2">
          <span class="font-bold text-brand-secondary">2.</span>
          <span>{{ t("menuProImport.zipStep2") }}</span>
        </li>
        <li class="flex flex-wrap items-center gap-2">
          <span class="font-bold text-brand-secondary">3.</span>
          <span class="min-w-0 flex-1">{{ t("menuProImport.zipStep3") }}</span>
          <label class="ui-btn-outline ui-touch-target ui-press inline-flex cursor-pointer items-center px-4 text-xs font-semibold">
            {{ zipFileName || t("menuProImport.zipChoose") }}
            <input type="file" accept=".zip,application/zip" class="sr-only" data-testid="menu-pro-zip-file" @change="onZipFile" />
          </label>
          <button
            type="button"
            class="ui-btn-primary ui-touch-target ui-press px-4 text-xs font-semibold disabled:opacity-50"
            :disabled="!zipFile || importingZip"
            data-testid="menu-pro-zip-import"
            @click="runZipImport"
          >
            {{ importingZip ? t("menuProImport.csvImporting") : t("menuProImport.zipImport") }}
          </button>
        </li>
      </ol>
      <p class="text-xs text-slate-500">{{ t("menuProImport.csvDraftNote") }}</p>
      <div v-if="zipResult" class="space-y-1" role="status" data-testid="menu-pro-zip-result">
        <p class="text-sm font-semibold text-emerald-300">
          {{ t("menuProImport.zipResult", { created: zipResult.created_dishes, photos: zipResult.photos_attached || 0, skipped: zipResult.skipped }) }}
        </p>
        <p v-for="(err, i) in zipErrors" :key="i" class="text-xs text-amber-200">{{ err }}</p>
      </div>
      <p v-if="zipError" class="text-xs text-red-300" role="alert">{{ zipError }}</p>
    </section>

    <!-- Door B: manual rapide — name + price + category, add-and-continue. -->
    <section v-else-if="activeMode === 'one'" class="ui-panel space-y-3 p-4 sm:p-5" data-testid="menu-pro-door-manual">
      <div>
        <h3 class="text-sm font-semibold text-white">{{ t("menuProImport.modeOneTitle") }}</h3>
        <p class="mt-0.5 text-[13px] leading-relaxed text-slate-400">{{ t("menuProImport.manualBody") }}</p>
      </div>
      <form class="grid gap-2 sm:grid-cols-[1fr_8rem_1fr_auto]" @submit.prevent="addManual">
        <label class="block">
          <span class="text-xs font-medium text-slate-400">{{ t("menuProImport.manualNameFr") }}</span>
          <input
            ref="manualNameRef"
            v-model="manual.name_fr"
            type="text"
            class="ui-input mt-1 w-full"
            :placeholder="t('menuProImport.manualNamePh')"
            data-testid="menu-pro-manual-name"
          />
        </label>
        <label class="block">
          <span class="text-xs font-medium text-slate-400">{{ t("menuProImport.manualPrice") }}</span>
          <input
            v-model="manual.price"
            type="text"
            inputmode="decimal"
            class="ui-input mt-1 w-full"
            :placeholder="t('menuProImport.manualPricePh')"
            data-testid="menu-pro-manual-price"
          />
        </label>
        <label class="block">
          <span class="text-xs font-medium text-slate-400">{{ t("menuProImport.manualCategory") }}</span>
          <select v-model="manual.categoryId" class="ui-input mt-1 w-full" data-testid="menu-pro-manual-category">
            <option value="">{{ t("menuProImport.manualNewCategory") }}</option>
            <option v-for="cat in categories" :key="cat.id" :value="String(cat.id)">{{ cat.name }}</option>
          </select>
        </label>
        <button
          type="submit"
          class="ui-btn-primary ui-touch-target ui-press self-end px-4 text-xs font-semibold disabled:opacity-50"
          :disabled="addingManual"
          data-testid="menu-pro-manual-add"
        >
          {{ t("menuProImport.manualAddContinue") }}
        </button>
        <details class="sm:col-span-4" data-testid="menu-pro-manual-languages">
          <summary class="ui-touch-target cursor-pointer text-xs font-semibold text-slate-300">
            {{ t("menuProImport.manualLanguages") }}
          </summary>
          <div class="mt-2 grid gap-2 sm:grid-cols-2">
            <label class="block">
              <span class="text-xs font-medium text-slate-400">{{ t("menuProImport.manualNameAr") }}</span>
              <input v-model="manual.name_ar" type="text" dir="rtl" class="ui-input mt-1 w-full" data-testid="menu-pro-manual-name-ar" />
            </label>
            <label class="block">
              <span class="text-xs font-medium text-slate-400">{{ t("menuProImport.manualNameEn") }}</span>
              <input v-model="manual.name_en" type="text" class="ui-input mt-1 w-full" data-testid="menu-pro-manual-name-en" />
            </label>
            <label class="block">
              <span class="text-xs font-medium text-slate-400">{{ t("menuProImport.manualDescFr") }}</span>
              <input v-model="manual.description_fr" type="text" class="ui-input mt-1 w-full" data-testid="menu-pro-manual-desc-fr" />
            </label>
            <label class="block">
              <span class="text-xs font-medium text-slate-400">{{ t("menuProImport.manualDescAr") }}</span>
              <input v-model="manual.description_ar" type="text" dir="rtl" class="ui-input mt-1 w-full" data-testid="menu-pro-manual-desc-ar" />
            </label>
            <label class="block sm:col-span-2">
              <span class="text-xs font-medium text-slate-400">{{ t("menuProImport.manualDescEn") }}</span>
              <input v-model="manual.description_en" type="text" class="ui-input mt-1 w-full" data-testid="menu-pro-manual-desc-en" />
            </label>
          </div>
        </details>
        <label v-if="!manual.categoryId" class="block sm:col-span-4">
          <span class="text-xs font-medium text-slate-400">{{ t("menuProImport.manualNewCategory") }}</span>
          <input
            v-model="manual.newCategory"
            type="text"
            class="ui-input mt-1 w-full"
            :placeholder="t('menuProImport.manualNewCategoryPh')"
            data-testid="menu-pro-manual-new-category"
          />
        </label>
      </form>
      <button
        type="button"
        class="ui-btn-outline ui-touch-target ui-press px-4 text-xs font-semibold disabled:opacity-50"
        :disabled="addingManual"
        data-testid="menu-pro-manual-add-publish"
        @click="addManual(true)"
      >
        {{ t("menuProImport.manualAddPublish") }}
      </button>
      <p v-if="manualError" class="text-xs text-red-300" role="alert">{{ manualError }}</p>
      <p v-if="manualAdded" class="text-xs font-semibold text-emerald-300" role="status">
        {{ t("menuProImport.manualAdded", { n: manualAdded }) }}
      </p>
    </section>

    <details class="ui-panel p-4 sm:p-5" data-testid="menu-pro-other-ways">
      <summary class="ui-touch-target cursor-pointer text-sm font-semibold text-slate-200">
        {{ t("menuProImport.otherWays") }}
      </summary>
      <div class="mt-3 space-y-3">
        <div class="grid grid-cols-3 gap-2" role="tablist" :aria-label="t('menuProImport.otherWays')">
          <button
            v-for="door in doors"
            :key="door.key"
            type="button"
            role="tab"
            :aria-selected="activeDoor === door.key"
            class="ui-touch-target ui-press rounded-2xl border px-2 text-xs font-semibold"
            :class="activeDoor === door.key
              ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary'
              : 'border-slate-700 text-slate-200'"
            :data-testid="`menu-pro-door-tab-${door.key}`"
            @click="activeDoor = door.key"
          >
            {{ door.label }}
          </button>
        </div>
    <!-- Door A (default): photo of the paper menu (MenuPhotoImportDialog,
         same door as the builder toolbar — extraction lands as drafts
         the owner confirms; blank price is asked, never invented; an
         unconfigured vision key answers honestly inside the dialog).
         It belongs here, in the guided path, not only buried in the
         builder toolbar among four equal buttons. -->
    <section v-if="activeDoor === 'photo'" class="ui-panel space-y-3 p-4 sm:p-5" data-testid="menu-pro-door-photo">
      <div>
        <h3 class="text-sm font-semibold text-white">{{ t("photoImport.title") }}</h3>
        <p class="mt-0.5 text-[13px] leading-relaxed text-slate-400">{{ t("photoImport.subtitle") }}</p>
      </div>
      <button
        type="button"
        class="ui-btn-primary ui-touch-target ui-press px-4 text-xs font-semibold"
        data-testid="menu-pro-door-photo-open"
        @click="showPhotoImport = true"
      >
        {{ t("photoImport.button") }}
      </button>
    </section>

    <!-- Door C: CSV import, draft landing + owner-word row errors. -->
    <section v-else-if="activeDoor === 'csv'" class="ui-panel space-y-3 p-4 sm:p-5" data-testid="menu-pro-door-csv">
      <div>
        <h3 class="text-sm font-semibold text-white">{{ t("menuProImport.doorCsvTitle") }}</h3>
        <p class="mt-0.5 text-[13px] leading-relaxed text-slate-400">{{ t("menuProImport.doorCsvBody") }}</p>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <button type="button" class="ui-btn-outline ui-touch-target ui-press px-4 text-xs font-semibold" @click="downloadCsvExample">
          {{ t("menuProImport.csvDownloadExample") }}
        </button>
        <label class="ui-btn-outline ui-touch-target ui-press inline-flex cursor-pointer items-center px-4 text-xs font-semibold">
          {{ csvFileName || t("menuProImport.csvChoose") }}
          <input type="file" accept=".csv,text/csv" class="sr-only" data-testid="menu-pro-csv-file" @change="onCsvFile" />
        </label>
        <button
          type="button"
          class="ui-btn-primary ui-touch-target ui-press px-4 text-xs font-semibold disabled:opacity-50"
          :disabled="!csvFile || importing"
          data-testid="menu-pro-csv-import"
          @click="runCsvImport"
        >
          {{ importing ? t("menuProImport.csvImporting") : t("menuProImport.csvImport") }}
        </button>
      </div>
      <p class="text-xs text-slate-500">{{ t("menuProImport.csvDraftNote") }}</p>
      <div v-if="csvResult" class="space-y-1" role="status" data-testid="menu-pro-csv-result">
        <p class="text-sm font-semibold text-emerald-300">
          {{ t("menuProImport.csvResult", { created: csvResult.created_dishes, skipped: csvResult.skipped }) }}
        </p>
        <p v-for="(err, i) in csvErrors" :key="i" class="text-xs text-amber-200">{{ err }}</p>
      </div>
      <p v-if="csvError" class="text-xs text-red-300" role="alert">{{ csvError }}</p>
    </section>

    <!-- Door D (last): template pack (existing gallery; confirm + draft
         note are already honest there). -->
    <section v-else-if="activeDoor === 'template'" class="ui-panel space-y-3 p-4 sm:p-5" data-testid="menu-pro-door-template">
      <div>
        <h3 class="text-sm font-semibold text-white">{{ t("menuProImport.doorTemplateTitle") }}</h3>
        <p class="mt-0.5 text-[13px] leading-relaxed text-slate-400">{{ t("menuProImport.doorTemplateBody") }}</p>
      </div>
      <TemplateGallery @applied="onDoorApplied" />
    </section>

      </div>
    </details>

    <!-- Review: every door lands here. Grouped by category, inline
         name/price edit, availability + publish toggles, delete. -->
    <section id="menu-pro-review" class="ui-panel scroll-mt-24 space-y-3 p-4 sm:p-5" data-testid="menu-pro-review">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 class="text-sm font-semibold text-white">{{ t("menuProImport.reviewTitle") }}</h3>
          <p class="mt-0.5 text-[13px] text-slate-400" data-testid="menu-pro-review-counts" role="status" aria-live="polite">
            {{ t("menuProImport.reviewReady", { ready: counts.ready, total: counts.total }) }}
            <span v-if="counts.drafts"> · {{ t("menuProImport.reviewDrafts", { n: counts.drafts }) }}</span>
            <span v-if="counts.missingPhotos"> · {{ t("menuProImport.reviewMissingPhotos", { n: counts.missingPhotos }) }}</span>
          </p>
        </div>
        <div class="flex items-center gap-2">
          <RouterLink to="/owner/menu-builder?tab=dishes" class="text-xs font-semibold text-slate-300 underline">
            {{ t("menuProImport.fullEditor") }}
          </RouterLink>
          <button
            v-if="counts.drafts"
            type="button"
            class="ui-btn-primary ui-touch-target ui-press px-4 text-xs font-semibold disabled:opacity-50"
            :disabled="publishingAll"
            data-testid="menu-pro-publish-all"
            @click="publishAllDrafts"
          >
            {{ t("menuProImport.publishAll") }}
          </button>
        </div>
      </div>


      <!-- Completion next-action (29 Dec): ready items + no drafts is the
           win moment — route to the guide's next derived step (design /
           WhatsApp / publish / share QR) instead of leaving the owner
           to scroll back to "Back to the guide". -->
      <div
        v-if="nextAction"
        class="flex flex-col gap-2 rounded-2xl border border-emerald-500/40 bg-emerald-500/10 p-3 sm:flex-row sm:items-center"
        role="status"
        data-testid="menu-pro-import-next"
      >
        <div class="min-w-0 flex-1">
          <h4 class="text-sm font-semibold text-emerald-200">{{ t("menuProImport.nextTitle") }}</h4>
          <p class="mt-0.5 text-[13px] leading-relaxed text-slate-300">{{ t("menuProImport.nextBody") }}</p>
        </div>
        <RouterLink
          :to="nextAction.to"
          class="ui-btn-primary ui-touch-target ui-press inline-flex shrink-0 items-center justify-center px-4 text-xs font-semibold"
          data-testid="menu-pro-import-next-cta"
        >
          {{ nextAction.label }}
        </RouterLink>
      </div>

      <!-- Bulk photos: one picker, files matched to items by name
           ("Tajine poulet.jpg" -> item "Tajine poulet"). Anything that
           cannot be matched safely is named back, never guessed; the
           per-row photo button below is the manual fallback. -->
      <div
        v-if="counts.total"
        class="flex flex-col gap-2 rounded-2xl border border-slate-700/60 bg-slate-900/40 p-3 sm:flex-row sm:items-center"
        data-testid="menu-pro-photo-bulk"
      >
        <div class="min-w-0 flex-1">
          <h4 class="text-xs font-semibold text-white">{{ t("menuProImport.photoBulkTitle") }}</h4>
          <p class="mt-0.5 text-[13px] leading-relaxed text-slate-400">{{ t("menuProImport.photoBulkBody") }}</p>
          <div v-if="photoResult" class="mt-1 space-y-0.5" role="status" data-testid="menu-pro-photo-result">
            <p class="text-xs font-semibold text-emerald-300">
              {{ t("menuProImport.photoBulkResult", { attached: photoResult.attached, unmatched: photoResult.unmatched.length }) }}
            </p>
            <div v-for="(u, i) in photoResult.unmatched" :key="i" class="space-y-1">
              <p class="flex flex-wrap items-center gap-2 text-xs text-amber-200">
                <span>{{ photoUnmatchedText(u) }}</span>
                <button
                  v-if="u.file"
                  type="button"
                  class="ui-btn-outline ui-touch-target ui-press px-3 text-xs font-semibold"
                  :data-testid="`menu-pro-photo-assign-${i}`"
                  :aria-expanded="assignOpenIndex === i"
                  @click="toggleAssign(i)"
                >
                  {{ t("menuProImport.photoAssign") }}
                </button>
              </p>
              <div
                v-if="assignOpenIndex === i"
                class="space-y-1.5 rounded-xl border border-slate-700/60 bg-slate-950/40 p-2"
                :data-testid="`menu-pro-photo-assign-picker-${i}`"
              >
                <input
                  v-if="assignCandidates(u).length > 20"
                  v-model="assignQuery"
                  type="search"
                  class="ui-input w-full"
                  :placeholder="t('menuProImport.photoAssignSearch')"
                  :aria-label="t('menuProImport.photoAssignSearch')"
                  data-testid="menu-pro-photo-assign-search"
                />
                <p v-if="!assignCandidates(u).length" class="text-xs text-slate-400">
                  {{ t("menuProImport.photoAssignEmpty") }}
                </p>
                <button
                  v-for="dish in assignCandidates(u)"
                  :key="dish.id"
                  type="button"
                  class="ui-btn-outline ui-touch-target ui-press flex w-full items-center justify-between px-3 text-left text-xs font-semibold disabled:opacity-50"
                  :disabled="assignBusy"
                  :data-testid="`menu-pro-photo-assign-dish-${dish.id}`"
                  @click="assignPhoto(i, dish)"
                >
                  <span class="min-w-0 truncate">{{ dish.name }}</span>
                  <span v-if="dish.image_url" class="shrink-0 text-amber-300">{{ t("menuProImport.photoAssignReplace") }}</span>
                </button>
              </div>
            </div>
          </div>
        </div>
        <label
          class="ui-btn-outline ui-touch-target ui-press inline-flex shrink-0 cursor-pointer items-center justify-center px-4 text-xs font-semibold"
          :class="photoBusy ? 'pointer-events-none opacity-50' : ''"
        >
          {{ photoBusy ? t("menuProImport.photoBulkUploading", { done: photoProgress.done, total: photoProgress.total }) : t("menuProImport.photoBulkChoose") }}
          <input
            type="file"
            accept="image/*"
            multiple
            class="sr-only"
            :disabled="photoBusy"
            data-testid="menu-pro-photo-bulk-file"
            @change="onBulkPhotos"
          />
        </label>
      </div>


      <!-- A8 item 1: after a bulk attach added real photos, offer the
           big-photo card layout with a phone-frame preview of the
           owner's own dishes. One tap applies, one tap back; never
           auto-switches silently. -->
      <div
        v-if="cardPanel"
        class="flex flex-col gap-3 rounded-2xl border border-amber-500/40 bg-amber-500/10 p-3 sm:flex-row sm:items-center"
        role="status"
        data-testid="menu-pro-card-preview"
      >
        <div class="mx-auto w-[200px] shrink-0 overflow-hidden rounded-[1.4rem] border border-slate-600/70 bg-slate-950/70 p-1.5" aria-hidden="true">
          <div v-for="dish in cardPreview" :key="dish.id" class="mb-1.5 overflow-hidden rounded-xl bg-slate-900 last:mb-0">
            <img :src="dish.image_url" alt="" class="h-24 w-full object-cover" />
            <p class="truncate px-2 pt-1 text-xs font-semibold text-white">{{ dish.name }}</p>
            <p class="px-2 pb-1.5 text-xs text-amber-300">{{ dish.price }} MAD</p>
          </div>
        </div>
        <div class="min-w-0 flex-1">
          <h4 class="text-sm font-semibold text-amber-100">{{ t("menuProImport.cardPreviewTitle") }}</h4>
          <p class="mt-0.5 text-[13px] leading-relaxed text-slate-300">
            {{ cardPanel === "applied" ? t("menuProImport.cardPreviewApplied") : t("menuProImport.cardPreviewBody") }}
          </p>
          <p v-if="cardError" class="mt-1 text-xs font-semibold text-red-300" role="alert">{{ cardError }}</p>
          <div class="mt-2 flex flex-wrap gap-2">
            <button
              v-if="cardPanel === 'suggest'"
              type="button"
              class="ui-btn-primary ui-touch-target ui-press px-4 text-xs font-semibold disabled:opacity-50"
              :disabled="cardBusy"
              data-testid="menu-pro-card-apply"
              @click="applyCardLayout('card')"
            >
              {{ t("menuProImport.cardPreviewApply") }}
            </button>
            <button
              v-if="cardPanel === 'suggest'"
              type="button"
              class="ui-btn-outline ui-touch-target ui-press px-4 text-xs font-semibold disabled:opacity-50"
              :disabled="cardBusy"
              data-testid="menu-pro-card-keep"
              @click="cardPanel = ''"
            >
              {{ t("menuProImport.cardPreviewKeep") }}
            </button>
            <button
              v-if="cardPanel === 'applied'"
              type="button"
              class="ui-btn-outline ui-touch-target ui-press px-4 text-xs font-semibold disabled:opacity-50"
              :disabled="cardBusy"
              data-testid="menu-pro-card-revert"
              @click="applyCardLayout(cardPrevLayout || 'row')"
            >
              {{ t("menuProImport.cardPreviewRevert") }}
            </button>
          </div>
        </div>
      </div>

      <label v-if="counts.total > 6" class="block">
        <span class="sr-only">{{ t("menuProImport.reviewSearch") }}</span>
        <input
          v-model="reviewQuery"
          type="search"
          class="ui-input w-full"
          :placeholder="t('menuProImport.reviewSearch')"
          data-testid="menu-pro-review-search"
        />
      </label>
      <p v-if="loading" class="text-sm text-slate-400" aria-busy="true">{{ t("menuProImport.loading") }}</p>
      <div v-else-if="loadError" class="ui-empty-state space-y-2 text-center" role="alert">
        <p class="text-sm font-semibold text-slate-100">{{ t("menuProImport.loadFailed") }}</p>
        <button type="button" class="ui-btn-outline ui-touch-target px-3 py-1.5 text-xs" @click="load">
          {{ t("menuProImport.retry") }}
        </button>
      </div>
      <div v-else-if="!counts.total" class="ui-empty-state space-y-1 p-5 text-center">
        <p class="text-sm font-semibold text-slate-100">{{ t("menuProImport.reviewEmpty") }}</p>
        <p class="text-xs text-slate-400">{{ t("menuProImport.reviewEmptyHint") }}</p>
      </div>

      <div v-for="group in groups" :key="group.category?.id ?? 'unassigned'" class="space-y-2">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h4 class="text-xs font-bold uppercase tracking-wide text-slate-300">
            {{ group.category?.name || t("menuProImport.unassigned") }}
          </h4>
          <button
            v-if="group.category && group.category.is_published !== true"
            type="button"
            class="ui-btn-outline ui-touch-target ui-press px-3 text-xs font-semibold"
            @click="publishCategory(group.category)"
          >
            {{ t("menuProImport.publishCategory") }}
          </button>
        </div>
        <ul class="list-none space-y-2 p-0">
          <li
            v-for="dish in group.dishes"
            :key="dish.id"
            class="flex flex-col gap-2 rounded-2xl border border-slate-700/60 bg-slate-900/40 p-3 sm:flex-row sm:items-center"
            :data-testid="`menu-pro-review-row-${dish.id}`"
          >
            <img
              v-if="dish.image_url"
              :src="dish.image_url"
              alt=""
              class="h-11 w-11 shrink-0 rounded-xl object-cover"
              loading="lazy"
            />
            <div class="min-w-0 flex-1 space-y-1">
              <div class="flex flex-wrap items-center gap-1.5">
                <input
                  :value="dish.name"
                  type="text"
                  class="ui-input min-w-0 flex-1 px-2 py-1 text-sm"
                  :aria-label="`${t('menuProImport.rowNameLabel')}: ${dish.name}`"
                  @change="editDish(dish, { name: $event.target.value })"
                />
                <input
                  :value="dish.price"
                  type="text"
                  inputmode="decimal"
                  class="ui-input w-24 px-2 py-1 text-sm"
                  :aria-label="`${t('menuProImport.rowPriceLabel')}: ${dish.name}`"
                  @change="editDishPrice(dish, $event.target.value)"
                />
              </div>
              <p class="flex flex-wrap gap-1.5 text-[11px] font-semibold">
                <span v-if="dish.is_demo" class="rounded-full border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-amber-300">
                  {{ t("menuProImport.badgeDemo") }}
                </span>
                <span v-if="dish.is_published !== true" class="rounded-full border border-slate-500/40 bg-slate-500/10 px-1.5 py-0.5 text-slate-300">
                  {{ t("menuProImport.badgeDraft") }}
                </span>
                <span v-else-if="isReadyDish(dish, group.category)" class="rounded-full border border-emerald-500/40 bg-emerald-500/10 px-1.5 py-0.5 text-emerald-300">
                  {{ t("menuProImport.badgeReady") }}
                </span>
                <span v-if="dish.is_available === false" class="rounded-full border border-rose-500/40 bg-rose-500/10 px-1.5 py-0.5 text-rose-300">
                  {{ t("menuProImport.badgeUnavailable") }}
                </span>
              </p>
            </div>
            <div
              class="flex shrink-0 flex-wrap items-center gap-1.5"
              :data-testid="`menu-pro-review-actions-${dish.id}`"
            >
              <label
                v-if="dish.is_demo !== true"
                class="ui-btn-outline ui-touch-target ui-press inline-flex cursor-pointer items-center px-3 text-xs font-semibold"
                :class="[photoUploadingId === dish.id ? 'pointer-events-none opacity-50' : '', rowActionClass(dish, 'photo')]"
                data-row-action="photo"
              >
                {{ photoUploadingId === dish.id ? t("menuProImport.rowPhotoUploading") : dish.image_url ? t("menuProImport.rowReplacePhoto") : t("menuProImport.rowAddPhoto") }}
                <input
                  type="file"
                  accept="image/*"
                  class="sr-only"
                  :disabled="photoUploadingId === dish.id"
                  :data-testid="`menu-pro-row-photo-${dish.id}`"
                  @change="onRowPhoto(dish, $event)"
                />
              </label>
              <button
                type="button"
                class="ui-btn-outline ui-touch-target ui-press px-3 text-xs font-semibold"
                :class="rowActionClass(dish, 'availability')"
                data-row-action="availability"
                @click="editDish(dish, { is_available: dish.is_available === false }); openRowActionsId = null"
              >
                {{ dish.is_available === false ? t("menuProImport.rowMakeAvailable") : t("menuProImport.rowMakeUnavailable") }}
              </button>
              <button
                type="button"
                class="ui-touch-target ui-press px-3 text-xs font-semibold"
                :class="[dish.is_published === true ? 'ui-btn-outline' : 'ui-btn-primary', rowActionClass(dish, 'publish')]"
                data-row-action="publish"
                @click="editDish(dish, { is_published: dish.is_published !== true }); openRowActionsId = null"
              >
                {{ dish.is_published === true ? t("menuProImport.rowUnpublish") : t("menuProImport.rowPublish") }}
              </button>
              <button
                type="button"
                class="ui-btn-outline ui-touch-target ui-press px-3 text-xs font-semibold text-rose-300"
                :class="rowActionClass(dish, 'delete')"
                data-row-action="delete"
                @click="deleteDish(dish); openRowActionsId = null"
              >
                {{ t("menuProImport.rowDelete") }}
              </button>
              <!-- A8 item 3: at phone width the row keeps ONE primary
                   action (Publier for a draft, Photo once published)
                   plus this overflow toggle; the rest expand inline
                   below, so RTL mirroring is automatic and desktop
                   (>480px, toggle hidden) is unchanged. -->
              <button
                type="button"
                class="ui-btn-outline ui-touch-target ui-press px-3 text-xs font-semibold min-[481px]:hidden"
                :aria-expanded="openRowActionsId === dish.id ? 'true' : 'false'"
                :aria-label="`${t('menuProImport.rowMoreActions')}: ${dish.name}`"
                :data-testid="`menu-pro-row-more-${dish.id}`"
                @click="toggleRowActions(dish)"
              >
                {{ t("menuProImport.rowMoreActions") }}
              </button>
            </div>
          </li>
        </ul>
      </div>
      <p v-if="reviewError" class="text-xs text-red-300" role="alert">{{ reviewError }}</p>
    </section>
    <!-- Sticky review summary (29 Dec): the review + publish-all must stay
         reachable while scrolling a door (template gallery especially),
         and the win moment must carry the next action instead of a dead
         end. One bar, same counts/action as the review header. It lives
         at the END of the page flow: sticky-bottom only pins an element
         whose natural place is below the fold (verified by scroll probe
         29 Dec — a top-placed bar scrolls away). -->
    <div
      v-if="counts.total && !loading"
      class="sticky bottom-[5.5rem] z-20 flex flex-wrap items-center justify-between gap-2 rounded-2xl border border-slate-600/70 bg-slate-900/95 p-3 shadow-lg lg:bottom-4"
      data-testid="menu-pro-review-sticky"
    >
      <p class="min-w-0 text-[13px] font-medium text-slate-200" role="status">
        {{ t("menuProImport.reviewReady", { ready: counts.ready, total: counts.total }) }}
        <span v-if="counts.drafts"> · {{ t("menuProImport.reviewDrafts", { n: counts.drafts }) }}</span>
      </p>
      <button
        v-if="counts.drafts"
        type="button"
        class="ui-btn-primary ui-touch-target ui-press shrink-0 px-4 text-xs font-semibold disabled:opacity-50"
        :disabled="publishingAll"
        data-testid="menu-pro-sticky-publish-all"
        @click="publishAllDrafts"
      >
        {{ t("menuProImport.publishAll") }}
      </button>
      <RouterLink
        v-else-if="nextAction"
        :to="nextAction.to"
        class="ui-btn-primary ui-touch-target ui-press inline-flex shrink-0 items-center px-4 text-xs font-semibold"
        data-testid="menu-pro-sticky-next"
      >
        {{ nextAction.label }}
      </RouterLink>
      <a
        v-else
        href="#menu-pro-review"
        class="ui-btn-outline ui-touch-target ui-press inline-flex shrink-0 items-center px-4 text-xs font-semibold"
      >
        {{ t("menuProImport.reviewTitle") }}
      </a>
    </div>

    <MenuPhotoImportDialog
      :open="showPhotoImport"
      :has-items="counts.total > 0"
      @close="showPhotoImport = false"
      @imported="onPhotoImported"
      @route="onPhotoRoute"
    />
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, ref } from "vue";
import { RouterLink } from "vue-router";
import MenuPhotoImportDialog from "../components/MenuPhotoImportDialog.vue";
import TemplateGallery from "../components/TemplateGallery.vue";
import { useConfirmModal } from "../composables/useConfirmModal";
import { useI18n } from "../composables/useI18n";
import api from "../lib/api";
import { buildSetupChecklist, nextSetupStep } from "../lib/setupChecklist";
import { useTenantStore } from "../stores/tenant";
import { categoryApi, dishApi, profileApi, superCategoryApi, uploadApi } from "../lib/onboardingApi";
import {
  buildCsvExample,
  buildManualPayload,
  cardPreviewDishes,
  shouldSuggestCardLayout,
  filterReviewDishes,
  groupReview,
  isReadyDish,
  mapCsvError,
  mapZipErrorDetail,
  photoAssignCandidates,
  planBulkPhotos,
  reviewCounts,
  validateManual,
} from "../lib/menuProImport";

const { t } = useI18n();
const tenant = useTenantStore();
// Two ways first (29 Dec): batch ZIP or one item. Empty menu opens on
// batch (first time, whole menu); a menu with items opens on one-item
// (daily add in seconds) until the owner picks otherwise. Photo / CSV /
// template are secondary, collapsed under "other ways".
const activeMode = ref("batch");
const modeChosen = ref(false);
const chooseMode = (mode) => {
  activeMode.value = mode;
  modeChosen.value = true;
};
const activeDoor = ref("photo");
const doors = computed(() => [
  { key: "photo", label: t("menuProImport.doorPhotoShort") },
  { key: "csv", label: t("menuProImport.doorCsvShort") },
  { key: "template", label: t("menuProImport.doorTemplateShort") },
]);
const { confirm } = useConfirmModal();

const categories = ref([]);
const superCategories = ref([]);
const dishes = ref([]);
const loading = ref(true);
const loadError = ref(false);
const reviewError = ref("");

const reviewQuery = ref("");

// A8 item 3 (390px review rows): one primary action stays visible,
// the others collapse behind the overflow toggle until tapped.
// Primary = the row's next action: Publier while draft, Photo once
// published (demo rows have no photo door, so Publier stays primary).
const openRowActionsId = ref(null);
const primaryRowAction = (dish) =>
  dish.is_published !== true || dish.is_demo === true ? "publish" : "photo";
const rowActionClass = (dish, action) =>
  primaryRowAction(dish) === action || openRowActionsId.value === dish.id
    ? ""
    : "max-[480px]:hidden";
const toggleRowActions = (dish) => {
  openRowActionsId.value = openRowActionsId.value === dish.id ? null : dish.id;
};
const groups = computed(() =>
  groupReview(categories.value, filterReviewDishes(dishes.value, reviewQuery.value))
);
const counts = computed(() => reviewCounts(categories.value, dishes.value));

// Completion next-action: only at the win moment (ready items, no
// drafts left). Derived from the same checklist as the hub so the two
// surfaces can never name different next steps. Unknown profile meta
// routes back to the guide instead of guessing a step.
const nextAction = computed(() => {
  if (loading.value || !(counts.value.ready > 0) || counts.value.drafts > 0) return null;
  const profile = tenant.meta?.profile;
  if (!profile) return { key: "guide", to: "/owner/menu-pro", label: t("menuProImport.backHub") };
  const checklist = buildSetupChecklist({
    profile,
    visibleDishes: counts.value.ready,
    isMenuOnly: true,
  });
  const next = nextSetupStep(checklist);
  if (!next || next.key === "firstOrder") {
    return {
      key: "share",
      to: "/owner/menu-pro#menu-pro-qr",
      label: t("ownerHome.setupActionFirstOrderShare"),
    };
  }
  const labels = {
    product: t("ownerHome.setupActionProduct"),
    logo: t("ownerHome.setupActionLogo"),
    design: t("ownerHome.setupActionDesign"),
    about: t("ownerHome.setupActionAbout"),
    whatsapp: t("ownerHome.setupActionWhatsapp"),
    publish: t("ownerHome.setupActionPublish"),
  };
  return { key: next.key, to: next.to, label: labels[next.key] || t("menuProImport.backHub") };
});

const load = async () => {
  loading.value = true;
  loadError.value = false;
  try {
    const [cats, dishList, supers] = await Promise.all([
      api.get("/categories/", { timeout: 8000 }),
      api.get("/dishes/", { timeout: 8000 }),
      superCategoryApi.list().catch(() => []),
    ]);
    categories.value = Array.isArray(cats.data) ? cats.data : [];
    superCategories.value = Array.isArray(supers) ? supers : [];
    dishes.value = Array.isArray(dishList.data) ? dishList.data : [];
    if (!modeChosen.value && dishes.value.length) activeMode.value = "one";
    // Daily add must be seconds: when categories already exist the
    // one-item form defaults to the first of them instead of an empty
    // "new category" that only errors on submit (integrator walk
    // 29 Dec). First-time empty menus keep the new-category field.
    if (!manual.value.categoryId && !manual.value.newCategory && categories.value.length) {
      manual.value.categoryId = String(categories.value[0].id);
    }
  } catch {
    loadError.value = true;
  } finally {
    loading.value = false;
  }
};
onMounted(load);

// Template door: gallery already confirmed + toasted; refresh review so
// the seeded draft items are right there to check and publish.
const onDoorApplied = () => load();

// Photo door: confirmed extraction created drafts — close and refresh
// the review so they are checked/published in the same place.
const showPhotoImport = ref(false);
const onPhotoImported = () => {
  showPhotoImport.value = false;
  load();
};

// Photo reading unconfigured (503): the dialog's routed panel sends
// the owner to a door that works today, in one tap, no dead end.
const onPhotoRoute = async (target) => {
  showPhotoImport.value = false;
  if (target === "zip") {
    chooseMode("batch");
    await nextTick();
    document
      .querySelector('[data-testid="menu-pro-door-zip"]')
      ?.scrollIntoView({ behavior: "smooth", block: "start" });
  } else if (target === "one") {
    chooseMode("one");
    await nextTick();
    manualNameRef.value?.focus();
  } else if (target === "bulk") {
    await nextTick();
    document
      .querySelector('[data-testid="menu-pro-photo-bulk"]')
      ?.scrollIntoView({ behavior: "smooth", block: "start" });
  }
};

// ── Batch ZIP door ────────────────────────────────────────────────────
// Download the app-given form (README + menu.csv + photos/), fill it by
// hand or give it to an AI, upload it back: rows + photos land as
// drafts in the review. The backend never publishes from a ZIP.
const zipFile = ref(null);
const zipFileName = ref("");
const importingZip = ref(false);
const zipResult = ref(null);
const zipError = ref("");

const zipErrors = computed(() =>
  (zipResult.value?.error_details || []).map((raw) => {
    const e = mapZipErrorDetail(raw);
    const params = { row: e.row, name: e.name, file: e.file, category: e.category };
    const keys = {
      invalidPrice: "errInvalidPrice",
      duplicate: "errDuplicate",
      missingNameOrCategory: "errMissing",
      rowCap: "errRowCap",
      exampleSkipped: "errExampleSkipped",
      photoMissing: "errPhotoMissing",
      photoInvalid: "errPhotoInvalid",
      photoTooLarge: "errPhotoTooLarge",
      fileIgnored: "errFileIgnored",
      availableUnreadable: "errAvailableUnreadable",
      translationsTrimmed: "errTranslationsTrimmed",
    };
    if (keys[e.code]) return t(`menuProImport.${keys[e.code]}`, params);
    return t("menuProImport.errUnknown", { raw: e.raw });
  })
);

const downloadZipForm = async () => {
  try {
    const res = await api.get("/owner/menu/import/", {
      params: { format: "zip" },
      responseType: "blob",
      timeout: 15000,
    });
    const url = URL.createObjectURL(res.data);
    const a = document.createElement("a");
    a.href = url;
    a.download = "kepoli-menu-form.zip";
    a.click();
    URL.revokeObjectURL(url);
  } catch {
    zipError.value = t("menuProImport.zipDownloadFailed");
  }
};

const onZipFile = (event) => {
  zipFile.value = event.target.files?.[0] || null;
  zipFileName.value = zipFile.value?.name || "";
  zipResult.value = null;
  zipError.value = "";
};

const runZipImport = async () => {
  if (!zipFile.value || importingZip.value) return;
  importingZip.value = true;
  zipError.value = "";
  try {
    const formData = new FormData();
    formData.append("file", zipFile.value);
    formData.append("draft", "1");
    const res = await api.post("/owner/menu/import/", formData, {
      headers: { "Content-Type": "multipart/form-data" },
      timeout: 120000,
    });
    zipResult.value = res.data;
    await load();
  } catch (err) {
    zipError.value =
      err?.response?.data?.detail || t("menuProImport.zipFailed");
  } finally {
    importingZip.value = false;
  }
};

// ── CSV door ──────────────────────────────────────────────────────────
const csvFile = ref(null);
const csvFileName = ref("");
const importing = ref(false);
const csvResult = ref(null);
const csvError = ref("");

const csvErrors = computed(() =>
  (csvResult.value?.errors || []).map((raw) => {
    const e = mapCsvError(raw);
    if (e.code === "invalidPrice") return t("menuProImport.errInvalidPrice", { row: e.row, name: e.name });
    if (e.code === "duplicate") return t("menuProImport.errDuplicate", { row: e.row, name: e.name, category: e.category });
    if (e.code === "missingNameOrCategory") return t("menuProImport.errMissing", { row: e.row });
    if (e.code === "rowCap") return t("menuProImport.errRowCap");
    return t("menuProImport.errUnknown", { raw: e.raw });
  })
);

const downloadCsvExample = () => {
  const blob = new Blob([buildCsvExample()], { type: "text/csv" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "menu-pro-exemple.csv";
  a.click();
  URL.revokeObjectURL(url);
};

const onCsvFile = (event) => {
  csvFile.value = event.target.files?.[0] || null;
  csvFileName.value = csvFile.value?.name || "";
  csvResult.value = null;
  csvError.value = "";
};

const runCsvImport = async () => {
  if (!csvFile.value || importing.value) return;
  importing.value = true;
  csvError.value = "";
  try {
    const formData = new FormData();
    formData.append("file", csvFile.value);
    // Menu Pro rows land as drafts for review; the builder CSV door keeps
    // its existing publish-immediately behaviour (no draft field).
    formData.append("draft", "1");
    const res = await api.post("/owner/menu/import/", formData, {
      headers: { "Content-Type": "multipart/form-data" },
    });
    csvResult.value = res.data;
    await load();
  } catch {
    csvError.value = t("menuProImport.csvFailed");
  } finally {
    importing.value = false;
  }
};

// ── Manual rapide door ────────────────────────────────────────────────
const manual = ref({
  name_fr: "", name_ar: "", name_en: "",
  description_fr: "", description_ar: "", description_en: "",
  price: "", categoryId: "", newCategory: "",
});
const manualError = ref("");
const manualAdded = ref(0);
const addingManual = ref(false);
const manualNameRef = ref(null);

const manualErrorText = (code) => {
  if (code === "nameRequired") return t("menuProImport.valNameRequired");
  if (code === "priceRequired") return t("menuProImport.valPriceRequired");
  if (code === "priceInvalid") return t("menuProImport.valPriceInvalid");
  return t("menuProImport.valCategoryRequired");
};

const addManual = async (publish = false) => {
  if (addingManual.value) return;
  const payload = buildManualPayload(manual.value);
  const check = validateManual({ ...manual.value, name: payload.name });
  if (!check.ok) {
    manualError.value = manualErrorText(check.code);
    return;
  }
  addingManual.value = true;
  manualError.value = "";
  try {
    let categoryId = manual.value.categoryId;
    if (!categoryId) {
      // Category.super_category is NOT NULL: attach to the first section,
      // creating the default one exactly like the CSV import does.
      let superCategory = [...superCategories.value].sort(
        (a, b) => (a.position || 0) - (b.position || 0) || a.id - b.id
      )[0];
      if (!superCategory) {
        superCategory = await superCategoryApi.upsert({ name: "Menu", is_published: true });
        superCategories.value = [superCategory];
      }
      const created = await categoryApi.upsert({
        name: manual.value.newCategory.trim(),
        super_category: superCategory.id,
        is_published: true,
      });
      categoryId = String(created.id);
      manual.value.categoryId = categoryId;
      manual.value.newCategory = "";
    }
    if (publish) {
      // Explicit owner action: make sure the category is visible too,
      // else the item publishes into a hidden section.
      const cat = categories.value.find((c) => String(c.id) === String(categoryId));
      if (cat && cat.is_published !== true) {
        await api.patch(`/categories/${cat.id}/`, { is_published: true });
      }
    }
    await dishApi.upsert({
      ...payload,
      name: check.name,
      price: check.price,
      category: Number(categoryId),
      is_published: publish === true,
      is_available: true,
    });
    manualAdded.value += 1;
    manual.value.name_fr = "";
    manual.value.name_ar = "";
    manual.value.name_en = "";
    manual.value.description_fr = "";
    manual.value.description_ar = "";
    manual.value.description_en = "";
    manual.value.price = "";
    await load();
    await nextTick();
    manualNameRef.value?.focus();
  } catch {
    manualError.value = t("menuProImport.manualFailed");
  } finally {
    addingManual.value = false;
  }
};

// ── Review actions ────────────────────────────────────────────────────
const editDish = async (dish, patch) => {
  reviewError.value = "";
  try {
    const { data } = await api.patch(`/dishes/${dish.id}/`, patch);
    const i = dishes.value.findIndex((d) => d.id === dish.id);
    if (i >= 0) dishes.value[i] = { ...dishes.value[i], ...data };
  } catch {
    reviewError.value = t("menuProImport.rowSaveFailed");
    await load();
  }
};

const editDishPrice = (dish, raw) => {
  const check = validateManual({ name: dish.name, price: raw, categoryId: dish.category });
  if (!check.ok) {
    reviewError.value = manualErrorText(check.code);
    load();
    return;
  }
  editDish(dish, { price: check.price });
};

const publishCategory = async (category) => {
  reviewError.value = "";
  try {
    await api.patch(`/categories/${category.id}/`, { is_published: true });
    await load();
  } catch {
    reviewError.value = t("menuProImport.rowSaveFailed");
  }
};

const publishingAll = ref(false);
const publishAllDrafts = async () => {
  if (publishingAll.value) return;
  // Deliberate, named confirm: sample/example drafts must never go live
  // unedited by one stray tap. Demo rows are excluded entirely.
  const targets = dishes.value.filter((d) => d.is_published !== true && d.is_demo !== true);
  // Photoless publish is a named choice, never a surprise (A8).
  const noPhoto = targets.filter((d) => !String(d.image_url || "").trim()).length;
  const ok = await confirm({
    title: t("menuProImport.publishAllTitle"),
    body:
      t("menuProImport.publishAllBody", { n: targets.length }) +
      (noPhoto ? ` ${t("menuProImport.publishAllNoPhoto", { n: noPhoto })}` : ""),
    confirmLabel: t("menuProImport.publishAll"),
  });
  if (!ok) return;
  publishingAll.value = true;
  reviewError.value = "";
  try {
    // Publish unpublished categories first, else dishes publish into a
    // hidden category and the ready counter would (truthfully) not move.
    for (const cat of categories.value.filter((c) => c.is_published !== true)) {
      await api.patch(`/categories/${cat.id}/`, { is_published: true });
    }
    for (const dish of targets) {
      await api.patch(`/dishes/${dish.id}/`, { is_published: true });
    }
    await load();
  } catch {
    reviewError.value = t("menuProImport.rowSaveFailed");
    await load();
  } finally {
    publishingAll.value = false;
  }
};

// ── Photos: bulk by filename + per-row fallback ─────────────────────
// Reuses the builder's upload path (uploadApi.image, variant "dish")
// and a plain dish PATCH for image_url — no new endpoint, no fork.
// Sequential so progress and failures stay attributable; one failed
// file never blocks the rest, and unmatched files are named back.
const photoBusy = ref(false);
const photoProgress = ref({ done: 0, total: 0 });
const photoUploadingId = ref(null);
const photoResult = ref(null);

const photoUnmatchedText = (u) => {
  if (u.reason === "ambiguous") return t("menuProImport.photoUnmatchedAmbiguous", { file: u.fileName });
  if (u.reason === "duplicate") return t("menuProImport.photoUnmatchedDuplicate", { file: u.fileName });
  if (u.reason === "failed") return t("menuProImport.photoFailed", { file: u.fileName });
  return t("menuProImport.photoUnmatchedNoMatch", { file: u.fileName });
};

const attachPhoto = async (dish, file) => {
  const result = await uploadApi.image(file, { variant: "dish" });
  const url = result?.url || "";
  if (!url) throw new Error("upload returned no url");
  const { data } = await api.patch(`/dishes/${dish.id}/`, { image_url: url });
  const i = dishes.value.findIndex((d) => d.id === dish.id);
  if (i >= 0) dishes.value[i] = { ...dishes.value[i], ...data, image_url: data?.image_url || url };
};

const onRowPhoto = async (dish, event) => {
  const file = event.target.files?.[0] || null;
  event.target.value = "";
  if (!file || photoUploadingId.value) return;
  photoUploadingId.value = dish.id;
  reviewError.value = "";
  try {
    await attachPhoto(dish, file);
  } catch {
    reviewError.value = t("menuProImport.photoFailed", { file: file.name });
  } finally {
    photoUploadingId.value = null;
  }
};

const onBulkPhotos = async (event) => {
  const files = Array.from(event.target.files || []);
  event.target.value = "";
  if (!files.length || photoBusy.value) return;
  const plan = planBulkPhotos(dishes.value, files.map((f) => f.name));
  photoBusy.value = true;
  photoResult.value = null;
  reviewError.value = "";
  photoProgress.value = { done: 0, total: plan.assignments.length };
  let attached = 0;
  const unmatched = plan.unmatched.map((u) => ({ ...u, file: files[u.fileIndex] || null }));
  for (const a of plan.assignments) {
    const dish = dishes.value.find((d) => d.id === a.dishId);
    try {
      await attachPhoto(dish, files[a.fileIndex]);
      attached += 1;
    } catch {
      unmatched.push({ fileIndex: a.fileIndex, fileName: a.fileName, reason: "failed", candidateDishIds: [], file: files[a.fileIndex] || null });
    }
    photoProgress.value = { done: photoProgress.value.done + 1, total: plan.assignments.length };
  }
  photoResult.value = { attached, unmatched };
  photoBusy.value = false;
  await maybeSuggestCardLayout(attached);
};

// Tap-to-assign (A8): an unmatched file is attached by tapping the item
// it belongs to — no rename-and-retry. Ambiguous files offer only the
// same-name items; the rest offer items still missing a photo. Assigning
// to an item that already has a photo is a replace and is confirmed by
// name first. Cancel (closing the picker) changes nothing.
const assignOpenIndex = ref(null);
const assignQuery = ref("");
const assignBusy = ref(false);
const toggleAssign = (i) => {
  assignOpenIndex.value = assignOpenIndex.value === i ? null : i;
  assignQuery.value = "";
};
const assignCandidates = (u) => {
  const all = photoAssignCandidates(dishes.value, u);
  const q = assignQuery.value.trim().toLowerCase();
  if (!q || all.length <= 20) return all;
  return all.filter((d) => String(d.name || "").toLowerCase().includes(q));
};
const assignPhoto = async (i, dish) => {
  const entry = photoResult.value?.unmatched?.[i];
  if (!entry?.file || assignBusy.value) return;
  if (dish.image_url) {
    const ok = await confirm({
      title: t("menuProImport.photoAssignReplaceTitle"),
      body: t("menuProImport.photoAssignReplaceBody", { name: dish.name, file: entry.fileName }),
      confirmLabel: t("menuProImport.photoAssignReplace"),
    });
    if (!ok) return;
  }
  assignBusy.value = true;
  reviewError.value = "";
  try {
    await attachPhoto(dish, entry.file);
    photoResult.value = {
      attached: photoResult.value.attached + 1,
      unmatched: photoResult.value.unmatched.filter((_, j) => j !== i),
    };
    assignOpenIndex.value = null;
    assignQuery.value = "";
    await maybeSuggestCardLayout(1);
  } catch {
    reviewError.value = t("menuProImport.photoFailed", { file: entry.fileName });
  } finally {
    assignBusy.value = false;
  }
};

// A8 item 1 card preview: layout truth is the profile field the public
// menu reads (menu_card_layout, same save path as StepPublish). The
// suggestion only appears after a real attach; apply/revert persist via
// profileApi and refresh tenant meta. A failed profile read simply
// shows no suggestion — the attach itself already succeeded.
const cardPanel = ref("");
const cardBusy = ref(false);
const cardError = ref("");
const cardPrevLayout = ref("row");
const cardPreview = computed(() => cardPreviewDishes(dishes.value));
const maybeSuggestCardLayout = async (attached) => {
  if (!attached || cardPanel.value) return;
  try {
    const profile = await profileApi.get();
    const layout = profile?.menu_card_layout || "row";
    if (shouldSuggestCardLayout({ attached, layout, dishes: dishes.value })) {
      cardPrevLayout.value = layout;
      cardError.value = "";
      cardPanel.value = "suggest";
    }
  } catch { /* no suggestion on a failed read */ }
};
const applyCardLayout = async (layout) => {
  if (cardBusy.value) return;
  cardBusy.value = true;
  cardError.value = "";
  try {
    // Partial save only: a full-profile PUT revalidates every stored
    // field (a demo/legacy delivery_provider value 400s the layout
    // change, proven live 1 Jan). profileApi.save keeps partial partial.
    const saved = await profileApi.save({ menu_card_layout: layout });
    await tenant.fetchMeta({ force: true }).catch(() => {});
    cardPanel.value = (saved?.menu_card_layout || layout) === "card" ? "applied" : "";
  } catch {
    cardError.value = t("menuProImport.cardPreviewFailed");
  } finally {
    cardBusy.value = false;
  }
};

const deleteDish = async (dish) => {
  const ok = await confirm({
    title: t("menuProImport.rowDeleteTitle"),
    body: t("menuProImport.rowDeleteBody", { name: dish.name }),
    confirmLabel: t("menuProImport.rowDelete"),
    danger: true,
  });
  if (!ok) return;
  reviewError.value = "";
  try {
    await dishApi.remove(dish.id);
    dishes.value = dishes.value.filter((d) => d.id !== dish.id);
  } catch {
    reviewError.value = t("menuProImport.rowSaveFailed");
  }
};
</script>
