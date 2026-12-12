import { describe, expect, it } from 'vitest';
import {
  destinationPayload,
  pointInPolygon,
  polygonFromLatLngs,
  shiftLabel,
  shiftPayload,
  sosPayload,
  stackCapacity,
  stackedOfferSummary,
} from '../deliveryWaveDd';

describe('deliveryWaveDd', () => {
  it('stack capacity respects max_active_jobs', () => {
    expect(stackCapacity([], { max_active_jobs: 2 }).hasCapacity).toBe(true);
    expect(stackCapacity([{}, {}], { max_active_jobs: 2 }).hasCapacity).toBe(false);
    expect(stackCapacity([{}], {}).maxActiveJobs).toBe(2);
  });

  it('stacked summary preserves per-job payout and totals', () => {
    const active = [{ id: 1, tenant_id: 7, order_number: 'A', driver_payout: '14.00' }];
    const offer = { id: 2, tenant_id: 7, order_number: 'B', driver_payout: '10.00' };
    const summary = stackedOfferSummary(active, offer);
    expect(summary.rows).toHaveLength(2);
    expect(summary.totalPayout).toBe(24);
    expect(summary.candidatePayout).toBe(10);
    expect(summary.rows[1].sameRestaurant).toBe(true);
    expect(stackedOfferSummary([], offer)).toBeNull();
  });

  it('destination payload validates coords and radius', () => {
    expect(destinationPayload({ lat: 'x', lng: 1 })).toBeNull();
    expect(destinationPayload({
      lat: 33.6, lng: -7.6, label: 'Home', radiusKm: 99, filterEnabled: true,
    })).toEqual({
      lat: 33.6, lng: -7.6, label: 'Home', radius_km: 3, filter_enabled: true,
    });
  });

  it('shift payload and label', () => {
    expect(shiftPayload({ weekday: 0, startTime: '08:00', endTime: '16:00' }))
      .toEqual({ weekday: 0, start_time: '08:00', end_time: '16:00', is_active: true });
    expect(shiftPayload({ weekday: 7, startTime: '08:00', endTime: '16:00' })).toBeNull();
    expect(shiftPayload({ weekday: 0, startTime: '08:00', endTime: '08:00' })).toBeNull();
    const t = (k) => k;
    expect(shiftLabel({ weekday: 0, start_time: '08:00', end_time: '16:00' }, t))
      .toContain('weekdayMon');
  });

  it('sos payload carries key, coords and job', () => {
    const payload = sosPayload({
      message: 'help', lat: 33.6, lng: -7.6, jobId: 9, key: 'k1',
    });
    expect(payload).toMatchObject({
      kind: 'sos', message: 'help', lat: 33.6, lng: -7.6,
      job_id: 9, idempotency_key: 'k1',
    });
  });

  it('polygon conversion and point-in-polygon', () => {
    const polygon = polygonFromLatLngs([
      { lat: 33.58, lng: -7.62 }, [33.58, -7.58],
      { lat: 33.62, lng: -7.58 }, { lat: 33.62, lng: -7.62 },
    ]);
    expect(polygon).toHaveLength(4);
    expect(pointInPolygon(33.60, -7.60, polygon)).toBe(true);
    expect(pointInPolygon(33.58, -7.60, polygon)).toBe(true);
    expect(pointInPolygon(33.80, -7.60, polygon)).toBe(false);
  });
});
