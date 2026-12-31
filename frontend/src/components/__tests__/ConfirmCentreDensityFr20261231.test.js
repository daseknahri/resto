// Confirm-centre density + FR accents (31 Dec 2026).
// Density: the "A confirmer" segment used to toggle only the centre's
// visibility while the full orders list (same pending orders again),
// search, status tabs and batch-confirm stayed on screen below/above
// it -- three confirm-ish controls and every order twice at 390px.
// The segment is now a real view switch for P2/P3: confirm view =
// segment + centre; "Toutes" = the full orders surface. P1
// (menu_whatsapp) never sees the segment and keeps the list.
// FR accents: confirmCentre.* carries proper French accents
// (correctness, not new copy -- same words, accented). The namespace
// is exempt from the ASCII-only gate in verify-i18n.mjs, like the
// driver namespaces; the rest of the FR catalog stays de-accented
// until its own reviewed batch.
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import fr from "../../i18n/messages-fr.js";

const root = resolve(__dirname, "../..");
const read = (rel) => readFileSync(resolve(root, rel), "utf8");

describe("confirmCentre FR accents", () => {
  it("key strings are properly accented", () => {
    const cc = fr.confirmCentre;
    expect(cc.title).toBe("Commandes à confirmer");
    expect(cc.segment).toBe("À confirmer");
    expect(cc.badgeLabel).toBe("Commandes à confirmer : {count}");
    expect(cc.waitingSnoozed).toBe("(dont {n} à rappeler)");
    expect(cc.rateCounts).toBe("{confirmed} confirmées sur {decided}");
    expect(cc.period).toBe("Période");
    expect(cc.filter_due).toBe("À traiter");
    expect(cc.filter_snoozed).toBe("Rappels programmés");
    expect(cc.scheduledBeforeCallback).toBe("Commande prévue avant le rappel");
    expect(cc.noAnswer).toBe("Sans réponse");
    expect(cc.callbackLater).toBe("À rappeler plus tard");
    expect(cc.outcome_confirmed).toBe("Confirmée");
    expect(cc.outcome_cancelled).toBe("Annulée");
    expect(cc.outcome_snooze_cleared).toBe("Rappel avancé");
    expect(cc.emptyDueSnoozed).toBe(
      "Rien à traiter maintenant · {n} rappel(s) programmé(s)");
    expect(cc.toastSnoozed).toBe("Rappel programmé : {time}");
    expect(cc.toastCleared).toBe("Commande de retour à traiter");
    expect(cc.toastAlreadyDecided).toBe("Déjà traitée par quelqu'un d'autre");
    expect(cc.toastConfirmed).toBe("Commande {number} confirmée");
    expect(cc.toastCancelled).toBe("Commande {number} annulée");
    expect(cc.actionFailed).toBe("Cela n'est pas passé. Réessayez.");
  });

  it("no de-accented offender remains in the namespace", () => {
    const joined = Object.values(fr.confirmCentre).join("\n");
    expect(joined).not.toMatch(
      /\b(a confirmer|a traiter|a rappeler|reponse|deja|traitee|confirmees?|annulee|periode|programmes?|prevue|avance|passe|reessayez)\b/i);
  });
});

describe("confirm segment is a real view switch (density)", () => {
  const page = read("pages/OwnerOrders.vue");

  it("confirmSegmentActive gates the duplicated orders surface", () => {
    expect(page).toContain("const confirmSegmentActive = computed(");
    expect(page).toContain("tenant.productCode !== 'menu_whatsapp'");
    // Upcoming strip + active/history + order list wrapped once.
    expect(page).toContain('<template v-if="!confirmSegmentActive">');
  });

  it("list-only controls hide in confirm view", () => {
    // Search row, status tabs and batch-confirm bar are list controls;
    // leaving them up in confirm view is dead UI.
    expect(page).toContain("v-if=\"activeTab === 'active' && !confirmSegmentActive\"");
    expect(page).toContain('v-if="!confirmSegmentActive" class="ui-scroll-row');
    expect(page).toContain(
      'v-if="pendingOrdersList.length > 1 && !confirmSegmentActive"');
  });

  it("new-order banner tap leaves confirm view for the list", () => {
    expect(page).toContain(
      "ordersSegment = 'all'; segmentTouched = true; newOrderBannerCount = 0");
  });
});
