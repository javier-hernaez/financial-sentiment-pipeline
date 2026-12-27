import type { LeadLag } from '@/types';

export interface LeadLagReading {
  /** Lags whose correlation is larger than two unrelated series would give 95% of the time */
  outside: number[];
  /** How many of those chance alone would leave outside */
  expected: number;
  strongest: { lag: number; correlation: number } | null;
  /** Half height of the chart: never so small that a weak correlation fills it */
  extent: number;
}

export function readLeadLag(data: LeadLag): LeadLagReading {
  const measured = data.points.flatMap((p) => (p.correlation === null ? [] : [{ ...p, correlation: p.correlation }]));
  const strongest = measured.reduce<(typeof measured)[number] | null>((best, p) => (best && Math.abs(best.correlation) >= Math.abs(p.correlation) ? best : p), null);
  const largest = Math.max(0, ...measured.map((p) => Math.max(Math.abs(p.correlation), p.band)));
  return {
    outside: measured.filter((p) => Math.abs(p.correlation) > p.band).map((p) => p.lag),
    expected: Math.round(measured.length * 0.05),
    strongest: strongest && { lag: strongest.lag, correlation: strongest.correlation },
    extent: Math.max(0.2, Math.ceil(largest * 10) / 10),
  };
}
