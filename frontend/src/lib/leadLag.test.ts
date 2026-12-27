import { describe, expect, it } from 'vitest';
import { readLeadLag } from './leadLag';

const series = (values: (number | null)[], band = 0.1) => ({
  asset: 'BTCUSDT',
  days: 90,
  max_lag: 1,
  points: values.map((correlation, i) => ({ lag: i - Math.floor(values.length / 2), correlation, pairs: 400, band })),
});

describe('readLeadLag', () => {
  it('lists the lags outside the band, whatever their sign', () => {
    const reading = readLeadLag(series([0.3, 0.05, -0.12]));
    expect(reading.outside).toEqual([-1, 1]);
    expect(reading.strongest).toEqual({ lag: -1, correlation: 0.3 });
  });

  it('says how many would fall outside by chance', () => {
    expect(readLeadLag(series(Array(25).fill(0.01))).expected).toBe(1);
  });

  it('keeps a weak correlation looking weak', () => {
    expect(readLeadLag(series([0.02, 0.01, 0.03])).extent).toBe(0.2);
    expect(readLeadLag(series([0.02, 0.44, 0.03])).extent).toBe(0.5);
  });

  it('leaves out a series that never changes', () => {
    expect(readLeadLag(series([null, null, null]))).toEqual({ outside: [], expected: 0, strongest: null, extent: 0.2 });
  });
});
