// Cloudflare Turnstile seam for public signup.
//
// The backend (sales/billing_views.py `_verify_captcha`) fails CLOSED
// once KEPOLI_CAPTCHA_SECRET is set: a signup without a valid
// captcha_token is refused. This module is the matching frontend half:
// when VITE_TURNSTILE_SITE_KEY is set at build time the signup form
// renders the widget and sends the token; when it is unset nothing
// changes (honeypot + throttles carry abuse defence, as before).
// Deploy rule: set the secret and the site key together, or neither.

export const turnstileSiteKey = () =>
  String(import.meta.env.VITE_TURNSTILE_SITE_KEY || "").trim();

let scriptPromise = null;

export const loadTurnstile = (doc = typeof document !== "undefined" ? document : null) => {
  if (!doc) return Promise.reject(new Error("no document"));
  if (typeof window !== "undefined" && window.turnstile) {
    return Promise.resolve(window.turnstile);
  }
  if (!scriptPromise) {
    scriptPromise = new Promise((resolve, reject) => {
      const script = doc.createElement("script");
      script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
      script.async = true;
      script.defer = true;
      script.onload = () => resolve(window.turnstile);
      script.onerror = () => {
        scriptPromise = null;
        reject(new Error("turnstile load failed"));
      };
      doc.head.appendChild(script);
    });
  }
  return scriptPromise;
};

export const renderTurnstile = async (el, { siteKey, onToken, onExpire }) => {
  const turnstile = await loadTurnstile();
  return turnstile.render(el, {
    sitekey: siteKey,
    callback: (token) => onToken(String(token || "")),
    "expired-callback": () => onExpire && onExpire(),
    "error-callback": () => onExpire && onExpire(),
  });
};

export const resetTurnstile = (widgetId) => {
  if (typeof window !== "undefined" && window.turnstile && widgetId !== null && widgetId !== undefined) {
    try {
      window.turnstile.reset(widgetId);
    } catch {
      // widget already gone; a fresh render happens on remount
    }
  }
};
