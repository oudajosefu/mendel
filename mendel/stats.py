"""Statistical tests for Ask AI's exploratory mode, standard library only. A hypothesis the AI proposes is tested here on
numbers from Mendel's own results, so the p-values and the charts come from Mendel, not from the model.

run(test, args) -> one test's numbers, a plain-words summary and a chart for the page (`figure`, drawn by Figure in
web/src/figures.jsx: kind bar | xy | strip | forest, series of points, reference lines). Exact tests where they are cheap
(binomial, Poisson, Fisher, Mann-Whitney by enumerating relabellings), otherwise the usual large-sample approximations,
each named in its result. ai_figure() checks a chart the model draws from its look-ups. The incomplete gamma and beta
functions follow Numerical Recipes (3rd ed., §6.2 and §6.4); tests/test_stats.py checks them against SciPy.
"""
import inspect
import itertools
import math
import random
import statistics
from collections.abc import Callable, Sequence
from typing import Any

ND = statistics.NormalDist()
ALTERNATIVES = ('two-sided', 'greater', 'less')
TIE = 1 + 1e-7  # outcomes within this ratio of the observed one's probability count as equally extreme (as SciPy)
EXACT = 200_000  # Mann-Whitney: every relabelling up to this many, else MONTE_CARLO random ones
MONTE_CARLO = 20_000
Z95 = ND.inv_cdf(0.975)


# ---------------------------------------------------------------- distributions

def _fix(v: float) -> float:
    return v if abs(v) > 1e-300 else 1e-300


def gamma_pq(a: float, x: float) -> tuple[float, float]:
    """(P, Q): the regularised lower and upper incomplete gamma functions at (a, x)."""
    if x <= 0:
        return 0.0, 1.0
    lg = a * math.log(x) - x - math.lgamma(a)
    if x < a + 1:  # series
        term = total = 1 / a
        n = a
        for _ in range(100_000):
            n += 1
            term *= x / n
            total += term
            if term < total * 1e-16:
                break
        p = min(1.0, total * math.exp(lg))
        return p, 1 - p
    b, c, d = x + 1 - a, 1e300, 1 / (x + 1 - a)  # continued fraction (modified Lentz)
    h = d
    for i in range(1, 100_000):
        an = -i * (i - a)
        b += 2
        d, c = 1 / _fix(an * d + b), _fix(b + an / c)
        h *= d * c
        if abs(d * c - 1) < 1e-15:
            break
    q = min(1.0, math.exp(lg) * h)
    return 1 - q, q


def _betacf(a: float, b: float, x: float) -> float:
    qab, qap, qam = a + b, a + 1, a - 1
    c, d = 1.0, 1 / _fix(1 - qab * x / qap)
    h = d
    for m in range(1, 100_000):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d, c = 1 / _fix(1 + aa * d), _fix(1 + aa / c)
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d, c = 1 / _fix(1 + aa * d), _fix(1 + aa / c)
        h *= d * c
        if abs(d * c - 1) < 1e-15:
            break
    return h


def betainc(a: float, b: float, x: float) -> float:
    """The regularised incomplete beta function I_x(a, b)."""
    if x <= 0 or x >= 1:
        return float(x >= 1)
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1) / (a + b + 2):
        return front * _betacf(a, b, x) / a
    return 1 - front * _betacf(b, a, 1 - x) / b


def t_two_tailed(t: float, df: float) -> float:
    """P(|T| >= |t|) for Student's t with df degrees of freedom."""
    return 0.0 if math.isinf(t) else betainc(df / 2, 0.5, df / (df + t * t))


def t_cdf(t: float, df: float) -> float:
    tail = t_two_tailed(t, df) / 2
    return 1 - tail if t > 0 else tail


def _invert(cdf: Callable[[float], float], q: float, lo: float, hi: float) -> float:
    """x with cdf(x) = q, by bisection (cdf increasing on [lo, hi])."""
    for _ in range(300):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if cdf(mid) < q else (lo, mid)
        if hi - lo <= 1e-12 * max(1.0, abs(mid)):
            break
    return (lo + hi) / 2


def t_ppf(q: float, df: float) -> float:
    return _invert(lambda t: t_cdf(t, df), q, -1e4, 1e4)


def chi2_sf(x: float, df: float) -> float:
    return gamma_pq(df / 2, x / 2)[1]


def chi2_ppf(q: float, df: float) -> float:
    return _invert(lambda x: gamma_pq(df / 2, x / 2)[0], q, 0.0, df + 100 * math.sqrt(df) + 100)


def _logcomb(n: int, k: int) -> float:
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def _binom_pmf(k: int, n: int, p: float) -> float:
    return math.exp(_logcomb(n, k) + k * math.log(p) + (n - k) * math.log1p(-p))


def _wilson(k: int, n: int) -> tuple[float, float]:
    """95% Wilson score interval of a proportion."""
    p, z2 = k / n, Z95 ** 2
    mid, half = (p + z2 / (2 * n)) / (1 + z2 / n), Z95 * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return max(0.0, mid - half), min(1.0, mid + half)


def _ranks(v: Sequence[float]) -> list[float]:
    """Mid-ranks (1-based): tied values share their average rank."""
    order, r, i = sorted(range(len(v)), key=v.__getitem__), [0.0] * len(v), 0
    while i < len(v):
        j = i
        while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return r


def bh(ps: Sequence[float]) -> list[float]:
    """Benjamini-Hochberg adjusted p-values (q-values), in the order given."""
    m, q, prev = len(ps), [0.0] * len(ps), 1.0
    for rank, i in sorted(enumerate(sorted(range(m), key=ps.__getitem__), 1), reverse=True):
        prev = min(prev, ps[i] * m / rank)
        q[i] = prev
    return q


# ---------------------------------------------------------------- inputs and outputs

def _count(x: float, name: str) -> int:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or x < 0 or x != int(x):
        raise ValueError(f'{name} must be whole numbers of 0 or more')
    return int(x)


def _nums(v: list[float], name: str, least: int) -> list[float]:
    if not isinstance(v, list) or len(v) < least or not all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                                            and math.isfinite(x) for x in v):
        raise ValueError(f'{name} must be a list of at least {least} numbers')
    return [float(x) for x in v]


def _labels(labels: list[str] | None, n: int, default: Callable[[int], str]) -> list[str]:
    out = [str(x)[:40] for x in (labels or [])][:n]
    return out + [default(i) for i in range(len(out), n)]


def _g(x: float, digits: int = 4) -> float:
    return float(f'{x:.{digits}g}') if isinstance(x, float) and math.isfinite(x) else x


def _p(alternative: str, greater: float, less: float, two: float) -> float:
    return min(1.0, {'two-sided': two, 'greater': greater, 'less': less}[alternative])


def _reading(p: float, alternative: str) -> str:
    """A p-value in words, the reading the model is asked to keep."""
    how = {'two-sided': 'at least this far from H0, in either direction,', 'greater': 'at least this high',
           'less': 'at least this low'}[alternative]
    often = f'about {round(100 * p)} times in 100' if p >= 0.01 else f'about 1 time in {round(1 / p):,}' if p >= 1e-4 \
        else 'less than 1 time in 10,000'
    return (f'If H0 were true, a result {how} would turn up {often}. A small p-value counts against H0; it does not '
            'prove H1, and a large one does not prove H0.')


def _pv(p: float) -> str:
    return f'p = {p:.2g}' if p >= 1e-4 else f'p = {p:.1e}'


def _pmf_figure(title: str, x_label: str, pm: list[float], k: int, extreme: Callable[[int], bool],
                caption: str) -> dict[str, Any]:
    """A count's distribution under H0, the outcomes as or more extreme than the observed one highlighted: bars when
    few outcomes have visible probability, else a curve."""
    top = max(pm)
    keep = [i for i, v in enumerate(pm) if v >= top * 1e-4] + [k]
    lo, hi = min(keep), max(keep)
    if hi - lo <= 60:
        pts = [{'x': str(i), 'y': pm[i], **({'hl': True} if extreme(i) else {}), **({'obs': True} if i == k else {})}
               for i in range(lo, hi + 1)]
        return {'kind': 'bar', 'title': title, 'x_label': x_label, 'y_label': 'Probability if H0 is true',
                'series': [{'name': 'Each possible count if H0 is true', 'points': pts}], 'caption': caption,
                'hl_label': 'as or more extreme than observed'}
    step = max(1, (hi - lo) // 300)
    xs = range(lo, hi + 1, step)
    tail = [{'x': i, 'y': pm[i] if extreme(i) else None} for i in xs]
    return {'kind': 'xy', 'title': title, 'x_label': x_label, 'y_label': 'Probability if H0 is true', 'caption': caption,
            'series': [{'name': 'Each possible count if H0 is true', 'style': 'line', 'points': [{'x': i, 'y': pm[i]} for i in xs]},
                       {'name': 'As or more extreme than observed', 'style': 'area', 'points': tail}],
            'refs': [{'axis': 'x', 'value': k, 'label': f'observed {k:,}'}]}


def normal_figure(title: str, z: float, alternative: str, x_label: str, caption: str) -> dict[str, Any]:
    """The standard normal curve under H0, the area as or more extreme than the observed z shaded."""
    a = max(4.0, min(10.0, abs(z) + 0.75))
    xs = [round(-a + i * a / 100, 4) for i in range(201)]
    far = {'two-sided': lambda x: abs(x) >= abs(z), 'greater': lambda x: x >= z, 'less': lambda x: x <= z}[alternative]
    return {'kind': 'xy', 'title': title, 'x_label': x_label, 'y_label': 'Density if H0 is true', 'caption': caption,
            'series': [{'name': 'If H0 is true', 'style': 'line', 'points': [{'x': x, 'y': _g(ND.pdf(x))} for x in xs]},
                       {'name': 'As or more extreme than observed', 'style': 'area',
                        'points': [{'x': x, 'y': _g(ND.pdf(x)) if far(x) else None} for x in xs]}],
            'refs': [{'axis': 'x', 'value': _g(z), 'label': f'observed z = {z:.2f}'}]}


# ---------------------------------------------------------------- tests

def binomial(successes: int, trials: int, p0: float = 0.5, alternative: str = 'two-sided',
             x_label: str | None = None) -> dict[str, Any]:
    """Exact binomial test of k successes in n trials against probability p0."""
    k, n = _count(successes, 'successes'), _count(trials, 'trials')
    if not 0 < n <= 100_000 or k > n or not 0 < p0 < 1:
        raise ValueError('needs 0 <= successes <= trials <= 100,000, trials > 0 and 0 < p0 < 1')
    pm = [_binom_pmf(i, n, p0) for i in range(n + 1)]
    obs = pm[k] * TIE
    p = _p(alternative, sum(pm[k:]), sum(pm[:k + 1]), sum(v for v in pm if v <= obs))
    lo, hi = _wilson(k, n)
    extreme = {'two-sided': lambda i: pm[i] <= obs, 'greater': lambda i: i >= k, 'less': lambda i: i <= k}[alternative]
    summary = f'{k} of {n} ({k / n:.0%}, 95% CI {lo:.0%}–{hi:.0%}) against an expected {p0:.0%}: {_pv(p)} ({alternative}).'
    return {'test': 'exact binomial test', 'statistic': {'successes': k, 'trials': n, 'expected': _g(n * p0)},
            'p_value': _g(p, 3), 'effect': {'proportion': _g(k / n), 'ci95': [_g(lo), _g(hi)], 'p0': p0},
            'summary': summary, 'reading': _reading(p, alternative),
            'figure': _pmf_figure(f'{k} of {n} against the chance of each count if H0 is true',
                                  x_label or f'Successes out of {n}', pm, k, extreme, summary)}


def poisson(observed: int, expected: float, alternative: str = 'two-sided',
            x_label: str | None = None) -> dict[str, Any]:
    """Exact Poisson test of an observed count against its expected number."""
    k, lam = _count(observed, 'observed'), float(expected)
    if not 0 < lam <= 1e5 or k > 1e5:
        raise ValueError('needs 0 < expected <= 100,000 and observed <= 100,000')
    top = int(max(k, lam) + 12 * math.sqrt(max(k, lam)) + 30)
    pm = [math.exp(i * math.log(lam) - lam - math.lgamma(i + 1)) for i in range(top + 1)]
    obs = pm[k] * TIE
    greater, less = gamma_pq(k, lam)[0] if k else 1.0, gamma_pq(k + 1, lam)[1]  # P(X >= k), P(X <= k)
    p = _p(alternative, greater, less, sum(v for v in pm if v <= obs))
    lo = chi2_ppf(0.025, 2 * k) / 2 / lam if k else 0.0  # exact (Garwood) interval of the rate ratio
    hi = chi2_ppf(0.975, 2 * k + 2) / 2 / lam
    extreme = {'two-sided': lambda i: pm[i] <= obs, 'greater': lambda i: i >= k, 'less': lambda i: i <= k}[alternative]
    summary = (f'{k:,} observed against {lam:,.4g} expected (rate ratio {k / lam:.3g}, 95% CI {lo:.3g}–{hi:.3g}): '
               f'{_pv(p)} ({alternative}).')
    return {'test': 'exact Poisson test', 'statistic': {'observed': k, 'expected': _g(lam)}, 'p_value': _g(p, 3),
            'effect': {'rate_ratio': _g(k / lam), 'ci95': [_g(lo), _g(hi)]}, 'summary': summary,
            'reading': _reading(p, alternative),
            'figure': _pmf_figure(f'{k:,} observed against the chance of each count if H0 is true',
                                  x_label or 'Count', pm, k, extreme, summary)}


def chi_square(counts: list[int], expected_proportions: list[float] | None = None, labels: list[str] | None = None,
               x_label: str | None = None) -> dict[str, Any]:
    """Chi-square goodness of fit of counts against expected proportions (equal if not given)."""
    o = [_count(x, 'counts') for x in counts] if isinstance(counts, list) else []
    props = expected_proportions or [1] * len(o)
    if len(o) < 2 or len(props) != len(o) or not all(isinstance(x, (int, float)) and x > 0 for x in props):
        raise ValueError('needs two or more counts and as many positive expected proportions')
    n = sum(o)
    if not n:
        raise ValueError('the counts add up to 0')
    e = [n * x / sum(props) for x in props]
    x2, df = sum((a - b) ** 2 / b for a, b in zip(o, e)), len(o) - 1
    p = chi2_sf(x2, df)
    names = _labels(labels, len(o), lambda i: f'category {i + 1}')
    summary = f'Chi-square = {x2:.3g} with {df} degree{"s" * (df > 1)} of freedom (N = {n:,}): {_pv(p)}.'
    notes = (['Some expected counts are below 5, so the chi-square approximation is rough; for two categories use the '
              'exact binomial test.'] if min(e) < 5 else [])
    return {'test': 'chi-square goodness-of-fit test', 'statistic': {'chi_square': _g(x2), 'df': df, 'n': n},
            'p_value': _g(p, 3), 'effect': {'cohens_w': _g(math.sqrt(x2 / n))},
            'observed_vs_expected': [{'label': a, 'observed': b, 'expected': _g(c)} for a, b, c in zip(names, o, e)],
            'summary': summary, 'reading': _reading(p, 'two-sided'), 'notes': notes,
            'figure': {'kind': 'bar', 'title': 'Observed counts against those expected if H0 is true', 'caption': summary,
                       'x_label': x_label or '', 'y_label': 'Count',
                       'series': [{'name': 'Observed', 'points': [{'x': a, 'y': b} for a, b in zip(names, o)]},
                                  {'name': 'Expected if H0 is true', 'points': [{'x': a, 'y': _g(c)} for a, c in zip(names, e)]}]}}


def fisher_exact(table: list[int], labels: list[str] | None = None, alternative: str = 'two-sided') -> dict[str, Any]:
    """Fisher's exact test of a 2x2 table [a, b, c, d] = [[a, b], [c, d]] (rows: groups; columns: outcome yes / no)."""
    if not isinstance(table, list) or len(table) != 4:
        raise ValueError('table must be four counts [a, b, c, d]: row 1 = group 1 (yes, no), row 2 = group 2 (yes, no)')
    a, b, c, d = (_count(x, 'table') for x in table)
    r1, r2, c1, n = a + b, c + d, a + c, a + b + c + d
    if not (r1 and r2):
        raise ValueError('each group (row) needs at least one count')
    lp = lambda x: math.exp(_logcomb(r1, x) + _logcomb(r2, c1 - x) - _logcomb(n, c1))  # noqa: E731
    pm = {x: lp(x) for x in range(max(0, c1 - r2), min(r1, c1) + 1)}
    obs = pm[a] * TIE
    p = _p(alternative, sum(v for x, v in pm.items() if x >= a), sum(v for x, v in pm.items() if x <= a),
           sum(v for v in pm.values() if v <= obs))
    aa, bb, cc, dd = (x + 0.5 for x in (a, b, c, d)) if 0 in (a, b, c, d) else (a, b, c, d)  # Haldane-Anscombe
    odds, se = aa * dd / (bb * cc), math.sqrt(1 / aa + 1 / bb + 1 / cc + 1 / dd)
    lo, hi = odds * math.exp(-Z95 * se), odds * math.exp(Z95 * se)
    g1, g2, yes, no = _labels(labels, 4, lambda i: ['group 1', 'group 2', 'yes', 'no'][i])
    summary = (f'{g1}: {a} of {r1} {yes}; {g2}: {c} of {r2} {yes}. Odds ratio {odds:.3g} (95% CI {lo:.3g}–{hi:.3g}): '
               f'{_pv(p)} ({alternative}).')
    w1, w2 = _wilson(a, r1), _wilson(c, r2)
    return {'test': "Fisher's exact test", 'table': {g1: {yes: a, no: b}, g2: {yes: c, no: d}}, 'p_value': _g(p, 3),
            'effect': {'odds_ratio': _g(odds), 'ci95': [_g(lo), _g(hi)], 'note': 'sample odds ratio, Woolf interval'
                       + (' (0.5 added to every cell: a count is 0)' if 0 in (a, b, c, d) else '')},
            'summary': summary, 'reading': _reading(p, alternative),
            'figure': {'kind': 'bar', 'title': f'Share {yes} in each group', 'caption': summary, 'x_label': '',
                       'y_label': f'Share {yes} (95% CI)', 'percent': True,
                       'series': [{'name': f'Share {yes}', 'points': [
                           {'x': g1, 'y': _g(a / r1), 'lo': _g(w1[0]), 'hi': _g(w1[1]), 'label': f'{a} of {r1}'},
                           {'x': g2, 'y': _g(c / r2), 'lo': _g(w2[0]), 'hi': _g(w2[1]), 'label': f'{c} of {r2}'}]}]}}


def z(value: float, mean: float = 0, sd: float = 1, alternative: str = 'two-sided',
      x_label: str | None = None) -> dict[str, Any]:
    """z test of one value against a normal reference distribution (mean, sd)."""
    if not all(isinstance(x, (int, float)) and math.isfinite(x) for x in (value, mean, sd)) or sd <= 0:
        raise ValueError('needs a finite value and mean and sd > 0')
    zz = (value - mean) / sd
    p = _p(alternative, ND.cdf(-zz), ND.cdf(zz), 2 * ND.cdf(-abs(zz)))
    summary = f'z = {zz:.3g} (the {100 * ND.cdf(zz):.1f}th percentile of the reference): {_pv(p)} ({alternative}).'
    return {'test': 'z test', 'statistic': {'z': _g(zz)}, 'p_value': _g(p, 3),
            'effect': {'percentile': _g(100 * ND.cdf(zz), 3), 'difference': _g(value - mean)}, 'summary': summary,
            'reading': _reading(p, alternative),
            'figure': normal_figure('The observed value against the reference distribution', zz, alternative,
                                    x_label or 'Standard deviations from the reference mean (z)', summary)}


def _group(name: str, v: list[float]) -> dict[str, Any]:
    m, n = statistics.fmean(v), len(v)
    half = t_ppf(0.975, n - 1) * statistics.stdev(v) / math.sqrt(n) if n > 1 else 0.0
    return {'name': name, 'points': [{'y': x} for x in v], 'center': _g(m), 'lo': _g(m - half), 'hi': _g(m + half),
            'center_label': 'mean (95% CI)'}


def t_test(x: list[float], y: list[float] | None = None, mean: float = 0, labels: list[str] | None = None,
           alternative: str = 'two-sided', y_label: str | None = None) -> dict[str, Any]:
    """Welch's two-sample t test of x against y, or a one-sample t test of x against mean."""
    x = _nums(x, 'x', 2)
    names = _labels(labels, 2, lambda i: ['x', 'y'][i])
    if y is None:
        n, m, s = len(x), statistics.fmean(x), statistics.stdev(x)
        if not s:
            raise ValueError('x does not vary')
        se, df = s / math.sqrt(n), n - 1
        t, diff = (m - mean) / se, m - mean
        groups, test, d = [_group(names[0], x)], 'one-sample t test', diff / s
        refs = [{'axis': 'y', 'value': mean, 'label': f'H0: mean {mean:g}'}]
    else:
        y = _nums(y, 'y', 2)
        n1, n2, m1, m2, v1, v2 = len(x), len(y), statistics.fmean(x), statistics.fmean(y), statistics.variance(x), statistics.variance(y)
        se = math.sqrt(v1 / n1 + v2 / n2)
        if not se:
            raise ValueError('neither group varies')
        df = (v1 / n1 + v2 / n2) ** 2 / ((v1 / n1) ** 2 / (n1 - 1) + (v2 / n2) ** 2 / (n2 - 1))  # Welch-Satterthwaite
        t, diff = (m1 - m2) / se, m1 - m2
        pooled = math.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / (n1 + n2 - 2))
        groups, test, d, refs = [_group(names[0], x), _group(names[1], y)], "Welch's two-sample t test", diff / (pooled or 1e-300), []
    p = _p(alternative, 1 - t_cdf(t, df), t_cdf(t, df), t_two_tailed(t, df))
    half = t_ppf(0.975, df) * se
    summary = (f'Difference in means {diff:.4g} (95% CI {diff - half:.4g} to {diff + half:.4g}), t = {t:.3g} with '
               f'{df:.3g} degrees of freedom: {_pv(p)} ({alternative}).')
    return {'test': test, 'statistic': {'t': _g(t), 'df': _g(df)}, 'p_value': _g(p, 3),
            'effect': {'difference': _g(diff), 'ci95': [_g(diff - half), _g(diff + half)], 'cohens_d': _g(d)},
            'groups': [{'name': g['name'], 'n': len(g['points']), 'mean': g['center']} for g in groups],
            'summary': summary, 'reading': _reading(p, alternative),
            'figure': {'kind': 'strip', 'title': 'Each value, with the mean and its 95% CI', 'caption': summary,
                       'y_label': y_label or '', 'series': groups, 'refs': refs}}


def mann_whitney(x: list[float], y: list[float], labels: list[str] | None = None, alternative: str = 'two-sided',
                 y_label: str | None = None) -> dict[str, Any]:
    """Mann-Whitney U (Wilcoxon rank-sum) test: exact by enumerating every relabelling of small samples."""
    x, y = _nums(x, 'x', 1), _nums(y, 'y', 1)
    n1, n2 = len(x), len(y)
    r = _ranks(x + y)
    shift, mid = n1 * (n1 + 1) / 2, n1 * n2 / 2
    u = sum(r[:n1]) - shift
    exact = math.comb(n1 + n2, n1) <= EXACT
    rng = random.Random(0)
    us = [s - shift for s in ((sum(c) for c in itertools.combinations(r, n1)) if exact
                              else (sum(rng.sample(r, n1)) for _ in range(MONTE_CARLO)))]
    eps = 1e-9
    hits = {'two-sided': sum(abs(v - mid) >= abs(u - mid) - eps for v in us), 'greater': sum(v >= u - eps for v in us),
            'less': sum(v <= u + eps for v in us)}[alternative]
    p = hits / len(us) if exact else (hits + 1) / (len(us) + 1)
    sup = u / (n1 * n2)
    names = _labels(labels, 2, lambda i: ['x', 'y'][i])
    summary = (f'U = {u:g}: a random value from {names[0]} exceeds one from {names[1]} with probability {sup:.2f} '
               f'(0.5 = no difference): {_pv(p)} ({alternative}, {"exact" if exact else f"{MONTE_CARLO:,} random relabellings"}).')
    groups = [{'name': nm, 'points': [{'y': v} for v in vs], 'center': _g(statistics.median(vs)), 'center_label': 'median'}
              for nm, vs in zip(names, (x, y))]
    return {'test': 'Mann-Whitney U test', 'statistic': {'U': _g(u), 'n': [n1, n2]}, 'p_value': _g(p, 3),
            'method': 'exact' if exact else 'Monte Carlo', 'effect': {'probability_of_superiority': _g(sup),
                                                                       'rank_biserial': _g(2 * sup - 1)},
            'summary': summary, 'reading': _reading(p, alternative),
            'figure': {'kind': 'strip', 'title': 'Each value, with the median of each group', 'caption': summary,
                       'y_label': y_label or '', 'series': groups}}


def correlation(x: list[float], y: list[float], method: str = 'pearson', labels: list[str] | None = None,
                alternative: str = 'two-sided', x_label: str | None = None,
                y_label: str | None = None) -> dict[str, Any]:
    """Pearson or Spearman correlation of paired values, tested with the t approximation."""
    x, y = _nums(x, 'x', 3), _nums(y, 'y', 3)
    if len(x) != len(y) or method not in ('pearson', 'spearman'):
        raise ValueError('x and y must be paired (the same length); method pearson or spearman')
    try:
        r = statistics.correlation(*((_ranks(x), _ranks(y)) if method == 'spearman' else (x, y)))
        slope, intercept = statistics.linear_regression(x, y)
    except statistics.StatisticsError:
        raise ValueError('x or y does not vary') from None
    n = len(x)
    t = r * math.sqrt((n - 2) / (1 - r * r)) if abs(r) < 1 else math.copysign(math.inf, r)
    p = _p(alternative, 1 - t_cdf(t, n - 2), t_cdf(t, n - 2), t_two_tailed(t, n - 2))
    # Fisher's z interval: none for 3 pairs, a point for a perfect correlation
    ci = None if n < 4 else [r, r] if abs(r) == 1 else [math.tanh(math.atanh(r) + s * Z95 / math.sqrt(n - 3)) for s in (-1, 1)]
    names = _labels(labels, n, lambda i: '')
    summary = (f'{method.title()} r = {r:.3g} ({f"95% CI {ci[0]:.2g} to {ci[1]:.2g}, " if ci else ""}n = {n}): {_pv(p)} ({alternative}). '
               f'Least-squares line: y = {slope:.4g} x {"+" if intercept >= 0 else "−"} {abs(intercept):.4g}.')
    xs = (min(x), max(x))
    return {'test': f'{method.title()} correlation', 'statistic': {'r': _g(r), 'n': n}, 'p_value': _g(p, 3),
            'effect': {'r': _g(r), 'ci95': ci and [_g(v) for v in ci], 'slope': _g(slope), 'intercept': _g(intercept)},
            'summary': summary, 'reading': _reading(p, alternative),
            'notes': ['A correlation is not causation, and a few points can drive it.']
            + (['With Spearman the interval and p-value are approximate.'] if method == 'spearman' else []),
            'figure': {'kind': 'xy', 'title': f'{method.title()} correlation (r = {r:.3g})', 'caption': summary,
                       'x_label': x_label or 'x', 'y_label': y_label or 'y',
                       'series': [{'name': 'Values', 'style': 'points', 'points': [
                           {'x': a, 'y': b, **({'label': nm} if nm else {})} for a, b, nm in zip(x, y, names)]},
                           {'name': 'Least-squares line', 'style': 'line', 'points': [
                               {'x': v, 'y': _g(intercept + slope * v)} for v in xs]}]}}


def adjust_p(p_values: list[float], labels: list[str] | None = None) -> dict[str, Any]:
    """Benjamini-Hochberg and Bonferroni adjustment of every p-value from one question's tests."""
    ps = _nums(p_values, 'p_values', 1)
    if not all(0 <= p <= 1 for p in ps):
        raise ValueError('p-values lie between 0 and 1')
    m, q = len(ps), bh(ps)
    names = _labels(labels, m, lambda i: f'test {i + 1}')
    rows: list[dict[str, Any]] = [{'label': a, 'p': _g(p, 3), 'bh_q': _g(b, 3), 'bonferroni': _g(min(1.0, p * m), 3)} for a, p, b in zip(names, ps, q)]
    sig = [r['label'] for r in rows if r['bh_q'] < 0.05]
    summary = (f'{len(sig)} of {m} test{"s" * (m > 1)} stay below 0.05 after the Benjamini-Hochberg correction'
               + (f' ({", ".join(sig)})' if sig else '') + f'; {sum(r["bonferroni"] < 0.05 for r in rows)} after Bonferroni.')
    return {'test': 'multiple-testing adjustment', 'results': rows, 'summary': summary,
            'reading': 'q (Benjamini-Hochberg) bounds the expected share of false positives among the results called '
                       'significant; Bonferroni bounds the chance of any false positive and is stricter.',
            'figure': {'kind': 'bar', 'title': 'Each test, on a −log10 p scale (higher = smaller p)', 'caption': summary,
                       'x_label': '', 'y_label': '−log10 p', 'hl_label': 'significant after Benjamini-Hochberg (q < 0.05)',
                       'series': [{'name': 'p-value', 'points': [
                           {'x': r['label'], 'y': _g(-math.log10(max(r['p'], 1e-300))), 'label': f"p = {r['p']:.2g}, q = {r['bh_q']:.2g}",
                            **({'hl': True} if r['bh_q'] < 0.05 else {})} for r in rows]}],
                       'refs': [{'axis': 'y', 'value': _g(-math.log10(0.05)), 'label': 'p = 0.05'},
                                *([{'axis': 'y', 'value': _g(-math.log10(0.05 / m)), 'label': 'Bonferroni'}] if m > 1 else [])]}}


TESTS = {f.__name__: f for f in (binomial, poisson, chi_square, fisher_exact, z, t_test, mann_whitney, correlation, adjust_p)}


def run(test: str, args: dict[str, Any]) -> dict[str, Any]:
    """One test with the model's arguments; ValueError (or TypeError) with what to fix."""
    fn = TESTS.get(test)
    if fn is None:
        raise ValueError(f'unknown test; use one of {", ".join(TESTS)}')
    params = inspect.signature(fn).parameters
    extra = sorted(set(args) - set(params))
    if extra:
        raise ValueError(f'{test} does not use {", ".join(extra)}; it takes {", ".join(params)}')
    missing = [k for k, v in params.items() if v.default is inspect.Parameter.empty and k not in args]
    if missing:
        raise ValueError(f'{test} needs {", ".join(missing)}')
    if args.get('alternative', 'two-sided') not in ALTERNATIVES:
        raise ValueError(f'alternative is one of {", ".join(ALTERNATIVES)}')
    return fn(**args)


KINDS = {'bar': ('bar', None), 'line': ('xy', 'line'), 'scatter': ('xy', 'points'), 'forest': ('forest', None)}


def ai_figure(kind: str, title: str, caption: str, series: list[dict[str, Any]], x_label: str = '', y_label: str = '',
              reference: float | None = None, log_scale: bool = False) -> dict[str, Any]:
    """A chart the model draws from its look-ups, checked and put in the page's figure format."""
    if kind not in KINDS or not isinstance(series, list) or not 0 < len(series) <= 6:
        raise ValueError(f'kind is one of {", ".join(KINDS)}, with 1-6 series')
    fig_kind, style = KINDS[kind]
    out = []
    for s in series:
        pts = s.get('points') if isinstance(s, dict) else None
        if not isinstance(pts, list) or not 0 < len(pts) <= 300:
            raise ValueError('each series is {name, points: [{x, y, lo?, hi?, label?}]} with 1-300 points')
        clean = []
        for pt in pts:
            if not isinstance(pt, dict) or not all(isinstance(pt.get(k), (int, float)) and not isinstance(pt.get(k), bool)
                                                   and math.isfinite(pt[k]) for k in ('y', *(k for k in ('lo', 'hi') if k in pt))):
                raise ValueError('every point needs a finite number y (and numbers lo, hi if given)')
            x = pt.get('x')
            if fig_kind == 'xy' and (isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x)):
                raise ValueError(f'a {kind} chart needs a number x for every point')
            if fig_kind != 'xy' and not isinstance(x, (str, int, float)):
                raise ValueError(f'a {kind} chart needs a category (text) x for every point')
            if log_scale and min(pt['y'], pt.get('lo', 1), pt.get('hi', 1)) <= 0:
                raise ValueError('a log scale needs positive values')
            clean.append({'x': x if fig_kind == 'xy' else str(x)[:40], 'y': pt['y'], **{k: pt[k] for k in ('lo', 'hi') if k in pt},
                          **({'label': str(pt['label'])[:60]} if pt.get('label') else {})})
        out.append({'name': str(s.get('name') or f'series {len(out) + 1}')[:60], **({'style': style} if style else {}),
                    'points': clean})
    refs = [] if reference is None else [{'axis': 'x' if fig_kind == 'forest' else 'y', 'value': reference,
                                          'label': f'{reference:g}'}]
    return {'kind': fig_kind, 'title': title, 'caption': caption, 'x_label': x_label, 'y_label': y_label, 'series': out,
            'refs': refs, 'log': bool(log_scale)}

