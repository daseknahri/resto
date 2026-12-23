// SECURITY (open-redirect guard, shared newwork23 B): a `next` query
// param feeds in-app router.push AND cross-host full-URL redirects.
// Accept ONLY a same-origin relative path -- single leading "/", not
// "//" and not "/\" (browsers normalize "\" to "/"), no "@"
// (userinfo), no whitespace/backslash. Anything else falls back.
export function sanitizeNext(raw, fallback = "/owner") {
  return typeof raw === "string" && /^\/(?![/\\])[^\s\\@]*$/.test(raw)
    ? raw
    : fallback;
}
