// Formatting and small maths shared by the pages.
import type { ReactNode } from 'react';

export const colour = (i: number): string => i < 10 ? `var(--c${i + 1})` : `hsl(${(i * 47) % 360} 55% 50%)`;
export const pct = (x: number | null | undefined, d = 0): string => x == null ? '—' : `${(100 * x).toFixed(d)}%`;
export const oneIn = (p: number | null | undefined): string => !p ? '—' : p >= 0.995 ? 'every child (100%)' : p > 0.5 ? `about ${Math.round(100 * p)} in 100` : p === 0.5 ? '1 in 2 (50%)'
  : `1 in ${Math.round(1 / p)} (${pct(p, p < 0.01 ? 1 : 0)})`;
export const ord = (n: number): string => n + (['th', 'st', 'nd', 'rd'][(n % 100 - 20) % 10] || ['th', 'st', 'nd', 'rd'][n % 100] || 'th');
export const pctile = (p: number | null | undefined): string => p == null ? '—' : p >= 99.5 ? 'above the 99th percentile' : p < 0.5 ? 'below the 1st percentile' : `${ord(Math.round(p))} percentile`;
export const clip = (s: string, n: number): string => s.length > n ? s.slice(0, n - 1) + '…' : s;
export const asList = <T>(x: T | T[] | null | undefined): T[] => Array.isArray(x) ? x : x ? [x] : [];
export const cap = (t: string): string => t[0].toUpperCase() + t.slice(1);
// a value from the server shown as text, as the old string templates did (React would refuse an object)
export const str = (x: unknown): ReactNode => x == null ? '' : typeof x === 'object' ? String(x) : x as ReactNode;

// standard normal CDF (Abramowitz & Stegun 7.1.26, error < 1.5e-7) and its inverse (bisection)
export const Phi = (z: number): number => { const t = 1 / (1 + 0.3275911 * Math.abs(z) / Math.SQRT2), y = 1 - t * (0.254829592 + t * (-0.284496736 + t * (1.421413741 + t * (-1.453152027 + t * 1.061405429)))) * Math.exp(-z * z / 2); return z >= 0 ? (1 + y) / 2 : (1 - y) / 2; };
export const PhiInv = (p: number): number => { let lo = -8, hi = 8; for (let i = 0; i < 60; i++) { const mid = (lo + hi) / 2; if (Phi(mid) < p) lo = mid; else hi = mid; } return (lo + hi) / 2; };
export const pctOf = (z: number): string => ord(Math.min(99, Math.max(1, Math.round(100 * Phi(z)))));
export const num = (x: number): string => x < 10 ? x.toFixed(1).replace(/\.0$/, '') : String(Math.round(x));
// a share given in percent, in words with a fixed denominator where it can be ("about 11 in 100", "about 1 in 380")
export const share = (x: number): string => x >= 99.5 ? 'more than 99 in 100' : x >= 1 ? `about ${num(x)} in 100` : x < 0.01 ? 'fewer than 1 in 10,000'
  : `about 1 in ${(+(100 / x).toPrecision(2)).toLocaleString()}`;
