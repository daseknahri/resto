<template>
  <div class="ui-panel ui-reveal space-y-3 p-4">
    <div class="ui-section-band ui-reveal rounded-[24px] p-4 space-y-3">
      <div class="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p class="ui-kicker">{{ t("stepDishes.title") }}</p>
          <h2 class="text-xl font-semibold text-white sm:text-2xl">{{ itemPlural }}</h2>
        </div>
        <div class="flex flex-wrap gap-2">
          <button class="ui-btn-outline px-4 py-2 text-sm" type="button" :disabled="saving || hasActiveUploads" @click="saveAndNext">
            {{ saving ? t("common.saving") : hasActiveUploads ? t("stepDishes.uploading") : t("common.save") }}
          </button>
          <button type="button" class="ui-btn-outline gap-1.5 px-3 py-2 text-sm" @click="csvImportOpen = true">
            <AppIcon name="download" class="h-3.5 w-3.5" aria-hidden="true" />
            {{ t("stepDishes.csvImportBtn") }}
          </button>
          <button v-if="sortedCategoryOptions.length" type="button" class="ui-btn-outline gap-1.5 px-3 py-2 text-sm" @click="openBulkPriceModal">
            <AppIcon name="tag" class="h-3.5 w-3.5" aria-hidden="true" />
            {{ t("stepDishes.bulkPriceAdjust") }}
          </button>
          <button v-if="sortedCategoryOptions.length" type="button" class="ui-btn-primary px-4 py-2 text-sm" @click="openQuickDishModal">
            {{ t("stepDishes.addDishToCategory", { item: itemSingular }) }}
          </button>
        </div>
      </div>
      <div class="ui-scroll-row">
        <span class="ui-data-strip">{{ activeCategoryDishesFiltered.length }} {{ itemPlural }}</span>
        <span class="ui-data-strip">{{ sortedCategoryOptions.length }} {{ groupPlural }}</span>
        <button v-if="unassignedDishCount" type="button" class="ui-data-strip text-amber-200 underline" :aria-pressed="unassignedOnly ? 'true' : 'false'" @click="unassignedOnly = true">{{ t("stepDishes.unassignedWarning", { count: unassignedDishCount }) }}</button>
      </div>
    </div>

    <div v-if="dishes.some((d) => d.is_demo)" class="rounded-2xl border border-cyan-500/30 bg-cyan-500/8 p-4" role="status">
      <p class="text-sm font-semibold text-cyan-200">{{ t("stepDishes.demoCatalogueTitle") }}</p>
      <p class="mt-0.5 text-xs text-cyan-100/80">{{ t("stepDishes.demoCatalogueHint") }}</p>
      <button type="button" class="mt-2 rounded-full border border-cyan-500/40 px-3 py-1.5 text-xs font-semibold text-cyan-200" @click="clearDemoCatalogue">
        {{ t("stepDishes.clearDemoCatalogue") }}
      </button>
    </div>
    <div v-if="duplicateCodes.length" class="rounded-2xl border border-amber-500/30 bg-amber-500/8 p-4" role="status">
      <p class="text-sm font-semibold text-amber-200">{{ t("stepDishes.duplicateCodesTitle") }}</p>
      <p class="mt-0.5 text-xs text-amber-100/80">{{ t("stepDishes.duplicateCodesHint") }}</p>
      <ul class="mt-2 space-y-1 text-xs text-amber-100">
        <li v-for="dup in duplicateCodes" :key="`${dup.field}:${dup.code}`">
          <span class="font-mono font-semibold">{{ dup.code }}</span>
          <span class="text-amber-200/70"> ({{ dup.field === "sku" ? t("stepDishes.attrSku") : t("stepDishes.attrBarcode") }})</span>
          — {{ dup.sources.join(", ") }}
        </li>
      </ul>
    </div>

    <div v-if="!sortedCategoryOptions.length" class="ui-empty-state flex items-start gap-3 p-5">
      <span class="relative z-10 inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl border border-amber-400/30 bg-amber-500/10 text-amber-300 shadow-lg shadow-black/20">
        <AppIcon name="info" class="h-5 w-5" aria-hidden="true" />
      </span>
      <p class="relative z-10 text-sm text-amber-100">{{ t("stepDishes.addCategoriesFirst") }}</p>
    </div>

    <template v-else>
      <div class="ui-section-band ui-reveal space-y-3 rounded-[24px] p-4" :style="{ '--ui-delay': '28ms' }">
        <div class="grid gap-2 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto_auto] lg:items-end">
          <div class="space-y-1">
            <p class="text-xs font-semibold uppercase tracking-[0.16em] text-slate-400">{{ t("stepDishes.selectCategory") }}</p>
            <select v-model="activeCategoryId" :aria-label="t('stepDishes.selectCategory')" class="ui-input border-slate-700 bg-slate-950/70" @change="unassignedOnly = false">
              <option v-for="category in sortedCategoryOptions" :key="category.id" :value="String(category.id)">
                {{ categoryLabel(category) }} ({{ dishCountForCategory(category.id) }})
              </option>
            </select>
          </div>
          <label class="text-sm text-slate-300">
            <span class="sr-only">{{ t("common.search") }}</span>
            <input v-model.trim="dishSearch" type="search" class="ui-input border-slate-700 bg-slate-950/70" enterkeyhint="search" :placeholder="t('common.search')" :aria-label="t('common.search')" />
          </label>
          <button type="button" class="ui-btn-outline px-3 py-2 text-xs" :disabled="!hasPreviousCategory" @click="goToPreviousCategory">
            {{ t("stepDishes.previousCategory") }}
          </button>
          <button type="button" class="ui-btn-outline px-3 py-2 text-xs" :disabled="!hasNextCategory" @click="goToNextCategory">
            {{ t("stepDishes.nextCategory") }}
          </button>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <span class="ui-data-strip">{{ activeCategoryRecord?.name }}</span>
          <span class="ui-data-strip">{{ activeCategoryDishesFiltered.length }} {{ itemPlural }}</span>
          <button type="button" class="ui-btn-outline ui-press px-3 py-1 text-xs" @click="publishAllInCategory">
            {{ t("stepDishes.bulkPublish") }}
          </button>
          <button type="button" class="ui-btn-outline ui-press px-3 py-1 text-xs" @click="unpublishAllInCategory">
            {{ t("stepDishes.bulkUnpublish") }}
          </button>
          <button type="button" class="ui-btn-outline ui-press px-3 py-1 text-xs" @click="markAllAvailableInCategory">
            {{ t("stepDishes.bulkMarkAvailable") }}
          </button>
          <button type="button" class="ui-btn-outline ui-press px-3 py-1 text-xs text-rose-400/80 hover:text-rose-300" @click="markAllUnavailableInCategory">
            {{ t("stepDishes.bulkMarkUnavailable") }}
          </button>
          <button v-if="unassignedDishCount" type="button" class="ui-btn-outline ui-press px-3 py-1 text-xs" :aria-pressed="unassignedOnly ? 'true' : 'false'" @click="unassignedOnly = !unassignedOnly">
            {{ t("stepDishes.unassignedFilter", { count: unassignedDishCount }) }}
          </button>
        </div>
      </div>

      <div class="space-y-1.5 ui-reveal" :style="{ '--ui-delay': '56ms' }">
        <ul v-if="visibleDishes.length" class="space-y-1.5">
          <li
            v-for="(dish, index) in visibleDishes"
            :key="dish.local_id"
            class="ui-surface-lift ui-reveal group flex items-center gap-2.5 rounded-xl border border-slate-800 bg-slate-950/70 p-2 transition hover:border-slate-700 sm:gap-3 sm:p-2.5"
            :class="[dish.is_published ? '' : 'opacity-70', dragOverId === dish.local_id ? 'border-brand-secondary/60 bg-brand-secondary/5' : '']"
            :style="{ '--ui-delay': `${Math.min(index, 9) * 28}ms`, 'content-visibility': 'auto', 'contain-intrinsic-size': 'auto 68px' }"
            draggable="true"
            @dragstart="onDishDragStart(dish.local_id, $event)"
            @dragover.prevent="dragOverId = dish.local_id"
            @dragleave="dragOverId = null"
            @drop.prevent="onDishDrop(dish.local_id)"
            @dragend="dragOverId = null; draggingDishId = null"
          >
            <!-- Reorder: up/down buttons (touch/keyboard alternative to drag) -->
            <div class="flex shrink-0 flex-col">
              <button
                class="ui-press ui-touch-target flex items-center justify-center rounded text-slate-500 transition hover:text-white disabled:opacity-20"
                type="button" :disabled="!canMoveDishUp(dish.local_id)" :aria-label="t('common.moveUp')"
                @click="moveDish(dish.local_id, -1)"
              >
                <AppIcon name="chevronUp" class="h-4 w-4" aria-hidden="true" />
              </button>
              <button
                class="ui-press ui-touch-target flex items-center justify-center rounded text-slate-500 transition hover:text-white disabled:opacity-20"
                type="button" :disabled="!canMoveDishDown(dish.local_id)" :aria-label="t('common.moveDown')"
                @click="moveDish(dish.local_id, 1)"
              >
                <AppIcon name="chevronDown" class="h-4 w-4" aria-hidden="true" />
              </button>
            </div>

            <!-- Reorder: drag handle -->
            <div
              class="flex shrink-0 cursor-grab items-center justify-center rounded px-0.5 text-slate-500 transition hover:text-slate-300 active:cursor-grabbing"
              :aria-label="t('stepDishes.dragToReorder')"
              :title="t('stepDishes.dragToReorder')"
            >
              <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 16" fill="currentColor" class="h-4 w-4 shrink-0" aria-hidden="true">
                <circle cx="3" cy="3" r="1.2"/><circle cx="7" cy="3" r="1.2"/>
                <circle cx="3" cy="8" r="1.2"/><circle cx="7" cy="8" r="1.2"/>
                <circle cx="3" cy="13" r="1.2"/><circle cx="7" cy="13" r="1.2"/>
              </svg>
            </div>

            <!-- Thumbnail (placeholder when no image) -->
            <img
              v-if="dish.image_url"
              :src="dish.image_url" alt="" loading="lazy" decoding="async"
              class="h-11 w-11 shrink-0 rounded-lg border border-slate-700 object-cover"
              @error="$event.target.style.display='none'"
            />
            <div v-else class="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg border border-slate-800 bg-slate-900/80 text-slate-600">
              <AppIcon name="cart" class="h-4 w-4" />
            </div>

            <!-- Name + meta — the whole block opens the editor except the inline price badge -->
            <div class="min-w-0 flex-1">
              <button type="button" class="w-full text-start" :aria-label="`${t('common.edit')} ${dish.name || t('stepDishes.dishNamePlaceholder', { item: itemSingular })}`" @click="openDishEditor(dish.local_id)">
                <div class="flex items-center gap-1.5">
                  <span class="h-1.5 w-1.5 shrink-0 rounded-full" :class="dish.is_published ? 'bg-emerald-400' : 'bg-slate-600'" />
                  <h3 class="truncate text-sm font-semibold text-white">{{ dish.name || t("stepDishes.dishNamePlaceholder", { item: itemSingular }) }}</h3>
                </div>
              </button>
              <div class="mt-0.5 flex items-center gap-1.5 truncate text-xs text-slate-500">
                <!-- Inline price badge: tap to edit, blur/enter to commit -->
                <span
                  v-if="inlinePriceEditId !== dish.local_id"
                  class="cursor-pointer rounded border border-transparent px-1 font-semibold tabular-nums text-slate-300 transition hover:border-slate-600 hover:bg-slate-800"
                  :title="t('stepDishes.tapToEditPrice')"
                  role="button"
                  tabindex="0"
                  :aria-label="t('stepDishes.tapToEditPrice')"
                  @click.stop="startInlinePriceEdit(dish)"
                  @keydown.enter.space.prevent="startInlinePriceEdit(dish)"
                >{{ Number(dish.price || 0).toFixed(2) }}</span>
                <input
                  v-else
                  ref="inlinePriceInputRef"
                  v-model.number="inlinePriceValue"
                  type="number"
                  min="0"
                  step="0.01"
                  class="w-20 rounded border border-brand-secondary/60 bg-slate-900 px-1 py-0.5 text-xs font-semibold tabular-nums text-white outline-none focus:border-brand-secondary"
                  :aria-label="t('stepDishes.pricePlaceholder')"
                  @blur="commitInlinePrice(dish)"
                  @keydown.enter.prevent="commitInlinePrice(dish)"
                  @click.stop
                />
                <span v-if="Array.isArray(dish.options) && dish.options.length">· {{ dish.options.length }} {{ t("stepDishes.variantsTitle") }}</span>
                <span v-if="dish.option_groups?.length" class="text-sky-300">· {{ dish.option_groups.length }} {{ t("stepDishes.optionGroupsTitle") }}</span>
                <span v-if="dish.combo_components?.length" class="rounded-full border border-violet-500/40 bg-violet-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-violet-300">{{ t("combos.badge") }}</span>
                <span v-if="dish.is_available === false || dish.stock_qty === 0" class="rounded-full border border-rose-500/40 bg-rose-500/10 px-1.5 py-0.5 text-[10px] font-semibold text-rose-300">{{ t("stepDishes.outOfStock") }}</span>
                <span v-if="dish.attributes?.brand || dish.attributes?.unit" class="text-[11px] text-slate-500">· {{ [dish.attributes?.brand, dish.attributes?.unit].filter(Boolean).join(" · ") }}</span>
              </div>
              <p v-if="rowError(dish, 'price')" class="mt-0.5 text-[11px] text-red-300" role="alert">{{ rowError(dish, "price") }}</p>
            </div>

            <!-- Inline actions: availability switch - publish switch · edit · delete -->
            <div class="flex shrink-0 items-center gap-1.5">
              <label
                class="ui-touch-target inline-flex cursor-pointer items-center justify-center px-1"
                :title="dish.is_available === false ? t('stepDishes.outOfStock') : t('stepDishes.inStock')"
              >
                <input
                  v-model="dish.is_available"
                  type="checkbox"
                  class="peer sr-only"
                  role="switch"
                  data-testid="dish-availability-switch"
                  :aria-checked="dish.is_available === false ? 'false' : 'true'"
                  :aria-label="dish.is_available === false ? t('stepDishes.outOfStock') : t('stepDishes.inStock')"
                  @change="toggleDishAvailability(dish)"
                />
                <span class="relative h-5 w-9 rounded-full bg-rose-500/70 transition after:absolute after:start-0.5 after:top-0.5 after:h-4 after:w-4 after:rounded-full after:bg-white after:transition peer-checked:bg-amber-500/80 peer-checked:after:translate-x-4 rtl:peer-checked:after:-translate-x-4" />
              </label>
              <label
                class="ui-touch-target inline-flex cursor-pointer items-center justify-center px-1"
                :title="dish.is_published ? t('stepPublish.published') : t('stepPublish.draft')"
              >
                <input
                  v-model="dish.is_published"
                  type="checkbox"
                  class="peer sr-only"
                  role="switch"
                  :aria-checked="dish.is_published ? 'true' : 'false'"
                  :aria-label="dish.is_published ? t('stepPublish.published') : t('stepPublish.draft')"
                />
                <span class="relative h-5 w-9 rounded-full bg-slate-700 transition after:absolute after:start-0.5 after:top-0.5 after:h-4 after:w-4 after:rounded-full after:bg-white after:transition peer-checked:bg-emerald-500/80 peer-checked:after:translate-x-4 rtl:peer-checked:after:-translate-x-4" />
              </label>
              <button
                class="ui-press ui-touch-target flex items-center justify-center rounded-lg border border-slate-700 text-slate-300 transition hover:border-slate-500 hover:text-white"
                type="button" :aria-label="t('common.edit')" @click="openDishEditor(dish.local_id)"
              >
                <AppIcon name="pencil" class="h-3.5 w-3.5" />
              </button>
              <button
                class="ui-press ui-touch-target flex items-center justify-center rounded-lg border border-slate-700 text-slate-400 transition hover:border-slate-500 hover:text-white"
                type="button" :aria-label="t('stepDishes.cloneDish', { item: itemSingular })" :title="t('stepDishes.cloneDish', { item: itemSingular })" @click="cloneDish(dish.local_id)"
              >
                <AppIcon name="copy" class="h-3.5 w-3.5" />
              </button>
              <button
                class="ui-press ui-touch-target flex items-center justify-center rounded-lg border border-red-400/25 text-red-300 transition hover:border-red-400/50 hover:text-red-200"
                type="button" :aria-label="t('stepDishes.removeDish', { item: itemSingular })" @click="removeDishByLocalId(dish.local_id)"
              >
                <AppIcon name="trash" class="h-3.5 w-3.5" />
              </button>
            </div>
          </li>
        </ul>

        <div
          v-else
          class="ui-empty-state flex flex-col items-start gap-4 p-5 text-start sm:flex-row sm:items-center sm:justify-between"
        >
          <div class="relative z-10 flex items-start gap-3">
            <span class="inline-flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl border border-slate-700/70 bg-slate-900/75 text-[var(--color-secondary)] shadow-lg shadow-black/25">
              <AppIcon :name="dishSearch ? 'search' : 'filter'" class="h-5 w-5" aria-hidden="true" />
            </span>
            <div class="space-y-1">
              <p class="ui-kicker">{{ t("stepDishes.title") }}</p>
              <h3 class="text-base font-semibold text-white">{{ dishSearch ? `${t("common.search")} — 0` : unassignedOnly ? t("stepDishes.unassignedEmptyTitle") : t("stepDishes.emptyCategoryTitle", { category: activeCategoryRecord?.name || '' }) }}</h3>
              <p v-if="!dishSearch" class="max-w-xl text-sm text-slate-400">{{ t("stepDishes.emptyCategoryText") }}</p>
            </div>
          </div>
          <button v-if="!dishSearch" type="button" class="ui-btn-primary relative z-10 px-4 py-2 text-sm" @click="openQuickDishModal(activeCategoryId)">
            {{ t("stepDishes.addDishToCategory", { item: itemSingular }) }}
          </button>
        </div>
      </div>
    </template>

    <Teleport to="body">
      <div
        v-if="dishEditorModalOpen && editingDish"
        class="fixed inset-0 z-[2100] flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
        @click.self="closeDishEditor"
      >
        <div ref="dishEditorDialogRef" role="dialog" aria-modal="true" :aria-busy="savingDishNow" aria-labelledby="step-dishes-editor-dialog-title" tabindex="-1" class="max-h-[92dvh] w-full max-w-4xl overflow-y-auto rounded-2xl border border-slate-700 bg-slate-950 shadow-2xl">
          <div class="sticky top-0 z-10 flex items-center justify-between gap-3 border-b border-slate-800 bg-slate-950/95 px-4 py-4 sm:px-5">
            <div class="space-y-1">
              <p class="ui-kicker">{{ itemPlural }}</p>
              <h3 id="step-dishes-editor-dialog-title" class="text-lg font-semibold text-white">{{ t("stepDishes.editDish", { item: itemSingular }) }}</h3>
            </div>
            <button type="button" class="ui-btn-outline px-3 py-1.5 text-xs" :disabled="savingDishNow" @click="closeDishEditor">{{ t("common.close") }}</button>
          </div>

          <!-- Heavy41 A: teleported editor edits the live row; without
               its own fieldset, edits during saveDishNow were snapshot
               by rememberSaved as saved though never sent. -->
          <fieldset class="m-0 min-w-0 border-0 p-0" :disabled="savingDishNow">
          <div class="space-y-4 px-4 pt-4 pb-5 sm:px-5 sm:pt-5">
            <div class="ui-scroll-row">
              <span class="ui-data-strip">{{ activeCategoryRecord?.name || t("stepDishes.selectCategory") }}</span>
              <span class="ui-data-strip">{{ t("stepDishes.pricePlaceholder") }}: {{ Number(editingDish.price || 0).toFixed(2) }}</span>
              <span class="ui-data-strip">{{ t("stepDishes.variantsTitle") }}: {{ Array.isArray(editingDish.options) ? editingDish.options.length : 0 }}</span>
            </div>

            <div class="rounded-2xl border border-slate-800 bg-slate-900/45 p-4">
              <div class="grid gap-3 sm:grid-cols-2">
                <div class="space-y-1">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <p class="text-xs text-slate-400">{{ t("stepDishes.dishNamePlaceholder", { item: itemSingular }) }}</p>
                    <div class="flex flex-wrap gap-1">
                      <button
                        v-for="locale in availableContentLocales"
                        :key="`dish-name-${locale.code}`"
                        type="button"
                        :aria-pressed="dishFieldLocales.name === locale.code"
                        class="rounded-full border px-2.5 py-1 text-[11px] font-semibold transition-colors"
                        :class="dishFieldLocales.name === locale.code ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700 text-slate-200 hover:border-brand-secondary'"
                        @click="dishFieldLocales.name = locale.code"
                      >
                        {{ locale.nativeLabel }}
                      </button>
                      <button
                        v-if="dishFieldLocales.name !== defaultLocale && localizedDishFieldValue(editingDish, 'name', defaultLocale)"
                        type="button"
                        class="rounded-full border border-sky-700/60 px-2.5 py-1 text-[11px] font-semibold text-sky-300 transition-colors hover:border-sky-500 hover:text-sky-200 disabled:opacity-50"
                        :disabled="dishTranslating[`${editingDish.local_id}_name`]"
                        @click="runDishTranslate(editingDish, 'name', dishFieldLocales.name)"
                      >
                        {{ dishTranslating[`${editingDish.local_id}_name`] ? t("common.translating") : t("common.translate") }}
                      </button>
                    </div>
                  </div>
                  <input
                    type="text"
                    :value="localizedDishFieldValue(editingDish, 'name', dishFieldLocales.name)"
                    class="ui-input"
                    :class="rowError(editingDish, 'name') ? 'border-red-400' : 'border-slate-700'"
                    :placeholder="t('stepDishes.dishNamePlaceholder', { item: itemSingular })"
                    :aria-label="t('stepDishes.dishNamePlaceholder', { item: itemSingular })"
                    :aria-invalid="rowError(editingDish, 'name') ? 'true' : undefined"
                    :aria-describedby="rowError(editingDish, 'name') ? `step-dishes-name-error-${editingDish.local_id}` : undefined"
                    @input="setLocalizedDishFieldValue(editingDish, 'name', dishFieldLocales.name, $event.target.value)"
                  />
                  <p v-if="rowError(editingDish, 'name')" :id="`step-dishes-name-error-${editingDish.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, "name") }}</p>
                </div>

                <div class="space-y-1">
                  <p class="text-[11px] text-slate-400">{{ t("stepDishes.selectCategory") }}</p>
                  <select
                    v-model="editingDish.category"
                    :aria-label="t('stepDishes.selectCategory')"
                    class="ui-input"
                    :class="rowError(editingDish, 'category') ? 'border-red-400' : 'border-slate-700'"
                    :aria-invalid="rowError(editingDish, 'category') ? 'true' : undefined"
                    :aria-describedby="rowError(editingDish, 'category') ? `step-dishes-category-error-${editingDish.local_id}` : undefined"
                    @change="clearRowError(editingDish.local_id, 'category')"
                  >
                    <option disabled value="">{{ t("stepDishes.selectCategory") }}</option>
                    <option v-for="cat in sortedCategoryOptions" :key="cat.id" :value="String(cat.id)">{{ categoryLabel(cat) }}</option>
                  </select>
                  <p v-if="rowError(editingDish, 'category')" :id="`step-dishes-category-error-${editingDish.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, "category") }}</p>
                </div>

                <div class="space-y-1">
                  <p class="text-[11px] text-slate-400">{{ t("stepDishes.pricePlaceholder") }}</p>
                  <input
                    v-model.number="editingDish.price"
                    type="number"
                    min="0"
                    step="0.01"
                    class="ui-input"
                    :class="rowError(editingDish, 'price') ? 'border-red-400' : 'border-slate-700'"
                    :placeholder="t('stepDishes.pricePlaceholder')"
                    :aria-label="t('stepDishes.pricePlaceholder')"
                    :aria-invalid="rowError(editingDish, 'price') ? 'true' : undefined"
                    :aria-describedby="rowError(editingDish, 'price') ? `step-dishes-price-error-${editingDish.local_id}` : undefined"
                    @input="clearRowError(editingDish.local_id, 'price')"
                  />
                  <p v-if="rowError(editingDish, 'price')" :id="`step-dishes-price-error-${editingDish.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, "price") }}</p>
                </div>

                <div class="space-y-1">
                  <p class="text-[11px] text-slate-400">{{ t("stepDishes.dishSlug", { item: itemSingular }) }}</p>
                  <input
                    v-model.trim="editingDish.slug"
                    type="text"
                    class="ui-input border-slate-700 font-mono text-sm"
                    :placeholder="t('stepDishes.dishSlug', { item: itemSingular })"
                    :aria-label="t('stepDishes.dishSlug', { item: itemSingular })"
                    :aria-invalid="rowError(editingDish, 'slug') ? 'true' : undefined"
                    :aria-describedby="rowError(editingDish, 'slug') ? `step-dishes-slug-error-${editingDish.local_id}` : undefined"
                    @input="clearRowError(editingDish.local_id, 'slug')"
                  />
                  <p v-if="rowError(editingDish, 'slug')" :id="`step-dishes-slug-error-${editingDish.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, "slug") }}</p>
                </div>

                <!-- Stock qty — null = unlimited; positive integer = tracked inventory -->
                <div class="space-y-1">
                  <p class="text-[11px] text-slate-400">{{ t("stepDishes.stockQtyLabel") }}</p>
                  <input
                    :value="editingDish.stock_qty ?? ''"
                    type="number"
                    min="0"
                    step="1"
                    class="ui-input border-slate-700"
                    :aria-label="t('stepDishes.stockQtyLabel')"
                    :placeholder="t('stepDishes.stockQtyPlaceholder')"
                    @change="editingDish.stock_qty = $event.target.value === '' ? null : Math.max(0, parseInt($event.target.value, 10) || 0)"
                  />
                  <p class="text-[10px] text-slate-600">{{ t("stepDishes.stockQtyHint") }}</p>
                </div>

                <div
                  class="rounded-xl border border-dashed p-3 transition-colors"
                  :class="draggingRows[editingDish.local_id] ? 'border-brand-secondary bg-brand-secondary/10' : 'border-slate-700 bg-slate-900/40'"
                  @dragenter="setDragState(editingDish.local_id, true)"
                  @dragleave="setDragState(editingDish.local_id, false)"
                  @dragover="preventDropDefaults"
                  @drop="dropImage(editingDish, $event)">
                  <div class="flex flex-wrap items-center justify-between gap-3">
                    <div class="flex min-w-0 items-center gap-3">
                      <img v-if="editingDish.image_url" :src="editingDish.image_url" alt="" loading="lazy" decoding="async" class="h-12 w-12 rounded-xl border border-slate-700 object-cover" @error="$event.target.style.display='none'" />
                      <div class="min-w-0">
                        <p class="text-xs font-medium text-slate-100">{{ t("stepDishes.uploadImage") }}</p>
                        <p class="text-xs text-slate-500">{{ t("stepDishes.acceptedFormats") }}</p>
                      </div>
                    </div>
                    <div class="flex flex-wrap items-center gap-2">
                      <label class="rounded-full border border-slate-700 px-3 py-1.5 text-xs text-slate-100 cursor-pointer hover:border-brand-secondary">
                        {{ uploadingRows[editingDish.local_id] ? t("stepDishes.uploadingProgress", { progress: uploadProgressRows[editingDish.local_id] || 0 }) : t("stepDishes.uploadImage") }}
                        <input type="file" accept="image/*" class="hidden" :disabled="uploadingRows[editingDish.local_id]" @change="uploadImage(editingDish, $event)" />
                      </label>
                      <button
                        v-if="editingDish.image_url"
                        type="button"
                        class="rounded-full border border-slate-700 px-3 py-1.5 text-xs text-slate-100 hover:border-red-400 hover:text-red-300"
                        @click="clearImage(editingDish)"
                      >
                        {{ t("stepDishes.removeImage") }}
                      </button>
                    </div>
                  </div>
                  <p class="mt-3 text-xs text-slate-500">{{ t("stepDishes.dropImageHint") }}</p>
                  <div v-if="uploadingRows[editingDish.local_id]" class="mt-3 h-1.5 w-full rounded bg-slate-800 overflow-hidden">
                    <div class="h-full bg-emerald-400 transition-all duration-150" :style="{ width: `${uploadProgressRows[editingDish.local_id] || 0}%` }"></div>
                  </div>
                </div>
              </div>
            </div>

            <div class="rounded-2xl border border-slate-800 bg-slate-900/45 p-4 space-y-3">
              <div class="space-y-1">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <p class="text-xs text-slate-400">{{ t("stepDishes.descriptionPlaceholder") }}</p>
                  <div class="flex flex-wrap gap-1">
                    <button
                      v-for="locale in availableContentLocales"
                      :key="`dish-description-${locale.code}`"
                      type="button"
                      :aria-pressed="dishFieldLocales.description === locale.code"
                      class="rounded-full border px-2.5 py-1 text-[11px] font-semibold transition-colors"
                      :class="dishFieldLocales.description === locale.code ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700 text-slate-200 hover:border-brand-secondary'"
                      @click="dishFieldLocales.description = locale.code"
                    >
                      {{ locale.nativeLabel }}
                    </button>
                    <button
                      v-if="dishFieldLocales.description !== defaultLocale && localizedDishFieldValue(editingDish, 'description', defaultLocale)"
                      type="button"
                      class="rounded-full border border-sky-700/60 px-2.5 py-1 text-[11px] font-semibold text-sky-300 transition-colors hover:border-sky-500 hover:text-sky-200 disabled:opacity-50"
                      :disabled="dishTranslating[`${editingDish.local_id}_description`]"
                      @click="runDishTranslate(editingDish, 'description', dishFieldLocales.description)"
                    >
                      {{ dishTranslating[`${editingDish.local_id}_description`] ? t("common.translating") : t("common.translate") }}
                    </button>
                  </div>
                </div>
                <textarea
                  :value="localizedDishFieldValue(editingDish, 'description', dishFieldLocales.description)"
                  rows="3"
                  class="ui-textarea"
                  :class="rowError(editingDish, 'description') ? 'border-red-400' : 'border-slate-700'"
                  :aria-label="t('common.description')"
                  :aria-invalid="rowError(editingDish, 'description') ? 'true' : undefined"
                  :aria-describedby="rowError(editingDish, 'description') ? `step-dishes-description-error-${editingDish.local_id}` : undefined"
                  :placeholder="t('stepDishes.descriptionPlaceholder')"
                  @input="setLocalizedDishFieldValue(editingDish, 'description', dishFieldLocales.description, $event.target.value)"
                ></textarea>
              </div>
              <p v-if="rowError(editingDish, 'description')" :id="`step-dishes-description-error-${editingDish.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, "description") }}</p>

              <div class="rounded-xl border border-slate-800 bg-slate-900/60 p-3 space-y-2">
                <p class="text-sm font-semibold text-slate-100">{{ t("stepDishes.tagsTitle") }}</p>
                <div class="flex flex-wrap gap-2">
                  <label
                    v-for="tag in DISH_TAGS"
                    :key="tag"
                    class="inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-3 py-1 text-xs transition-colors select-none"
                    :class="editingDish.tags?.includes(tag) ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700 text-slate-300 hover:border-slate-600'"
                  >
                    <input type="checkbox" class="sr-only" :checked="editingDish.tags?.includes(tag)" @change="toggleTag(editingDish, tag, $event.target.checked)" />
                    {{ t(`stepDishes.tag_${tag}`) }}
                  </label>
                </div>
              </div>

              <!-- Allergen declarations (food-ish types only: a retail /
                   pharmacy / other shop never sees allergen wording) -->
              <div v-if="showsAllergens(tenant.businessType)" class="rounded-xl border border-slate-800 bg-slate-900/60 p-3 space-y-2">
                <div class="flex items-center justify-between gap-2">
                  <p class="text-sm font-semibold text-slate-100">{{ t("stepDishes.allergensTitle") }}</p>
                  <p class="text-[10px] text-slate-500">{{ t("stepDishes.allergensHint") }}</p>
                </div>
                <div class="flex flex-wrap gap-2">
                  <label
                    v-for="allergen in ALLERGENS"
                    :key="allergen"
                    class="inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-3 py-1 text-xs transition-colors select-none"
                    :class="editingDish.allergens?.includes(allergen) ? 'border-amber-400/70 bg-amber-400/10 text-amber-300' : 'border-slate-700 text-slate-300 hover:border-amber-400/40'"
                  >
                    <input type="checkbox" class="sr-only" :checked="editingDish.allergens?.includes(allergen)" @change="toggleAllergen(editingDish, allergen, $event.target.checked)" />
                    {{ t(`stepDishes.allergen_${allergen}`) }}
                  </label>
                </div>
              </div>

              <!-- Product details (retail only) -->
              <div v-if="isShop" class="rounded-xl border border-slate-800 bg-slate-900/60 p-3 space-y-2">
                <div>
                  <p class="text-sm font-semibold text-slate-100">{{ t("stepDishes.productDetails") }}</p>
                  <p class="text-xs text-slate-500">{{ t("stepDishes.productDetailsHint") }}</p>
                </div>
                <div class="grid gap-2 sm:grid-cols-2">
                  <div class="space-y-1">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.attrSku") }}</p>
                    <input
                      v-model.trim="editingDish.attributes.sku"
                      type="text"
                      class="ui-input border-slate-700"
                      :aria-label="t('stepDishes.attrSku')"
                      :placeholder="t('stepDishes.attrSku')"
                    />
                  </div>
                  <div class="space-y-1">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.attrBarcode") }}</p>
                    <input
                      v-model.trim="editingDish.attributes.barcode"
                      type="text"
                      class="ui-input border-slate-700"
                      :aria-label="t('stepDishes.attrBarcode')"
                      :placeholder="t('stepDishes.attrBarcode')"
                    />
                  </div>
                  <div class="space-y-1">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.attrBrand") }}</p>
                    <input
                      v-model.trim="editingDish.attributes.brand"
                      type="text"
                      class="ui-input border-slate-700"
                      :aria-label="t('stepDishes.attrBrand')"
                      :placeholder="t('stepDishes.attrBrand')"
                    />
                  </div>
                  <div class="space-y-1">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.sellingMode") }}</p>
                    <select v-model="editingDish.selling_mode" class="ui-input border-slate-700" :aria-label="t('stepDishes.sellingMode')">
                      <option value="piece">{{ t("stepDishes.sellingModePiece") }}</option>
                      <option value="weight">{{ t("stepDishes.sellingModeWeight") }}</option>
                      <option value="quote">{{ t("stepDishes.sellingModeQuote") }}</option>
                      <option value="service">{{ t("stepDishes.sellingModeService") }}</option>
                    </select>
                    <p v-if="editingDish.selling_mode === 'quote' || editingDish.selling_mode === 'service'" class="text-[11px] text-amber-300">{{ t("stepDishes.sellingModeQuoteHint") }}</p>
                  </div>
                  <div class="space-y-1">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.priceVisibility") }}</p>
                    <select v-model="editingDish.price_visibility" class="ui-input border-slate-700" :aria-label="t('stepDishes.priceVisibility')">
                      <option value="public">{{ t("stepDishes.pricePublic") }}</option>
                      <option value="on_request">{{ t("stepDishes.priceOnRequest") }}</option>
                    </select>
                  </div>
                  <div class="space-y-1">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.packMinQty") }}</p>
                    <input v-model.number="editingDish.pack_min_qty" type="number" min="1" step="1" class="ui-input border-slate-700" :aria-label="t('stepDishes.packMinQty')" placeholder="12" :aria-invalid="rowError(editingDish, 'pack_min_qty') ? 'true' : undefined" :aria-describedby="rowError(editingDish, 'pack_min_qty') ? `step-dishes-pack-min-error-${editingDish.local_id}` : undefined" @input="clearRowError(editingDish.local_id, 'pack_min_qty')" />
                    <p v-if="rowError(editingDish, 'pack_min_qty')" :id="`step-dishes-pack-min-error-${editingDish.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, "pack_min_qty") }}</p>
                  </div>
                  <div class="space-y-1">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.packStepQty") }}</p>
                    <input v-model.number="editingDish.pack_step_qty" type="number" min="1" step="1" class="ui-input border-slate-700" :aria-label="t('stepDishes.packStepQty')" placeholder="6" :aria-invalid="rowError(editingDish, 'pack_step_qty') ? 'true' : undefined" :aria-describedby="rowError(editingDish, 'pack_step_qty') ? `step-dishes-pack-step-error-${editingDish.local_id}` : undefined" @input="clearRowError(editingDish.local_id, 'pack_step_qty')" />
                    <p v-if="rowError(editingDish, 'pack_step_qty')" :id="`step-dishes-pack-step-error-${editingDish.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, "pack_step_qty") }}</p>
                  </div>
                  <label class="flex items-center gap-2 text-xs text-slate-300 select-none">
                    <input v-model="editingDish.stock_on_confirmation" type="checkbox" class="h-4 w-4 rounded border-slate-600 bg-slate-900 text-brand-secondary" />
                    {{ t("stepDishes.stockOnConfirmation") }}
                  </label>
                  <p v-if="editingDish.is_demo" class="text-[11px] text-cyan-300">{{ t("stepDishes.demoRowHint") }}</p>
                  <div v-if="editingDish.selling_mode === 'weight'" class="space-y-1">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.unitStep") }}</p>
                    <input v-model.number="editingDish.unit_step" type="number" min="0.001" step="0.001" class="ui-input border-slate-700" :aria-label="t('stepDishes.unitStep')" placeholder="0.250" :aria-invalid="rowError(editingDish, 'unit_step') ? 'true' : undefined" :aria-describedby="rowError(editingDish, 'unit_step') ? `step-dishes-unit-step-error-${editingDish.local_id}` : undefined" @input="clearRowError(editingDish.local_id, 'unit_step')" />
                    <p v-if="rowError(editingDish, 'unit_step')" :id="`step-dishes-unit-step-error-${editingDish.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, "unit_step") }}</p>
                  </div>
                  <div v-if="editingDish.selling_mode === 'weight'" class="space-y-1">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.minQty") }}</p>
                    <input v-model.number="editingDish.min_qty" type="number" min="0.001" step="0.001" class="ui-input border-slate-700" :aria-label="t('stepDishes.minQty')" placeholder="0.250" :aria-invalid="rowError(editingDish, 'min_qty') ? 'true' : undefined" :aria-describedby="rowError(editingDish, 'min_qty') ? `step-dishes-min-qty-error-${editingDish.local_id}` : undefined" @input="clearRowError(editingDish.local_id, 'min_qty')" />
                    <p v-if="rowError(editingDish, 'min_qty')" :id="`step-dishes-min-qty-error-${editingDish.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, "min_qty") }}</p>
                  </div>
                  <div v-if="editingDish.selling_mode === 'weight'" class="space-y-1">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.weightTolerance") }}</p>
                    <input v-model.number="editingDish.weight_tolerance_pct" type="number" min="0" max="50" step="1" class="ui-input border-slate-700" :aria-label="t('stepDishes.weightTolerance')" placeholder="10" :aria-invalid="rowError(editingDish, 'weight_tolerance_pct') ? 'true' : undefined" :aria-describedby="rowError(editingDish, 'weight_tolerance_pct') ? `step-dishes-tolerance-error-${editingDish.local_id}` : undefined" @input="clearRowError(editingDish.local_id, 'weight_tolerance_pct')" />
                    <p v-if="rowError(editingDish, 'weight_tolerance_pct')" :id="`step-dishes-tolerance-error-${editingDish.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, "weight_tolerance_pct") }}</p>
                  </div>
                  <div class="space-y-1 sm:col-span-2">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.galleryUrls") }}</p>
                    <textarea
                      :value="(editingDish.gallery_urls || []).join('\n')"
                      rows="3"
                      class="ui-input border-slate-700"
                      :aria-label="t('stepDishes.galleryUrls')"
                      :placeholder="t('stepDishes.galleryUrlsPlaceholder')"
                      @input="editingDish.gallery_urls = normalizeGalleryUrls($event.target.value.split('\n'))"
                    ></textarea>
                    <!-- Heavy26 C: upload gallery photos instead of pasting URLs -->
                    <div v-if="(editingDish.gallery_urls || []).length" class="flex flex-wrap gap-2 pt-1">
                      <span v-for="(url, gi) in editingDish.gallery_urls" :key="url" class="relative">
                        <img :src="url" alt="" loading="lazy" decoding="async" class="h-14 w-14 rounded-xl border border-slate-700 object-cover" @error="$event.target.style.display='none'" />
                        <button
                          type="button"
                          class="absolute -end-1 -top-1 flex h-5 w-5 items-center justify-center rounded-full bg-slate-900 text-[11px] text-slate-200 ring-1 ring-slate-600"
                          :aria-label="t('stepDishes.removeImage')"
                          @click="editingDish.gallery_urls = editingDish.gallery_urls.filter((_, i) => i !== gi)"
                        >x</button>
                        <span class="mt-0.5 flex justify-between">
                          <button type="button" class="rounded border border-slate-700 px-1 text-[10px] text-slate-400 disabled:opacity-30" :disabled="gi === 0" :aria-label="t('stepDishes.movePhotoEarlier')" @click="editingDish.gallery_urls = moveGalleryUrl(editingDish.gallery_urls, gi, -1)">‹</button>
                          <button type="button" class="rounded border border-slate-700 px-1 text-[10px] text-slate-400 disabled:opacity-30" :disabled="gi === editingDish.gallery_urls.length - 1" :aria-label="t('stepDishes.movePhotoLater')" @click="editingDish.gallery_urls = moveGalleryUrl(editingDish.gallery_urls, gi, 1)">›</button>
                        </span>
                      </span>
                    </div>
                    <label
                      v-if="(editingDish.gallery_urls || []).length < 8"
                      class="mt-1 inline-block rounded-full border border-slate-700 px-3 py-1.5 text-xs text-slate-100 cursor-pointer hover:border-brand-secondary"
                    >
                      {{ uploadingRows[editingDish.local_id] ? t("stepDishes.uploadingProgress", { progress: uploadProgressRows[editingDish.local_id] || 0 }) : t("stepDishes.uploadImage") }}
                      <input type="file" accept="image/*" multiple class="hidden" :disabled="uploadingRows[editingDish.local_id]" @change="uploadGalleryImages(editingDish, $event)" />
                    </label>
                  </div>
                  <div class="space-y-1">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.attrUnit") }}</p>
                    <input
                      v-model.trim="editingDish.attributes.unit"
                      type="text"
                      class="ui-input border-slate-700"
                      :aria-label="t('stepDishes.attrUnit')"
                      :placeholder="t('stepDishes.attrUnitPlaceholder')"
                    />
                  </div>
                  <!-- Heavy36 C: pharmacy/parapharmacy traceability.
                       Expiry/lot/age + medicine flags feed the
                       order-time guardrails; medicines are in-store
                       only, never sold or delivered online. -->
                  <div class="space-y-1">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.attrExpiryDate") }}</p>
                    <input v-model="editingDish.attributes.expiry_date" type="date" class="ui-input border-slate-700" :aria-label="t('stepDishes.attrExpiryDate')" />
                  </div>
                  <div class="space-y-1">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.attrLotNumber") }}</p>
                    <input v-model.trim="editingDish.attributes.lot_number" type="text" maxlength="64" class="ui-input border-slate-700" :aria-label="t('stepDishes.attrLotNumber')" :placeholder="t('stepDishes.attrLotNumber')" />
                  </div>
                  <div class="space-y-1">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.attrMinAge") }}</p>
                    <input v-model.number="editingDish.attributes.min_age" type="number" min="0" max="99" step="1" class="ui-input border-slate-700" :aria-label="t('stepDishes.attrMinAge')" placeholder="18" />
                  </div>
                  <div class="space-y-2 sm:col-span-2">
                    <label class="flex items-center gap-2 text-xs text-slate-300 select-none">
                      <input type="checkbox" class="h-4 w-4 rounded border-slate-600 bg-slate-900 text-brand-secondary" :checked="editingDish.attributes.prescription_only === 'true'" @change="editingDish.attributes.prescription_only = $event.target.checked ? 'true' : ''" />
                      {{ t("stepDishes.attrPrescriptionOnly") }}
                    </label>
                    <label class="flex items-center gap-2 text-xs text-slate-300 select-none">
                      <input type="checkbox" class="h-4 w-4 rounded border-slate-600 bg-slate-900 text-brand-secondary" :checked="editingDish.attributes.regulated_medicine === 'true'" @change="editingDish.attributes.regulated_medicine = $event.target.checked ? 'true' : ''" />
                      {{ t("stepDishes.attrRegulatedMedicine") }}
                    </label>
                    <p class="text-[11px] text-amber-300">{{ t("stepDishes.attrMedicineHint") }}</p>
                  </div>
                </div>
              </div>

              <!-- Availability schedule -->
              <div class="rounded-xl border border-slate-800 bg-slate-900/60 p-3 space-y-3">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p class="text-sm font-semibold text-slate-100">{{ t("stepDishes.availabilityTitle") }}</p>
                    <p class="text-xs text-slate-500">{{ t("stepDishes.availabilityHint") }}</p>
                  </div>
                  <label class="inline-flex cursor-pointer items-center gap-2 text-xs text-slate-300 select-none">
                    <input
                      type="checkbox"
                      :checked="!!editingDish.availability_schedule"
                      class="h-4 w-4 rounded border-slate-600 bg-slate-900 text-brand-secondary"
                      @change="toggleDishAvailabilitySchedule(editingDish, $event.target.checked)"
                    />
                    {{ t("stepDishes.availabilityRestrict") }}
                  </label>
                </div>

                <div v-if="editingDish.availability_schedule" class="space-y-3">
                  <div class="space-y-1.5">
                    <p class="text-xs text-slate-400">{{ t("stepDishes.availabilityDays") }}</p>
                    <div class="flex flex-wrap gap-2">
                      <label
                        v-for="day in WEEKDAYS"
                        :key="day.key"
                        class="inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-3 py-1 text-xs transition-colors select-none"
                        :class="(editingDish.availability_schedule.days || []).includes(day.key)
                          ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary'
                          : 'border-slate-700 text-slate-300 hover:border-slate-600'"
                      >
                        <input
                          type="checkbox"
                          class="sr-only"
                          :checked="(editingDish.availability_schedule.days || []).includes(day.key)"
                          @change="toggleAvailabilityDay(editingDish, day.key, $event.target.checked)"
                        />
                        {{ t(`stepDishes.weekday_${day.key}`) }}
                      </label>
                    </div>
                    <p class="text-[10px] text-slate-600">{{ t("stepDishes.availabilityDaysHint") }}</p>
                  </div>

                  <div class="flex flex-wrap items-end gap-4">
                    <div class="space-y-1">
                      <p class="text-xs text-slate-400">{{ t("stepDishes.availabilityFrom") }}</p>
                      <input
                        v-model="editingDish.availability_schedule.time_start"
                        type="time"
                        class="ui-input w-32 border-slate-700"
                        :aria-label="t('stepDishes.availabilityFrom')"
                        :aria-invalid="rowError(editingDish, 'availability_schedule') ? 'true' : undefined"
                        :aria-describedby="rowError(editingDish, 'availability_schedule') ? `step-dishes-availability-error-${editingDish.local_id}` : undefined"
                      />
                    </div>
                    <div class="space-y-1">
                      <p class="text-xs text-slate-400">{{ t("stepDishes.availabilityTo") }}</p>
                      <input
                        v-model="editingDish.availability_schedule.time_end"
                        type="time"
                        class="ui-input w-32 border-slate-700"
                        :aria-label="t('stepDishes.availabilityTo')"
                        :aria-invalid="rowError(editingDish, 'availability_schedule') ? 'true' : undefined"
                        :aria-describedby="rowError(editingDish, 'availability_schedule') ? `step-dishes-availability-error-${editingDish.local_id}` : undefined"
                      />
                    </div>
                    <p class="pb-1 text-[10px] text-slate-600">{{ t("stepDishes.availabilityTimeHint") }}</p>
                  </div>
                  <p v-if="rowError(editingDish, 'availability_schedule')" :id="`step-dishes-availability-error-${editingDish.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, "availability_schedule") }}</p>
                </div>
              </div>

              <div class="rounded-xl border border-slate-800 bg-slate-900/60 p-3 space-y-2">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <p class="text-sm font-semibold text-slate-100">{{ t("stepDishes.variantsTitle") }}</p>
              <button
                type="button"
                class="ui-btn-outline ui-press px-3 py-1.5 text-xs"
                @click="addOption(editingDish)"
              >
                {{ t("stepDishes.addVariant") }}
              </button>
            </div>
            <p class="text-xs text-slate-500">{{ t("stepDishes.variantsHint") }}</p>

            <div v-if="editingDish.options?.length" class="space-y-2">
              <div
                v-for="(option, optIdx) in editingDish.options"
                :key="option.local_id"
                class="rounded-lg border border-slate-800 bg-slate-900/70 p-3"
              >
                <div class="grid gap-2 sm:grid-cols-[1fr,130px,130px,auto] sm:items-center">
                  <div class="space-y-1">
                    <div class="flex flex-wrap items-center justify-between gap-2">
                      <p class="text-[11px] text-slate-400">{{ t("stepDishes.variantNamePlaceholder") }}</p>
                      <div class="flex flex-wrap gap-1">
                        <button
                          v-for="locale in availableContentLocales"
                          :key="`variant-name-${option.local_id}-${locale.code}`"
                          type="button"
                          :aria-pressed="dishFieldLocales.variantName === locale.code"
                          class="rounded-full border px-2 py-0.5 text-[10px] font-semibold transition-colors"
                          :class="dishFieldLocales.variantName === locale.code ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700 text-slate-200 hover:border-brand-secondary'"
                          @click="dishFieldLocales.variantName = locale.code"
                        >
                          {{ locale.nativeLabel }}
                        </button>
                      </div>
                    </div>
                    <input
                      type="text"
                      :value="localizedVariantNameValue(option, dishFieldLocales.variantName)"
                      class="ui-input"
                      :class="rowError(editingDish, optionFieldKey(option, 'name')) ? 'border-red-400' : 'border-slate-700'"
                      :placeholder="t('stepDishes.variantNamePlaceholder')"
                      :aria-label="t('stepDishes.variantNamePlaceholder')"
                      :aria-invalid="rowError(editingDish, optionFieldKey(option, 'name')) ? 'true' : undefined"
                      :aria-describedby="rowError(editingDish, optionFieldKey(option, 'name')) ? `step-dishes-opt-name-error-${option.local_id}` : undefined"
                      @input="setLocalizedVariantNameValue(editingDish, option, dishFieldLocales.variantName, $event.target.value)"
                    />
                  </div>
                  <input
                    v-model.number="option.price_delta"
                    type="number"
                    min="0"
                    step="0.01"
                    class="ui-input"
                    :class="rowError(editingDish, optionFieldKey(option, 'price_delta')) ? 'border-red-400' : 'border-slate-700'"
                    :placeholder="t('stepDishes.extraPricePlaceholder')"
                    :aria-label="t('stepDishes.extraPricePlaceholder')"
                    :aria-invalid="rowError(editingDish, optionFieldKey(option, 'price_delta')) ? 'true' : undefined"
                    :aria-describedby="rowError(editingDish, optionFieldKey(option, 'price_delta')) ? `step-dishes-opt-price-error-${option.local_id}` : undefined"
                    @input="clearRowError(editingDish.local_id, optionFieldKey(option, 'price_delta'))"
                  />
                  <input
                    v-model.number="option.max_select"
                    type="number"
                    min="1"
                    step="1"
                    class="ui-input"
                    :class="rowError(editingDish, optionFieldKey(option, 'max_select')) ? 'border-red-400' : 'border-slate-700'"
                    :placeholder="t('stepDishes.maxSelectPlaceholder')"
                    :aria-label="t('stepDishes.maxSelectPlaceholder')"
                    :aria-invalid="rowError(editingDish, optionFieldKey(option, 'max_select')) ? 'true' : undefined"
                    :aria-describedby="rowError(editingDish, optionFieldKey(option, 'max_select')) ? `step-dishes-opt-maxselect-error-${option.local_id}` : undefined"
                    @input="clearRowError(editingDish.local_id, optionFieldKey(option, 'max_select'))"
                  />
                  <button
                    type="button"
                    class="rounded-full border border-slate-700 px-3 py-2 text-xs text-red-200 hover:border-red-400/60"
                    :aria-label="`${t('stepDishes.remove')} ${localizedVariantNameValue(option, dishFieldLocales.variantName) || t('stepDishes.variantNamePlaceholder')}`"
                    @click="removeOption(editingDish, optIdx)"
                  >
                    {{ t("stepDishes.remove") }}
                  </button>
                </div>
                <div class="mt-2 flex flex-wrap items-center gap-3">
                  <label class="inline-flex items-center gap-2 text-xs text-slate-300">
                    <input v-model="option.is_required" type="checkbox" class="h-4 w-4 rounded border-slate-600 bg-slate-900 text-brand-secondary" />
                    {{ t("stepDishes.requiredBeforeAddToCart") }}
                  </label>
                  <input v-model.trim="option.sku" type="text" class="ui-input w-28 border-slate-700" :placeholder="t('stepDishes.attrSku')" :aria-label="t('stepDishes.attrSku')" />
                  <input v-model.trim="option.barcode" type="text" class="ui-input w-28 border-slate-700" :placeholder="t('stepDishes.attrBarcode')" :aria-label="t('stepDishes.attrBarcode')" />
                  <span class="inline-flex items-center gap-1.5">
                    <img v-if="option.image_url" :src="option.image_url" alt="" loading="lazy" decoding="async" class="h-8 w-8 rounded-lg border border-slate-700 object-cover" @error="$event.target.style.display='none'" />
                    <input v-model.trim="option.image_url" type="url" class="ui-input w-40 border-slate-700" :placeholder="t('stepDishes.variantImageUrl')" :aria-label="t('stepDishes.variantImageUrl')" />
                  </span>
                  <input v-model.number="option.stock_qty" type="number" min="0" step="1" class="ui-input w-24 border-slate-700" :placeholder="t('stepDishes.variantStock')" :aria-label="t('stepDishes.variantStock')" :aria-invalid="rowError(editingDish, optionFieldKey(option, 'stock_qty')) ? 'true' : undefined" :aria-describedby="rowError(editingDish, optionFieldKey(option, 'stock_qty')) ? `step-dishes-opt-stock-error-${option.local_id}` : undefined" @input="clearRowError(editingDish.local_id, optionFieldKey(option, 'stock_qty'))" />
                  <input v-model.number="option.price_absolute" type="number" min="0" step="0.01" class="ui-input w-28 border-slate-700" :placeholder="t('stepDishes.variantAbsolutePrice')" :aria-label="t('stepDishes.variantAbsolutePrice')" :aria-invalid="rowError(editingDish, optionFieldKey(option, 'price_absolute')) ? 'true' : undefined" :aria-describedby="rowError(editingDish, optionFieldKey(option, 'price_absolute')) ? `step-dishes-opt-absolute-error-${option.local_id}` : undefined" @input="clearRowError(editingDish.local_id, optionFieldKey(option, 'price_absolute'))" />
                  <input v-model.trim="option.brand" type="text" class="ui-input w-28 border-slate-700" :placeholder="t('stepDishes.variantBrand')" :aria-label="t('stepDishes.variantBrand')" />
                  <input v-model.trim="option.unit_label" type="text" class="ui-input w-28 border-slate-700" :placeholder="t('stepDishes.variantUnitLabel')" :aria-label="t('stepDishes.variantUnitLabel')" />
                  <label class="inline-flex items-center gap-2 text-xs text-slate-300">
                    <input v-model="option.is_available" type="checkbox" class="h-4 w-4 rounded border-slate-600 bg-slate-900 text-brand-secondary" />
                    {{ t("stepDishes.variantAvailable") }}
                  </label>
                  <div class="ms-auto flex items-center gap-1">
                    <button type="button" class="rounded border border-slate-700 px-2 py-1 text-xs text-slate-400 hover:border-slate-500 disabled:opacity-30" :disabled="!canMoveOptionUp(editingDish, optIdx)" :aria-label="t('common.moveUp')" @click="moveOption(editingDish, optIdx, -1)">↑</button>
                    <button type="button" class="rounded border border-slate-700 px-2 py-1 text-xs text-slate-400 hover:border-slate-500 disabled:opacity-30" :disabled="!canMoveOptionDown(editingDish, optIdx)" :aria-label="t('common.moveDown')" @click="moveOption(editingDish, optIdx, 1)">↓</button>
                  </div>
                </div>
                <p v-if="rowError(editingDish, optionFieldKey(option, 'name'))" :id="`step-dishes-opt-name-error-${option.local_id}`" class="mt-1 text-xs text-red-300" role="alert">{{ rowError(editingDish, optionFieldKey(option, "name")) }}</p>
                <p v-if="rowError(editingDish, optionFieldKey(option, 'price_delta'))" :id="`step-dishes-opt-price-error-${option.local_id}`" class="mt-1 text-xs text-red-300" role="alert">{{ rowError(editingDish, optionFieldKey(option, "price_delta")) }}</p>
                <p v-if="rowError(editingDish, optionFieldKey(option, 'max_select'))" :id="`step-dishes-opt-maxselect-error-${option.local_id}`" class="mt-1 text-xs text-red-300" role="alert">{{ rowError(editingDish, optionFieldKey(option, "max_select")) }}</p>
                <p v-if="rowError(editingDish, optionFieldKey(option, 'price_absolute'))" :id="`step-dishes-opt-absolute-error-${option.local_id}`" class="mt-1 text-xs text-red-300" role="alert">{{ rowError(editingDish, optionFieldKey(option, "price_absolute")) }}</p>
                <p v-if="rowError(editingDish, optionFieldKey(option, 'stock_qty'))" :id="`step-dishes-opt-stock-error-${option.local_id}`" class="mt-1 text-xs text-red-300" role="alert">{{ rowError(editingDish, optionFieldKey(option, "stock_qty")) }}</p>
              </div>
            </div>
            <p v-else class="text-xs text-slate-500">{{ t("stepDishes.noVariants") }}</p>
            <p v-if="rowError(editingDish, 'options')" :id="`step-dishes-options-error-${editingDish.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, "options") }}</p>
              </div>

              <div class="rounded-xl border border-sky-900/40 bg-sky-950/20 p-3 space-y-3">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p class="text-sm font-semibold text-slate-100">{{ t("stepDishes.optionGroupsTitle") }}</p>
                    <p class="text-xs text-slate-500">{{ t("stepDishes.optionGroupsHint") }}</p>
                  </div>
                  <button
                    type="button"
                    class="ui-btn-outline ui-press px-3 py-1.5 text-xs"
                    @click="addGroup(editingDish)"
                  >
                    {{ t("stepDishes.addGroup") }}
                  </button>
                </div>

                <div class="rounded-lg border border-slate-700/60 bg-slate-900/60 p-3 space-y-2">
                  <p class="text-sm font-semibold text-slate-100">{{ t("stepDishes.variantMatrixTitle") }}</p>
                  <p class="text-xs text-slate-500">{{ t("stepDishes.variantMatrixHint") }}</p>
                  <div class="flex flex-wrap items-center gap-2">
                    <input v-model.trim="matrixForm.sizes" type="text" class="ui-input w-44" :placeholder="t('stepDishes.variantMatrixSizes')" :aria-label="t('stepDishes.variantMatrixSizes')" :aria-invalid="matrixErrors.sizes ? 'true' : undefined" :aria-describedby="matrixErrors.sizes ? 'step-dishes-matrix-sizes-error' : undefined" @input="matrixErrors.sizes = ''" />
                    <input v-model.trim="matrixForm.colors" type="text" class="ui-input w-44" :placeholder="t('stepDishes.variantMatrixColors')" :aria-label="t('stepDishes.variantMatrixColors')" :aria-invalid="matrixErrors.colors ? 'true' : undefined" :aria-describedby="matrixErrors.colors ? 'step-dishes-matrix-colors-error' : undefined" @input="matrixErrors.colors = ''" />
                    <input v-model.trim="matrixForm.skuPrefix" type="text" class="ui-input w-32" :placeholder="t('stepDishes.variantMatrixSkuPrefix')" :aria-label="t('stepDishes.variantMatrixSkuPrefix')" />
                    <input v-model.number="matrixForm.stockQty" type="number" min="0" step="1" class="ui-input w-28" :placeholder="t('stepDishes.variantMatrixStock')" :aria-label="t('stepDishes.variantMatrixStock')" :aria-invalid="matrixErrors.stockQty ? 'true' : undefined" :aria-describedby="matrixErrors.stockQty ? 'step-dishes-matrix-stock-error' : undefined" @input="matrixErrors.stockQty = ''" />
                    <input v-model.number="matrixForm.priceAbsolute" type="number" min="0" step="0.01" class="ui-input w-32" :placeholder="t('stepDishes.variantMatrixPrice')" :aria-label="t('stepDishes.variantMatrixPrice')" :aria-invalid="matrixErrors.priceAbsolute ? 'true' : undefined" :aria-describedby="matrixErrors.priceAbsolute ? 'step-dishes-matrix-price-error' : undefined" @input="matrixErrors.priceAbsolute = ''" />
                    <button type="button" class="ui-btn-outline ui-press px-3 py-1.5 text-xs" @click="generateVariantMatrix(editingDish)">{{ t("stepDishes.variantMatrixGenerate") }}</button>
                    <button type="button" class="ui-btn-outline ui-press px-3 py-1.5 text-xs" @click="applyMatrixBulkPrice(editingDish)">{{ t("stepDishes.variantMatrixBulkPrice") }}</button>
                  </div>
                  <p v-if="matrixErrors.sizes" id="step-dishes-matrix-sizes-error" class="text-xs text-red-300" role="alert">{{ matrixErrors.sizes }}</p>
                  <p v-if="matrixErrors.colors" id="step-dishes-matrix-colors-error" class="text-xs text-red-300" role="alert">{{ matrixErrors.colors }}</p>
                  <p v-if="matrixErrors.stockQty" id="step-dishes-matrix-stock-error" class="text-xs text-red-300" role="alert">{{ matrixErrors.stockQty }}</p>
                  <p v-if="matrixErrors.priceAbsolute" id="step-dishes-matrix-price-error" class="text-xs text-red-300" role="alert">{{ matrixErrors.priceAbsolute }}</p>
                </div>

                <div v-if="editingDish.option_groups?.length" class="space-y-3">
                  <div
                    v-for="(group, groupIdx) in editingDish.option_groups"
                    :key="group.local_id"
                    class="rounded-lg border border-slate-700/60 bg-slate-900/60 p-3 space-y-2"
                  >
                    <div class="space-y-2">
                      <div class="space-y-1">
                        <div class="flex flex-wrap items-center justify-between gap-2">
                          <p class="text-[11px] text-slate-400">{{ t("stepDishes.groupNamePlaceholder") }}</p>
                          <div class="flex flex-wrap gap-1">
                            <button
                              v-for="locale in availableContentLocales"
                              :key="`group-name-${group.local_id}-${locale.code}`"
                              type="button"
                              :aria-pressed="dishFieldLocales.groupName === locale.code"
                              class="rounded-full border px-2 py-0.5 text-[10px] font-semibold transition-colors"
                              :class="dishFieldLocales.groupName === locale.code ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700 text-slate-200 hover:border-brand-secondary'"
                              @click="dishFieldLocales.groupName = locale.code"
                            >
                              {{ locale.nativeLabel }}
                            </button>
                          </div>
                        </div>
                        <input
                          type="text"
                          :value="localizedGroupNameValue(group, dishFieldLocales.groupName)"
                          class="ui-input w-full"
                          :class="rowError(editingDish, groupFieldKey(group, 'name')) ? 'border-red-400' : ''"
                          :aria-label="t('stepDishes.groupNamePlaceholder')"
                          :placeholder="t('stepDishes.groupNamePlaceholder')"
                          :aria-invalid="rowError(editingDish, groupFieldKey(group, 'name')) ? 'true' : undefined"
                          :aria-describedby="rowError(editingDish, groupFieldKey(group, 'name')) ? `step-dishes-group-name-error-${group.local_id}` : undefined"
                          @input="setLocalizedGroupNameValue(group, dishFieldLocales.groupName, $event.target.value); clearRowError(editingDish.local_id, groupFieldKey(group, 'name'))"
                        />
                        <p v-if="rowError(editingDish, groupFieldKey(group, 'name'))" :id="`step-dishes-group-name-error-${group.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, groupFieldKey(group, "name")) }}</p>
                      </div>
                      <div class="flex flex-wrap items-center gap-2">
                        <label class="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer">
                          <input
                            type="checkbox"
                            :checked="group.min_select > 0"
                            class="h-4 w-4 rounded border-slate-600 bg-slate-900 text-brand-secondary"
                            @change="group.min_select = $event.target.checked ? 1 : 0"
                          />
                          {{ t("stepDishes.groupRequired") }}
                        </label>
                        <div class="flex items-center gap-1.5">
                          <p class="text-[11px] text-slate-400">{{ t("stepDishes.groupMaxSelect") }}</p>
                          <input
                            v-model.number="group.max_select"
                            type="number"
                            min="1"
                            class="ui-input w-16 border-slate-700 text-xs"
                            :aria-label="t('stepDishes.groupMaxSelect')"
                            :aria-invalid="rowError(editingDish, groupFieldKey(group, 'max_select')) ? 'true' : undefined"
                            :aria-describedby="rowError(editingDish, groupFieldKey(group, 'max_select')) ? `step-dishes-group-max-error-${group.local_id}` : undefined"
                            @input="clearRowError(editingDish.local_id, groupFieldKey(group, 'max_select'))"
                          />
                          <p v-if="rowError(editingDish, groupFieldKey(group, 'max_select'))" :id="`step-dishes-group-max-error-${group.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, groupFieldKey(group, "max_select")) }}</p>
                        </div>
                        <div class="ms-auto flex items-center gap-1">
                          <button type="button" class="rounded border border-slate-700 px-2 py-1 text-xs text-slate-400 hover:border-slate-500 disabled:opacity-30" :disabled="!canMoveGroupUp(editingDish, groupIdx)" :aria-label="t('common.moveUp')" @click="moveGroup(editingDish, groupIdx, -1)">↑</button>
                          <button type="button" class="rounded border border-slate-700 px-2 py-1 text-xs text-slate-400 hover:border-slate-500 disabled:opacity-30" :disabled="!canMoveGroupDown(editingDish, groupIdx)" :aria-label="t('common.moveDown')" @click="moveGroup(editingDish, groupIdx, 1)">↓</button>
                        </div>
                        <button
                          type="button"
                          class="rounded-full border border-slate-700 px-3 py-1.5 text-xs text-red-200 hover:border-red-400/60 shrink-0"
                          :aria-label="`${t('stepDishes.remove')} ${localizedGroupNameValue(group, dishFieldLocales.groupName) || t('stepDishes.groupNamePlaceholder')}`"
                          @click="removeGroup(editingDish, groupIdx)"
                        >
                          {{ t("stepDishes.remove") }}
                        </button>
                      </div>
                    </div>

                    <div v-if="group.options?.length" class="space-y-2 ps-1">
                      <div
                        v-for="(opt, optIdx) in group.options"
                        :key="opt.local_id"
                        class="space-y-1"
                      >
                        <div class="flex flex-wrap items-center justify-between gap-1">
                          <p class="text-[11px] text-slate-400">{{ t("stepDishes.variantNamePlaceholder") }}</p>
                          <div class="flex flex-wrap gap-1">
                            <button
                              v-for="locale in availableContentLocales"
                              :key="`group-opt-name-${opt.local_id}-${locale.code}`"
                              type="button"
                              :aria-pressed="dishFieldLocales.groupOptionName === locale.code"
                              class="rounded-full border px-2 py-0.5 text-[10px] font-semibold transition-colors"
                              :class="dishFieldLocales.groupOptionName === locale.code ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700 text-slate-200 hover:border-brand-secondary'"
                              @click="dishFieldLocales.groupOptionName = locale.code"
                            >
                              {{ locale.nativeLabel }}
                            </button>
                          </div>
                        </div>
                        <div class="flex items-center gap-2">
                          <input
                            type="text"
                            :value="localizedGroupOptionNameValue(opt, dishFieldLocales.groupOptionName)"
                            class="ui-input flex-1 min-w-0"
                            :class="rowError(editingDish, groupOptionFieldKey(group, opt, 'name')) ? 'border-red-400' : ''"
                            :aria-label="t('stepDishes.variantNamePlaceholder')"
                            :placeholder="t('stepDishes.variantNamePlaceholder')"
                            :aria-invalid="rowError(editingDish, groupOptionFieldKey(group, opt, 'name')) ? 'true' : undefined"
                            :aria-describedby="rowError(editingDish, groupOptionFieldKey(group, opt, 'name')) ? `step-dishes-group-opt-name-error-${opt.local_id}` : undefined"
                            @input="setLocalizedGroupOptionNameValue(opt, dishFieldLocales.groupOptionName, $event.target.value); clearRowError(editingDish.local_id, groupOptionFieldKey(group, opt, 'name'))"
                          />
                          <input
                            v-model.number="opt.price_delta"
                            type="number"
                            min="0"
                            step="0.01"
                            class="ui-input w-24 shrink-0"
                            :aria-label="t('stepDishes.extraPricePlaceholder')"
                            :placeholder="t('stepDishes.extraPricePlaceholder')"
                            :aria-invalid="rowError(editingDish, groupOptionFieldKey(group, opt, 'price_delta')) ? 'true' : undefined"
                            :aria-describedby="rowError(editingDish, groupOptionFieldKey(group, opt, 'price_delta')) ? `step-dishes-group-opt-price-error-${opt.local_id}` : undefined"
                            @input="clearRowError(editingDish.local_id, groupOptionFieldKey(group, opt, 'price_delta'))"
                          />
                          <button type="button" class="rounded border border-slate-700 px-1.5 py-1 text-xs text-slate-400 hover:border-slate-500 disabled:opacity-30 shrink-0" :disabled="!canMoveGroupOptionUp(group, optIdx)" :aria-label="t('common.moveUp')" @click="moveGroupOption(group, optIdx, -1)">↑</button>
                          <button type="button" class="rounded border border-slate-700 px-1.5 py-1 text-xs text-slate-400 hover:border-slate-500 disabled:opacity-30 shrink-0" :disabled="!canMoveGroupOptionDown(group, optIdx)" :aria-label="t('common.moveDown')" @click="moveGroupOption(group, optIdx, 1)">↓</button>
                          <button
                            type="button"
                            class="rounded-full border border-slate-700 px-2.5 py-1.5 text-xs text-red-200 hover:border-red-400/60 shrink-0"
                            :aria-label="`${t('stepDishes.remove')} ${localizedGroupOptionNameValue(opt, dishFieldLocales.groupOptionName) || t('stepDishes.variantNamePlaceholder')}`"
                            @click="removeGroupOption(editingDish, group, optIdx)"
                          >
                            {{ t("stepDishes.remove") }}
                          </button>
                        </div>
                        <div class="mt-1.5 flex flex-wrap items-center gap-2">
                          <input v-model.trim="opt.sku" type="text" class="ui-input w-28" :placeholder="t('stepDishes.attrSku')" :aria-label="t('stepDishes.attrSku')" />
                          <input v-model.trim="opt.barcode" type="text" class="ui-input w-28" :placeholder="t('stepDishes.attrBarcode')" :aria-label="t('stepDishes.attrBarcode')" />
                          <input v-model.number="opt.stock_qty" type="number" min="0" step="1" class="ui-input w-24" :placeholder="t('stepDishes.variantStock')" :aria-label="t('stepDishes.variantStock')" />
                          <input v-model.number="opt.price_absolute" type="number" min="0" step="0.01" class="ui-input w-28" :placeholder="t('stepDishes.variantAbsolutePrice')" :aria-label="t('stepDishes.variantAbsolutePrice')" :aria-invalid="rowError(editingDish, groupOptionFieldKey(group, opt, 'price_absolute')) ? 'true' : undefined" :aria-describedby="rowError(editingDish, groupOptionFieldKey(group, opt, 'price_absolute')) ? `step-dishes-group-opt-absolute-error-${opt.local_id}` : undefined" @input="clearRowError(editingDish.local_id, groupOptionFieldKey(group, opt, 'price_absolute'))" />
                          <span class="inline-flex items-center gap-1.5">
                            <img v-if="opt.image_url" :src="opt.image_url" alt="" loading="lazy" decoding="async" class="h-8 w-8 rounded-lg border border-slate-700 object-cover" @error="$event.target.style.display='none'" />
                            <input v-model.trim="opt.image_url" type="url" class="ui-input w-40" :placeholder="t('stepDishes.variantImageUrl')" :aria-label="t('stepDishes.variantImageUrl')" />
                          </span>
                          <input v-model.trim="opt.brand" type="text" class="ui-input w-28" :placeholder="t('stepDishes.variantBrand')" :aria-label="t('stepDishes.variantBrand')" />
                          <input v-model.trim="opt.unit_label" type="text" class="ui-input w-28" :placeholder="t('stepDishes.variantUnitLabel')" :aria-label="t('stepDishes.variantUnitLabel')" />
                          <label class="inline-flex items-center gap-2 text-xs text-slate-300">
                            <input v-model="opt.is_available" type="checkbox" class="h-4 w-4 rounded border-slate-600 bg-slate-900 text-brand-secondary" />
                            {{ t("stepDishes.variantAvailable") }}
                          </label>
                        </div>
                        <p v-if="rowError(editingDish, groupOptionFieldKey(group, opt, 'name'))" :id="`step-dishes-group-opt-name-error-${opt.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, groupOptionFieldKey(group, opt, "name")) }}</p>
                        <p v-if="rowError(editingDish, groupOptionFieldKey(group, opt, 'price_delta'))" :id="`step-dishes-group-opt-price-error-${opt.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, groupOptionFieldKey(group, opt, "price_delta")) }}</p>
                        <p v-if="rowError(editingDish, groupOptionFieldKey(group, opt, 'price_absolute'))" :id="`step-dishes-group-opt-absolute-error-${opt.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, groupOptionFieldKey(group, opt, "price_absolute")) }}</p>
                        <p v-if="rowError(editingDish, groupOptionFieldKey(group, opt, 'stock_qty'))" :id="`step-dishes-group-opt-stock-error-${opt.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, groupOptionFieldKey(group, opt, "stock_qty")) }}</p>
                      </div>
                    </div>

                    <button
                      type="button"
                      class="rounded-full border border-slate-700/60 px-3 py-1 text-xs text-slate-400 hover:text-slate-200 hover:border-slate-600"
                      @click="addGroupOption(group)"
                    >
                      {{ t("stepDishes.addGroupOption") }}
                    </button>
                  </div>
                </div>
                <p v-else class="text-xs text-slate-500">{{ t("stepDishes.noGroups") }}</p>
              </div>

              <!-- Combo builder -->
              <div class="rounded-xl border border-violet-900/40 bg-violet-950/15 p-3 space-y-3">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <p class="text-sm font-semibold text-slate-100">{{ t("combos.builderToggle") }}</p>
                    <p class="text-xs text-slate-500">{{ t("combos.builderHint") }}</p>
                  </div>
                  <label class="inline-flex cursor-pointer items-center gap-2 text-xs text-slate-300 select-none">
                    <input
                      type="checkbox"
                      :checked="isComboBuilderOpen(editingDish)"
                      class="h-4 w-4 rounded border-slate-600 bg-slate-900 text-violet-500"
                      @change="toggleComboMode(editingDish, $event.target.checked)"
                    />
                    {{ t("combos.badge") }}
                  </label>
                </div>

                <template v-if="isComboBuilderOpen(editingDish)">
                  <!-- Savings hint -->
                  <p v-if="comboSavings(editingDish) > 0" class="text-xs font-semibold text-emerald-400">
                    {{ t("combos.savings", { amount: Number(comboSavings(editingDish)).toFixed(2) }) }}
                  </p>

                  <!-- Component rows -->
                  <ul class="space-y-2">
                    <li
                      v-for="(comp, compIdx) in editingDish.combo_components"
                      :key="comp.component_local_id || comp.component_id"
                      class="flex items-center gap-2 rounded-lg border border-slate-700/60 bg-slate-900/60 px-3 py-2 text-sm"
                    >
                      <span class="min-w-0 flex-1 text-slate-200">{{ comp.name || comp.component_id }}</span>
                      <div class="flex shrink-0 items-center gap-1">
                        <span class="text-[11px] text-slate-400">{{ t("combos.componentQty") }}</span>
                        <input
                          :value="comp.qty"
                          type="number"
                          min="1"
                          max="9"
                          step="1"
                          class="ui-input w-14 border-slate-700 text-xs"
                          :aria-label="t('combos.componentQty')"
                          @change="comp.qty = Math.min(9, Math.max(1, parseInt($event.target.value, 10) || 1))"
                        />
                      </div>
                      <button
                        type="button"
                        class="shrink-0 rounded-full border border-slate-700 px-2.5 py-1 text-xs text-red-300 hover:border-red-400/50"
                        :aria-label="t('combos.removeComponent')"
                        @click="removeComboComponent(editingDish, compIdx)"
                      >
                        {{ t("combos.removeComponent") }}
                      </button>
                    </li>
                  </ul>

                  <!-- Add component picker -->
                  <div v-if="editingDish.combo_components.length < 8" class="flex flex-wrap items-center gap-2">
                    <select
                      v-model="comboPicker[editingDish.local_id]"
                      class="ui-input flex-1 border-slate-700 text-sm"
                      :aria-label="t('combos.addComponent')"
                    >
                      <option value="">{{ t("combos.addComponent") }}</option>
                      <option
                        v-for="d in availableComboComponents(editingDish)"
                        :key="d.local_id"
                        :value="String(d.local_id)"
                      >{{ d.name }}</option>
                    </select>
                    <button
                      type="button"
                      class="ui-btn-outline px-3 py-2 text-xs"
                      @click="addComboComponent(editingDish)"
                    >{{ t("combos.addComponent") }}</button>
                    <p v-if="availableComboComponents(editingDish).some((d) => !d.id)" class="w-full text-[11px] text-slate-500">{{ t("stepDishes.comboUnsavedNote") }}</p>
                  </div>
                  <p v-else class="text-[11px] text-slate-500">{{ t("combos.maxComponents") }}</p>
                </template>
              </div>

              <p v-if="rowError(editingDish, 'image_url')" :id="`step-dishes-image-error-${editingDish.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, "image_url") }}</p>
              <p v-if="rowError(editingDish, 'non_field_errors')" class="text-xs text-red-300" role="alert">{{ rowError(editingDish, "non_field_errors") }}</p>
            </div>
          </div>

          <div class="sticky bottom-0 z-10 flex justify-end gap-2 border-t border-slate-800 bg-slate-950/95 px-4 py-4 sm:px-5">
            <button type="button" class="ui-btn-outline px-4 py-2 text-sm" :disabled="savingDishNow" @click="closeDishEditor">{{ t("common.close") }}</button>
            <button type="button" class="ui-btn-primary px-4 py-2 text-sm" :disabled="savingDishNow" @click="saveDishNow">
              {{ savingDishNow ? t("common.saving") : t("common.save") }}
            </button>
          </div>
          </fieldset>
        </div>
      </div>
    </Teleport>

    <Teleport to="body">
      <div
        v-if="quickDishModalOpen"
        class="fixed inset-0 z-[2100] flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-sm"
        @click.self="closeQuickDishModal"
      >
        <div ref="quickDishDialogRef" role="dialog" aria-modal="true" aria-labelledby="step-dishes-quick-dialog-title" tabindex="-1" class="w-full max-w-3xl rounded-2xl border border-slate-700 bg-slate-950 shadow-2xl">
          <div class="sticky top-0 z-10 flex items-center justify-between gap-3 border-b border-slate-800 bg-slate-950/95 px-4 py-4">
            <div class="space-y-1">
              <p class="ui-kicker">{{ itemPlural }}</p>
              <h3 id="step-dishes-quick-dialog-title" class="text-lg font-semibold text-white">{{ t("stepDishes.addDishToCategory", { item: itemSingular }) }}</h3>
            </div>
            <button type="button" class="ui-btn-outline px-3 py-1.5 text-xs" @click="closeQuickDishModal">{{ t("common.close") }}</button>
          </div>

          <div class="space-y-4 p-4">
            <div class="rounded-2xl border border-slate-800 bg-slate-900/45 p-4">
              <div class="grid gap-3 sm:grid-cols-2">
                <div class="space-y-1">
                  <select
                    v-model="quickDish.category"
                    :aria-label="t('stepDishes.selectCategory')"
                    class="ui-input"
                    :class="quickDishErrors.category ? 'border-red-400' : ''"
                    :aria-invalid="quickDishErrors.category ? 'true' : undefined"
                    :aria-describedby="quickDishErrors.category ? 'step-dishes-quick-category-error' : undefined"
                    @change="quickDishErrors.category = ''"
                  >
                    <option disabled value="">{{ t("stepDishes.selectCategory") }}</option>
                    <option v-for="cat in sortedCategoryOptions" :key="cat.id" :value="String(cat.id)">{{ categoryLabel(cat) }}</option>
                  </select>
                  <p v-if="quickDishErrors.category" id="step-dishes-quick-category-error" class="text-xs text-red-300" role="alert">{{ quickDishErrors.category }}</p>
                </div>
                <div class="space-y-1">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.dishNamePlaceholder", { item: itemSingular }) }}</p>
                    <div class="flex flex-wrap gap-1">
                      <button
                        v-for="locale in availableContentLocales"
                        :key="`quick-dish-name-${locale.code}`"
                        type="button"
                        class="rounded-full border px-2 py-0.5 text-[10px] font-semibold transition-colors"
                        :class="quickDishFieldLocales.name === locale.code ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700 text-slate-200 hover:border-brand-secondary'"
                        @click="quickDishFieldLocales.name = locale.code"
                      >
                        {{ locale.nativeLabel }}
                      </button>
                      <button
                        v-if="quickDishFieldLocales.name !== defaultLocale && localizedQuickDishFieldValue('name', defaultLocale)"
                        type="button"
                        class="rounded-full border border-sky-700/60 px-2 py-0.5 text-[10px] font-semibold text-sky-300 transition-colors hover:border-sky-500 hover:text-sky-200 disabled:opacity-50"
                        :disabled="dishTranslating['quick_name']"
                        @click="runQuickDishTranslate('name', quickDishFieldLocales.name)"
                      >
                        {{ dishTranslating["quick_name"] ? t("common.translating") : t("common.translate") }}
                      </button>
                    </div>
                  </div>
                  <input
                    ref="quickDishNameInputRef"
                    type="text"
                    :value="localizedQuickDishFieldValue('name', quickDishFieldLocales.name)"
                    class="ui-input"
                    :class="quickDishErrors.name ? 'border-red-400' : ''"
                    :placeholder="t('stepDishes.dishNamePlaceholder', { item: itemSingular })"
                    :aria-label="t('stepDishes.dishNamePlaceholder', { item: itemSingular })"
                    :aria-invalid="quickDishErrors.name ? 'true' : undefined"
                    :aria-describedby="quickDishErrors.name ? 'step-dishes-quick-name-error' : undefined"
                    @input="setLocalizedQuickDishFieldValue('name', quickDishFieldLocales.name, $event.target.value); quickDishErrors.name = ''"
                  />
                  <p v-if="quickDishErrors.name" id="step-dishes-quick-name-error" class="text-xs text-red-300 mt-1" role="alert">{{ quickDishErrors.name }}</p>
                </div>
                <div class="space-y-1">
                  <input v-model.number="quickDish.price" type="number" min="0" step="0.01" class="ui-input" :aria-label="t('stepDishes.pricePlaceholder')" :placeholder="t('stepDishes.pricePlaceholder')" :aria-invalid="rowError(quickDish, 'price') ? 'true' : undefined" :aria-describedby="rowError(quickDish, 'price') ? 'step-dishes-quick-price-error' : undefined" @input="clearRowError(quickDish.local_id, 'price')" />
                  <p v-if="rowError(quickDish, 'price')" id="step-dishes-quick-price-error" class="text-xs text-red-300" role="alert">{{ rowError(quickDish, "price") }}</p>
                </div>
                <div class="space-y-1">
                  <p class="text-[11px] text-slate-400">{{ t("stepDishes.sellingMode") }}</p>
                  <select v-model="quickDish.selling_mode" class="ui-input" :aria-label="t('stepDishes.sellingMode')">
                    <option value="piece">{{ t("stepDishes.sellingModePiece") }}</option>
                    <option value="weight">{{ t("stepDishes.sellingModeWeight") }}</option>
                    <option value="quote">{{ t("stepDishes.sellingModeQuote") }}</option>
                    <option value="service">{{ t("stepDishes.sellingModeService") }}</option>
                  </select>
                  <p v-if="quickDish.selling_mode === 'quote' || quickDish.selling_mode === 'service'" class="text-[11px] text-amber-300">{{ t("stepDishes.sellingModeQuoteHint") }}</p>
                </div>
                <div v-if="quickDish.selling_mode === 'weight'" class="grid grid-cols-3 gap-2">
                  <div class="space-y-1 min-w-0">
                    <input v-model.number="quickDish.unit_step" type="number" min="0.001" step="0.001" class="ui-input w-full min-w-0" :aria-label="t('stepDishes.unitStep')" :placeholder="t('stepDishes.unitStep')" :aria-invalid="rowError(quickDish, 'unit_step') ? 'true' : undefined" :aria-describedby="rowError(quickDish, 'unit_step') ? 'step-dishes-quick-unit-step-error' : undefined" @input="clearRowError(quickDish.local_id, 'unit_step')" />
                    <p v-if="rowError(quickDish, 'unit_step')" id="step-dishes-quick-unit-step-error" class="text-xs text-red-300" role="alert">{{ rowError(quickDish, "unit_step") }}</p>
                  </div>
                  <div class="space-y-1 min-w-0">
                    <input v-model.number="quickDish.min_qty" type="number" min="0.001" step="0.001" class="ui-input w-full min-w-0" :aria-label="t('stepDishes.minQty')" :placeholder="t('stepDishes.minQty')" :aria-invalid="rowError(quickDish, 'min_qty') ? 'true' : undefined" :aria-describedby="rowError(quickDish, 'min_qty') ? 'step-dishes-quick-min-qty-error' : undefined" @input="clearRowError(quickDish.local_id, 'min_qty')" />
                    <p v-if="rowError(quickDish, 'min_qty')" id="step-dishes-quick-min-qty-error" class="text-xs text-red-300" role="alert">{{ rowError(quickDish, "min_qty") }}</p>
                  </div>
                  <div class="space-y-1 min-w-0">
                    <input v-model.number="quickDish.weight_tolerance_pct" type="number" min="0" max="50" step="1" class="ui-input w-full min-w-0" :aria-label="t('stepDishes.weightTolerance')" :placeholder="t('stepDishes.weightTolerance')" :aria-invalid="rowError(quickDish, 'weight_tolerance_pct') ? 'true' : undefined" :aria-describedby="rowError(quickDish, 'weight_tolerance_pct') ? 'step-dishes-quick-tolerance-error' : undefined" @input="clearRowError(quickDish.local_id, 'weight_tolerance_pct')" />
                    <p v-if="rowError(quickDish, 'weight_tolerance_pct')" id="step-dishes-quick-tolerance-error" class="text-xs text-red-300" role="alert">{{ rowError(quickDish, "weight_tolerance_pct") }}</p>
                  </div>
                </div>
                <div
                  class="rounded-xl border border-dashed p-3 transition-colors"
                  :class="draggingRows[quickDish.local_id] ? 'border-brand-secondary bg-brand-secondary/10' : 'border-slate-700 bg-slate-900/40'"
                  @dragenter="setDragState(quickDish.local_id, true)"
                  @dragleave="setDragState(quickDish.local_id, false)"
                  @dragover="preventDropDefaults"
                  @drop="dropImage(quickDish, $event)"
                >
                  <div class="flex flex-wrap items-center justify-between gap-3">
                    <div class="flex min-w-0 items-center gap-3">
                      <img v-if="quickDish.image_url" :src="quickDish.image_url" alt="" loading="lazy" decoding="async" class="h-12 w-12 rounded-xl border border-slate-700 object-cover" @error="$event.target.style.display='none'" />
                      <div class="min-w-0">
                        <p class="text-xs font-medium text-slate-100">{{ t("stepDishes.uploadImage") }}</p>
                        <p class="text-xs text-slate-500">{{ t("stepDishes.acceptedFormats") }}</p>
                      </div>
                    </div>
                    <div class="flex flex-wrap items-center gap-2">
                      <label class="rounded-full border border-slate-700 px-3 py-1.5 text-xs text-slate-100 cursor-pointer hover:border-brand-secondary">
                        {{ uploadingRows[quickDish.local_id] ? t("stepDishes.uploadingProgress", { progress: uploadProgressRows[quickDish.local_id] || 0 }) : t("stepDishes.uploadImage") }}
                        <input type="file" accept="image/*" class="hidden" :disabled="uploadingRows[quickDish.local_id]" @change="uploadImage(quickDish, $event)" />
                      </label>
                      <button
                        v-if="quickDish.image_url"
                        type="button"
                        class="rounded-full border border-slate-700 px-3 py-1.5 text-xs text-slate-100 hover:border-red-400 hover:text-red-300"
                        @click="clearImage(quickDish)"
                      >
                        {{ t("stepDishes.removeImage") }}
                      </button>
                    </div>
                  </div>
                  <p class="mt-3 text-xs text-slate-500">{{ t("stepDishes.dropImageHint") }}</p>
                  <div v-if="uploadingRows[quickDish.local_id]" class="mt-3 h-1.5 w-full rounded bg-slate-800 overflow-hidden">
                    <div class="h-full bg-emerald-400 transition-all duration-150" :style="{ width: `${uploadProgressRows[quickDish.local_id] || 0}%` }"></div>
                  </div>
                </div>
                <div class="space-y-1 sm:col-span-2">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <p class="text-[11px] text-slate-400">{{ t("stepDishes.descriptionPlaceholder") }}</p>
                    <div class="flex flex-wrap gap-1">
                      <button
                        v-for="locale in availableContentLocales"
                        :key="`quick-dish-description-${locale.code}`"
                        type="button"
                        class="rounded-full border px-2 py-0.5 text-[10px] font-semibold transition-colors"
                        :class="quickDishFieldLocales.description === locale.code ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700 text-slate-200 hover:border-brand-secondary'"
                        @click="quickDishFieldLocales.description = locale.code"
                      >
                        {{ locale.nativeLabel }}
                      </button>
                      <button
                        v-if="quickDishFieldLocales.description !== defaultLocale && localizedQuickDishFieldValue('description', defaultLocale)"
                        type="button"
                        class="rounded-full border border-sky-700/60 px-2 py-0.5 text-[10px] font-semibold text-sky-300 transition-colors hover:border-sky-500 hover:text-sky-200 disabled:opacity-50"
                        :disabled="dishTranslating['quick_description']"
                        @click="runQuickDishTranslate('description', quickDishFieldLocales.description)"
                      >
                        {{ dishTranslating["quick_description"] ? t("common.translating") : t("common.translate") }}
                      </button>
                    </div>
                  </div>
                  <textarea
                    :value="localizedQuickDishFieldValue('description', quickDishFieldLocales.description)"
                    rows="3"
                    class="ui-textarea"
                    :aria-label="t('common.description')"
                    :placeholder="t('stepDishes.descriptionPlaceholder')"
                    @input="setLocalizedQuickDishFieldValue('description', quickDishFieldLocales.description, $event.target.value)"
                  ></textarea>
                </div>
              </div>
            </div>

            <div class="rounded-2xl border border-slate-800 bg-slate-900/45 p-4">
              <div class="rounded-xl border border-slate-800 bg-slate-900/60 p-3 space-y-2">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <p class="text-sm font-semibold text-slate-100">{{ t("stepDishes.variantsTitle") }}</p>
                  <button
                    type="button"
                    class="ui-btn-outline ui-press px-3 py-1.5 text-xs"
                    @click="addQuickOption"
                  >
                    {{ t("stepDishes.addVariant") }}
                  </button>
                </div>

                <div v-if="quickDish.options.length" class="space-y-2">
                  <div
                    v-for="(option, idx) in quickDish.options"
                    :key="option.local_id"
                    class="rounded-lg border border-slate-800 bg-slate-900/70 p-3"
                  >
                    <div class="grid gap-2 sm:grid-cols-[1fr,130px,130px,auto] sm:items-center">
                      <div class="space-y-1">
                        <div class="flex flex-wrap items-center justify-between gap-2">
                          <p class="text-[11px] text-slate-400">{{ t("stepDishes.variantNamePlaceholder") }}</p>
                          <div class="flex flex-wrap gap-1">
                            <button
                              v-for="locale in availableContentLocales"
                              :key="`quick-variant-name-${option.local_id}-${locale.code}`"
                              type="button"
                              :aria-pressed="quickDishFieldLocales.variantName === locale.code"
                              class="rounded-full border px-2 py-0.5 text-[10px] font-semibold transition-colors"
                              :class="quickDishFieldLocales.variantName === locale.code ? 'border-brand-secondary bg-brand-secondary/10 text-brand-secondary' : 'border-slate-700 text-slate-200 hover:border-brand-secondary'"
                              @click="quickDishFieldLocales.variantName = locale.code"
                            >
                              {{ locale.nativeLabel }}
                            </button>
                          </div>
                        </div>
                        <input
                          type="text"
                          :value="localizedQuickVariantNameValue(option, quickDishFieldLocales.variantName)"
                          class="ui-input"
                          :aria-label="t('stepDishes.variantNamePlaceholder')"
                          :placeholder="t('stepDishes.variantNamePlaceholder')"
                          :aria-invalid="rowError(quickDish, optionFieldKey(option, 'name')) ? 'true' : undefined"
                          :aria-describedby="rowError(quickDish, optionFieldKey(option, 'name')) ? `step-dishes-quick-opt-name-error-${option.local_id}` : undefined"
                          @input="setLocalizedQuickVariantNameValue(option, quickDishFieldLocales.variantName, $event.target.value); clearRowError(quickDish.local_id, optionFieldKey(option, 'name'))"
                        />
                      </div>
                      <input
                        v-model.number="option.price_delta"
                        type="number"
                        min="0"
                        step="0.01"
                        class="ui-input"
                        :aria-label="t('stepDishes.extraPricePlaceholder')"
                        :placeholder="t('stepDishes.extraPricePlaceholder')"
                        :aria-invalid="rowError(quickDish, optionFieldKey(option, 'price_delta')) ? 'true' : undefined"
                        :aria-describedby="rowError(quickDish, optionFieldKey(option, 'price_delta')) ? `step-dishes-quick-opt-price-error-${option.local_id}` : undefined"
                        @input="clearRowError(quickDish.local_id, optionFieldKey(option, 'price_delta'))"
                      />
                      <input
                        v-model.number="option.max_select"
                        type="number"
                        min="1"
                        step="1"
                        class="ui-input"
                        :aria-label="t('stepDishes.maxSelectPlaceholder')"
                        :placeholder="t('stepDishes.maxSelectPlaceholder')"
                        :aria-invalid="rowError(quickDish, optionFieldKey(option, 'max_select')) ? 'true' : undefined"
                        :aria-describedby="rowError(quickDish, optionFieldKey(option, 'max_select')) ? `step-dishes-quick-opt-maxselect-error-${option.local_id}` : undefined"
                        @input="clearRowError(quickDish.local_id, optionFieldKey(option, 'max_select'))"
                      />
                      <button
                        type="button"
                        class="rounded-full border border-slate-700 px-3 py-2 text-xs text-red-200 hover:border-red-400/60"
                        @click="removeQuickOption(idx)"
                      >
                        {{ t("stepDishes.remove") }}
                      </button>
                    </div>
                    <label class="mt-2 inline-flex items-center gap-2 text-xs text-slate-300">
                      <input
                        v-model="option.is_required"
                        type="checkbox"
                        class="h-4 w-4 rounded border-slate-600 bg-slate-900 text-brand-secondary"
                      />
                      {{ t("stepDishes.requiredBeforeAddToCart") }}
                    </label>
                    <div class="mt-2 flex flex-wrap gap-2">
                      <input v-model.trim="option.sku" type="text" class="ui-input w-28" :placeholder="t('stepDishes.attrSku')" :aria-label="t('stepDishes.attrSku')" />
                      <input v-model.trim="option.barcode" type="text" class="ui-input w-28" :placeholder="t('stepDishes.attrBarcode')" :aria-label="t('stepDishes.attrBarcode')" />
                      <input v-model.number="option.stock_qty" type="number" min="0" step="1" class="ui-input w-24" :placeholder="t('stepDishes.variantStock')" :aria-label="t('stepDishes.variantStock')" :aria-invalid="rowError(quickDish, optionFieldKey(option, 'stock_qty')) ? 'true' : undefined" :aria-describedby="rowError(quickDish, optionFieldKey(option, 'stock_qty')) ? `step-dishes-quick-opt-stock-error-${option.local_id}` : undefined" @input="clearRowError(quickDish.local_id, optionFieldKey(option, 'stock_qty'))" />
                      <input v-model.number="option.price_absolute" type="number" min="0" step="0.01" class="ui-input w-28" :placeholder="t('stepDishes.variantAbsolutePrice')" :aria-label="t('stepDishes.variantAbsolutePrice')" :aria-invalid="rowError(quickDish, optionFieldKey(option, 'price_absolute')) ? 'true' : undefined" :aria-describedby="rowError(quickDish, optionFieldKey(option, 'price_absolute')) ? `step-dishes-quick-opt-absolute-error-${option.local_id}` : undefined" @input="clearRowError(quickDish.local_id, optionFieldKey(option, 'price_absolute'))" />
                      <input v-model.trim="option.brand" type="text" class="ui-input w-28" :placeholder="t('stepDishes.variantBrand')" :aria-label="t('stepDishes.variantBrand')" />
                      <input v-model.trim="option.unit_label" type="text" class="ui-input w-28" :placeholder="t('stepDishes.variantUnitLabel')" :aria-label="t('stepDishes.variantUnitLabel')" />
                      <span class="inline-flex items-center gap-1.5">
                        <img v-if="option.image_url" :src="option.image_url" alt="" loading="lazy" decoding="async" class="h-8 w-8 rounded-lg border border-slate-700 object-cover" @error="$event.target.style.display='none'" />
                        <input v-model.trim="option.image_url" type="url" class="ui-input w-40" :placeholder="t('stepDishes.variantImageUrl')" :aria-label="t('stepDishes.variantImageUrl')" />
                      </span>
                      <label class="inline-flex items-center gap-2 text-xs text-slate-300">
                        <input v-model="option.is_available" type="checkbox" class="h-4 w-4 rounded border-slate-600 bg-slate-900 text-brand-secondary" />
                        {{ t("stepDishes.variantAvailable") }}
                      </label>
                    </div>
                    <p v-if="rowError(quickDish, optionFieldKey(option, 'name'))" :id="`step-dishes-quick-opt-name-error-${option.local_id}`" class="mt-1 text-xs text-red-300" role="alert">{{ rowError(quickDish, optionFieldKey(option, "name")) }}</p>
                    <p v-if="rowError(quickDish, optionFieldKey(option, 'price_delta'))" :id="`step-dishes-quick-opt-price-error-${option.local_id}`" class="mt-1 text-xs text-red-300" role="alert">{{ rowError(quickDish, optionFieldKey(option, "price_delta")) }}</p>
                    <p v-if="rowError(quickDish, optionFieldKey(option, 'max_select'))" :id="`step-dishes-quick-opt-maxselect-error-${option.local_id}`" class="mt-1 text-xs text-red-300" role="alert">{{ rowError(quickDish, optionFieldKey(option, "max_select")) }}</p>
                    <p v-if="rowError(quickDish, optionFieldKey(option, 'price_absolute'))" :id="`step-dishes-quick-opt-absolute-error-${option.local_id}`" class="mt-1 text-xs text-red-300" role="alert">{{ rowError(quickDish, optionFieldKey(option, "price_absolute")) }}</p>
                    <p v-if="rowError(quickDish, optionFieldKey(option, 'stock_qty'))" :id="`step-dishes-quick-opt-stock-error-${option.local_id}`" class="mt-1 text-xs text-red-300" role="alert">{{ rowError(quickDish, optionFieldKey(option, "stock_qty")) }}</p>
                  </div>
                </div>
                <p v-else class="text-xs text-slate-500">{{ t("stepDishes.noVariants") }}</p>
              </div>

              <div class="rounded-xl border border-sky-900/40 bg-sky-950/20 p-3 space-y-2">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <p class="text-sm font-semibold text-slate-100">{{ t("stepDishes.optionGroupsTitle") }}</p>
                  <button type="button" class="ui-btn-outline ui-press px-3 py-1.5 text-xs" @click="addQuickGroup">
                    {{ t("stepDishes.addGroup") }}
                  </button>
                </div>
                <div v-if="quickDish.option_groups.length" class="space-y-3">
                  <div v-for="(group, groupIdx) in quickDish.option_groups" :key="group.local_id" class="rounded-lg border border-slate-700/60 bg-slate-900/60 p-3 space-y-2">
                    <div class="flex flex-wrap items-center gap-2">
                      <input v-model="group.name" type="text" class="ui-input flex-1 min-w-0" :aria-label="t('stepDishes.groupNamePlaceholder')" :placeholder="t('stepDishes.groupNamePlaceholder')" :aria-invalid="rowError(quickDish, groupFieldKey(group, 'name')) ? 'true' : undefined" :aria-describedby="rowError(quickDish, groupFieldKey(group, 'name')) ? `step-dishes-quick-group-name-error-${group.local_id}` : undefined" @input="clearRowError(quickDish.local_id, groupFieldKey(group, 'name'))" />
                      <label class="inline-flex items-center gap-1.5 text-xs text-slate-300 cursor-pointer shrink-0">
                        <input type="checkbox" :checked="group.min_select > 0" class="h-4 w-4 rounded border-slate-600 bg-slate-900 text-brand-secondary" @change="group.min_select = $event.target.checked ? 1 : 0" />
                        {{ t("stepDishes.groupRequired") }}
                      </label>
                      <button type="button" class="rounded-full border border-slate-700 px-3 py-1.5 text-xs text-red-200 hover:border-red-400/60 shrink-0" @click="removeQuickGroup(groupIdx)">
                        {{ t("stepDishes.remove") }}
                      </button>
                    </div>
                    <p v-if="rowError(quickDish, groupFieldKey(group, 'name'))" :id="`step-dishes-quick-group-name-error-${group.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(quickDish, groupFieldKey(group, "name")) }}</p>
                    <div v-if="group.options?.length" class="space-y-1.5 ps-1">
                      <div v-for="(opt, optIdx) in group.options" :key="opt.local_id" class="space-y-1.5">
                        <div class="flex items-center gap-2">
                          <input v-model="opt.name" type="text" class="ui-input flex-1 min-w-0" :aria-label="t('stepDishes.variantNamePlaceholder')" :placeholder="t('stepDishes.variantNamePlaceholder')" :aria-invalid="rowError(quickDish, groupOptionFieldKey(group, opt, 'name')) ? 'true' : undefined" :aria-describedby="rowError(quickDish, groupOptionFieldKey(group, opt, 'name')) ? `step-dishes-quick-group-opt-name-error-${opt.local_id}` : undefined" @input="clearRowError(quickDish.local_id, groupOptionFieldKey(group, opt, 'name'))" />
                          <input v-model.number="opt.price_delta" type="number" min="0" step="0.01" class="ui-input w-24 shrink-0" :aria-label="t('stepDishes.extraPricePlaceholder')" :placeholder="t('stepDishes.extraPricePlaceholder')" :aria-invalid="rowError(quickDish, groupOptionFieldKey(group, opt, 'price_delta')) ? 'true' : undefined" :aria-describedby="rowError(quickDish, groupOptionFieldKey(group, opt, 'price_delta')) ? `step-dishes-quick-group-opt-price-error-${opt.local_id}` : undefined" @input="clearRowError(quickDish.local_id, groupOptionFieldKey(group, opt, 'price_delta'))" />
                          <button type="button" class="rounded-full border border-slate-700 px-2.5 py-1.5 text-xs text-red-200 hover:border-red-400/60 shrink-0" @click="removeQuickGroupOption(group, optIdx)">
                            {{ t("stepDishes.remove") }}
                          </button>
                        </div>
                        <!-- Heavy31 C: quick grouped variants get the same
                             sku/stock/absolute/brand/unit inputs as every
                             other variant row (they were uneditable here). -->
                        <div class="flex flex-wrap gap-2">
                          <input v-model.trim="opt.sku" type="text" maxlength="64" class="ui-input w-28" :placeholder="t('stepDishes.attrSku')" :aria-label="t('stepDishes.attrSku')" />
                          <input v-model.trim="opt.barcode" type="text" maxlength="64" class="ui-input w-28" :placeholder="t('stepDishes.attrBarcode')" :aria-label="t('stepDishes.attrBarcode')" />
                          <input v-model.number="opt.stock_qty" type="number" min="0" step="1" class="ui-input w-24" :placeholder="t('stepDishes.variantStock')" :aria-label="t('stepDishes.variantStock')" :aria-invalid="rowError(quickDish, groupOptionFieldKey(group, opt, 'stock_qty')) ? 'true' : undefined" :aria-describedby="rowError(quickDish, groupOptionFieldKey(group, opt, 'stock_qty')) ? `step-dishes-quick-group-opt-stock-error-${opt.local_id}` : undefined" @input="clearRowError(quickDish.local_id, groupOptionFieldKey(group, opt, 'stock_qty'))" />
                          <input v-model.number="opt.price_absolute" type="number" min="0" step="0.01" class="ui-input w-28" :placeholder="t('stepDishes.variantAbsolutePrice')" :aria-label="t('stepDishes.variantAbsolutePrice')" :aria-invalid="rowError(quickDish, groupOptionFieldKey(group, opt, 'price_absolute')) ? 'true' : undefined" :aria-describedby="rowError(quickDish, groupOptionFieldKey(group, opt, 'price_absolute')) ? `step-dishes-quick-group-opt-absolute-error-${opt.local_id}` : undefined" @input="clearRowError(quickDish.local_id, groupOptionFieldKey(group, opt, 'price_absolute'))" />
                          <input v-model.trim="opt.brand" type="text" maxlength="80" class="ui-input w-28" :placeholder="t('stepDishes.variantBrand')" :aria-label="t('stepDishes.variantBrand')" />
                          <input v-model.trim="opt.unit_label" type="text" maxlength="40" class="ui-input w-28" :placeholder="t('stepDishes.variantUnitLabel')" :aria-label="t('stepDishes.variantUnitLabel')" />
                        </div>
                        <p v-if="rowError(quickDish, groupOptionFieldKey(group, opt, 'name'))" :id="`step-dishes-quick-group-opt-name-error-${opt.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(quickDish, groupOptionFieldKey(group, opt, "name")) }}</p>
                        <p v-if="rowError(quickDish, groupOptionFieldKey(group, opt, 'price_delta'))" :id="`step-dishes-quick-group-opt-price-error-${opt.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(quickDish, groupOptionFieldKey(group, opt, "price_delta")) }}</p>
                        <p v-if="rowError(quickDish, groupOptionFieldKey(group, opt, 'price_absolute'))" :id="`step-dishes-quick-group-opt-absolute-error-${opt.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(quickDish, groupOptionFieldKey(group, opt, "price_absolute")) }}</p>
                        <p v-if="rowError(quickDish, groupOptionFieldKey(group, opt, 'stock_qty'))" :id="`step-dishes-quick-group-opt-stock-error-${opt.local_id}`" class="text-xs text-red-300" role="alert">{{ rowError(quickDish, groupOptionFieldKey(group, opt, "stock_qty")) }}</p>
                      </div>
                    </div>
                    <button type="button" class="rounded-full border border-slate-700/60 px-3 py-1 text-xs text-slate-400 hover:text-slate-200 hover:border-slate-600" @click="addQuickGroupOption(group)">
                      {{ t("stepDishes.addGroupOption") }}
                    </button>
                  </div>
                </div>
                <p v-else class="text-xs text-slate-500">{{ t("stepDishes.noGroups") }}</p>
              </div>
            </div>
          </div>

          <div class="sticky bottom-0 z-10 flex justify-end gap-2 border-t border-slate-800 bg-slate-950/95 px-4 py-4">
            <button type="button" class="ui-btn-outline px-4 py-2 text-sm" @click="closeQuickDishModal">{{ t("common.close") }}</button>
            <button type="button" class="ui-btn-primary px-4 py-2 text-sm" @click="quickAddDish">{{ t("stepDishes.addDishToCategory", { item: itemSingular }) }}</button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- ── Bulk price adjustment modal ────────────────────────────────────── -->
    <Teleport to="body">
      <div
        v-if="bulkPriceModalOpen"
        class="fixed inset-0 z-50 flex items-center justify-center p-4"
        role="dialog"
        aria-modal="true"
        :aria-busy="bulkPriceLoading || bulkPriceApplying"
        :aria-label="t('stepDishes.bulkPriceTitle')"
        @click.self="closeBulkPriceModal"
      >
        <div class="absolute inset-0 bg-black/70 backdrop-blur-sm" aria-hidden="true" />
        <div
          ref="bulkPriceDialogRef"
          class="relative z-10 w-full max-w-lg rounded-2xl border border-slate-700 bg-slate-900 shadow-2xl"
        >
          <!-- Header -->
          <div class="flex items-center justify-between border-b border-slate-800 px-5 py-4">
            <div>
              <h2 class="text-base font-semibold text-white">{{ t("stepDishes.bulkPriceTitle") }}</h2>
              <p class="mt-0.5 text-xs text-slate-400">{{ t("stepDishes.bulkPriceSubtitle") }}</p>
              <p class="mt-0.5 text-xs text-amber-200/90">{{ t("stepDishes.bulkPricePublishedOnly") }}</p>
            </div>
            <button type="button" class="ui-icon-btn" :aria-label="t('common.close')" :disabled="bulkPriceLoading || bulkPriceApplying" @click="closeBulkPriceModal">
              <AppIcon name="x" class="h-4 w-4" aria-hidden="true" />
            </button>
          </div>

          <!-- Body -->
          <div class="space-y-4 px-5 py-4">
            <!-- Action type -->
            <div>
              <label class="ui-label mb-1.5 block">{{ t("stepDishes.bulkPriceActionLabel") }}</label>
              <div class="grid grid-cols-2 gap-2">
                <button
                  v-for="opt in [
                    { value: 'increase_percent', label: t('stepDishes.bulkPriceIncreasePercent') },
                    { value: 'decrease_percent', label: t('stepDishes.bulkPriceDecreasePercent') },
                    { value: 'increase_flat',    label: t('stepDishes.bulkPriceIncreaseFlat') },
                    { value: 'decrease_flat',    label: t('stepDishes.bulkPriceDecreaseFlat') },
                  ]"
                  :key="opt.value"
                  type="button"
                  class="rounded-xl border px-3 py-2 text-sm transition"
                  :class="bulkPriceAction === opt.value
                    ? 'border-violet-500 bg-violet-500/15 text-violet-300'
                    : 'border-slate-700 bg-slate-800/60 text-slate-300 hover:border-slate-500'"
                  :disabled="bulkPriceLoading || bulkPriceApplying"
                  @click="bulkPriceAction = opt.value; bulkPricePreview = []"
                >{{ opt.label }}</button>
              </div>
            </div>

            <!-- Value + Scope row -->
            <div class="grid grid-cols-2 gap-3">
              <div>
                <label class="ui-label mb-1.5 block">{{ t("stepDishes.bulkPriceValue") }}</label>
                <input
                  v-model="bulkPriceValue"
                  type="number"
                  min="0.01"
                  :max="isPercentAction ? 100 : undefined"
                  step="0.01"
                  class="ui-input w-full"
                  :placeholder="isPercentAction ? t('stepDishes.bulkPriceValueHintPercent') : t('stepDishes.bulkPriceValueHintFlat')"
                  :aria-label="t('stepDishes.bulkPriceValue')"
                  :disabled="bulkPriceLoading || bulkPriceApplying"
                  :aria-invalid="bulkPriceError ? 'true' : undefined"
                  :aria-describedby="bulkPriceError ? 'step-dishes-bulk-price-error' : undefined"
                  @input="bulkPricePreview = []"
                />
              </div>
              <div>
                <label class="ui-label mb-1.5 block">{{ t("stepDishes.bulkPriceScopeLabel") }}</label>
                <select v-model="bulkPriceCategoryId" class="ui-select w-full" :disabled="bulkPriceLoading || bulkPriceApplying" @change="bulkPricePreview = []">
                  <option value="">{{ t("stepDishes.bulkPriceScopeAll") }}</option>
                  <option v-for="cat in sortedCategoryOptions" :key="cat.id" :value="String(cat.id)">
                    {{ categoryLabel(cat) }}
                  </option>
                </select>
              </div>
            </div>

            <!-- Rounding -->
            <div>
              <label class="ui-label mb-1.5 block">{{ t("stepDishes.bulkPriceRoundLabel") }}</label>
              <div class="flex flex-wrap gap-2">
                <button
                  v-for="opt in [
                    { value: 0,   label: t('stepDishes.bulkPriceRoundNone') },
                    { value: 50,  label: t('stepDishes.bulkPriceRound50') },
                    { value: 100, label: t('stepDishes.bulkPriceRound100') },
                    { value: 500, label: t('stepDishes.bulkPriceRound500') },
                  ]"
                  :key="opt.value"
                  type="button"
                  class="rounded-lg border px-3 py-1.5 text-xs transition"
                  :class="bulkPriceRoundTo === opt.value
                    ? 'border-violet-500 bg-violet-500/15 text-violet-300'
                    : 'border-slate-700 bg-slate-800/60 text-slate-300 hover:border-slate-500'"
                  :disabled="bulkPriceLoading || bulkPriceApplying"
                  @click="bulkPriceRoundTo = opt.value; bulkPricePreview = []"
                >{{ opt.label }}</button>
              </div>
            </div>

            <!-- Error -->
            <p v-if="bulkPriceError" id="step-dishes-bulk-price-error" class="text-sm text-red-400" role="alert">{{ bulkPriceError }}</p>

            <!-- Preview table -->
            <div v-if="bulkPricePreview.length" class="max-h-48 overflow-y-auto rounded-xl border border-slate-700 bg-slate-800/50">
              <table class="w-full text-sm">
                <thead class="sticky top-0 bg-slate-900/90">
                  <tr class="text-start text-xs text-slate-400">
                    <th scope="col" class="px-3 py-2">{{ t("stepDishes.bulkPriceColItem") }}</th>
                    <th scope="col" class="px-3 py-2 text-end">{{ t("stepDishes.bulkPriceColBefore") }}</th>
                    <th scope="col" class="px-3 py-2 text-end">{{ t("stepDishes.bulkPriceColAfter") }}</th>
                  </tr>
                </thead>
                <tbody class="divide-y divide-slate-700/50">
                  <tr v-for="item in bulkPricePreview" :key="item.id" class="text-slate-300">
                    <td class="max-w-[180px] truncate px-3 py-2">{{ item.name }}</td>
                    <td class="px-3 py-2 text-end tabular-nums text-slate-400">{{ item.old_price }}</td>
                    <td class="px-3 py-2 text-end tabular-nums font-medium text-emerald-400">{{ item.new_price }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <p v-else-if="!bulkPriceLoading" class="text-sm text-slate-500">
              {{ t("stepDishes.bulkPricePreviewEmpty") }}
            </p>
            <div v-if="bulkPriceLoading" class="flex items-center justify-center py-4">
              <span class="h-5 w-5 animate-spin rounded-full border-2 border-violet-500 border-t-transparent" />
            </div>
          </div>

          <!-- Footer -->
          <div class="flex items-center justify-between border-t border-slate-800 px-5 py-4">
            <button type="button" class="ui-btn-outline px-4 py-2 text-sm" :disabled="bulkPriceLoading || bulkPriceApplying" @click="closeBulkPriceModal">
              {{ t("common.cancel") }}
            </button>
            <div class="flex gap-2">
              <button
                type="button"
                class="ui-btn-outline px-4 py-2 text-sm"
                :disabled="bulkPriceLoading || bulkPriceApplying"
                @click="previewBulkPrice"
              >
                {{ bulkPriceLoading ? "…" : t("stepDishes.bulkPricePreviewBtn") }}
              </button>
              <button
                v-if="bulkPricePreview.length"
                type="button"
                class="ui-btn-primary px-4 py-2 text-sm"
                :disabled="bulkPriceApplying || bulkPriceLoading"
                @click="applyBulkPrice"
              >
                {{ bulkPriceApplying
                    ? t("stepDishes.bulkPriceApplying")
                    : t("stepDishes.bulkPriceApplyBtn", { count: bulkPricePreview.length }) }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- CSV Import Modal -->
    <Teleport to="body">
      <div
        v-if="csvImportOpen"
        class="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/80 backdrop-blur-sm"
        role="dialog"
        aria-modal="true"
        aria-labelledby="csv-import-dialog-title"
        :aria-busy="csvImporting"
        @click.self="closeCsvImport"
      >
        <div ref="csvImportDialogRef" class="relative z-10 w-full max-w-md rounded-2xl border border-slate-700 bg-slate-900 shadow-2xl">
          <div class="flex items-center justify-between border-b border-slate-800 px-5 py-4">
            <div>
              <h2 id="csv-import-dialog-title" class="text-base font-semibold text-white">{{ t("stepDishes.csvImportTitle") }}</h2>
              <p class="mt-0.5 text-xs text-slate-400">{{ t("stepDishes.csvImportHint") }}</p>
            </div>
            <button type="button" class="ui-icon-btn" :aria-label="t('common.close')" :disabled="csvImporting" @click="closeCsvImport">
              <AppIcon name="x" class="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
          <div class="space-y-4 px-5 py-4">
            <p class="text-xs text-slate-400">{{ t("stepDishes.csvImportFormatHint") }}</p>
            <button
              type="button"
              class="inline-flex items-center gap-1.5 text-xs text-teal-400 hover:text-teal-300 focus:outline-none"
              @click="downloadCsvTemplate"
            >
              <AppIcon name="download" class="h-3.5 w-3.5" aria-hidden="true" />
              {{ t("stepDishes.csvImportSample") }}
            </button>
            <div>
              <label class="ui-label mb-1.5 block" for="csv-import-file-input">{{ t("stepDishes.csvImportUploadLabel") }}</label>
              <input
                id="csv-import-file-input"
                ref="csvFileInputRef"
                type="file"
                accept=".csv,text/csv"
                class="block w-full text-sm text-slate-300 file:me-3 file:rounded-xl file:border-0 file:bg-slate-800 file:px-3 file:py-1.5 file:text-sm file:font-medium file:text-slate-200 hover:file:bg-slate-700"
                :disabled="csvImporting"
                :aria-invalid="csvImportError ? 'true' : undefined"
                :aria-describedby="csvImportError ? 'step-dishes-csv-import-error' : undefined"
                @change="onCsvFileChange"
              />
            </div>
            <p v-if="csvImportError" id="step-dishes-csv-import-error" class="text-xs text-red-400" role="alert">{{ csvImportError }}</p>
            <p v-if="csvImportResult" class="text-xs text-emerald-400" role="status">{{ csvImportResult }}</p>
            <div v-if="csvImportDetails" class="space-y-1 rounded-xl border border-slate-700 bg-slate-800/50 p-3">
              <p v-if="csvImportDetails.created_categories" class="text-xs text-slate-300">{{ t("stepDishes.csvImportCreatedCategories", { count: csvImportDetails.created_categories }) }}</p>
              <p v-if="csvImportDetails.skipped" class="text-xs text-amber-300">{{ t("stepDishes.csvImportSkipped", { count: csvImportDetails.skipped }) }}</p>
              <div v-if="csvImportDetails.errors.length" class="space-y-0.5" role="alert">
                <p class="text-xs font-semibold text-amber-300">{{ t("stepDishes.csvImportErrorsTitle") }}</p>
                <p v-for="(importErr, i) in csvImportDetails.errors" :key="i" class="text-[11px] text-amber-200">&#x2022; {{ importErr }}</p>
              </div>
            </div>
            <div class="flex justify-end gap-2 pt-1">
              <button type="button" class="ui-btn-outline px-4 py-2 text-sm" :disabled="csvImporting" @click="closeCsvImport">
                {{ t("common.close") }}
              </button>
              <button
                type="button"
                class="ui-btn-primary px-4 py-2 text-sm disabled:opacity-60"
                :disabled="csvImporting || !csvFile"
                @click="submitCsvImport"
              >
                {{ csvImporting ? t("stepDishes.csvImporting") : t("stepDishes.csvImportSubmit") }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>

    <div v-if="globalError" class="flex items-start gap-2 rounded-xl border border-red-500/30 bg-red-500/8 px-3 py-2.5" role="alert">
      <svg aria-hidden="true" viewBox="0 0 20 20" class="mt-0.5 h-4 w-4 shrink-0 text-red-400" fill="currentColor"><path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-8-5a.75.75 0 01.75.75v4.5a.75.75 0 01-1.5 0v-4.5A.75.75 0 0110 5zm0 10a1 1 0 100-2 1 1 0 000 2z" clip-rule="evenodd"/></svg>
      <p class="flex-1 text-sm text-red-300">{{ globalError }}</p>
    </div>

    <div class="flex flex-wrap items-center gap-3">
      <button type="button" class="ui-btn-primary px-4 py-2" :disabled="saving || hasActiveUploads" @click="saveAndNext">
        {{ saving ? t("common.saving") : hasActiveUploads ? t("stepDishes.uploading") : props.standalone ? t("common.save") : t("common.saveAndNext") }}
      </button>
      <button v-if="!props.standalone" type="button" class="ui-btn-outline px-4 py-2" @click="$emit('back')">{{ t("common.previous") }}</button>
      <p class="text-sm text-slate-400">{{ status }}</p>
      <button v-if="loadFailed" type="button" class="ui-btn-outline px-3 py-1.5 text-xs" @click="load">{{ t("common.retry") }}</button>
    </div>
  </div>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from "vue";
import AppIcon from "../components/AppIcon.vue";
import { categoryApi, dishApi, dishOptionApi, optionGroupApi, uploadApi } from "../lib/onboardingApi";
import api, { extractApiErrorMessage } from "../lib/api";
import { useI18n } from "../composables/useI18n";
import { useEscapeDismiss, useFocusTrap } from "../composables/useFocusTrap";
import { useTranslate } from "../composables/useTranslate";
import { useVocabulary } from "../composables/useVocabulary";
import { showsAllergens } from "../lib/verticals";
import { appendGalleryUrls, applyVariantBulkPrice, dishMatchesSearch, findDuplicateCodes, moveGalleryUrl, normalizeGalleryUrls, variantHasData, variantMatrixRows } from "../lib/shopCatalog";
import { LOCALE_OPTIONS, normalizeLocale } from "../i18n/config";
import { useTenantStore } from "../stores/tenant";
import { useToastStore } from "../stores/toast";
import { useConfirmModal } from "../composables/useConfirmModal";

const dishes = reactive([]);
const categoryOptions = ref([]);
const removedIds = ref([]);
const rowErrors = reactive({});
const uploadingRows = reactive({});
const uploadProgressRows = reactive({});
const draggingRows = reactive({});
const pendingCleanup = ref([]);
const globalError = ref("");
const saving = ref(false);
const status = ref("");
const loadFailed = ref(false); // A3-38: load failed — local list kept, retry offered
const dishSearch = ref("");
// Heavy28 C: duplicate SKU/barcode report (non-blocking owner surface).
const duplicateCodes = computed(() => findDuplicateCodes(dishes));
// Heavy29 C R1: one-click clear of seeded demo rows only.
const clearDemoCatalogue = async () => {
  try {
    await api.post("/owner/demo-catalogue/clear/");
    for (let i = dishes.length - 1; i >= 0; i -= 1) {
      if (dishes[i].is_demo) dishes.splice(i, 1);
    }
  } catch { /* owner can retry; demo rows stay marked */ }
};
const unassignedOnly = ref(false); // A3-39: show orphan dishes with no category
const toast = useToastStore();
const { confirm } = useConfirmModal();
const tenant = useTenantStore();
const { isShop, itemSingular, itemPlural, groupPlural } = useVocabulary();
const { t } = useI18n();
const { translating: dishTranslating, translateError: dishTranslateError, translateField } = useTranslate();
const emit = defineEmits(["next", "back"]);
const DISH_TAGS = ["vegan", "vegetarian", "spicy", "gluten_free", "dairy_free", "nuts", "halal", "kosher"];
const ALLERGENS = [
  "gluten", "crustaceans", "eggs", "fish", "peanuts", "soy",
  "milk", "tree_nuts", "celery", "mustard", "sesame",
  "sulphites", "lupin", "molluscs",
];
import { useRoute } from "vue-router";
const props = defineProps({
  standalone: {
    type: Boolean,
    default: false,
  },
});
const route = useRoute();
const activeCategoryId = ref("");
const dishEditorModalOpen = ref(false);
const dishEditorDialogRef = ref(null);
const dishEditorLocalId = ref("");
const dishFieldLocales = reactive({
  name: "en",
  description: "en",
  variantName: "en",
  groupName: "en",
  groupOptionName: "en",
});
const quickDishModalOpen = ref(false);
const quickDishDialogRef = ref(null);
const quickDishNameInputRef = ref(null);

// Drag-to-reorder state
const draggingDishId = ref(null);
const dragOverId = ref(null);

const onDishDragStart = (localId, evt) => {
  draggingDishId.value = localId;
  if (evt.dataTransfer) {
    evt.dataTransfer.effectAllowed = "move";
    evt.dataTransfer.setData("text/plain", String(localId));
  }
};

const canMoveDishUp = (localId) =>
  orderedActiveCategoryDishes.value.findIndex((d) => String(d.local_id) === String(localId)) > 0;
const canMoveDishDown = (localId) => {
  const index = orderedActiveCategoryDishes.value.findIndex((d) => String(d.local_id) === String(localId));
  return index > -1 && index < orderedActiveCategoryDishes.value.length - 1;
};

// A3-16: touch/keyboard alternative to drag reorder (same swap + renumber
// pattern as onDishDrop, scoped to the active category's ordered list).
const moveDish = (localId, direction) => {
  const ordered = [...orderedActiveCategoryDishes.value];
  const index = ordered.findIndex((d) => String(d.local_id) === String(localId));
  const targetIndex = index + direction;
  if (index < 0 || targetIndex < 0 || targetIndex >= ordered.length) return;
  [ordered[index], ordered[targetIndex]] = [ordered[targetIndex], ordered[index]];
  ordered.forEach((dish, i) => { dish.position = i; });
};

const onDishDrop = (targetLocalId) => {
  const sourceId = draggingDishId.value;
  dragOverId.value = null;
  draggingDishId.value = null;
  if (!sourceId || sourceId === targetLocalId) return;
  const ordered = [...orderedActiveCategoryDishes.value];
  const fromIdx = ordered.findIndex((d) => String(d.local_id) === String(sourceId));
  const toIdx = ordered.findIndex((d) => String(d.local_id) === String(targetLocalId));
  if (fromIdx < 0 || toIdx < 0) return;
  const [moved] = ordered.splice(fromIdx, 1);
  ordered.splice(toIdx, 0, moved);
  ordered.forEach((dish, i) => { dish.position = i; });
};

// Inline price edit state
const inlinePriceEditId = ref(null);
const inlinePriceValue = ref(0);
const inlinePriceInputRef = ref(null);

const startInlinePriceEdit = async (dish) => {
  inlinePriceEditId.value = dish.local_id;
  inlinePriceValue.value = Number(dish.price || 0);
  await nextTick();
  if (inlinePriceInputRef.value) {
    const el = Array.isArray(inlinePriceInputRef.value) ? inlinePriceInputRef.value[0] : inlinePriceInputRef.value;
    el?.focus();
    el?.select();
  }
};

// A3-15: an invalid / negative inline price is no longer silently reverted —
// the old price is kept AND the priceMin error is shown (row error in the
// list + toast), so the owner knows the value was rejected.
// Heavy31-A: inline-price Escape was input-subtree only; shared
// non-modal layer (a dish-editor modal above still answers first).
// Blur-commit guard in commitInlinePrice makes the unmount blur a no-op.
useEscapeDismiss(() => inlinePriceEditId.value !== null, () => { inlinePriceEditId.value = null; });

const commitInlinePrice = (dish) => {
  if (inlinePriceEditId.value !== dish.local_id) return;
  const val = parseFloat(inlinePriceValue.value);
  if (isNaN(val) || val < 0) {
    setRowError(dish.local_id, "price", t("stepDishes.priceMin"));
    toast.show(t("stepDishes.priceMin"), "error");
    inlinePriceEditId.value = null;
    return;
  }
  clearRowError(dish.local_id, "price");
  dish.price = val;
  inlinePriceEditId.value = null;
};

useFocusTrap(dishEditorDialogRef, dishEditorModalOpen, { onEscape: () => closeDishEditor() });
useFocusTrap(quickDishDialogRef, quickDishModalOpen, { onEscape: () => closeQuickDishModal() });
const quickDishErrors = reactive({ category: "", name: "" });
const quickDish = reactive({
  local_id: "quick-dish",
  category: "",
  name: "",
  name_i18n: {},
  description: "",
  description_i18n: {},
  price: 0,
  image_url: "",
  selling_mode: "piece",
  unit_step: 0.25,
  min_qty: 0.25,
  weight_tolerance_pct: 10,
  options: [],
  option_groups: [],
});
const quickDishFieldLocales = reactive({
  name: "en",
  description: "en",
  variantName: "en",
});
const editingDish = computed(
  () => dishes.find((dish) => String(dish.local_id) === String(dishEditorLocalId.value)) || null
);

const hasActiveUploads = computed(() => Object.values(uploadingRows).some(Boolean));
const maxTranslationLocales = computed(() =>
  Math.max(0, Number(tenant.entitlements?.max_languages || 1) - 1)
);
const defaultLocale = computed(() => normalizeLocale(tenant.resolvedMeta?.profile?.language || "en"));
const availableContentLocales = computed(() => {
  const primary = LOCALE_OPTIONS.find((option) => option.code === defaultLocale.value) || LOCALE_OPTIONS[0];
  const secondary = LOCALE_OPTIONS.filter((option) => option.code !== primary.code).slice(0, maxTranslationLocales.value);
  return [primary, ...secondary];
});
const categoryLabel = (category) => {
  const superCategoryName = String(category?.super_category_name || "").trim();
  const categoryName = String(category?.name || "").trim();
  if (!superCategoryName || !categoryName) return categoryName || superCategoryName;
  return `${superCategoryName} / ${categoryName}`;
};
const sortedCategoryOptions = computed(() =>
  [...categoryOptions.value].sort(
    (left, right) =>
      String(left?.super_category_name || "").localeCompare(String(right?.super_category_name || "")) ||
      Number(left?.position ?? 0) - Number(right?.position ?? 0) ||
      String(left?.name || "").localeCompare(String(right?.name || ""))
  )
);
const activeCategoryRecord = computed(
  () => sortedCategoryOptions.value.find((category) => String(category.id) === String(activeCategoryId.value)) || null
);
const activeCategoryIndex = computed(() =>
  sortedCategoryOptions.value.findIndex((category) => String(category.id) === String(activeCategoryId.value))
);
const activeCategoryDishes = computed(() =>
  dishes
    .filter((dish) => String(dish.category || "") === String(activeCategoryId.value))
    .sort(
      (left, right) =>
        Number(left.position || 0) - Number(right.position || 0) ||
        String(left.name || "").localeCompare(String(right.name || ""))
    )
);
const activeCategoryDishesFiltered = computed(() => {
  const query = dishSearch.value.trim().toLowerCase();
  if (!query) return activeCategoryDishes.value;
  return activeCategoryDishes.value.filter((dish) => dishMatchesSearch(dish, query));
});
// A3-39: orphan rows (no category) are invisible in the per-category list,
// so they get their own filtered view, searchable like the rest.
const unassignedDishesFiltered = computed(() => {
  const query = dishSearch.value.trim().toLowerCase();
  const orphans = dishes.filter((dish) => !dish.category && hasMeaningfulDishContent(dish));
  if (!query) return orphans;
  return orphans.filter((dish) => dishMatchesSearch(dish, query));
});
const visibleDishes = computed(() => (unassignedOnly.value ? unassignedDishesFiltered.value : activeCategoryDishesFiltered.value));
const hasPreviousCategory = computed(() => activeCategoryIndex.value > 0);
const hasNextCategory = computed(
  () => activeCategoryIndex.value >= 0 && activeCategoryIndex.value < sortedCategoryOptions.value.length - 1
);

const hasMeaningfulDishContent = (dish) =>
  Boolean(
    String(dish?.name || "").trim() ||
      String(dish?.description || "").trim() ||
      dish?.image_url ||
      Number(dish?.price || 0) > 0 ||
      (Array.isArray(dish?.options) && dish.options.length)
  );

const unassignedDishCount = computed(
  () => dishes.filter((dish) => !dish.category && hasMeaningfulDishContent(dish)).length
);

const dishCountForCategory = (categoryId) =>
  dishes.filter((dish) => String(dish.category || "") === String(categoryId)).length;

const renumberDishesForCategory = (categoryId) => {
  const ordered = dishes
    .filter((dish) => String(dish.category || "") === String(categoryId))
    .sort(
      (left, right) =>
        Number(left.position || 0) - Number(right.position || 0) ||
        String(left.name || "").localeCompare(String(right.name || ""))
    );
  ordered.forEach((dish, index) => {
    dish.position = index;
  });
};

const orderedActiveCategoryDishes = computed(() =>
  [...activeCategoryDishes.value].sort(
    (left, right) =>
      Number(left.position || 0) - Number(right.position || 0) ||
      String(left.name || "").localeCompare(String(right.name || ""))
  )
);

const syncActiveCategory = () => {
  if (!sortedCategoryOptions.value.length) {
    activeCategoryId.value = "";
    return;
  }
  // On first load, honour the ?category= query param passed from the categories tab.
  // Only applied when activeCategoryId is not yet set (initial mount), so the user's
  // own dropdown interactions take precedence afterwards.
  if (!activeCategoryId.value) {
    const requested = route?.query?.category;
    if (requested && sortedCategoryOptions.value.some((c) => String(c.id) === String(requested))) {
      activeCategoryId.value = String(requested);
      return;
    }
  }
  const exists = sortedCategoryOptions.value.some(
    (category) => String(category.id) === String(activeCategoryId.value)
  );
  if (!exists) {
    activeCategoryId.value = String(sortedCategoryOptions.value[0].id);
  }
};

watch(sortedCategoryOptions, syncActiveCategory, { immediate: true });

const syncDishFieldLocales = () => {
  const allowed = new Set(availableContentLocales.value.map((locale) => locale.code));
  if (!allowed.has(dishFieldLocales.name)) dishFieldLocales.name = defaultLocale.value;
  if (!allowed.has(dishFieldLocales.description)) dishFieldLocales.description = defaultLocale.value;
  if (!allowed.has(dishFieldLocales.variantName)) dishFieldLocales.variantName = defaultLocale.value;
  if (!allowed.has(dishFieldLocales.groupName)) dishFieldLocales.groupName = defaultLocale.value;
  if (!allowed.has(dishFieldLocales.groupOptionName)) dishFieldLocales.groupOptionName = defaultLocale.value;
  if (!allowed.has(quickDishFieldLocales.name)) quickDishFieldLocales.name = defaultLocale.value;
  if (!allowed.has(quickDishFieldLocales.description)) quickDishFieldLocales.description = defaultLocale.value;
  if (!allowed.has(quickDishFieldLocales.variantName)) quickDishFieldLocales.variantName = defaultLocale.value;
};

watch([availableContentLocales, defaultLocale], syncDishFieldLocales, { immediate: true });

const localizedDishFieldValue = (dish, field, localeCode) => {
  if (!dish) return "";
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  if (locale === defaultLocale.value) return String(dish[field] || "");
  const map = dish[`${field}_i18n`];
  if (!map || typeof map !== "object") return "";
  return String(map[locale] || "");
};

const setLocalizedDishFieldValue = (dish, field, localeCode, value) => {
  if (!dish) return;
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  const nextValue = String(value || "");
  if (locale === defaultLocale.value) {
    dish[field] = nextValue;
  } else {
    const mapField = `${field}_i18n`;
    if (!dish[mapField] || typeof dish[mapField] !== "object") dish[mapField] = {};
    if (nextValue.trim()) {
      dish[mapField][locale] = nextValue;
    } else {
      delete dish[mapField][locale];
    }
  }
  clearRowError(dish.local_id, field);
};

const runDishTranslate = async (dish, field, targetLocale) => {
  if (!dish) return;
  const sourceText = localizedDishFieldValue(dish, field, defaultLocale.value);
  if (!sourceText.trim()) return;
  const key = `${dish.local_id}_${field}`;
  const result = await translateField(key, sourceText, targetLocale, defaultLocale.value);
  if (result) {
    setLocalizedDishFieldValue(dish, field, targetLocale, result);
  } else if (dishTranslateError.value === "notConfigured") {
    toast.show(t("common.translateErrorNotConfigured"), "error");
  } else if (dishTranslateError.value) {
    toast.show(t("common.translateErrorGeneric"), "error");
  }
};

const localizedVariantNameValue = (option, localeCode) => {
  if (!option) return "";
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  if (locale === defaultLocale.value) return String(option.name || "");
  const map = option.name_i18n;
  if (!map || typeof map !== "object") return "";
  return String(map[locale] || "");
};

const setLocalizedVariantNameValue = (dish, option, localeCode, value) => {
  if (!dish || !option) return;
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  const nextValue = String(value || "");
  if (locale === defaultLocale.value) {
    option.name = nextValue;
  } else {
    if (!option.name_i18n || typeof option.name_i18n !== "object") option.name_i18n = {};
    if (nextValue.trim()) {
      option.name_i18n[locale] = nextValue;
    } else {
      delete option.name_i18n[locale];
    }
  }
  clearRowError(dish.local_id, optionFieldKey(option, "name"));
};

const localizedGroupNameValue = (group, localeCode) => {
  if (!group) return "";
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  if (locale === defaultLocale.value) return String(group.name || "");
  const map = group.name_i18n;
  if (!map || typeof map !== "object") return "";
  return String(map[locale] || "");
};

const setLocalizedGroupNameValue = (group, localeCode, value) => {
  if (!group) return;
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  const nextValue = String(value || "");
  if (locale === defaultLocale.value) {
    group.name = nextValue;
  } else {
    if (!group.name_i18n || typeof group.name_i18n !== "object") group.name_i18n = {};
    if (nextValue.trim()) {
      group.name_i18n[locale] = nextValue;
    } else {
      delete group.name_i18n[locale];
    }
  }
};

const localizedGroupOptionNameValue = (opt, localeCode) => {
  if (!opt) return "";
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  if (locale === defaultLocale.value) return String(opt.name || "");
  const map = opt.name_i18n;
  if (!map || typeof map !== "object") return "";
  return String(map[locale] || "");
};

const setLocalizedGroupOptionNameValue = (opt, localeCode, value) => {
  if (!opt) return;
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  const nextValue = String(value || "");
  if (locale === defaultLocale.value) {
    opt.name = nextValue;
  } else {
    if (!opt.name_i18n || typeof opt.name_i18n !== "object") opt.name_i18n = {};
    if (nextValue.trim()) {
      opt.name_i18n[locale] = nextValue;
    } else {
      delete opt.name_i18n[locale];
    }
  }
};

const runQuickDishTranslate = async (field, targetLocale) => {
  const sourceText = localizedQuickDishFieldValue(field, defaultLocale.value);
  if (!sourceText.trim()) return;
  const key = `quick_${field}`;
  const result = await translateField(key, sourceText, targetLocale, defaultLocale.value);
  if (result) {
    setLocalizedQuickDishFieldValue(field, targetLocale, result);
  } else if (dishTranslateError.value === "notConfigured") {
    toast.show(t("common.translateErrorNotConfigured"), "error");
  } else if (dishTranslateError.value) {
    toast.show(t("common.translateErrorGeneric"), "error");
  }
};

const localizedQuickDishFieldValue = (field, localeCode) => {
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  if (locale === defaultLocale.value) return String(quickDish[field] || "");
  const map = quickDish[`${field}_i18n`];
  if (!map || typeof map !== "object") return "";
  return String(map[locale] || "");
};

const setLocalizedQuickDishFieldValue = (field, localeCode, value) => {
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  const nextValue = String(value || "");
  if (locale === defaultLocale.value) {
    quickDish[field] = nextValue;
  } else {
    const mapField = `${field}_i18n`;
    if (!quickDish[mapField] || typeof quickDish[mapField] !== "object") quickDish[mapField] = {};
    if (nextValue.trim()) {
      quickDish[mapField][locale] = nextValue;
    } else {
      delete quickDish[mapField][locale];
    }
  }
};

const localizedQuickVariantNameValue = (option, localeCode) => {
  if (!option) return "";
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  if (locale === defaultLocale.value) return String(option.name || "");
  const map = option.name_i18n;
  if (!map || typeof map !== "object") return "";
  return String(map[locale] || "");
};

const setLocalizedQuickVariantNameValue = (option, localeCode, value) => {
  if (!option) return;
  const locale = normalizeLocale(localeCode || defaultLocale.value);
  const nextValue = String(value || "");
  if (locale === defaultLocale.value) {
    option.name = nextValue;
  } else {
    if (!option.name_i18n || typeof option.name_i18n !== "object") option.name_i18n = {};
    if (nextValue.trim()) {
      option.name_i18n[locale] = nextValue;
    } else {
      delete option.name_i18n[locale];
    }
  }
};
const isManagedUpload = (value = "") => /\/uploads\//.test(String(value));
const cleanupManagedUpload = async (value) => {
  if (!isManagedUpload(value)) return;
  try {
    await uploadApi.removeImage(value);
  } catch {
    // Non-blocking cleanup.
  }
};

const queueCleanup = (value) => {
  if (!isManagedUpload(value)) return;
  if (pendingCleanup.value.includes(value)) return;
  pendingCleanup.value.push(value);
};

const flushPendingCleanup = async () => {
  if (!pendingCleanup.value.length) return;
  const stillReferenced = new Set(dishes.map((dish) => dish.image_url).filter(Boolean));
  const queue = [...pendingCleanup.value];
  pendingCleanup.value = [];
  for (const value of queue) {
    if (stillReferenced.has(value)) continue;
    await cleanupManagedUpload(value);
  }
};

const preventDropDefaults = (event) => {
  event.preventDefault();
  event.stopPropagation();
};

const setDragState = (localId, active) => {
  draggingRows[localId] = active;
};

const fileFromEvent = (event) => {
  if (!event) return null;
  if (event.dataTransfer?.files?.length) return event.dataTransfer.files[0];
  if (event.target?.files?.length) return event.target.files[0];
  return null;
};

const normalizeOption = (option = {}) => ({
  id: option.id,
  local_id: option.id ? `opt-${option.id}` : crypto.randomUUID(),
  name: option.name || "",
  name_i18n: option.name_i18n && typeof option.name_i18n === "object" ? { ...option.name_i18n } : {},
  price_delta: Number(option.price_delta || 0),
  price_absolute: option.price_absolute != null && option.price_absolute !== "" ? Number(option.price_absolute) : null,
  brand: option.brand || "",
  unit_label: option.unit_label || "",
  is_required: option.is_required === true,
  max_select: Math.max(1, Number(option.max_select) || 1),
  position: Number(option.position || 0),
  // Heavy24 A variant depth
  sku: option.sku || "",
  barcode: option.barcode || "",
  stock_qty: option.stock_qty != null && option.stock_qty !== "" ? parseInt(option.stock_qty, 10) : null,
  image_url: option.image_url || "",
  is_available: option.is_available ?? true,
});

const normalizeGroupOption = (opt = {}) => ({
  id: opt.id,
  local_id: opt.id ? `gopt-${opt.id}` : crypto.randomUUID(),
  name: opt.name || "",
  name_i18n: opt.name_i18n && typeof opt.name_i18n === "object" ? { ...opt.name_i18n } : {},
  price_delta: Number(opt.price_delta || 0),
  price_absolute: opt.price_absolute != null && opt.price_absolute !== "" ? Number(opt.price_absolute) : null,
  brand: opt.brand || "",
  unit_label: opt.unit_label || "",
  position: Number(opt.position || 0),
  sku: opt.sku || "",
  barcode: opt.barcode || "",
  stock_qty: opt.stock_qty != null && opt.stock_qty !== "" ? parseInt(opt.stock_qty, 10) : null,
  image_url: opt.image_url || "",
  is_available: opt.is_available ?? true,
});

const normalizeOptionGroup = (group = {}) => ({
  id: group.id,
  local_id: group.id ? `group-${group.id}` : crypto.randomUUID(),
  name: group.name || "",
  name_i18n: group.name_i18n && typeof group.name_i18n === "object" ? { ...group.name_i18n } : {},
  min_select: Math.max(0, Number(group.min_select ?? 1)),
  max_select: Math.max(1, Number(group.max_select ?? 1)),
  position: Number(group.position || 0),
  options: Array.isArray(group.options) ? group.options.map(normalizeGroupOption) : [],
});

const WEEKDAYS = [
  { key: "mon" }, { key: "tue" }, { key: "wed" }, { key: "thu" },
  { key: "fri" }, { key: "sat" }, { key: "sun" },
];

const normalizeComboComponents = (list) => {
  if (!Array.isArray(list)) return [];
  return list.map((c) => ({
    component_id: c.component_id != null ? Number(c.component_id) : null,
    // A3-18: keep the local id so a not-yet-saved component can be resolved
    // to its backend id at save time (persistDish).
    component_local_id: c.component_local_id || "",
    name: String(c.name || ""),
    qty: Math.max(1, Number(c.qty) || 1),
    position: Number(c.position || 0),
  }));
};

const normalize = (dish = {}) => ({
  id: dish.id,
  local_id: dish.id || crypto.randomUUID(),
  name: dish.name || "",
  name_i18n: dish.name_i18n && typeof dish.name_i18n === "object" ? { ...dish.name_i18n } : {},
  slug: dish.slug || "",
  category: dish.category ? String(dish.category) : "",
  price: Number(dish.price || 0),
  currency: dish.currency || "MAD",
  image_url: dish.image_url || "",
  description: dish.description || "",
  description_i18n: dish.description_i18n && typeof dish.description_i18n === "object" ? { ...dish.description_i18n } : {},
  position: dish.position ?? dishes.length,
  is_published: dish.is_published ?? true,
  // A3-03: keep the server availability — dropping it hid the sold-out badge
  // after reload and let a local "mark unavailable" look saved while the
  // server still sold the dish.
  is_available: dish.is_available ?? true,
  stock_qty: dish.stock_qty != null ? parseInt(dish.stock_qty, 10) : null,
  availability_schedule: dish.availability_schedule || null,
  options: Array.isArray(dish.options) ? dish.options.map((option) => normalizeOption(option)) : [],
  option_groups: Array.isArray(dish.option_groups) ? dish.option_groups.map(normalizeOptionGroup) : [],
  tags: Array.isArray(dish.tags) ? [...dish.tags] : [],
  allergens: Array.isArray(dish.allergens) ? [...dish.allergens] : [],
  attributes: dish.attributes && typeof dish.attributes === "object" ? { ...dish.attributes } : {},
  // Heavy24 A Phase2 shop depth
  gallery_urls: Array.isArray(dish.gallery_urls) ? [...dish.gallery_urls] : [],
  selling_mode: dish.selling_mode || "piece",
  unit_step: dish.unit_step != null ? Number(dish.unit_step) : null,
  min_qty: dish.min_qty != null ? Number(dish.min_qty) : null,
  weight_tolerance_pct: dish.weight_tolerance_pct != null ? Number(dish.weight_tolerance_pct) : null,
  // Heavy29 C R1
  price_visibility: dish.price_visibility || "public",
  pack_min_qty: dish.pack_min_qty != null ? Number(dish.pack_min_qty) : null,
  pack_step_qty: dish.pack_step_qty != null ? Number(dish.pack_step_qty) : null,
  stock_on_confirmation: dish.stock_on_confirmation === true,
  is_demo: dish.is_demo === true,
  combo_components: normalizeComboComponents(dish.combo_components),
});

const toggleDishAvailabilitySchedule = (dish, enabled) => {
  if (enabled) {
    dish.availability_schedule = { days: [], time_start: "", time_end: "" };
  } else {
    dish.availability_schedule = null;
  }
};

const toggleAvailabilityDay = (dish, dayKey, checked) => {
  if (!dish.availability_schedule) return;
  const days = Array.isArray(dish.availability_schedule.days) ? [...dish.availability_schedule.days] : [];
  if (checked && !days.includes(dayKey)) {
    dish.availability_schedule.days = [...days, dayKey];
  } else if (!checked) {
    dish.availability_schedule.days = days.filter((d) => d !== dayKey);
  }
};

const pickI18nMap = (input, allowedLocales = null) => {
  const out = {};
  if (!input || typeof input !== "object") return out;
  const allowed = Array.isArray(allowedLocales) ? new Set(allowedLocales.map((locale) => String(locale || "").trim().toLowerCase())) : null;
  Object.entries(input).forEach(([rawLocale, rawValue]) => {
    const locale = String(rawLocale || "").trim().toLowerCase();
    const value = String(rawValue || "").trim();
    if (!locale) return;
    if (allowed && !allowed.has(locale)) return;
    if (value) out[locale] = value;
  });
  return out;
};

const normalizeCurrency = (value) => {
  const cleaned = String(value || "MAD").trim().toUpperCase();
  if (cleaned.length === 3 && /^[A-Z]{3}$/.test(cleaned)) return cleaned;
  return "MAD";
};

const optionFieldKey = (option, field) => `option_${option?.local_id || "new"}_${field}`;

// A3-13: row-error keys for option groups and their options.
const groupFieldKey = (group, field) => `group_${group?.local_id || "new"}_${field}`;
const groupOptionFieldKey = (group, option, field) =>
  `group_${group?.local_id || "new"}_option_${option?.local_id || "new"}_${field}`;

// Effective (display) name of a group / group option: the base name, or any
// filled translation when the base name is empty (same rule as A3-23 for
// categories - a name that exists only in a translation still counts).
const localizedNameValue = (row) => {
  const base = String(row?.name || "").trim();
  if (base) return base;
  const map = row?.name_i18n;
  if (map && typeof map === "object") {
    for (const value of Object.values(map)) {
      const text = String(value || "").trim();
      if (text) return text;
    }
  }
  return "";
};

const clearRowErrorsWithPrefix = (localId, prefix) => {
  const errors = rowErrors[localId];
  if (!errors) return;
  Object.keys(errors).forEach((key) => {
    if (key.startsWith(prefix)) delete errors[key];
  });
  if (!Object.keys(errors).length) delete rowErrors[localId];
};

// Store-A clothing: size x colour matrix entry. Generates one
// required group whose every combination carries its own stock/SKU/
// price; re-generating only appends combinations not already there.
const matrixForm = reactive({ sizes: "", colors: "", skuPrefix: "", stockQty: "", priceAbsolute: "" });
// Heavy37 A: matrix errors name their field (was toast-only for empty
// axes; negative stock/price silently clamped to 0 = sold out / free).
const matrixErrors = reactive({ sizes: "", colors: "", stockQty: "", priceAbsolute: "" });

const generateVariantMatrix = (dish) => {
  matrixErrors.sizes = "";
  matrixErrors.colors = "";
  matrixErrors.stockQty = "";
  matrixErrors.priceAbsolute = "";
  if (!String(matrixForm.sizes || "").trim() && !String(matrixForm.colors || "").trim()) {
    matrixErrors.sizes = t("stepDishes.variantMatrixEmpty");
    matrixErrors.colors = t("stepDishes.variantMatrixEmpty");
    return;
  }
  if (matrixForm.stockQty !== "" && matrixForm.stockQty != null
      && (!Number.isInteger(Number(matrixForm.stockQty)) || Number(matrixForm.stockQty) < 0)) {
    matrixErrors.stockQty = t("stepDishes.variantStockInvalid");
    return;
  }
  if (matrixForm.priceAbsolute !== "" && matrixForm.priceAbsolute != null
      && Number(matrixForm.priceAbsolute) < 0) {
    matrixErrors.priceAbsolute = t("stepDishes.extraPriceMin");
    return;
  }
  if (!Array.isArray(dish.option_groups)) dish.option_groups = [];
  const groupName = t("stepDishes.variantMatrixGroupName");
  let group = dish.option_groups.find(
    (g) => String(g.name || "").trim().toLowerCase() === groupName.toLowerCase());
  const existingNames = group ? (group.options || []).map((o) => o.name) : [];
  const rows = variantMatrixRows(matrixForm.sizes, matrixForm.colors, {
    skuPrefix: matrixForm.skuPrefix,
    stockQty: matrixForm.stockQty,
    priceAbsolute: matrixForm.priceAbsolute,
    existingNames,
  });
  if (!rows.length) {
    toast.show(t("stepDishes.variantMatrixEmpty"), "error");
    return;
  }
  if (!group) {
    group = normalizeOptionGroup({ name: groupName, min_select: 1, max_select: 1 });
    dish.option_groups.push(group);
  }
  group.min_select = Math.max(1, Number(group.min_select) || 1);
  group.max_select = 1;
  if (!Array.isArray(group.options)) group.options = [];
  rows.forEach((row) => {
    group.options.push(normalizeGroupOption({
      ...row, price_delta: 0, position: group.options.length,
    }));
  });
  toast.show(t("stepDishes.variantMatrixAdded", { count: rows.length }), "success");
};

// Heavy38 C: reprice every existing variant at the matrix price in
// one tap (clothing matrix bulk edit); invalid price names its field.
const applyMatrixBulkPrice = (dish) => {
  matrixErrors.priceAbsolute = "";
  if (matrixForm.priceAbsolute === "" || matrixForm.priceAbsolute == null
      || !Number.isFinite(Number(matrixForm.priceAbsolute))
      || Number(matrixForm.priceAbsolute) < 0) {
    matrixErrors.priceAbsolute = t("stepDishes.extraPriceMin");
    return;
  }
  const count = applyVariantBulkPrice(dish, matrixForm.priceAbsolute);
  if (!count) {
    toast.show(t("stepDishes.variantMatrixEmpty"), "error");
    return;
  }
  toast.show(t("stepDishes.variantMatrixBulkPriceApplied", { count }), "success");
};

const addOption = (dish) => {
  if (!Array.isArray(dish.options)) dish.options = [];
  dish.options.push(normalizeOption());
};

const removeOption = (dish, optionIndex) => {
  if (!Array.isArray(dish.options)) return;
  const [option] = dish.options.splice(optionIndex, 1);
  if (!option) return;
  clearRowError(dish.local_id, optionFieldKey(option, "name"));
  clearRowError(dish.local_id, optionFieldKey(option, "price_delta"));
  clearRowError(dish.local_id, optionFieldKey(option, "max_select"));
  clearRowError(dish.local_id, "options");
};

const addGroup = (dish) => {
  if (!Array.isArray(dish.option_groups)) dish.option_groups = [];
  dish.option_groups.push(normalizeOptionGroup());
};

const removeGroup = (dish, groupIndex) => {
  if (!Array.isArray(dish.option_groups)) return;
  const [group] = dish.option_groups.splice(groupIndex, 1);
  if (group) clearRowErrorsWithPrefix(dish.local_id, `group_${group.local_id}_`);
};

const addGroupOption = (group) => {
  if (!Array.isArray(group.options)) group.options = [];
  group.options.push(normalizeGroupOption());
};

const removeGroupOption = (dish, group, optIdx) => {
  if (!Array.isArray(group.options)) return;
  const [opt] = group.options.splice(optIdx, 1);
  if (opt) {
    clearRowErrorsWithPrefix(
      dish.local_id,
      `group_${group.local_id}_option_${opt.local_id}_`
    );
  }
};

const canMoveOptionUp = (dish, optIdx) => optIdx > 0;
const canMoveOptionDown = (dish, optIdx) => Array.isArray(dish.options) && optIdx < dish.options.length - 1;
const moveOption = (dish, optIdx, direction) => {
  if (!Array.isArray(dish.options)) return;
  const target = optIdx + direction;
  if (target < 0 || target >= dish.options.length) return;
  [dish.options[optIdx], dish.options[target]] = [dish.options[target], dish.options[optIdx]];
  dish.options.forEach((o, i) => { o.position = i; });
};

const canMoveGroupUp = (dish, groupIdx) => groupIdx > 0;
const canMoveGroupDown = (dish, groupIdx) => Array.isArray(dish.option_groups) && groupIdx < dish.option_groups.length - 1;
const moveGroup = (dish, groupIdx, direction) => {
  if (!Array.isArray(dish.option_groups)) return;
  const target = groupIdx + direction;
  if (target < 0 || target >= dish.option_groups.length) return;
  [dish.option_groups[groupIdx], dish.option_groups[target]] = [dish.option_groups[target], dish.option_groups[groupIdx]];
  dish.option_groups.forEach((g, i) => { g.position = i; });
};

const canMoveGroupOptionUp = (group, optIdx) => optIdx > 0;
const canMoveGroupOptionDown = (group, optIdx) => Array.isArray(group.options) && optIdx < group.options.length - 1;
const moveGroupOption = (group, optIdx, direction) => {
  if (!Array.isArray(group.options)) return;
  const target = optIdx + direction;
  if (target < 0 || target >= group.options.length) return;
  [group.options[optIdx], group.options[target]] = [group.options[target], group.options[optIdx]];
  group.options.forEach((o, i) => { o.position = i; });
};

const toggleTag = (dish, tag, checked) => {
  if (!Array.isArray(dish.tags)) dish.tags = [];
  if (checked) {
    if (!dish.tags.includes(tag)) dish.tags.push(tag);
  } else {
    dish.tags = dish.tags.filter((t) => t !== tag);
  }
};

const toggleAllergen = (dish, allergen, checked) => {
  if (!Array.isArray(dish.allergens)) dish.allergens = [];
  if (checked) {
    if (!dish.allergens.includes(allergen)) dish.allergens.push(allergen);
  } else {
    dish.allergens = dish.allergens.filter((a) => a !== allergen);
  }
};

const publishAllInCategory = async () => {
  const count = activeCategoryDishes.value.length;
  if (!count) return;
  const ok = await confirm({
    title: t("stepDishes.confirmBulkPublish", { count }),
    confirmLabel: t("stepDishes.bulkPublish"),
  });
  if (!ok) return;
  activeCategoryDishes.value.forEach((dish) => { dish.is_published = true; });
};
const unpublishAllInCategory = async () => {
  const count = activeCategoryDishes.value.length;
  if (!count) return;
  const ok = await confirm({
    title: t("stepDishes.confirmBulkUnpublish", { count }),
    confirmLabel: t("stepDishes.bulkUnpublish"),
    danger: true,
  });
  if (!ok) return;
  activeCategoryDishes.value.forEach((dish) => { dish.is_published = false; });
};

const markAllAvailableInCategory = async () => {
  const count = activeCategoryDishes.value.filter((d) => d.is_available === false).length;
  if (!count) return;
  const ok = await confirm({
    title: t("stepDishes.confirmBulkMarkAvailable", { count }),
    confirmLabel: t("stepDishes.bulkMarkAvailable"),
  });
  if (!ok) return;
  activeCategoryDishes.value.forEach((dish) => { dish.is_available = true; });
};

const markAllUnavailableInCategory = async () => {
  const count = activeCategoryDishes.value.filter((d) => d.is_available !== false).length;
  if (!count) return;
  const ok = await confirm({
    title: t("stepDishes.confirmBulkMarkUnavailable", { count }),
    confirmLabel: t("stepDishes.bulkMarkUnavailable"),
    danger: true,
  });
  if (!ok) return;
  activeCategoryDishes.value.forEach((dish) => { dish.is_available = false; });
};

const addQuickGroup = () => {
  if (!Array.isArray(quickDish.option_groups)) quickDish.option_groups = [];
  quickDish.option_groups.push(normalizeOptionGroup());
};
const removeQuickGroup = (groupIdx) => {
  if (!Array.isArray(quickDish.option_groups)) return;
  quickDish.option_groups.splice(groupIdx, 1);
};
const addQuickGroupOption = (group) => {
  if (!Array.isArray(group.options)) group.options = [];
  group.options.push(normalizeGroupOption());
};
const removeQuickGroupOption = (group, optIdx) => {
  if (!Array.isArray(group.options)) return;
  group.options.splice(optIdx, 1);
};

const rowError = (dish, field) => rowErrors[dish.local_id]?.[field] || "";

// A3-13: the page Save must show WHAT failed, not just "fix validation" — the
// per-row group/option errors only render inside the editor, so when the page
// save blocks with the editor closed the user sees nothing actionable.
// Surface the first per-row error in the page banner (globalError).
const firstRowErrorMessage = () => {
  for (const localId of Object.keys(rowErrors)) {
    const first = Object.values(rowErrors[localId] || {})[0];
    if (first) return first;
  }
  return "";
};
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

// A3-14: HH:MM (an optional :SS tail is accepted - the server may return
// "09:00:00" - and both-or-neither times, mirroring the server rule in
// normalizeAvailabilitySchedule / the DishSerializer schedule validation.
const TIME_HH_MM = /^([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?$/;
const validateAvailabilitySchedule = (dish) => {
  const schedule = dish.availability_schedule;
  if (!schedule || typeof schedule !== "object") return true;
  const start = String(schedule.time_start || "").trim();
  const end = String(schedule.time_end || "").trim();
  if (!start && !end) return true; // empty collapses to null server-side
  if (!start || !end) {
    setRowError(dish.local_id, "availability_schedule", t("stepDishes.availabilityTimeBothOrNeither"));
    return false;
  }
  if (!TIME_HH_MM.test(start) || !TIME_HH_MM.test(end)) {
    setRowError(dish.local_id, "availability_schedule", t("stepDishes.availabilityTimeInvalid"));
    return false;
  }
  return true;
};

// A3-13: mirror the server's option-group rules (OptionGroupSerializer /
// DishOptionSerializer) - group-name-required, group-option name/price,
// duplicates, max_select >= 1 and max >= min. A group with no name and no
// option data is skipped, like an empty flat-option row.
const validateOptionGroups = (dish) => {
  let valid = true;
  const groupRows = Array.isArray(dish.option_groups) ? dish.option_groups : [];
  const groupNames = new Set();
  for (const group of groupRows) {
    const groupOptions = Array.isArray(group?.options) ? group.options : [];
    const groupName = localizedNameValue(group);
    const hasAnyData =
      groupName.length > 0 ||
      groupOptions.some((opt) => variantHasData(opt));
    if (!hasAnyData) continue;

    if (!groupName) {
      setRowError(dish.local_id, groupFieldKey(group, "name"), t("stepDishes.groupNameRequired"));
      valid = false;
    } else {
      const normalizedGroupName = groupName.toLowerCase();
      if (groupNames.has(normalizedGroupName)) {
        setRowError(dish.local_id, groupFieldKey(group, "name"), t("stepDishes.groupNameDuplicate"));
        valid = false;
      } else {
        groupNames.add(normalizedGroupName);
      }
    }

    const minSelect = Number(group.min_select ?? 0);
    const maxSelect = Number(group.max_select ?? 1);
    if (maxSelect < 1) {
      setRowError(dish.local_id, groupFieldKey(group, "max_select"), t("stepDishes.maxSelectMin"));
      valid = false;
    } else if (maxSelect < minSelect) {
      setRowError(dish.local_id, groupFieldKey(group, "max_select"), t("stepDishes.groupMaxLessThanMin"));
      valid = false;
    }

    const groupOptionNames = new Set();
    for (const opt of groupOptions) {
      const optName = localizedNameValue(opt);
      // Heavy31 C: sku/stock/absolute-only grouped rows carry data
      // and must validate (name required), not drop silently.
      const optHasData = variantHasData(opt);
      if (!optHasData) continue;
      if (!optName) {
        setRowError(dish.local_id, groupOptionFieldKey(group, opt, "name"), t("stepDishes.variantNameRequired"));
        valid = false;
        continue;
      }
      const normalizedOptName = optName.toLowerCase();
      if (groupOptionNames.has(normalizedOptName)) {
        setRowError(dish.local_id, groupOptionFieldKey(group, opt, "name"), t("stepDishes.variantDuplicate"));
        valid = false;
      } else {
        groupOptionNames.add(normalizedOptName);
      }
      if (Number(opt.price_delta) < 0) {
        setRowError(dish.local_id, groupOptionFieldKey(group, opt, "price_delta"), t("stepDishes.extraPriceMin"));
        valid = false;
      }
      if (opt.price_absolute != null && opt.price_absolute !== ""
          && Number(opt.price_absolute) < 0) {
        setRowError(dish.local_id, groupOptionFieldKey(group, opt, "price_absolute"), t("stepDishes.extraPriceMin"));
        valid = false;
      }
      // Heavy32 C: grouped variant stock had no client validation
      // (ungrouped rows did) — negative/fractional hit a server 400.
      if (opt.stock_qty != null && opt.stock_qty !== ""
          && (!Number.isInteger(Number(opt.stock_qty)) || Number(opt.stock_qty) < 0)) {
        setRowError(dish.local_id, groupOptionFieldKey(group, opt, "stock_qty"), t("stepDishes.variantStockInvalid"));
        valid = false;
      }
    }
  }
  return valid;
};

// A3-21: the per-dish half of validateClient, so the editor Save can run the
// FULL validation for just the open dish (groups, schedule, price) instead of
// only name + category. Clears this dish's stale errors first, then re-sets
// the ones that still fail.
const validateDishClient = (dish) => {
  if (!dish) return false;
  delete rowErrors[dish.local_id];
  let valid = true;
  const name = String(dish.name || "").trim();
  if (name.length < 2) {
    setRowError(dish.local_id, "name", t("stepDishes.nameMin"));
    valid = false;
  }
  if (!dish.category) {
    setRowError(dish.local_id, "category", t("stepDishes.selectCategoryError"));
    valid = false;
  }
  if (Number(dish.price) < 0) {
    setRowError(dish.local_id, "price", t("stepDishes.priceMin"));
    valid = false;
  }
  // Heavy38 A: weight/pack knobs had no client validation in QuickDish
  // or the editor -- negative step/min reached persist (server 400, or
  // silent clamp in the quick payload), tolerance unbounded. Mirror
  // the serializer bounds; blank = server default, allowed. Existing
  // generic positive-number copy, no new strings.
  if (dish.selling_mode === "weight") {
    const step = dish.unit_step === "" || dish.unit_step == null ? null : Number(dish.unit_step);
    const minimum = dish.min_qty === "" || dish.min_qty == null ? null : Number(dish.min_qty);
    const tolerance = dish.weight_tolerance_pct === "" || dish.weight_tolerance_pct == null ? null : Number(dish.weight_tolerance_pct);
    if (step !== null && (!Number.isFinite(step) || step <= 0 || step > 100)) {
      setRowError(dish.local_id, "unit_step", t("stepDishes.bulkPriceValueError"));
      valid = false;
    }
    if (minimum !== null && (!Number.isFinite(minimum) || minimum <= 0 || minimum > 999
        || (step !== null && Number.isFinite(step) && step > 0
            && (minimum < step || Math.abs(minimum / step - Math.round(minimum / step)) > 1e-9)))) {
      setRowError(dish.local_id, "min_qty", t("stepDishes.bulkPriceValueError"));
      valid = false;
    }
    if (tolerance !== null && (!Number.isFinite(tolerance) || tolerance < 0 || tolerance > 50)) {
      setRowError(dish.local_id, "weight_tolerance_pct", t("stepDishes.bulkPriceValueError"));
      valid = false;
    }
  }
  const packStep = dish.pack_step_qty === "" || dish.pack_step_qty == null ? null : Number(dish.pack_step_qty);
  const packMin = dish.pack_min_qty === "" || dish.pack_min_qty == null ? null : Number(dish.pack_min_qty);
  if (packStep !== null && (!Number.isInteger(packStep) || packStep < 1 || packStep > 9999)) {
    setRowError(dish.local_id, "pack_step_qty", t("stepDishes.bulkPriceValueError"));
    valid = false;
  }
  if (packMin !== null && (!Number.isInteger(packMin) || packMin < 1 || packMin > 9999
      || packMin % (packStep !== null && Number.isInteger(packStep) && packStep > 0 ? packStep : 1) !== 0)) {
    setRowError(dish.local_id, "pack_min_qty", t("stepDishes.bulkPriceValueError"));
    valid = false;
  }
  if (!validateAvailabilitySchedule(dish)) valid = false;

  const optionNames = new Set();
  const optionRows = Array.isArray(dish.options) ? dish.options : [];
  for (const option of optionRows) {
    const optionName = String(option?.name || "").trim();
    const hasAnyData = variantHasData(option);

    if (!hasAnyData) continue;

    if (!optionName) {
      setRowError(dish.local_id, optionFieldKey(option, "name"), t("stepDishes.variantNameRequired"));
      valid = false;
      continue;
    }

    const normalizedName = optionName.toLowerCase();
    if (optionNames.has(normalizedName)) {
      setRowError(dish.local_id, optionFieldKey(option, "name"), t("stepDishes.variantDuplicate"));
      valid = false;
    } else {
      optionNames.add(normalizedName);
    }

    if (Number(option.price_delta) < 0) {
      setRowError(dish.local_id, optionFieldKey(option, "price_delta"), t("stepDishes.extraPriceMin"));
      valid = false;
    }

    if (option.price_absolute != null && option.price_absolute !== ""
        && Number(option.price_absolute) < 0) {
      setRowError(dish.local_id, optionFieldKey(option, "price_absolute"), t("stepDishes.extraPriceMin"));
      valid = false;
    }

    if (Number(option.max_select || 0) < 1) {
      setRowError(dish.local_id, optionFieldKey(option, "max_select"), t("stepDishes.maxSelectMin"));
      valid = false;
    }

    if (option.stock_qty != null && option.stock_qty !== ""
        && (!Number.isInteger(Number(option.stock_qty)) || Number(option.stock_qty) < 0)) {
      setRowError(dish.local_id, optionFieldKey(option, "stock_qty"), t("stepDishes.variantStockInvalid"));
      valid = false;
    }
  }

  if (!validateOptionGroups(dish)) valid = false;
  return valid;
};

const validateClient = () => {
  clearAllErrors();
  const filled = dishes.filter((d) => d.name?.trim());
  if (!filled.length) {
    globalError.value = t("stepDishes.addAtLeastOne");
    return false;
  }

  let valid = true;
  for (const dish of filled) {
    if (!validateDishClient(dish)) valid = false;
  }
  if (!valid) {
    const firstError = firstRowErrorMessage();
    if (firstError) globalError.value = firstError;
  }
  return valid;
};

// ── Dirty tracking ───────────────────────────────────────────────────────────
// Save used to re-save EVERY dish (PUT + options GET/sync + groups GET/sync =
// 3+ requests each) on every click — 500+ requests on a large menu. Snapshot
// each dish's saved state and only persist rows that actually changed.
const savedSnapshots = new Map(); // local_id → serialized saved state
// local_id → stock_qty as last loaded from / saved to the server. dishApi.upsert only
// sends stock_qty when the editor's value differs from this baseline, so a re-save can't
// reset stock that orders have decremented since the menu was loaded.
const savedStockQty = new Map();
// local_id → is_available as last loaded from / saved to the server. dishApi.upsert
// only sends is_available when the editor's value differs from this baseline (same
// discipline as stock_qty) — see lib/onboardingApi.js dishApi.upsert.
const savedIsAvailable = new Map();

const dishSnapshot = (dish) => {
  const { local_id, ...rest } = dish; // eslint-disable-line no-unused-vars
  return JSON.stringify(rest);
};

const rememberSaved = (dish, sentDish) => {
  // Heavy43-A: baseline what was SENT, not the current dish — an edit
  // made while persistDish awaited was snapshotted as clean without
  // ever reaching the server, then the page save reported success.
  savedSnapshots.set(dish.local_id, dishSnapshot(sentDish || dish));
  savedStockQty.set(dish.local_id, dish.stock_qty ?? null);
  savedIsAvailable.set(dish.local_id, dish.is_available ?? true);
};

const isDishDirty = (dish) =>
  !dish.id || savedSnapshots.get(dish.local_id) !== dishSnapshot(dish);

const allowedTranslationLocalesNow = () =>
  availableContentLocales.value
    .map((locale) => locale.code)
    .filter((locale) => locale !== defaultLocale.value);

// Persist ONE dish (create/update + options sync + option-groups sync) and
// refresh its dirty-tracking snapshot. Throws on failure — callers map the
// error onto the row. Used by the editor-form Save, quick-add, and the
// page-level save loop.
const persistDish = async (dish, allowedTranslationLocales) => {
  // A3-18: resolve unsaved combo components first — a component picked before
  // it was saved has a local_id but no backend id yet. Persist it now so the
  // combo upsert below sends a real component_id. Components are never combos
  // themselves, so this cannot recurse into another combo.
  for (const comp of Array.isArray(dish.combo_components) ? dish.combo_components : []) {
    if (comp.component_id) continue;
    const local = dishes.find((d) => d.local_id === comp.component_local_id);
    if (!local || local === dish) continue;
    if (!local.id) await persistDish(local, allowedTranslationLocales);
    comp.component_id = local.id ?? null;
  }
  // Drop components whose dish vanished mid-save (deleted elsewhere) rather
  // than sending a null component_id to the server.
  dish.combo_components = (dish.combo_components || []).filter((c) => c.component_id);
  // Heavy43-A: deep copy of the state this persist sends (server-assigned
  // fields are folded back in below before baselining).
  const sentDish = JSON.parse(JSON.stringify(dish));
  const rawAttrs = dish.attributes && typeof dish.attributes === "object" ? dish.attributes : {};
  const cleanedAttrs = Object.fromEntries(
    Object.entries(rawAttrs)
      .map(([k, v]) => [k, typeof v === "string" ? v.trim() : v])
      .filter(([, v]) => v !== "" && v != null)
  );
  const saved = await dishApi.upsert(
    {
      ...dish,
      category: Number(dish.category) || dish.category,
      price: Number(dish.price) || 0,
      currency: normalizeCurrency(dish.currency),
      name_i18n: pickI18nMap(dish.name_i18n, allowedTranslationLocales),
      description_i18n: pickI18nMap(dish.description_i18n, allowedTranslationLocales),
      attributes: cleanedAttrs,
    },
    { baselineStockQty: savedStockQty.get(dish.local_id), baselineIsAvailable: savedIsAvailable.get(dish.local_id) }
  );
  dish.id = saved.id;
  dish.slug = saved.slug;
  // Show the server's LIVE stock (orders may have decremented it since the load); the
  // rememberSaved() below re-baselines on it for the next re-save.
  if (saved && "stock_qty" in saved) {
    dish.stock_qty = saved.stock_qty != null ? parseInt(saved.stock_qty, 10) : null;
  }
  // A3-03: the server may flip availability (a restock re-enables a sold-out
  // dish) — take the stored value so the local row never disagrees with it.
  if (saved && "is_available" in saved) {
    dish.is_available = saved.is_available ?? true;
  }
  const desiredOptions = Array.isArray(dish.options) ? dish.options : [];
  const savedOptions = await dishOptionApi.syncForDish(
    dish.id,
    desiredOptions.map((option) => ({
      ...option,
      name_i18n: pickI18nMap(option.name_i18n, allowedTranslationLocales),
    }))
  );
  dish.options = savedOptions.map((option) => normalizeOption(option));

  const desiredGroups = Array.isArray(dish.option_groups) ? dish.option_groups : [];
  const savedGroups = await optionGroupApi.syncForDish(
    dish.id,
    desiredGroups.map((group) => ({
      ...group,
      name_i18n: pickI18nMap(group.name_i18n, allowedTranslationLocales),
      options: (group.options || []).map((opt) => ({
        ...opt,
        name_i18n: pickI18nMap(opt.name_i18n, allowedTranslationLocales),
      })),
    }))
  );
  dish.option_groups = savedGroups.map(normalizeOptionGroup);
  // Fold server-assigned state into the sent copy; anything else that
  // changed on the live dish mid-flight stays dirty for the next pass.
  sentDish.id = dish.id;
  sentDish.slug = dish.slug;
  sentDish.stock_qty = dish.stock_qty;
  sentDish.is_available = dish.is_available;
  sentDish.options = dish.options;
  sentDish.option_groups = dish.option_groups;
  sentDish.combo_components = dish.combo_components;
  rememberSaved(dish, sentDish);
};

// OPS-5: surface plan-limit errors with a clear "upgrade your plan" message.
// dishApi.upsert wraps the axios error and keeps the original on `.raw`, so the
// backend `code` ("dish_limit_reached") is reachable there.
const isDishLimitError = (err) =>
  err?.raw?.response?.data?.code === "dish_limit_reached";

const showDishSaveError = (err) => {
  if (isDishLimitError(err)) {
    toast.show(t("stepDishes.dishLimitReached"), "error");
    return true;
  }
  return false;
};

// A3-06: merge server rows into the local list instead of replacing it, so
// unsaved dish edits survive a bulk-price apply or CSV import (both reload the
// list on success). Dirty rows are kept verbatim; clean rows are refreshed from
// the server; new server rows are appended. Returns the number of dirty rows kept.
const mergeServerDishes = (serverRows) => {
  const removed = new Set((removedIds.value || []).map((id) => Number(id)));
  const serverById = new Map();
  for (const row of serverRows) {
    if (row.id != null && !removed.has(Number(row.id))) serverById.set(Number(row.id), row);
  }
  let keptDirty = 0;
  const next = [];
  for (const local of dishes) {
    if (local.id == null) {
      // Never-saved local row (e.g. a quick-add whose persist failed): keep as-is.
      next.push(local);
      continue;
    }
    const serverRow = serverById.get(Number(local.id));
    if (!serverRow) {
      // Gone from the server. A dirty row is unsaved work — keep it; a clean row
      // was deleted elsewhere — drop it (with its snapshots / row errors).
      if (isDishDirty(local)) {
        keptDirty += 1;
        next.push(local);
      } else {
        savedSnapshots.delete(local.local_id);
        savedStockQty.delete(local.local_id);
        delete rowErrors[local.local_id];
        if (String(dishEditorLocalId.value) === String(local.local_id)) closeDishEditor();
      }
      continue;
    }
    serverById.delete(Number(local.id));
    if (isDishDirty(local)) {
      keptDirty += 1;
      next.push(local);
    } else {
      // Keep the local_id so the open editor, row errors and snapshots stay
      // attached to the refreshed row.
      serverRow.local_id = local.local_id;
      delete rowErrors[local.local_id];
      next.push(serverRow);
      rememberSaved(serverRow);
    }
  }
  // Server rows with no local row (e.g. freshly CSV-imported dishes): append.
  for (const row of serverById.values()) {
    next.push(row);
    rememberSaved(row);
  }
  dishes.splice(0, dishes.length, ...next);
  return keptDirty;
};

const load = async () => {
  // A3-38: a failed load must NOT wipe the local list (unsaved rows included)
  // or clear the dirty snapshots — a transient failure must not look like an
  // empty menu and invite recreating dishes that already exist on the server.
  loadFailed.value = false;
  try {
    categoryOptions.value = await categoryApi.list();
  } catch {
    loadFailed.value = true;
  }
  try {
    const data = await dishApi.list();
    const rows = data.length ? data.map(normalize) : [];
    const keptDirty = mergeServerDishes(rows);
    if (keptDirty > 0) {
      toast.show(t("stepDishes.loadKeptUnsavedEdits", { count: keptDirty }), "info");
    }
  } catch {
    status.value = t("common.loadFailed");
    loadFailed.value = true;
  }
  syncActiveCategory();
};

const setActiveCategory = (categoryId) => {
  activeCategoryId.value = String(categoryId || "");
  dishSearch.value = "";
  unassignedOnly.value = false;
};

const goToPreviousCategory = () => {
  if (!hasPreviousCategory.value) return;
  const previous = sortedCategoryOptions.value[activeCategoryIndex.value - 1];
  if (previous) setActiveCategory(previous.id);
};

const goToNextCategory = () => {
  if (!hasNextCategory.value) return;
  const next = sortedCategoryOptions.value[activeCategoryIndex.value + 1];
  if (next) setActiveCategory(next.id);
};

const openDishEditor = (localId) => {
  if (savingDishNow.value) return;
  dishEditorLocalId.value = String(localId || "");
  dishEditorModalOpen.value = true;
};

// Heavy35-A: no close while the per-dish save POST is in flight -- the
// error landed on a closed editor and reopening a dish inherited it.
// `savingDishNow` is declared below; the closure reads it at call time.
const closeDishEditor = (force = false) => {
  if (savingDishNow.value && !force) return;
  dishEditorModalOpen.value = false;
  dishEditorLocalId.value = "";
};

// Form-level save: persist ONLY the dish open in the editor dialog.
const savingDishNow = ref(false);
// Per-dish availability (menu-owner panel, 16 Dec): a sold-out dish is a
// one-tap fix during service, so a saved dish persists immediately instead
// of waiting for the form-level Save. Unsaved rows just flip locally and
// ride the normal save. On failure the switch reverts - never lie to owner.
const toggleDishAvailability = async (dish) => {
  // Heavy43-A: no concurrent persistDish for the same dish while the
  // page/editor save runs — the flip stays dirty and that save's
  // loop-until-clean pass persists it.
  if (!dish?.id || saving.value || savingDishNow.value) return;
  const next = dish.is_available !== false;
  try {
    await persistDish(dish, allowedTranslationLocalesNow());
    toast.show(t(next ? "stepDishes.markedInStock" : "stepDishes.markedOutOfStock"), "success");
  } catch (e) {
    dish.is_available = !next;
    toast.show(e?.message || t("stepDishes.availabilityFailed"), "error");
  }
};

const saveDishNow = async () => {
  const dish = editingDish.value;
  if (!dish || savingDishNow.value || saving.value) return;
  // A3-21: full per-dish validation (name, category, price, schedule,
  // flat options AND option groups) - not just name + category - so bad
  // groups / schedules surface here instead of as server errors on the row.
  if (!validateDishClient(dish)) {
    toast.show(t("stepDishes.fixValidation"), "error");
    return;
  }
  savingDishNow.value = true;
  try {
    await persistDish(dish, allowedTranslationLocalesNow());
    delete rowErrors[dish.local_id];
    toast.show(t("stepDishes.savedToast"), "success");
    closeDishEditor(true);
  } catch (e) {
    if (isDishLimitError(e)) {
      setRowError(dish.local_id, "options", t("stepDishes.dishLimitReached"));
      toast.show(t("stepDishes.dishLimitReached"), "error");
    } else {
      mapServerErrorsToRow(dish.local_id, e?.fieldErrors || {});
      if (e?.message) setRowError(dish.local_id, "options", e.message);
      toast.show(e?.message || t("stepDishes.saveFailed"), "error");
    }
  } finally {
    savingDishNow.value = false;
  }
};

const resolveQuickDishCategory = (candidate = activeCategoryId.value) => {
  if (!sortedCategoryOptions.value.length) return "";
  const normalizedCandidate = String(candidate || "");
  if (
    normalizedCandidate &&
    sortedCategoryOptions.value.some((category) => String(category.id) === normalizedCandidate)
  ) {
    return normalizedCandidate;
  }
  const normalizedActive = String(activeCategoryId.value || "");
  if (
    normalizedActive &&
    sortedCategoryOptions.value.some((category) => String(category.id) === normalizedActive)
  ) {
    return normalizedActive;
  }
  return String(sortedCategoryOptions.value[0]?.id || "");
};

const resetQuickDish = (categoryId = activeCategoryId.value) => {
  quickDish.category = resolveQuickDishCategory(categoryId);
  quickDish.name = "";
  quickDish.name_i18n = {};
  quickDish.description = "";
  quickDish.description_i18n = {};
  quickDish.price = 0;
  quickDish.image_url = "";
  quickDish.selling_mode = "piece";
  quickDish.unit_step = 0.25;
  quickDish.min_qty = 0.25;
  quickDish.weight_tolerance_pct = 10;
  quickDish.options = [];
  quickDish.option_groups = [];
  uploadingRows[quickDish.local_id] = false;
  uploadProgressRows[quickDish.local_id] = 0;
  draggingRows[quickDish.local_id] = false;
  quickDishFieldLocales.name = defaultLocale.value;
  quickDishFieldLocales.description = defaultLocale.value;
  quickDishFieldLocales.variantName = defaultLocale.value;
};

const openQuickDishModal = (categoryId = activeCategoryId.value) => {
  if (!sortedCategoryOptions.value.length) {
    toast.show(t("stepDishes.addCategoriesFirst"), "error");
    return;
  }
  resetQuickDish(categoryId);
  quickDishErrors.category = "";
  quickDishErrors.name = "";
  delete rowErrors[quickDish.local_id];
  quickDishModalOpen.value = true;
  nextTick(() => quickDishNameInputRef.value?.focus());
};

// A3-02: the add path keeps the uploaded image — closing the modal deletes a
// managed upload by default, so quickAddDish passes the kept URL to skip
// cleanup for it. The discard path (X / backdrop / Escape, no argument) still
// deletes the upload.
const closeQuickDishModal = (keepImageUrl = "") => {
  const kept = String(keepImageUrl || "").trim();
  if (quickDish.image_url && isManagedUpload(quickDish.image_url) && quickDish.image_url !== kept) {
    cleanupManagedUpload(quickDish.image_url);
  }
  quickDish.image_url = "";
  quickDishModalOpen.value = false;
};

const addQuickOption = () => {
  quickDish.options.push(normalizeOption());
};

const removeQuickOption = (idx) => {
  quickDish.options.splice(idx, 1);
};

const quickAddDish = async () => {
  quickDishErrors.category = "";
  quickDishErrors.name = "";
  const name = String(quickDish.name || "").trim();
  const category = resolveQuickDishCategory(quickDish.category);
  const allowedTranslationLocales = availableContentLocales.value
    .map((locale) => locale.code)
    .filter((locale) => locale !== defaultLocale.value);
  if (!category) {
    quickDishErrors.category = t("stepDishes.selectCategoryError");
    return;
  }
  if (name.length < 2) {
    quickDishErrors.name = t("stepDishes.nameMin");
    nextTick(() => quickDishNameInputRef.value?.focus());
    return;
  }
  // Heavy37 A: quick-add bypassed validateDishClient entirely --
  // negative price/delta/stock, unnamed/duplicate variants and
  // unnamed groups (silently dropped below) reached persist/close.
  // Row errors key on quickDish.local_id and render in this modal.
  if (!validateDishClient(quickDish)) {
    nextTick(() => {
      quickDishDialogRef.value?.querySelector('[aria-invalid="true"]')?.focus();
    });
    return;
  }
  const row = normalize({
    category,
    name,
    name_i18n: pickI18nMap(quickDish.name_i18n, allowedTranslationLocales),
    description: String(quickDish.description || "").trim(),
    description_i18n: pickI18nMap(quickDish.description_i18n, allowedTranslationLocales),
    price: Number(quickDish.price) || 0,
    image_url: String(quickDish.image_url || "").trim(),
    selling_mode: quickDish.selling_mode || "piece",
    unit_step: quickDish.selling_mode === "weight" ? Number(quickDish.unit_step) || 0.25 : null,
    min_qty: quickDish.selling_mode === "weight" ? Number(quickDish.min_qty) || 0.25 : null,
    weight_tolerance_pct: quickDish.selling_mode === "weight" ? Number(quickDish.weight_tolerance_pct ?? 10) : null,
    position: activeCategoryDishes.value.length,
    options: (Array.isArray(quickDish.options) ? quickDish.options : [])
      .map((option) =>
        normalizeOption({
          ...option,
          name_i18n: pickI18nMap(option?.name_i18n, allowedTranslationLocales),
        })
      )
      .filter((option) => variantHasData(option)),
    option_groups: (Array.isArray(quickDish.option_groups) ? quickDish.option_groups : [])
      .map(normalizeOptionGroup)
      .filter((g) => String(g.name || "").trim()),
  });
  dishes.push(row);
  setActiveCategory(category);
  renumberDishesForCategory(category);
  // A3-02: snapshot the kept image BEFORE closing — closeQuickDishModal()
  // deletes a managed upload, and the row above already points at this file.
  closeQuickDishModal(String(quickDish.image_url || "").trim());
  // Persist the new dish immediately (form-level save). On failure the row
  // stays local and dirty — the page-level Save will retry it.
  try {
    await persistDish(row, allowedTranslationLocales);
    toast.show(t("stepDishes.savedToast"), "success");
  } catch (e) {
    if (showDishSaveError(e)) {
      setRowError(row.local_id, "options", t("stepDishes.dishLimitReached"));
    } else {
      mapServerErrorsToRow(row.local_id, e?.fieldErrors || {});
      toast.show(e?.message || t("stepDishes.saveFailed"), "error");
    }
  }
};

const remove = async (idx) => {
  const [dish] = dishes.splice(idx, 1);
  if (String(dishEditorLocalId.value) === String(dish?.local_id || "")) {
    closeDishEditor();
  }
  if (dish?.id) removedIds.value.push(dish.id);
  delete rowErrors[dish?.local_id];
  delete uploadingRows[dish?.local_id];
  delete uploadProgressRows[dish?.local_id];
  delete draggingRows[dish?.local_id];
  queueCleanup(dish?.image_url || "");
  if (dish?.category) {
    renumberDishesForCategory(dish.category);
  }
};

const cloneDish = (localId) => {
  const original = dishes.find((d) => d.local_id === localId);
  if (!original) return;
  const clone = normalize({
    ...original,
    id: undefined,                        // new dish — no backend id yet
    name: t("stepDishes.cloneDishName", { name: original.name || t("stepDishes.dishNamePlaceholder") }),
    name_i18n: {},                        // don't copy translations - name changed
    description_i18n: {},                 // A3-17: description translations belong to the original text
    stock_qty: null,                      // A3-17: never inherit the live stock count
    is_available: true,                   // A3-17: a clone of a sold-out dish must not be born sold-out
    slug: "",                             // auto-generated on save
    // Heavy32 C: variant stock/availability reset like dish stock
    // (A3-17) — a clone must not inherit a sold-out variant count.
    options: original.options.map((o) => ({ ...o, id: undefined, local_id: crypto.randomUUID(), stock_qty: null, is_available: true })),
    option_groups: original.option_groups.map((g) => ({
      ...g,
      id: undefined,
      local_id: crypto.randomUUID(),
      options: (g.options || []).map((o) => ({ ...o, id: undefined, local_id: crypto.randomUUID(), stock_qty: null, is_available: true })),
    })),
  });
  // Insert right after the original
  const idx = dishes.findIndex((d) => d.local_id === localId);
  dishes.splice(idx + 1, 0, clone);
  // Open the editor so the owner can tweak before saving
  nextTick(() => openDishEditor(clone.local_id));
};

// ── Combo builder ─────────────────────────────────────────────────────────────
const comboPicker = reactive({}); // localId -> selected component id string

// A3-18: dishes valid as combo components for the given dish (no combos, no
// self). Unsaved dishes (no backend id yet) are allowed — they are keyed by
// local_id here and resolved to a real id in persistDish() before the combo
// is saved.
const availableComboComponents = (dish) => {
  const existingIds = new Set((dish.combo_components || []).map((c) => c.component_id).filter((id) => id != null));
  const existingLocalIds = new Set((dish.combo_components || []).map((c) => c.component_local_id).filter(Boolean));
  return dishes.filter(
    (d) =>
      d.local_id !== dish.local_id &&
      !existingIds.has(d.id) &&
      !existingLocalIds.has(d.local_id) &&
      (!Array.isArray(d.combo_components) || d.combo_components.length === 0)
  );
};

/** Sum of component prices using the current loaded dish list */
const comboComponentsTotal = (dish) => {
  let total = 0;
  for (const comp of dish.combo_components || []) {
    // A3-18: match an unsaved component by local_id as well as by backend id.
    const found = dishes.find((d) => d.id === comp.component_id || (comp.component_local_id && d.local_id === comp.component_local_id));
    if (found) total += Number(found.price || 0) * comp.qty;
  }
  return total;
};

/** How much the combo saves vs buying components individually */
const comboSavings = (dish) => {
  const componentTotal = comboComponentsTotal(dish);
  const comboPrice = Number(dish.price || 0);
  return componentTotal > comboPrice ? componentTotal - comboPrice : 0;
};

// The builder body is open when the dish already has components OR the
// owner just switched combo mode on (toggleComboMode records that by setting
// comboPicker[local_id]); the old `length > 0` check alone hid the picker for
// every fresh combo.
const isComboBuilderOpen = (dish) =>
  (dish?.combo_components?.length || 0) > 0 ||
  comboPicker[dish?.local_id] !== undefined;

const toggleComboMode = (dish, enabled) => {
  if (!dish) return;
  if (!enabled) {
    dish.combo_components = [];
    delete comboPicker[dish.local_id];
  } else {
    if (!Array.isArray(dish.combo_components)) dish.combo_components = [];
    comboPicker[dish.local_id] = "";
  }
};

const addComboComponent = (dish) => {
  const picked = comboPicker[dish.local_id];
  if (!picked) return;
  // A3-18: the picker value is the dish's local_id, so unsaved dishes (UUID
  // local_id, no backend id) can be picked too; the id is resolved at save.
  const found = dishes.find((d) => String(d.local_id) === String(picked));
  if (!found) return;
  if (!Array.isArray(dish.combo_components)) dish.combo_components = [];
  if (dish.combo_components.length >= 8) return;
  if (found.combo_components?.length) {
    toast.show(t("combos.nestingError"), "error");
    return;
  }
  if (dish.combo_components.some((c) => c.component_id === found.id || (c.component_local_id && c.component_local_id === found.local_id))) return;
  dish.combo_components.push({ component_id: found.id ?? null, component_local_id: found.local_id, name: found.name, qty: 1, position: dish.combo_components.length });
  comboPicker[dish.local_id] = "";
};

const removeComboComponent = (dish, idx) => {
  if (!Array.isArray(dish.combo_components)) return;
  dish.combo_components.splice(idx, 1);
};

const removeDishByLocalId = async (localId) => {
  const dish = dishes.find((d) => d.local_id === localId);
  const ok = await confirm({
    title: t("stepDishes.confirmRemoveDish", { name: dish?.name || t("common.thisDish") }),
    body: t("confirmModal.defaultBody"),
    confirmLabel: t("common.delete"),
  });
  if (!ok) return;
  const index = dishes.findIndex((d) => d.local_id === localId);
  if (index < 0) return;
  // If the dish has a backend id, attempt the delete first so we catch 409 early.
  if (dish?.id) {
    try {
      await dishApi.remove(dish.id);
    } catch (e) {
      if (e?.status === 409 || e?.raw?.response?.status === 409) {
        toast.show(t("combos.protectedDelete"), "error");
        return;
      }
      toast.show(e?.message || t("common.saveFailed"), "error");
      return;
    }
    // Remove from removedIds if it was queued (shouldn't be, but guard)
    removedIds.value = removedIds.value.filter((id) => id !== dish.id);
    dishes.splice(index, 1);
    if (dish.category) renumberDishesForCategory(dish.category);
    queueCleanup(dish.image_url || "");
    delete rowErrors[dish.local_id];
    delete uploadingRows[dish.local_id];
    delete uploadProgressRows[dish.local_id];
    delete draggingRows[dish.local_id];
    if (String(dishEditorLocalId.value) === String(dish.local_id)) closeDishEditor();
  } else {
    await remove(index);
  }
};

const clearImage = async (dish) => {
  const old = dish.image_url;
  dish.image_url = "";
  queueCleanup(old);
};

const mapServerErrorsToRow = (localId, fieldErrors = {}) => {
  Object.entries(fieldErrors).forEach(([field, message]) => {
    setRowError(localId, field, message);
  });
};

const uploadImageFile = async (dish, file) => {
  if (!file) return;
  uploadingRows[dish.local_id] = true;
  uploadProgressRows[dish.local_id] = 0;
  clearRowError(dish.local_id, "image_url");
  const old = dish.image_url;
  try {
    const result = await uploadApi.image(file, {
      variant: "dish",
      onProgress: (pct) => {
        uploadProgressRows[dish.local_id] = pct;
      },
    });
    dish.image_url = result.url || "";
    queueCleanup(old);
    toast.show(t("stepDishes.imageUploaded"), "success");
  } catch (e) {
    mapServerErrorsToRow(dish.local_id, e?.fieldErrors || {});
    globalError.value = e?.message || t("stepDishes.imageUploadFailed");
    toast.show(globalError.value, "error");
  } finally {
    uploadingRows[dish.local_id] = false;
    setDragState(dish.local_id, false);
  }
};

const uploadImage = async (dish, event) => {
  const file = fileFromEvent(event);
  if (event?.target) event.target.value = "";
  await uploadImageFile(dish, file);
};

// Heavy26 C: gallery upload - appends uploaded photos (max 8 total,
// deduped) instead of forcing the owner to paste URLs. Sequential so
// progress/errors stay attributable; a failed file stops the batch
// with the photos already added kept.
const uploadGalleryImages = async (dish, event) => {
  const files = Array.from(event?.target?.files || []);
  if (event?.target) event.target.value = "";
  if (!files.length) return;
  uploadingRows[dish.local_id] = true;
  uploadProgressRows[dish.local_id] = 0;
  try {
    for (const file of files) {
      if ((dish.gallery_urls || []).length >= 8) break;
      const result = await uploadApi.image(file, {
        variant: "dish",
        onProgress: (pct) => { uploadProgressRows[dish.local_id] = pct; },
      });
      if (result?.url) {
        dish.gallery_urls = appendGalleryUrls(dish.gallery_urls || [], [result.url]);
      }
    }
    toast.show(t("stepDishes.imageUploaded"), "success");
  } catch (e) {
    mapServerErrorsToRow(dish.local_id, e?.fieldErrors || {});
    globalError.value = e?.message || t("stepDishes.imageUploadFailed");
    toast.show(globalError.value, "error");
  } finally {
    uploadingRows[dish.local_id] = false;
  }
};

const dropImage = async (dish, event) => {
  preventDropDefaults(event);
  setDragState(dish.local_id, false);
  await uploadImageFile(dish, fileFromEvent(event));
};

const saveAndNext = async () => {
  // Heavy41 A: no re-entry, and no page-level persist of the same
  // dish while the editor save is in flight (Wizard save-and-exit).
  if (saving.value || savingDishNow.value) return;
  saving.value = true;
  status.value = "";
  globalError.value = "";
  try {
    // Heavy43-A: loop until clean — rows stay editable during the save,
    // so edits/deletes/additions made mid-flight are persisted by a
    // following pass instead of being reported saved and left behind
    // (persistDish now baselines the sent state, so they stay dirty).
    for (let pass = 0; pass < 5; pass++) {
      if (!validateClient()) {
        status.value = t("stepDishes.fixValidation");
        return;
      }
      const validDishes = dishes.filter((d) => d.name?.trim() && d.category);
      // Only persist rows that changed since load / last save — re-saving the
      // whole menu fired hundreds of requests on large menus.
      const dirtyDishes = validDishes.filter(isDishDirty);
      if (!dirtyDishes.length && !removedIds.value.length) break;
      if (pass === 4) throw new Error(t("stepDishes.saveFailed"));
      const allowedTranslationLocales = availableContentLocales.value
        .map((locale) => locale.code)
        .filter((locale) => locale !== defaultLocale.value);
      for (const dish of dirtyDishes) {
        try {
          await persistDish(dish, allowedTranslationLocales);
        } catch (e) {
          if (isDishLimitError(e)) {
            setRowError(dish.local_id, "options", t("stepDishes.dishLimitReached"));
          } else {
            mapServerErrorsToRow(dish.local_id, e?.fieldErrors || {});
            if (e?.message) {
              setRowError(dish.local_id, "options", e.message);
            }
          }
          throw e;
        }
      }
      const removed = removedIds.value;
      removedIds.value = [];
      for (const id of removed) {
        try {
          await dishApi.remove(id);
        } catch (e) {
          if (e?.status === 409 || e?.raw?.response?.status === 409) {
            toast.show(t("combos.protectedDelete"), "error");
            continue;
          }
          throw e;
        }
      }
    }
    await flushPendingCleanup();
    status.value = t("common.saved");
    toast.show(t("stepDishes.savedToast"), "success");
    if (!props.standalone) emit("next");
  } catch (e) {
    status.value = t("common.saveFailed");
    globalError.value = isDishLimitError(e) ? t("stepDishes.dishLimitReached") : (e?.message || t("stepDishes.saveFailed"));
    toast.show(globalError.value, "error");
  } finally {
    saving.value = false;
  }
};

// ── Bulk price adjustment ─────────────────────────────────────────────────────
const bulkPriceModalOpen = ref(false);
const bulkPriceDialogRef = ref(null);
const bulkPriceAction = ref("increase_percent");
const bulkPriceValue = ref("");
const bulkPriceCategoryId = ref("");   // "" = all categories
const bulkPriceRoundTo = ref(0);
const bulkPricePreview = ref([]);
const bulkPriceLoading = ref(false);
const bulkPriceApplying = ref(false);
const bulkPriceError = ref("");

useFocusTrap(bulkPriceDialogRef, bulkPriceModalOpen, { onEscape: () => closeBulkPriceModal() });

const isPercentAction = computed(() =>
  bulkPriceAction.value === "increase_percent" || bulkPriceAction.value === "decrease_percent"
);

const openBulkPriceModal = () => {
  // Heavy41 A: a programmatic reopen must not reset the form under
  // an in-flight preview/apply request.
  if (bulkPriceLoading.value || bulkPriceApplying.value) return;
  bulkPriceAction.value = "increase_percent";
  bulkPriceValue.value = "";
  bulkPriceCategoryId.value = activeCategoryId.value || "";
  bulkPriceRoundTo.value = 0;
  bulkPricePreview.value = [];
  bulkPriceError.value = "";
  bulkPriceModalOpen.value = true;
};

// Heavy35-A: no close while a preview/apply request is in flight -- the
// result/error landed in a closed modal and reopening reset the form
// under the old request.
const closeBulkPriceModal = (force = false) => {
  if ((bulkPriceLoading.value || bulkPriceApplying.value) && !force) return;
  bulkPriceModalOpen.value = false;
};

const buildBulkPricePayload = (dryRun) => {
  const v = parseFloat(bulkPriceValue.value);
  const payload = { action: bulkPriceAction.value, value: v, dry_run: dryRun };
  if (bulkPriceCategoryId.value) payload.category_id = Number(bulkPriceCategoryId.value);
  if (bulkPriceRoundTo.value) payload.round_to = bulkPriceRoundTo.value;
  return payload;
};

const previewBulkPrice = async () => {
  if (bulkPriceLoading.value || bulkPriceApplying.value) return;
  const v = parseFloat(bulkPriceValue.value);
  if (!v || v <= 0) {
    bulkPriceError.value = t("stepDishes.bulkPriceValueError");
    return;
  }
  bulkPriceError.value = "";
  bulkPriceLoading.value = true;
  try {
    const { data } = await api.patch("/owner/dishes/bulk-price/", buildBulkPricePayload(true));
    bulkPricePreview.value = data.items || [];
  } catch (err) {
    bulkPriceError.value = extractApiErrorMessage(err, t("stepDishes.bulkPriceError"));
    bulkPricePreview.value = [];
  } finally {
    bulkPriceLoading.value = false;
  }
};

const applyBulkPrice = async () => {
  if (bulkPriceLoading.value || bulkPriceApplying.value) return;
  const v = parseFloat(bulkPriceValue.value);
  if (!v || v <= 0) {
    bulkPriceError.value = t("stepDishes.bulkPriceValueError");
    return;
  }
  bulkPriceError.value = "";
  bulkPriceApplying.value = true;
  try {
    const { data } = await api.patch("/owner/dishes/bulk-price/", buildBulkPricePayload(false));
    const count = data.updated || 0;
    toast.show(t("stepDishes.bulkPriceApplied", { count }), "success");
    closeBulkPriceModal(true);
    // Reload local dish list so prices reflect the update
    await load();
  } catch (err) {
    bulkPriceError.value = extractApiErrorMessage(err, t("stepDishes.bulkPriceError"));
  } finally {
    bulkPriceApplying.value = false;
  }
};

// ── CSV Import ─────────────────────────────────────────────────────────────────
const csvImportOpen = ref(false);
const csvImportDialogRef = ref(null);
useFocusTrap(csvImportDialogRef, csvImportOpen, { onEscape: () => closeCsvImport() });
// Heavy35-A: no close while the CSV import POST is in flight -- the
// result/error landed in a closed modal. `csvImporting` is declared
// below; the closure reads it at call time.
const closeCsvImport = () => { if (csvImporting.value) return; csvImportOpen.value = false; };
const csvFile = ref(null);
const csvFileInputRef = ref(null);
const csvImporting = ref(false);
const csvImportError = ref("");
const csvImportResult = ref("");
// A3-20: the server's import summary — created/skipped counts + per-row errors.
const csvImportDetails = ref(null);

const onCsvFileChange = (e) => {
  csvFile.value = e.target.files?.[0] || null;
  csvImportError.value = "";
  csvImportResult.value = "";
  csvImportDetails.value = null;
};

const downloadCsvTemplate = async () => {
  try {
    const resp = await api.get("/owner/menu/import/", { responseType: "blob" });
    const url = URL.createObjectURL(resp.data);
    const a = document.createElement("a");
    a.href = url;
    a.download = "menu_import_template.csv";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  } catch {
    toast.show(t("stepDishes.csvImportError"), "error");
  }
};

const submitCsvImport = async () => {
  if (!csvFile.value || csvImporting.value) return;
  csvImportError.value = "";
  csvImportResult.value = "";
  csvImportDetails.value = null;
  csvImporting.value = true;
  try {
    const fd = new FormData();
    fd.append("file", csvFile.value);
    const { data } = await api.post("/owner/menu/import/", fd, {
      headers: { "Content-Type": "multipart/form-data" },
    });
    const count = data?.created_dishes ?? data?.dishes_created ?? 0;
    csvImportResult.value = t("stepDishes.csvImportSuccess", { count });
    // A3-20: keep the server's skipped count, created categories and per-row
    // errors (already capped at 20 server-side) — a partial import must not
    // look fully successful. Same shape as OwnerMenuBuilder's import result.
    csvImportDetails.value = {
      created_categories: data?.created_categories ?? 0,
      created_dishes: count,
      skipped: data?.skipped ?? 0,
      errors: Array.isArray(data?.errors) ? data.errors : [],
    };
    csvFile.value = null;
    if (csvFileInputRef.value) csvFileInputRef.value.value = "";
    // Reload the dishes list so the newly imported items appear
    await load();
  } catch (err) {
    csvImportError.value = extractApiErrorMessage(err, t("stepDishes.csvImportError"));
  } finally {
    csvImporting.value = false;
  }
};

onMounted(load);

// Run 8 S1 (A3-07): expose the saver so Wizard.saveAndExit can save first.
defineExpose({ saveAndNext });
</script>












