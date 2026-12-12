// Wave D-D (scale) pure helpers: stacked jobs, destination filter,
// shifts, SOS, zone polygons. Framework-free for unit tests; the
// backend is the authority for every gate — these only shape UI.

const num = (v) => {
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};

/** Stack capacity picture from the scale payload + active list. */
export const stackCapacity = (activeJobs, scale) => {
  const active = Array.isArray(activeJobs) ? activeJobs : [];
  const max = Math.max(1, Number(scale?.max_active_jobs) || 2);
  return {
    activeCount: active.length,
    maxActiveJobs: max,
    hasCapacity: active.length < max,
    isStacked: active.length > 1,
  };
};

/**
 * Stacked-offer summary: the jobs already held + the candidate, with
 * per-job payout preserved and the combined total. Returns null when
 * there is no active job (solo offer renders as before).
 */
export const stackedOfferSummary = (activeJobs, offer) => {
  const active = Array.isArray(activeJobs) ? activeJobs : [];
  if (!active.length || !offer) return null;
  const rows = [...active, offer].map((job, i) => ({
    id: job.id,
    orderNumber: job.order_number || '',
    restaurantName: job.restaurant_name || '',
    payout: num(job.driver_payout) ?? 0,
    isCandidate: i === active.length,
    sameRestaurant: Boolean(
      i === active.length
      && active.some((j) => String(j.tenant_id) === String(offer.tenant_id)),
    ),
  }));
  return {
    rows,
    totalPayout: rows.reduce((sum, r) => sum + r.payout, 0),
    candidatePayout: rows[rows.length - 1].payout,
  };
};

/** Destination PATCH payload from panel form state (validated). */
export const destinationPayload = ({ lat, lng, label, radiusKm, filterEnabled }) => {
  const la = num(lat);
  const ln = num(lng);
  if (la == null || ln == null || la < -90 || la > 90 || ln < -180 || ln > 180) {
    return null;
  }
  const radius = num(radiusKm);
  return {
    lat: la,
    lng: ln,
    label: String(label || '').slice(0, 160),
    radius_km: radius != null && radius >= 0.1 && radius <= 50 ? radius : 3,
    filter_enabled: Boolean(filterEnabled),
  };
};

/** Weekday i18n keys (0=Monday, matching the backend). */
export const WEEKDAY_KEYS = [
  'weekdayMon', 'weekdayTue', 'weekdayWed', 'weekdayThu',
  'weekdayFri', 'weekdaySat', 'weekdaySun',
];

export const shiftLabel = (shift, t) => {
  if (!shift) return '';
  const day = t(`driver.${WEEKDAY_KEYS[shift.weekday] || 'weekdayMon'}`);
  return `${day} ${shift.start_time}–${shift.end_time}`;
};

/** Validate a shift form; returns payload or null. */
export const shiftPayload = ({ weekday, startTime, endTime }) => {
  const wd = Number(weekday);
  const validTime = (v) => /^\d{2}:\d{2}$/.test(String(v || ''));
  if (!Number.isInteger(wd) || wd < 0 || wd > 6) return null;
  if (!validTime(startTime) || !validTime(endTime) || startTime === endTime) {
    return null;
  }
  return { weekday: wd, start_time: startTime, end_time: endTime, is_active: true };
};

/** SOS payload with a stable idempotency key per tap burst. */
export const sosPayload = ({ kind = 'sos', message = '', lat, lng, jobId, key }) => {
  const payload = {
    kind,
    message: String(message || '').slice(0, 500),
    idempotency_key: key || `sos-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`,
  };
  const la = num(lat);
  const ln = num(lng);
  if (la != null && ln != null) {
    payload.lat = la;
    payload.lng = ln;
  }
  if (jobId) payload.job_id = jobId;
  return payload;
};

/** Leaflet latlngs -> API polygon [{lat,lng}] (rounded, closed shape
 * left open — the backend treats the ring as closed). */
export const polygonFromLatLngs = (latlngs) => (Array.isArray(latlngs) ? latlngs : [])
  .map((p) => {
    const lat = num(Array.isArray(p) ? p[0] : p?.lat);
    const lng = num(Array.isArray(p) ? p[1] : p?.lng);
    if (lat == null || lng == null) return null;
    return { lat: Math.round(lat * 1e6) / 1e6, lng: Math.round(lng * 1e6) / 1e6 };
  })
  .filter(Boolean);

/** Point-in-polygon (ray casting, boundary inside) — mirrors the
 * backend DeliveryZone.contains_point for the admin preview. */
export const pointInPolygon = (lat, lng, polygon) => {
  const pts = polygonFromLatLngs(
    (Array.isArray(polygon) ? polygon : []).map((p) => [p.lat, p.lng]),
  );
  if (pts.length < 3 || num(lat) == null || num(lng) == null) return false;
  let inside = false;
  for (let i = 0; i < pts.length; i += 1) {
    const a = pts[i];
    const b = pts[(i + 1) % pts.length];
    const cross = (lng - a.lng) * (b.lat - a.lat) - (lat - a.lat) * (b.lng - a.lng);
    if (Math.abs(cross) < 1e-12
      && lng >= Math.min(a.lng, b.lng) - 1e-12
      && lng <= Math.max(a.lng, b.lng) + 1e-12
      && lat >= Math.min(a.lat, b.lat) - 1e-12
      && lat <= Math.max(a.lat, b.lat) + 1e-12) {
      return true;
    }
    if ((a.lat > lat) !== (b.lat > lat)) {
      const xAt = a.lng + ((lat - a.lat) * (b.lng - a.lng)) / (b.lat - a.lat);
      if (lng < xAt) inside = !inside;
    }
  }
  return inside;
};
