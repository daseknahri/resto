<template>
  <div class="ui-panel space-y-5 p-5">
    <!-- Heavy39 A: fieldset locks rows/actions while saving; already-saved
         rows snapshot mid-flight edits as saved (rememberSaved). -->
    <fieldset class="space-y-5 m-0 min-w-0 border-0 p-0" :disabled="saving" :aria-busy="saving">
    <section class="ui-section-band ui-reveal space-y-4 rounded-[26px] p-4 sm:p-5">
      <div class="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div class="space-y-2">
          <p class="ui-kicker">{{ t("stepSuperCategories.title") }}</p>
          <div class="space-y-1">
            <h2 class="text-xl font-semibold text-white sm:text-2xl">{{ t("stepSuperCategories.heading") }}</h2>
            <p class="max-w-2xl text-sm text-slate-300">{{ t("stepSuperCategories.description") }}</p>
          </div>
          <div class="flex flex-wrap gap-2">
            <span class="ui-status-pill">
              <AppIcon name="filter" class="h-3.5 w-3.5" aria-hidden="true" />
              <span class="tabular-nums">{{ rows.length }}</span> {{ t("stepSuperCategories.heading") }}
            </span>
            <span class="ui-status-pill">
              <AppIcon name="check" class="h-3.5 w-3.5" aria-hidden="true" />
              <span class="tabular-nums">{{ enabledCount }}</span> {{ t("stepSuperCategories.enabledSummary") }}
            </span>
            <span class="ui-status-pill">
              <AppIcon name="close" class="h-3.5 w-3.5" aria-hidden="true" />
              <span class="tabular-nums">{{ disabledCount }}</span> {{ t("stepSuperCategories.disabled") }}
            </span>
          </div>
        </div>

        <div class="flex flex-wrap gap-2 lg:justify-end">
          <button class="ui-btn-primary gap-2 px-4 py-2 text-sm" type="button" :disabled="saving" @click="saveAll">
            <AppIcon :name="saving ? 'refresh' : 'check'" class="h-4 w-4" aria-hidden="true" />
            {{ saving ? t("common.saving") : t("common.save") }}
          </button>
          <button class="ui-btn-outline gap-2 px-4 py-2 text-sm" type="button" @click="openQuickModal">
            <AppIcon name="plus" class="h-4 w-4" aria-hidden="true" />
            {{ t("stepSuperCategories.add") }}
          </button>
        </div>
      </div>

      <div class="grid gap-3 lg:grid-cols-[minmax(0,1fr)_auto] lg:items-center">
        <label class="space-y-1 text-sm text-slate-300">
          <span class="sr-only">{{ t("common.search") }}</span>
          <div class="relative">
            <AppIcon name="search" class="pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" aria-hidden="true" />
            <input v-model.trim="search" type="search" class="ui-input ps-10" enterkeyhint="search" :placeholder="t('common.search')" :aria-label="t('common.search')" />
          </div>
        </label>
        <div class="min-w-0">
          <div class="ui-scroll-row">
            <span class="ui-data-strip tabular-nums">{{ filteredRows.length }} / {{ rows.length }}</span>
            <span class="ui-data-strip"><span class="tabular-nums">{{ enabledCount }}</span> {{ t("stepSuperCategories.enabledSummary") }}</span>
            <span class="ui-data-strip tabular-nums">{{ categoriesTotal }} {{ t("common.categories") }}</span>
          </div>
        </div>
      </div>
    </section>

    <ul class="space-y-3 list-none p-0">
      <li v-if="!filteredRows.length" class="list-none"><div
        class="ui-empty-state flex flex-col items-start gap-4 p-5 sm:flex-row sm:items-center sm:justify-between"
      >
        <div class="relative z-10 flex items-start gap-3">
          <span class="inline-flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl border border-slate-700/70 bg-slate-900/75 text-[var(--color-secondary)] shadow-lg shadow-black/25">
            <AppIcon :name="search ? 'search' : 'filter'" class="h-5 w-5" aria-hidden="true" />
          </span>
          <div class="space-y-1">
            <p class="ui-kicker">{{ t("stepSuperCategories.title") }}</p>
            <h3 class="text-base font-semibold text-white">{{ search ? t("common.search") : t("stepSuperCategories.empty") }}</h3>
            <p class="max-w-xl text-sm text-slate-400">
              {{ search ? `${t("common.search")} - 0` : t("stepSuperCategories.description") }}
            </p>
          </div>
        </div>
        <button v-if="!search" class="ui-btn-primary relative z-10 gap-2 px-4 py-2 text-sm" type="button" @click="openQuickModal">
          <AppIcon name="plus" class="h-4 w-4" aria-hidden="true" />
          {{ t("stepSuperCategories.add") }}
        </button>
      </div></li>

      <li
        v-for="(row, index) in filteredRows"
        :key="row.local_id"
        class="list-none"
      ><article
        class="ui-selection-card ui-surface-lift ui-reveal flex items-center gap-2.5 p-2.5 sm:gap-3"
        :data-warning="row.is_temporarily_disabled"
        :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms`, 'content-visibility': 'auto', 'contain-intrinsic-size': 'auto 64px' }"
      >
        <!-- Reorder: stacked chevrons -->
        <div class="flex shrink-0 flex-col gap-0.5">
          <button
            class="ui-press ui-touch-target flex items-center justify-center rounded text-slate-500 transition hover:text-white disabled:pointer-events-none disabled:opacity-20"
            type="button" :disabled="!canMoveUp(row.local_id)" :aria-label="t('common.moveUp')"
            @click="moveRow(row.local_id, -1)"
          >
            <AppIcon name="chevronUp" class="h-4 w-4" aria-hidden="true" />
          </button>
          <button
            class="ui-press ui-touch-target flex items-center justify-center rounded text-slate-500 transition hover:text-white disabled:pointer-events-none disabled:opacity-20"
            type="button" :disabled="!canMoveDown(row.local_id)" :aria-label="t('common.moveDown')"
            @click="moveRow(row.local_id, 1)"
          >
            <AppIcon name="chevronDown" class="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <!-- Name + slug + meta — the whole block drills into this group's categories (pencil edits) -->
        <button type="button" class="flex min-w-0 flex-1 items-center gap-2 text-start" :aria-label="t('stepSuperCategories.openCategories')" @click="drillIn(row)">
          <div class="min-w-0 flex-1">
            <div class="flex items-center gap-2">
              <span
                class="h-1.5 w-1.5 shrink-0 rounded-full"
                :class="(row.is_published && !row.is_temporarily_disabled) ? 'bg-emerald-400' : 'bg-slate-600'"
                aria-hidden="true"
              />
              <h3 class="truncate text-sm font-semibold text-white">{{ row.name || t("stepSuperCategories.namePlaceholder") }}</h3>
              <span v-if="isRowDirty(row)" class="shrink-0 rounded-full border border-amber-500/40 bg-amber-500/10 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">{{ t("stepSuperCategories.unsavedBadge") }}</span>
              <span class="ui-route-badge shrink-0">{{ row.slug || 'draft' }}</span>
            </div>
            <div class="mt-0.5 flex items-center gap-1.5 text-xs text-slate-500">
              <span :class="row.is_temporarily_disabled ? 'text-amber-300' : ''">
                {{ row.is_temporarily_disabled ? t("stepSuperCategories.disabled") : (row.is_published ? t("stepSuperCategories.enabled") : t("common.soon")) }}
              </span>
              <span aria-hidden="true">·</span>
              <span class="tabular-nums">{{ Number(row.category_count || 0) }}</span>
              <span>{{ t("common.categories") }}</span>
            </div>
          </div>
          <AppIcon name="chevronRight" class="h-4 w-4 shrink-0 text-slate-500 rtl:scale-x-[-1]" aria-hidden="true" />
        </button>

        <!-- Actions: publish switch · edit · delete (delete asks first: the backend cascade-deletes the group's categories and dishes) -->
        <div class="flex shrink-0 items-center gap-1.5">
            <!-- U4 (R10-J): inline publish/unpublish switch — the row showed the
                 Enabled/Soon state (dot + text) but the only way to change it
                 was the editor's visibility select. Mirrors the dish switch in
                 StepDishes (same stepPublish labels); persistence mirrors
                 StepCategories.togglePublish (see togglePublish). -->
            <label
              class="inline-flex cursor-pointer items-center"
              :title="row.is_published ? t('stepPublish.published') : t('stepPublish.draft')"
            >
              <input
                :checked="row.is_published"
                type="checkbox"
                class="peer sr-only"
                role="switch"
                :disabled="publishingRowId === row.id"
                :aria-checked="row.is_published ? 'true' : 'false'"
                :aria-label="row.is_published ? t('stepPublish.published') : t('stepPublish.draft')"
                @change="togglePublish(row)"
              />
              <span class="relative h-5 w-9 rounded-full bg-slate-700 transition after:absolute after:start-0.5 after:top-0.5 after:h-4 after:w-4 after:rounded-full after:bg-white after:transition peer-checked:bg-emerald-500/80 peer-checked:after:translate-x-4 rtl:peer-checked:after:-translate-x-4" />
            </label>
          <button
            class="ui-press flex h-8 w-8 items-center justify-center rounded-lg border border-slate-700 text-slate-300 transition hover:border-slate-500 hover:text-white"
            type="button" :aria-label="t('common.edit')" @click="openEditor(row.local_id)"
          >
            <AppIcon name="pencil" class="h-3.5 w-3.5" aria-hidden="true" />
          </button>
          <button
            class="ui-press flex h-8 w-8 items-center justify-center rounded-lg border border-red-400/25 text-red-300 transition hover:border-red-400/50 hover:text-red-200 disabled:cursor-not-allowed disabled:opacity-40"
            type="button"
            :disabled="deletingLocalId === row.local_id"
            :title="t('common.remove')"
            :aria-label="t('common.remove')"
            @click="removeByLocalId(row.local_id)"
          >
            <AppIcon name="trash" class="h-3.5 w-3.5" aria-hidden="true" />
          </button>
        </div>
      </article></li>
    </ul>

    <Teleport to="body">
      <div
        v-if="editorOpen && editingRow"
        class="fixed inset-0 z-[2100] flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
        @click.self="closeEditor"
      >
        <div ref="editorDialogRef" role="dialog" aria-modal="true" aria-labelledby="step-super-categories-editor-dialog-title" class="max-h-[92dvh] w-full max-w-3xl overflow-y-auto rounded-2xl border border-slate-700 bg-slate-950 shadow-2xl">
          <fieldset class="m-0 min-w-0 border-0 p-0" :disabled="saving" :aria-busy="saving">
          <div class="sticky top-0 z-10 flex items-center justify-between gap-3 border-b border-slate-800 bg-slate-950/95 px-4 py-4 sm:px-5">
            <div class="space-y-1">
              <p class="ui-kicker">{{ t("stepSuperCategories.title") }}</p>
              <h3 id="step-super-categories-editor-dialog-title" class="text-lg font-semibold text-white">{{ t("stepSuperCategories.edit") }}</h3>
            </div>
            <button type="button" class="ui-btn-outline gap-2 px-3 py-1.5 text-xs" @click="closeEditor">
              <AppIcon name="close" class="h-3.5 w-3.5" aria-hidden="true" />
              {{ t("common.close") }}
            </button>
          </div>

          <div class="space-y-4 px-4 pt-4 pb-5 sm:px-5 sm:pt-5">
            <div class="ui-scroll-row">
              <span class="ui-data-strip">{{ t("stepSuperCategories.position") }}: {{ Number(editingRow.position || 0) }}</span>
              <span class="ui-data-strip">{{ t("common.categories") }}: {{ Number(editingRow.category_count || 0) }}</span>
              <span class="ui-data-strip">{{ editingRow.slug || 'draft' }}</span>
            </div>

            <div class="rounded-2xl border border-slate-800 bg-slate-900/45 p-4 space-y-3">
              <div class="space-y-1">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <p class="text-xs text-slate-400">{{ t("stepSuperCategories.namePlaceholder") }}</p>
                  <div class="flex flex-wrap gap-1">
                    <button
                      v-for="locale in availableContentLocales"
                      :key="`super-name-${locale.code}`"
                      type="button"
                      :aria-pressed="fieldLocales.name === locale.code"
                      class="rounded-full border px-2.5 py-1 text-[11px] font-semibold transition-colors"
                      :class="fieldLocales.name === locale.code ? 'border-[var(--color-secondary)] bg-[var(--color-secondary)]/10 text-[var(--color-secondary)]' : 'border-slate-700 text-slate-200 hover:border-[var(--color-secondary)]'"
                      @click="fieldLocales.name = locale.code"
                    >
                      {{ locale.nativeLabel }}
                    </button>
                  </div>
                </div>
                <input
                  type="text"
                  :value="localizedFieldValue(editingRow, 'name', fieldLocales.name)"
                  class="ui-input"
                  :placeholder="t('stepSuperCategories.namePlaceholder')"
                  :aria-label="t('stepSuperCategories.namePlaceholder')"
                  :aria-invalid="rowError(editingRow, 'name') ? 'true' : undefined"
                  :aria-describedby="rowError(editingRow, 'name') ? `step-supcat-name-error-${editingRow.local_id}` : undefined"
                  @input="setLocalizedFieldValue(editingRow, 'name', fieldLocales.name, $event.target.value)"
                />
                <p v-if="rowError(editingRow, 'name')" :id="`step-supcat-name-error-${editingRow.local_id}`" role="alert" class="text-xs text-red-300">{{ rowError(editingRow, 'name') }}</p>
              </div>

              <!-- Description (tagline for menu-selector card) -->
              <div class="space-y-1">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <p class="text-xs text-slate-400">{{ t("stepSuperCategories.descriptionLabel") }}</p>
                  <div class="flex flex-wrap gap-1">
                    <button
                      v-for="locale in availableContentLocales"
                      :key="`super-desc-${locale.code}`"
                      type="button"
                      :aria-pressed="fieldLocales.description === locale.code"
                      class="rounded-full border px-2.5 py-1 text-[11px] font-semibold transition-colors"
                      :class="fieldLocales.description === locale.code ? 'border-[var(--color-secondary)] bg-[var(--color-secondary)]/10 text-[var(--color-secondary)]' : 'border-slate-700 text-slate-200 hover:border-[var(--color-secondary)]'"
                      @click="fieldLocales.description = locale.code"
                    >{{ locale.nativeLabel }}</button>
                  </div>
                </div>
                <input
                  type="text"
                  :value="localizedFieldValue(editingRow, 'description', fieldLocales.description)"
                  class="ui-input"
                  :aria-label="t('stepSuperCategories.descriptionLabel')"
                  :placeholder="t('stepSuperCategories.descriptionPlaceholder')"
                  maxlength="280"
                  @input="setLocalizedFieldValue(editingRow, 'description', fieldLocales.description, $event.target.value)"
                />
                <p class="text-[11px] text-slate-500">{{ t("stepSuperCategories.descriptionHint") }}</p>
              </div>

              <!-- Cover image URL -->
              <div class="space-y-1">
                <p class="text-xs text-slate-400">{{ t("stepSuperCategories.imageUrlLabel") }}</p>
                <input
                  v-model.trim="editingRow.image_url"
                  class="ui-input"
                  type="url"
                  :aria-label="t('stepSuperCategories.imageUrlLabel')"
                  :placeholder="t('stepSuperCategories.imageUrlPlaceholder')"
                />
                <p class="text-[11px] text-slate-500">{{ t("stepSuperCategories.imageUrlHint") }}</p>
              </div>

              <div class="grid gap-3 sm:grid-cols-2">
                <label class="space-y-1 text-sm text-slate-300">
                  <span class="text-xs text-slate-400">{{ t("stepSuperCategories.position") }}</span>
                  <input v-model.number="editingRow.position" type="number" min="0" class="ui-input" @input="clearRowError(editingRow.local_id, 'position')" />
                </label>
                <label class="space-y-1 text-sm text-slate-300">
                  <span class="text-xs text-slate-400">{{ t("stepSuperCategories.visibility") }}</span>
                  <select v-model="editingRow.is_published" class="ui-input">
                    <option :value="true">{{ t("common.available") }}</option>
                    <option :value="false">{{ t("common.soon") }}</option>
                  </select>
                </label>
              </div>

              <div class="rounded-2xl border border-slate-800 bg-slate-950/45 p-4 space-y-3">
                <label class="inline-flex items-center gap-2 text-sm text-slate-200">
                  <input v-model="editingRow.is_temporarily_disabled" type="checkbox" class="h-4 w-4 rounded border-slate-600 bg-slate-900 accent-[var(--color-secondary)]" />
                  {{ t("stepSuperCategories.disableToggle") }}
                </label>
                <label class="space-y-1 text-sm text-slate-300">
                  <span class="text-xs text-slate-400">{{ t("stepSuperCategories.disabledNote") }}</span>
                  <textarea
                    v-model.trim="editingRow.disabled_note"
                    rows="3"
                    class="ui-textarea"
                    :placeholder="t('stepSuperCategories.disabledNotePlaceholder')"
                  ></textarea>
                </label>
              </div>
            </div>
          </div>

          <div class="sticky bottom-0 z-10 flex flex-wrap items-center gap-2 border-t border-slate-800 bg-slate-950/95 px-4 py-4 sm:px-5">
            <p v-if="editingRow && isRowDirty(editingRow)" class="me-auto text-xs text-amber-300">{{ t("stepSuperCategories.unsavedHint") }}</p>
            <button type="button" class="ui-btn-primary ms-auto gap-2 px-4 py-2 text-sm" @click="closeEditor">
              <AppIcon name="check" class="h-4 w-4" aria-hidden="true" />
              {{ editingRow && isRowDirty(editingRow) ? t("stepSuperCategories.doneUnsaved") : t("common.close") }}
            </button>
          </div>
          </fieldset>
        </div>
      </div>
    </Teleport>

    <Teleport to="body">
      <div
        v-if="quickModalOpen"
        class="fixed inset-0 z-[2100] flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm"
        @click.self="closeQuickModal"
      >
        <div ref="quickDialogRef" role="dialog" aria-modal="true" aria-labelledby="step-super-categories-quick-dialog-title" class="w-full max-w-2xl rounded-2xl border border-slate-700 bg-slate-950 shadow-2xl">
          <fieldset class="m-0 min-w-0 border-0 p-0" :disabled="saving" :aria-busy="saving">
          <div class="sticky top-0 z-10 flex items-center justify-between gap-3 border-b border-slate-800 bg-slate-950/95 px-4 py-4">
            <div class="space-y-1">
              <p class="ui-kicker">{{ t("stepSuperCategories.title") }}</p>
              <h3 id="step-super-categories-quick-dialog-title" class="text-lg font-semibold text-white">{{ t("stepSuperCategories.add") }}</h3>
            </div>
            <button type="button" class="ui-btn-outline gap-2 px-3 py-1.5 text-xs" @click="closeQuickModal">
              <AppIcon name="close" class="h-3.5 w-3.5" aria-hidden="true" />
              {{ t("common.close") }}
            </button>
          </div>
          <div class="space-y-4 p-4">
            <div class="ui-scroll-row">
              <span class="ui-data-strip"><AppIcon name="plus" class="h-3.5 w-3.5" aria-hidden="true" />{{ t("stepSuperCategories.heading") }}</span>
              <span class="ui-data-strip">{{ t("stepSuperCategories.visibility") }}</span>
            </div>
            <div class="rounded-2xl border border-slate-800 bg-slate-900/45 p-4 space-y-3">
              <div class="space-y-1">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <p class="text-xs text-slate-400">{{ t("stepSuperCategories.namePlaceholder") }}</p>
                  <div class="flex flex-wrap gap-1">
                    <button
                      v-for="locale in availableContentLocales"
                      :key="`quick-super-name-${locale.code}`"
                      type="button"
                      :aria-pressed="quickFieldLocales.name === locale.code"
                      class="rounded-full border px-2.5 py-1 text-[11px] font-semibold transition-colors"
                      :class="quickFieldLocales.name === locale.code ? 'border-[var(--color-secondary)] bg-[var(--color-secondary)]/10 text-[var(--color-secondary)]' : 'border-slate-700 text-slate-200 hover:border-[var(--color-secondary)]'"
                      @click="quickFieldLocales.name = locale.code"
                    >
                      {{ locale.nativeLabel }}
                    </button>
                  </div>
                </div>
                <input
                  ref="quickNameInputRef"
                  type="text"
                  :value="localizedQuickFieldValue('name', quickFieldLocales.name)"
                  class="ui-input"
                  :class="quickAddError ? 'border-red-400' : ''"
                  :placeholder="t('stepSuperCategories.namePlaceholder')"
                  :aria-label="t('stepSuperCategories.namePlaceholder')"
                  :aria-invalid="quickAddError ? 'true' : undefined"
                  :aria-describedby="quickAddError ? 'step-supcat-quick-name-error' : undefined"
                  @input="setLocalizedQuickFieldValue('name', quickFieldLocales.name, $event.target.value); quickAddError = ''"
                />
                <p v-if="quickAddError" id="step-supcat-quick-name-error" role="alert" class="text-xs text-red-300 mt-1">{{ quickAddError }}</p>
              </div>

              <div class="grid gap-3 sm:grid-cols-2">
                <label class="space-y-1 text-sm text-slate-300">
                  <span class="text-xs text-slate-400">{{ t("stepSuperCategories.position") }}</span>
                  <input v-model.number="quickRow.position" type="number" min="0" class="ui-input" :placeholder="t('stepSuperCategories.position')" />
                </label>
                <label class="space-y-1 text-sm text-slate-300">
                  <span class="text-xs text-slate-400">{{ t("stepSuperCategories.visibility") }}</span>
                  <select v-model="quickRow.is_published" class="ui-input">
                    <option :value="true">{{ t("common.available") }}</option>
                    <option :value="false">{{ t("common.soon") }}</option>
                  </select>
                </label>
              </div>

              <label class="inline-flex items-center gap-2 text-sm text-slate-200">
                <input v-model="quickRow.is_temporarily_disabled" type="checkbox" class="h-4 w-4 rounded border-slate-600 bg-slate-900 accent-[var(--color-secondary)]" />
                {{ t("stepSuperCategories.disableToggle") }}
              </label>

              <textarea
                v-model.trim="quickRow.disabled_note"
                rows="3"
                class="ui-textarea"
                :aria-label="t('stepSuperCategories.disabledNote')"
                :placeholder="t('stepSuperCategories.disabledNotePlaceholder')"
              ></textarea>
            </div>
          </div>
          <div class="sticky bottom-0 z-10 flex justify-end gap-2 border-t border-slate-800 bg-slate-950/95 px-4 py-4">
            <button type="button" class="ui-btn-outline gap-2 px-4 py-2 text-sm" @click="closeQuickModal">
              <AppIcon name="close" class="h-4 w-4" aria-hidden="true" />
              {{ t("common.close") }}
            </button>
            <button type="button" class="ui-btn-primary gap-2 px-4 py-2 text-sm" @click="quickAdd">
              <AppIcon name="plus" class="h-4 w-4" aria-hidden="true" />
              {{ t("stepSuperCategories.add") }}
            </button>
          </div>
          </fieldset>
        </div>
      </div>
    </Teleport>

    <div v-if="globalError" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
      <AppIcon name="info" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" aria-hidden="true" />
      <p class="flex-1 text-sm text-red-300">{{ globalError }}</p>
    </div>

    <div class="ui-toolbar-band flex flex-wrap items-center justify-between gap-3 border-t border-slate-800/80 pt-3">
      <div class="flex flex-wrap gap-2 text-xs text-slate-400">
        <span class="ui-data-strip tabular-nums">{{ rows.length }} {{ t("stepSuperCategories.heading") }}</span>
        <span class="ui-data-strip tabular-nums">{{ enabledCount }} {{ t("stepSuperCategories.enabledSummary") }}</span>
      </div>
      <div class="flex flex-wrap items-center gap-3">
        <p class="text-sm text-slate-400" aria-live="polite">{{ status }}</p>
        <button type="button" class="ui-btn-outline gap-2 px-4 py-2 text-sm" :disabled="saving" @click="saveAll">
          <AppIcon :name="saving ? 'refresh' : 'check'" class="h-4 w-4" aria-hidden="true" />
          {{ saving ? t("common.saving") : t("common.save") }}
        </button>
      </div>
    </div>
    </fieldset>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from "vue";
import { useRouter } from "vue-router";
import AppIcon from "../components/AppIcon.vue";
import api from "../lib/api";
import { categoryApi, dishApi, superCategoryApi } from "../lib/onboardingApi";
import { useConfirmModal } from "../composables/useConfirmModal";
import { useI18n } from "../composables/useI18n";
import { useFocusTrap } from "../composables/useFocusTrap";
import { LOCALE_OPTIONS, normalizeLocale } from "../i18n/config";
import { useTenantStore } from "../stores/tenant";
import { useToastStore } from "../stores/toast";

const rows = reactive([]);
const rowErrors = reactive({});
const globalError = ref("");
const saving = ref(false);
// Local id of the group whose delete is in flight (count fetch / confirm / API
// delete) — the delete button is disabled while set so a double-click cannot
// queue the same destructive delete twice.
const deletingLocalId = ref("");
const publishingRowId = ref(null);
const status = ref("");
const search = ref("");
const quickModalOpen = ref(false);
const quickNameInputRef = ref(null);
const quickAddError = ref("");
const editorOpen = ref(false);
const editorDialogRef = ref(null);
const quickDialogRef  = ref(null);
useFocusTrap(editorDialogRef, editorOpen, { onEscape: () => closeEditor() });
useFocusTrap(quickDialogRef, quickModalOpen, { onEscape: () => closeQuickModal() });
const editorLocalId = ref("");
const tenant = useTenantStore();
const toast = useToastStore();
const { confirm } = useConfirmModal();
const { t } = useI18n();
const router = useRouter();

// Clicking a super-category row drills into its categories (the pencil edits it).
// Unsaved drafts have no id yet — fall back to opening the editor.
const drillIn = async (row) => {
  if (!row?.id) {
    openEditor(row.local_id);
    return;
  }
  // A3-26: the categories tab unmounts this step (OwnerMenuBuilder renders its
  // tabs with NO KeepAlive), so drilling in with unsaved edits discards them.
  // Ask first; a "no" keeps the owner on this step with their edits intact.
  const ok = await confirmDiscardUnsaved();
  if (!ok) return;
  router.push({ name: "owner-menu-builder", query: { tab: "categories", super: String(row.id) } });
};

const fieldLocales = reactive({ name: "en", description: "en" });
const quickFieldLocales = reactive({ name: "en" });
const quickRow = reactive({
  local_id: "quick-super-category",
  name: "",
  name_i18n: {},
  position: 0,
  is_published: true,
  is_temporarily_disabled: false,
  disabled_note: "",
  category_count: 0,
});

const maxTranslationLocales = computed(() => Math.max(0, Number(tenant.entitlements?.max_languages || 1) - 1));
const defaultLocale = computed(() => normalizeLocale(tenant.resolvedMeta?.profile?.language || "en"));
const availableContentLocales = computed(() => {
  const primary = LOCALE_OPTIONS.find((option) => option.code === defaultLocale.value) || LOCALE_OPTIONS[0];
  const secondary = LOCALE_OPTIONS.filter((option) => option.code !== primary.code).slice(0, maxTranslationLocales.value);
  return [primary, ...secondary];
});
const enabledCount = computed(() => rows.filter((row) => row.is_published && !row.is_temporarily_disabled).length);
const disabledCount = computed(() => rows.filter((row) => row.is_temporarily_disabled).length);
const categoriesTotal = computed(() => rows.reduce((sum, row) => sum + Number(row.category_count || 0), 0));
const editingRow = computed(() => rows.find((row) => String(row.local_id) === String(editorLocalId.value)) || null);

// ── Dirty tracking (A3-26 / A3-27) ───────────────────────────────────────────
// Same snapshot discipline as StepDishes (savedSnapshots map): a row is dirty
// when it has no backend id yet, or its saved-state fields differ from the last
// loaded/saved snapshot. Rows loaded from the server are baselined by the
// watcher below the first time their local_id appears. category_count and slug
// are excluded — the server owns them, and they change without an owner edit.
const savedSnapshots = new Map();
const rowSnapshot = (row) =>
  JSON.stringify({
    id: row.id ?? null,
    name: row.name ?? "",
    name_i18n: row.name_i18n || {},
    description: row.description ?? "",
    description_i18n: row.description_i18n || {},
    image_url: row.image_url ?? "",
    position: Number(row.position) || 0,
    is_published: row.is_published ?? true,
    is_temporarily_disabled: row.is_temporarily_disabled === true,
    disabled_note: row.disabled_note ?? "",
  });
const rememberSaved = (row) => {
  savedSnapshots.set(row.local_id, rowSnapshot(row));
};
const forgetSaved = (localId) => {
  savedSnapshots.delete(localId);
};
const isRowDirty = (row) => {
  if (!row.id) return true;
  const snap = savedSnapshots.get(row.local_id);
  if (snap === undefined) return false;
  return snap !== rowSnapshot(row);
};
const hasUnsavedChanges = computed(() => rows.some(isRowDirty));
watch(
  () => rows.map((row) => row.local_id).join(","),
  () => {
    rows.forEach((row) => {
      if (!savedSnapshots.has(row.local_id)) rememberSaved(row);
    });
  }
);
// Ask before navigating away with unsaved edits; true = proceed (clean, or the
// owner confirmed the discard). The confirm modal resolves a boolean.
const confirmDiscardUnsaved = async () => {
  if (!hasUnsavedChanges.value) return true;
  return confirm({
    title: t("stepSuperCategories.unsavedChangesTitle"),
    body: t("stepSuperCategories.unsavedChangesBody"),
    confirmLabel: t("stepSuperCategories.discardChanges"),
    danger: true,
  });
};
const filteredRows = computed(() => {
  const query = search.value.trim().toLowerCase();
  const source = [...rows].sort((a, b) => (Number(a.position || 0) - Number(b.position || 0)) || String(a.name || "").localeCompare(String(b.name || "")));
  if (!query) return source;
  return source.filter((row) => [row.name, row.slug, row.disabled_note].filter(Boolean).some((value) => String(value).toLowerCase().includes(query)));
});
const orderedRows = computed(() => [...rows].sort((a, b) => (Number(a.position || 0) - Number(b.position || 0)) || String(a.name || "").localeCompare(String(b.name || ""))));

const syncFieldLocales = () => {
  const allowed = new Set(availableContentLocales.value.map((locale) => locale.code));
  if (!allowed.has(fieldLocales.name)) fieldLocales.name = defaultLocale.value;
  if (!allowed.has(fieldLocales.description)) fieldLocales.description = defaultLocale.value;
  if (!allowed.has(quickFieldLocales.name)) quickFieldLocales.name = defaultLocale.value;
};
watch([availableContentLocales, defaultLocale], syncFieldLocales, { immediate: true });

const normalizeRow = (row = {}) => ({
  id: row.id,
  local_id: row.id || crypto.randomUUID(),
  name: row.name || "",
  name_i18n: row.name_i18n && typeof row.name_i18n === "object" ? { ...row.name_i18n } : {},
  slug: row.slug || "",
  description: row.description || "",
  description_i18n: row.description_i18n && typeof row.description_i18n === "object" ? { ...row.description_i18n } : {},
  image_url: row.image_url || "",
  position: row.position ?? rows.length,
  is_published: row.is_published ?? true,
  is_temporarily_disabled: row.is_temporarily_disabled === true,
  disabled_note: row.disabled_note || "",
  category_count: Number(row.category_count || 0),
});

const pickI18nMap = (input, allowedLocales = null) => {
  const out = {};
  if (!input || typeof input !== "object") return out;
  const allowed = Array.isArray(allowedLocales) ? new Set(allowedLocales.map((locale) => String(locale || "").trim().toLowerCase())) : null;
  Object.entries(input).forEach(([rawLocale, rawValue]) => {
    const locale = String(rawLocale || "").trim().toLowerCase();
    const value = String(rawValue || "").trim();
    if (!locale || !value) return;
    if (allowed && !allowed.has(locale)) return;
    out[locale] = value;
  });
  return out;
};

const localizedFieldValue = (row, field, localeCode) => {
  if (!row) return "";
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  if (locale === defaultLocale.value) return String(row[field] || "");
  const map = row[`${field}_i18n`];
  if (!map || typeof map !== "object") return "";
  return String(map[locale] || "");
};
const setLocalizedFieldValue = (row, field, localeCode, value) => {
  if (!row) return;
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  const nextValue = String(value || "");
  if (locale === defaultLocale.value) {
    row[field] = nextValue;
  } else {
    const mapField = `${field}_i18n`;
    if (!row[mapField] || typeof row[mapField] !== "object") row[mapField] = {};
    if (nextValue.trim()) row[mapField][locale] = nextValue;
    else delete row[mapField][locale];
  }
  clearRowError(row.local_id, field);
};

const localizedQuickFieldValue = (field, localeCode) => {
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  if (locale === defaultLocale.value) return String(quickRow[field] || "");
  const map = quickRow[`${field}_i18n`];
  if (!map || typeof map !== "object") return "";
  return String(map[locale] || "");
};
const setLocalizedQuickFieldValue = (field, localeCode, value) => {
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  const nextValue = String(value || "");
  if (locale === defaultLocale.value) {
    quickRow[field] = nextValue;
  } else {
    const mapField = `${field}_i18n`;
    if (!quickRow[mapField] || typeof quickRow[mapField] !== "object") quickRow[mapField] = {};
    if (nextValue.trim()) quickRow[mapField][locale] = nextValue;
    else delete quickRow[mapField][locale];
  }
};

const rowError = (row, field) => rowErrors[row.local_id]?.[field] || "";
const setRowError = (localId, field, message) => {
  rowErrors[localId] = { ...(rowErrors[localId] || {}), [field]: message };
};
const clearRowError = (localId, field) => {
  if (!rowErrors[localId]?.[field]) return;
  const next = { ...rowErrors[localId] };
  delete next[field];
  if (Object.keys(next).length) rowErrors[localId] = next;
  else delete rowErrors[localId];
};
const clearAllErrors = () => {
  Object.keys(rowErrors).forEach((key) => delete rowErrors[key]);
  globalError.value = "";
};

const validateClient = () => {
  clearAllErrors();
  const filled = rows.filter((row) => row.name?.trim());
  if (!filled.length) {
    globalError.value = t("stepSuperCategories.empty");
    return false;
  }
  const names = new Map();
  let valid = true;
  for (const row of filled) {
    const name = String(row.name || "").trim();
    if (name.length < 2) {
      setRowError(row.local_id, "name", t("stepSuperCategories.nameMin"));
      valid = false;
    }
    const key = name.toLowerCase();
    if (names.has(key)) {
      setRowError(row.local_id, "name", t("stepSuperCategories.duplicateName"));
      setRowError(names.get(key), "name", t("stepSuperCategories.duplicateName"));
      valid = false;
    } else {
      names.set(key, row.local_id);
    }
    if (Number(row.position) < 0) {
      setRowError(row.local_id, "position", t("stepSuperCategories.positionMin"));
      valid = false;
    }
  }
  return valid;
};

const renumberRows = (collection) => {
  collection.forEach((row, index) => {
    row.position = index;
  });
};

const canMoveUp = (localId) => orderedRows.value.findIndex((row) => String(row.local_id) === String(localId)) > 0;
const canMoveDown = (localId) => {
  const index = orderedRows.value.findIndex((row) => String(row.local_id) === String(localId));
  return index > -1 && index < orderedRows.value.length - 1;
};

const moveRow = (localId, direction) => {
  const ordered = [...orderedRows.value];
  const index = ordered.findIndex((row) => String(row.local_id) === String(localId));
  const targetIndex = index + direction;
  if (index < 0 || targetIndex < 0 || targetIndex >= ordered.length) return;
  [ordered[index], ordered[targetIndex]] = [ordered[targetIndex], ordered[index]];
  renumberRows(ordered);
};

const load = async () => {
  try {
    const data = await superCategoryApi.list();
    const normalized = Array.isArray(data) ? data.map(normalizeRow) : [];
    rows.splice(0, rows.length, ...normalized);
  } catch {
    rows.splice(0, rows.length);
    status.value = t("common.loadFailed");
  }
};

const openEditor = (localId) => {
  if (saving.value) return;
  editorLocalId.value = String(localId || "");
  editorOpen.value = true;
};
const closeEditor = () => {
  if (saving.value) return;
  editorOpen.value = false;
  editorLocalId.value = "";
};
const openQuickModal = () => {
  if (saving.value) return;
  quickRow.name = "";
  quickRow.name_i18n = {};
  quickRow.position = rows.length;
  quickRow.is_published = true;
  quickRow.is_temporarily_disabled = false;
  quickRow.disabled_note = "";
  quickFieldLocales.name = defaultLocale.value;
  quickAddError.value = "";
  quickModalOpen.value = true;
  nextTick(() => quickNameInputRef.value?.focus());
};
const closeQuickModal = () => {
  if (saving.value) return;
  quickModalOpen.value = false;
};

const quickAdd = () => {
  if (saving.value) return;
  const name = String(quickRow.name || "").trim();
  if (name.length < 2) {
    quickAddError.value = t("stepSuperCategories.nameMin");
    return;
  }
  quickAddError.value = "";
  const allowedTranslationLocales = availableContentLocales.value.map((locale) => locale.code).filter((locale) => locale !== defaultLocale.value);
  rows.push(normalizeRow({
    name,
    name_i18n: pickI18nMap(quickRow.name_i18n, allowedTranslationLocales),
    position: orderedRows.value.length,
    is_published: quickRow.is_published,
    is_temporarily_disabled: quickRow.is_temporarily_disabled,
    disabled_note: String(quickRow.disabled_note || "").trim(),
  }));
  closeQuickModal();
};

// A3-05: delete is confirmed with LIVE counts and executed immediately — the old
// code spliced the row with no confirm and only fired the DELETE later, inside
// saveAll, while the only guard (load-time category_count) went stale the moment
// a category was added elsewhere. The backend cascade-deletes the group's
// categories AND their dishes, so a single unconfirmed click could wipe a whole
// menu section. Live counts come from the category/dish lists (not the stale
// row.category_count); a failed count fetch cancels the delete instead of
// asking on stale numbers. Like StepCategories, the API delete runs BEFORE the
// local splice so a protected-delete 409 (a combo still uses a dish in this
// group) leaves the row in place.
const removeByLocalId = async (localId) => {
  const index = rows.findIndex((row) => row.local_id === localId);
  if (index < 0 || deletingLocalId.value) return;
  deletingLocalId.value = String(localId);
  try {
    const row = rows[index];
    const rowName = row?.name?.trim() || t("stepSuperCategories.cardLabel", { index: index + 1 });
    let categoryCount = 0;
    let dishCount = 0;
    if (row?.id) {
      try {
        const [categories, dishes] = await Promise.all([categoryApi.list(), dishApi.list()]);
        const ownedIds = new Set(
          (Array.isArray(categories) ? categories : [])
            .filter((cat) => Number(cat.super_category) === Number(row.id))
            .map((cat) => Number(cat.id))
        );
        categoryCount = ownedIds.size;
        dishCount = (Array.isArray(dishes) ? dishes : [])
          .filter((dish) => ownedIds.has(Number(dish.category))).length;
      } catch {
        toast.show(t("stepSuperCategories.deleteCountsFailed"), "error");
        return;
      }
    }
    const body =
      categoryCount > 0 || dishCount > 0
        ? t("stepSuperCategories.removeConfirmBody", { categories: categoryCount, dishes: dishCount })
        : t("stepSuperCategories.removeConfirmEmpty");
    const ok = await confirm({
      title: t("stepSuperCategories.removeConfirm", { name: rowName }),
      body,
      confirmLabel: t("common.remove"),
      danger: true,
    });
    if (!ok) return;
    if (row?.id) {
      try {
        await superCategoryApi.remove(row.id);
      } catch (error) {
        if (error?.status === 409 || error?.response?.status === 409) {
          toast.show(t("stepSuperCategories.comboProtectedDelete"), "error");
          return;
        }
        toast.show(error?.message || t("common.saveFailed"), "error");
        return;
      }
    }
    rows.splice(index, 1);
    if (String(editorLocalId.value) === String(localId)) closeEditor();
    delete rowErrors[localId];
    forgetSaved(localId);
    renumberRows(orderedRows.value);
  } finally {
    deletingLocalId.value = "";
  }
};


// U4 (R10-J): inline publish/unpublish for a super-category row — wired to
// the EXISTING is_published flag (SuperCategorySerializer + SuperCategory-
// ViewSet accept it on PATCH, same as the editor's PUT; no new publish
// model). Same persistence contract as StepCategories.togglePublish: a saved
// row PATCHes immediately (optimistic update, revert + toast on failure, and
// rememberSaved() re-baselines the snapshot — is_published IS in
// rowSnapshot), an unsaved row flips locally only and the page Save persists
// it via upsert. Unpublishing can trip the R10-03 backstop, same as the
// editor select, by design.
const togglePublish = async (row) => {
  if (publishingRowId.value === row.id) return;
  const next = !row.is_published;
  if (!row.id) {
    row.is_published = next;
    return;
  }
  row.is_published = next;
  publishingRowId.value = row.id;
  try {
    await api.patch(`/super-categories/${row.id}/`, { is_published: next });
    rememberSaved(row);
  } catch {
    row.is_published = !next;
    toast.show(t("stepPublish.publishFailed"), "error");
  } finally {
    publishingRowId.value = null;
  }
};

const mapServerErrorsToRow = (localId, fieldErrors = {}) => {
  Object.entries(fieldErrors).forEach(([field, message]) => setRowError(localId, field, message));
};

const saveAll = async () => {
  if (saving.value) return false;
  saving.value = true;
  status.value = "";
  if (!validateClient()) {
    status.value = t("stepSuperCategories.fixValidation");
    saving.value = false;
    return false;
  }
  try {
    const validRows = rows.filter((row) => row.name?.trim());
    const allowedTranslationLocales = availableContentLocales.value.map((locale) => locale.code).filter((locale) => locale !== defaultLocale.value);
    for (const row of validRows) {
      try {
        const saved = await superCategoryApi.upsert({
          ...row,
          position: Number(row.position) || 0,
          name_i18n: pickI18nMap(row.name_i18n, allowedTranslationLocales),
          // A3-04: description / description_i18n / image_url are editable in the
          // editor and were silently dropped by superCategoryApi.upsert's
          // whitelist — pass them explicitly (translations filtered to allowed
          // locales, like name_i18n) so the save actually persists them.
          description: String(row.description || "").trim(),
          description_i18n: pickI18nMap(row.description_i18n, allowedTranslationLocales),
          image_url: String(row.image_url || "").trim(),
          disabled_note: String(row.disabled_note || "").trim(),
        });
        row.id = saved.id;
        row.slug = saved.slug;
        row.description = saved.description ?? row.description;
        row.image_url = saved.image_url ?? row.image_url;
        row.category_count = Number(saved.category_count || row.category_count || 0);
        rememberSaved(row);
      } catch (error) {
        mapServerErrorsToRow(row.local_id, error?.fieldErrors || {});
        throw error;
      }
    }
    // No deferred-delete loop: deletes are immediate (see removeByLocalId) —
    // the old removedIds queue fired the DELETE inside saveAll, minutes after
    // the click, with no confirm.
    status.value = t("common.saved");
    toast.show(t("stepSuperCategories.savedToast"), "success");
    return true;
  } catch (error) {
    status.value = t("common.saveFailed");
    globalError.value = error?.message || t("stepSuperCategories.saveFailed");
    toast.show(globalError.value, "error");
    return false;
  } finally {
    saving.value = false;
  }
};

// Exposed so a parent (e.g. the onboarding Wizard's "Save & exit") can persist
// this step's edits before navigating away. Returns saveAll's boolean.
defineExpose({ saveAll });

onMounted(load);
</script>


