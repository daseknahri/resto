/**
 * deliveryVocab.js
 *
 * Pure helper — maps (businessType, variant) to the correct i18n key from the
 * `deliveryVocab` block so every surface uses identical branching logic.
 *
 * @param {string|null|undefined} businessType - value from the payload's
 *   business_type field ("restaurant" | "pharmacy" | "retail" | "grocery" |
 *   "bakery" | … future).  Missing/null/empty falls back to the restaurant key.
 * @param {'at'|'preparing'|'collect'} variant
 *   - 'at'       → "At the restaurant / store / pharmacy"  (tracker status label)
 *   - 'preparing' → "The kitchen / store / pharmacy is preparing your order"
 *   - 'collect'  → "Collect at the restaurant / store / pharmacy"
 * @returns {string} Fully-qualified i18n key, e.g. "deliveryVocab.atPickupStore"
 */
import { isShopBusinessType } from './verticals';

export function pickupLabelKey(businessType, variant) {
  const bt = (businessType || '').toLowerCase();
  const isPharmacy = bt === 'pharmacy';
  // Shop types, 'other', and any unknown non-blank type read "store"
  // (fail closed — never "the kitchen is preparing" for a shop).
  // 'cafe' and blank/missing (legacy payloads) keep restaurant wording:
  // cafés are kitchen-prep food businesses.
  const isStore = !isPharmacy && isShopBusinessType(bt);

  if (variant === 'at') {
    if (isPharmacy) return 'deliveryVocab.atPickupPharmacy';
    if (isStore)    return 'deliveryVocab.atPickupStore';
    return 'deliveryVocab.atPickupRestaurant';
  }
  if (variant === 'preparing') {
    if (isPharmacy) return 'deliveryVocab.preparingPharmacy';
    if (isStore)    return 'deliveryVocab.preparingStore';
    return 'deliveryVocab.preparingRestaurant';
  }
  if (variant === 'collect') {
    if (isPharmacy) return 'deliveryVocab.collectPharmacy';
    if (isStore)    return 'deliveryVocab.collectStore';
    return 'deliveryVocab.collectRestaurant';
  }
  // Unknown variant — safe fallback
  return 'deliveryVocab.atPickupRestaurant';
}

/**
 * Heavy38 C: owner order-dashboard vocabulary. Shops pack orders,
 * kitchens prepare them - the confirmed -> preparing -> ready action
 * and status labels follow the business type (pharmacy packs too;
 * parapharmacy only, medicines stay blocked). Status VALUES are
 * unchanged, only the words the owner reads.
 */
/**
 * Heavy42 C: marketplace checkout closed banner/error read
 * "Restaurant closed" for shops/pharmacies. Shop types reuse the
 * existing neutral cart copy ("Currently closed"); restaurant,
 * cafe and blank/legacy keep the marketplace wording.
 */
export function closedLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'cartPage.restaurantClosed'
    : 'mktMenu.restaurantClosed';
}

/**
 * Heavy43 C: shop contact labels. Customer/driver surfaces read
 * "WhatsApp/Call/Contact the restaurant" for shop orders even
 * though the payload already carries business_type. Shops reuse
 * existing neutral copy (no new strings to translate); restaurant,
 * cafe and blank/legacy keep the caller's restaurant key.
 */
export function whatsappLabelKey(businessType, restaurantKey) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'ownerCustomers.whatsappLabel'
    : restaurantKey;
}

export function contactLabelKey(businessType, restaurantKey) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'common.contact'
    : restaurantKey;
}

/**
 * Heavy45 C: marketplace share aria-label read "Share this
 * restaurant" for shops. Shops reuse the existing neutral share
 * copy; restaurant, cafe and blank/legacy keep the restaurant key.
 */
export function shareLabelKey(
  businessType, restaurantKey = 'mktMenu.shareRestaurant') {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'mktMenu.share'
    : restaurantKey;
}

/**
 * Heavy49 C: shop vocab round 4. The sold-out toast read "This
 * dish is currently sold out." for shops (DishPage +
 * MarketplaceMenuPage), the lead-page share label read "Share
 * this restaurant" (shareLabelKey restaurantKey above), and the
 * cart menu_unpublished error read "Menu is not published yet."
 * Shops reuse existing neutral copy (mktMenu.menuEmpty takes
 * {catalog}); restaurant, cafe and blank/legacy keep theirs.
 */
export function soldOutToastKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'menu.soldOut'
    : 'menu.soldOutToast';
}

export function unpublishedCatalogLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'mktMenu.menuEmpty'
    : 'cartPage.menuNotPublishedYet';
}

/**
 * Heavy46 C: customer-storefront shop vocab. Empty-cart CTA read
 * "Browse menu", the product page loading label read "Loading
 * dish..." and the cart contact-missing error read "Restaurant
 * contact is not configured yet." for shops. Shops reuse existing
 * neutral copy; restaurant, cafe and blank/legacy keep theirs.
 */
export function browseCatalogLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'vocabulary.shop.catalog'
    : 'cartPage.browseMenu';
}

export function loadingItemLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'common.loading'
    : 'dishPage.loadingDish';
}

export function contactMissingLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'cartPage.checkoutNotConfigured'
    : 'cartPage.restaurantContactNotConfigured';
}

/**
 * Heavy47 C: customer-storefront shop vocab, round 2. The product
 * not-found CTA read "Menu" and the cart temporarily-disabled
 * error read "Menu is temporarily unavailable." for shops. Shops
 * reuse existing neutral copy; restaurant, cafe and blank/legacy
 * keep theirs.
 */
export function catalogNavLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'vocabulary.shop.catalog'
    : 'customerLayout.navMenu';
}

export function catalogUnavailableLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'menuSelect.temporarilyUnavailable'
    : 'cartPage.menuTemporarilyUnavailable';
}

/**
 * Heavy48 C: customer-storefront shop vocab, round 3. MenuSelect
 * kicker/subtitle and the Menu/MenuSelect empty + loading states
 * read "Choose a menu" / "{count} menus available" / "The menu is
 * on its way" / "Loading dishes..." for shops. Shops reuse
 * existing neutral copy (mktMenu.menuEmpty takes {catalog});
 * restaurant, cafe and blank/legacy keep theirs.
 */
export function emptyCatalogTitleKey(
  businessType, restaurantKey = 'menu.emptyTitle') {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'mktMenu.menuEmpty'
    : restaurantKey;
}

export function emptyCatalogBodyKey(
  businessType, restaurantKey = 'menu.emptyBody') {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'mktMenu.menuEmptyBody'
    : restaurantKey;
}

export function loadingCatalogKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'common.loading'
    : 'menu.loadingDishes';
}

export function menuSelectKickerKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'vocabulary.shop.catalog'
    : 'menuSelect.kicker';
}

export function menuSelectSubtitleKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'menuSelect.categoryCount'
    : 'menuSelect.subtitle';
}

export function callLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'common.call'
    : 'driver.callRestaurant';
}

/**
 * Heavy50 C: shop vocab round 5. Cart menu-only (WhatsApp) note +
 * contact error read "confirmed by the restaurant", the marketplace
 * share aria-label read "Share dish", the order-status back link
 * read "Back to menu" and the MenuSelect hero kicker read "Menu
 * browsing" for shops. Shops reuse existing neutral copy;
 * restaurant, cafe and blank/legacy keep theirs.
 */
export function whatsappConfirmNoteKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'cartPage.menuOnlyBody'
    : 'cartPage.menuOnlyNote';
}

export function whatsappContactKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'cartPage.guestCodContactRequired'
    : 'cartPage.menuOnlyContactRequired';
}

export function shareItemLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'mktMenu.share'
    : 'mktMenu.shareDish';
}

export function backToCatalogLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'vocabulary.shop.catalog'
    : 'orderStatus.backToMenu';
}

export function catalogKickerKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'vocabulary.shop.catalog'
    : 'menu.kicker';
}

/**
 * Heavy52 C: shop vocab round 7. Marketplace search hint/browse
 * read "dishes", the auto-promo row read "Restaurant offer",
 * wallet-unavailable copy read "call the restaurant" and the
 * guest-COD body read "before we start cooking" for shops. Shops
 * reuse existing neutral copy; restaurant, cafe and blank/legacy
 * keep theirs.
 */
export function searchNoMatchHintKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'mktMenu.noMatchDish'
    : 'mktMenu.noMatchHint';
}

export function browseAllLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'vocabulary.shop.catalog'
    : 'mktMenu.browseAll';
}

export function autoPromoLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'cartPage.promoDiscount'
    : 'mktMenu.autoPromoDiscount';
}

export function walletUnavailableLabelKey(businessType, restaurantKey) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'customerAccount.walletUnavailableBody'
    : restaurantKey;
}

export function guestCodBodyKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'cartPage.guestCodConfirmCallNote'
    : 'cartPage.guestCodBody';
}

/**
 * Heavy53 C: shop vocab round 8. Cart checkout errors read
 * "contact the restaurant" / "outside the restaurant's delivery
 * area" / "This restaurant isn't accepting new orders" and the
 * marketplace cancel failure read "call the restaurant" for
 * shops. Shops reuse existing neutral copy; restaurant, cafe and
 * blank/legacy keep theirs.
 */
export function checkoutErrorLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'mktMenu.orderError'
    : 'cartPage.genericCheckoutError';
}

export function deliveryOutOfRangeLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'apiClient.deliveryOutOfRange'
    : 'cartPage.deliveryOutOfRangeError';
}

export function orderingPausedLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'apiClient.orderingPaused'
    : 'cartPage.orderingPaused';
}

export function cancelFailedLabelKey(businessType) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'orderStatus.cancelFailed'
    : 'mktOrderStatus.cancelFailed';
}

/**
 * Heavy55 C: shop vocab round 10. Closed toasts/labels read the
 * Arabic "restaurant is closed" copy (cartPage key) for shops.
 * Shops reuse the neutral dishPage closed copy; restaurant, cafe
 * and blank/legacy keep the caller's restaurant key.
 */
export function currentlyClosedLabelKey(businessType, restaurantKey) {
  return isShopBusinessType((businessType || '').toLowerCase())
    ? 'dishPage.restaurantCurrentlyClosed'
    : restaurantKey;
}

export function ownerOrderLabelKey(businessType, variant) {
  const shop = isShopBusinessType((businessType || '').toLowerCase());
  if (variant === 'start') {
    return shop ? 'ownerOrders.startPacking' : 'ownerOrders.startPreparing';
  }
  if (variant === 'preparing') {
    return shop ? 'ownerOrders.statusPacking' : 'ownerOrders.statusPreparing';
  }
  if (variant === 'ready') {
    return shop ? 'ownerOrders.markPacked' : 'ownerOrders.markReady';
  }
  // Heavy39 C: bulk mark-all flow read "ready/preparing" for shops
  // even after the per-order labels learned "packed/packing".
  const bulk = {
    markAll: ['markAllPacked', 'markAllReady'],
    bulkTitle: ['bulkPackedConfirmTitle', 'bulkReadyConfirmTitle'],
    bulkBody: ['bulkPackedConfirmBody', 'bulkReadyConfirmBody'],
    bulkDone: ['bulkPackedDone', 'bulkReadyDone'],
    bulkPartial: ['bulkPackedPartial', 'bulkReadyPartial'],
    bulkFailed: ['bulkPackedFailed', 'bulkReadyFailed'],
  }[variant];
  if (bulk) return `ownerOrders.${shop ? bulk[0] : bulk[1]}`;
  return 'ownerOrders.statusPreparing';
}
