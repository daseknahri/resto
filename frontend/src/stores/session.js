import { defineStore } from "pinia";
import api, { extractApiErrorMessage } from "../lib/api";
import { translate } from "../i18n/translate";
import { bustMetaCaches, clearPrivateCaches } from "../lib/staleCache";

const extractErrorMessage = extractApiErrorMessage;  // shared canonical extractor (lib/api)

export const useSessionStore = defineStore("session", {
  state: () => ({
    user: null,
    loading: false,
    loaded: false,
    error: null,
  }),
  getters: {
    isAuthenticated: (state) => !!state.user,
    // Must match the backend admin endpoints, which require the PLATFORM_SUPERADMIN
    // role (is_platform_admin) — not merely Django is_staff/is_superuser. Using the
    // looser can_access_admin_console here let staff/superusers load admin pages that
    // then 403 on every data call.
    isPlatformAdmin: (state) => state.user?.is_platform_admin === true,
    canEditTenantMenu: (state) => state.user?.can_edit_tenant_menu === true,
    isTenantStaff: (state) => state.user?.role === "tenant_staff",
    isTenantOwner: (state) => state.user?.role === "tenant_owner",
    // Granular permissions (P0 truth: fail-closed, owner-or-explicit-true
    // like canKitchen; staff without a permissions object get no doors).
    // Owners always have all, so owner-only pages need no code changes.
    canManageOrders: (state) =>
      state.user?.role === "tenant_owner" || state.user?.permissions?.manage_orders === true,
    canViewRevenue: (state) =>
      state.user?.role === "tenant_owner" || state.user?.permissions?.view_revenue === true,
    canEditMenu: (state) =>
      state.user?.role === "tenant_owner" || state.user?.permissions?.edit_menu === true,
    // Kitchen-only staff (BE contract 4: permissions.kitchen is the
    // EFFECTIVE flag -- owner OR perm_kitchen OR perm_manage_orders --
    // and is always sent; integration 13 Dec dropped the pre-flag
    // manage_orders fallback, which let kitchen=false staff into KDS).
    canKitchen: (state) => {
      if (state.user?.role === "tenant_owner") return true;
      return state.user?.permissions?.kitchen === true;
    },
  },
  actions: {
    async fetchSession(force = false) {
      if (this.loaded && this.user && !force) return this.user;
      this.loading = true;
      this.error = null;
      try {
        const { data } = await api.get("/session/");
        const authenticated = data?.authenticated === true || (data?.user && data.user.id);
        const userPayload = data?.user ?? data;
        let resolvedUser = authenticated ? userPayload : null;

        // Auto-repair: if the user is a tenant_owner but their tenant FK was
        // NULLed (e.g. tenant was deleted + recreated with a new PK), all
        // owner API calls will 403.  Call the repair endpoint once so the link
        // is restored, then re-read the refreshed session payload.
        if (resolvedUser?.role === "tenant_owner" && resolvedUser?.tenant === null) {
          try {
            const repair = await api.post("/repair-tenant-link/");
            if (repair.data?.user) {
              resolvedUser = repair.data.user;
            }
          } catch {
            // Best-effort; proceed with the original (broken) user so the UI
            // can at least show a meaningful error rather than a blank page.
          }
        }

        if (!resolvedUser) {
          // Heavy32-D: session expired (or never signed in) -- owner.*
          // caches from a previous user must not linger on a shared
          // device until the next sign-in. A live session keeps them.
          clearPrivateCaches();
          bustMetaCaches();
        }
        this.user = resolvedUser;
        this.loaded = true;
        return this.user;
      } catch (err) {
        this.user = null;
        this.loaded = false;
        this.error = extractErrorMessage(err, translate("sessionStore.notAuthenticated"));
        throw err;
      } finally {
        this.loading = false;
      }
    },
    async signIn(identifier, password) {
      this.loading = true;
      this.error = null;
      try {
        const { data, status } = await api.post("/login/", { identifier, password });
        // HTTP 202 means MFA is required — do NOT set the user yet.
        // M-10: a role-forced user with no device gets 202 with
        // mfa_enrollment_required — the caller routes to the enrollment UI
        // (SecuritySettings) instead of the verify-code UI.
        if (status === 202 || data?.mfa_required === true) {
          this.user = null;
          this.loaded = false;
          return { mfaRequired: true, mfaEnrollmentRequired: data?.mfa_enrollment_required === true };
        }
        // Heavy32-D: sign-in after expiry (no sign-out, no PIN
        // switch) must not inherit the previous user's owner.*
        // caches. Purge on completed authentication only -- the
        // MFA-required 202 above and failures keep caches.
        clearPrivateCaches();
        bustMetaCaches();
        this.user = data?.user || null;
        this.loaded = true;
        return this.user;
      } catch (err) {
        this.user = null;
        this.loaded = false;
        this.error = extractErrorMessage(err, translate("sessionStore.signInFailed"));
        throw err;
      } finally {
        this.loading = false;
      }
    },
    async verifyMfa({ code, backup_code }) {
      this.loading = true;
      this.error = null;
      try {
        const payload = backup_code ? { backup_code } : { code };
        const { data } = await api.post("/mfa/verify/", payload);
        // Heavy32-D: MFA completion is the sign-in -- purge the
        // previous user's owner.* caches (see signIn).
        clearPrivateCaches();
        bustMetaCaches();
        this.user = data?.user || null;
        this.loaded = true;
        return this.user;
      } catch (err) {
        this.user = null;
        this.loaded = false;
        this.error = extractErrorMessage(err, translate("sessionStore.mfaInvalidCode"));
        throw err;
      } finally {
        this.loading = false;
      }
    },
    async signOut() {
      try {
        await api.post("/logout/");
      } catch {
        // keep local clear even if API fails
      } finally {
        // Heavy30-D: owner PII in localStorage must not survive
        // sign-out on a shared device.
        clearPrivateCaches();
        bustMetaCaches();
        this.clear();
      }
    },
    clear() {
      this.user = null;
      this.loading = false;
      this.loaded = false;
      this.error = null;
    },
  },
});
