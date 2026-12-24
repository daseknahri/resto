/**
 * useCustomerPush — Web Push subscription management for platform CUSTOMERS.
 *
 * Mirrors usePushNotifications (owner) but talks to the /customer/ endpoints and uses
 * its own localStorage key, so customer and owner subscriptions are independent. Used to
 * nudge a customer to approve a pending wallet charge even when the app is backgrounded.
 *
 * Shares the same VAPID setup as the owner push (one key pair per deployment).
 */

import { computed, ref, readonly } from 'vue';
import api from '../lib/api';

const _SW_PATH = '/sw.js';
const _LS_KEY = 'customer_push_subscribed';

const _supported =
  typeof window !== 'undefined' &&
  'serviceWorker' in navigator &&
  'PushManager' in window &&
  'Notification' in window;

const _permission = ref(
  typeof Notification !== 'undefined' ? Notification.permission : 'denied',
);
// Heavy35-A: blocked storage must not break module import, and a storage
// throw after a successful subscribe must not report it as failed.
const _readSubscribedFlag = () => {
  try { return typeof localStorage !== 'undefined' && localStorage.getItem(_LS_KEY) === '1'; } catch { return false; }
};
const _subscribed = ref(_readSubscribedFlag());
const _loading = ref(false);
const _enabled = ref(false); // true once VAPID public key confirmed present
// Wave D-A: subscribe failure must be SURFACED, not swallowed — a driver who
// thinks push is armed but isn't misses every screen-off offer. _lastError
// holds the machine-readable reason of the last failed subscribe:
// 'unsupported' | 'disabled' (no VAPID keys on server) | 'denied'
// (notification permission) | 'error' (SW/subscribe/API failure) | null.
const _lastError = ref(null);

function _urlB64ToUint8Array(base64String) {
  const padding = '='.repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
  const rawData = atob(base64);
  return Uint8Array.from([...rawData].map((c) => c.charCodeAt(0)));
}

async function _checkEnabled() {
  if (_enabled.value) return true;
  try {
    const { data } = await api.get('/customer/push-vapid-key/');
    _enabled.value = !!data?.enabled;
  } catch {
    _enabled.value = false;
  }
  return _enabled.value;
}

export function useCustomerPush() {
  // Returns { ok, reason } — callers (driver go-online) surface !ok to the
  // user; reactive `status`/`lastError` below carry the same for templates.
  const subscribe = async () => {
    if (!_supported) { _lastError.value = 'unsupported'; return { ok: false, reason: 'unsupported' }; }
    if (_loading.value) return { ok: false, reason: 'busy' };
    _loading.value = true;
    try {
      const { data: vapidData } = await api.get('/customer/push-vapid-key/');
      if (!vapidData?.enabled || !vapidData.public_key) {
        _enabled.value = false;
        _lastError.value = 'disabled';
        return { ok: false, reason: 'disabled' };
      }
      _enabled.value = true;

      const reg = await navigator.serviceWorker.register(_SW_PATH, { scope: '/' });
      await navigator.serviceWorker.ready;

      const perm = await Notification.requestPermission();
      _permission.value = perm;
      if (perm !== 'granted') {
        _lastError.value = 'denied';
        return { ok: false, reason: 'denied' };
      }

      let sub = await reg.pushManager.getSubscription();
      if (!sub) {
        sub = await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: _urlB64ToUint8Array(vapidData.public_key),
        });
      }

      const json = sub.toJSON();
      await api.post('/customer/push-subscribe/', {
        endpoint: json.endpoint,
        p256dh: json.keys.p256dh,
        auth: json.keys.auth,
      });

      _subscribed.value = true;
      _lastError.value = null;
      try { localStorage.setItem(_LS_KEY, '1'); } catch { /* best-effort */ }
      return { ok: true, reason: null };
    } catch (err) {
      console.warn('[customer-push] subscribe failed:', err);
      _lastError.value = 'error';
      return { ok: false, reason: 'error' };
    } finally {
      _loading.value = false;
    }
  };

  const unsubscribe = async () => {
    if (!_supported || _loading.value) return;
    _loading.value = true;
    try {
      const reg = await navigator.serviceWorker.getRegistration(_SW_PATH);
      if (reg) {
        const sub = await reg.pushManager.getSubscription();
        if (sub) {
          await api.delete('/customer/push-subscribe/', {
            data: { endpoint: sub.endpoint },
          }).catch(() => {});
          await sub.unsubscribe();
        }
      }
      _subscribed.value = false;
      try { localStorage.removeItem(_LS_KEY); } catch { /* best-effort */ }
    } catch (err) {
      console.warn('[customer-push] unsubscribe failed:', err);
    } finally {
      _loading.value = false;
    }
  };

  // Re-subscribe silently on load when the customer previously opted in (browser push
  // subscriptions can expire). Call once from CustomerLayout on mount.
  const autoRestore = async () => {
    if (!_supported) return { ok: false, reason: 'unsupported' };
    if (Notification.permission !== 'granted') return { ok: false, reason: 'denied' };
    if (!_readSubscribedFlag()) return { ok: false, reason: 'idle' };
    return subscribe();
  };

  // One-word status for UI: 'unsupported' | 'subscribed' | 'denied' |
  // 'disabled' | 'error' | 'idle' (not subscribed yet, no failure recorded).
  const status = computed(() => {
    if (!_supported) return 'unsupported';
    if (_subscribed.value) return 'subscribed';
    if (_lastError.value) return _lastError.value;
    if (_permission.value === 'denied') return 'denied';
    return 'idle';
  });

  return {
    supported: _supported,
    enabled: readonly(_enabled),
    permission: readonly(_permission),
    subscribed: readonly(_subscribed),
    loading: readonly(_loading),
    lastError: readonly(_lastError),
    status,
    subscribe,
    unsubscribe,
    autoRestore,
    checkEnabled: _checkEnabled,
  };
}
