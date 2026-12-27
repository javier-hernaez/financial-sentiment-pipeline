'use client';

import { Bar, BarChart, CartesianGrid, Cell, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { CHART_TOOLTIP } from './chart';
import { Empty, ErrorNote, Skeleton } from '../ui';
import { fetchLeadLag } from '@/lib/api';
import { num, signed } from '@/lib/format';
import { useLocale } from '@/lib/i18n';
import { readLeadLag } from '@/lib/leadLag';
import { useApi } from '@/lib/useApi';

/** Whether the headlines come before the price move or after it, with the range chance alone would give. */
export function LeadLagChart({ asset }: { asset: string }) {
  const { t, locale } = useLocale();
  const res = useApi((signal) => fetchLeadLag(asset, signal), [asset]);
  if (res.error) return <ErrorNote message={res.error} onRetry={res.reload} />;
  if (!res.data) return <Skeleton className="h-[300px] w-full" />;

  const { points, days } = res.data;
  const { outside, expected, strongest, extent } = readLeadLag(res.data);
  if (!strongest)
    return <Empty title={t('Todavía no hay horas suficientes con titulares para compararlas con el precio.', 'Not enough hours with headlines yet to compare them with the price.')} />;

  const hours = (lag: number) => (lag === 0 ? t('la misma hora', 'the same hour') : lag > 0 ? t(`${lag} h después`, `${lag} h later`) : t(`${-lag} h antes`, `${-lag} h earlier`));
  // Pairs change a little from lag to lag, so the widest band stands for all
  const band = Math.max(...points.map((p) => p.band));
  const weak = Math.abs(strongest.correlation) < 0.2;
  const after = outside.filter((lag) => lag > 0).length;
  const reading =
    outside.length <= expected
      ? t('No hay más relación que la que daría el azar.', 'There is no more relation than chance would give.')
      : after === 0
        ? t(`Relación ${weak ? 'muy débil' : 'apreciable'} y solo con precios de horas anteriores: los titulares cuentan lo que ya ha pasado.`, `${weak ? 'Very weak' : 'Noticeable'} relation, and only with the price of earlier hours: headlines tell what already happened.`)
        : t(`Relación ${weak ? 'muy débil' : 'apreciable'}, en parte con precios de horas posteriores.`, `${weak ? 'Very weak' : 'Noticeable'} relation, partly with the price of later hours.`);
  const summary = t(
    `${outside.length} de ${points.length} desfases salen de la banda; por azar se esperan ${expected}. La correlación más alta es ${signed(strongest.correlation, locale, 2)}, con el precio de ${hours(strongest.lag)}.`,
    `${outside.length} of ${points.length} lags fall outside the band; chance alone would leave ${expected}. The largest correlation is ${signed(strongest.correlation, locale, 2)}, with the price of ${hours(strongest.lag)}.`
  );
  const tick = { fill: 'var(--ink-3)', fontSize: 11 };

  return (
    <figure>
      <figcaption className="mb-3 max-w-[72ch] text-sm text-ink-2">
        <b className="font-semibold text-ink">{reading}</b> {summary}
      </figcaption>
      <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-2">
        <span><i aria-hidden="true" className="mr-1.5 inline-block h-2 w-2 rounded-full bg-(--line)" />{t('Fuera de la banda', 'Outside the band')}</span>
        <span><i aria-hidden="true" className="mr-1.5 inline-block h-2 w-2 rounded-full bg-ink-3" />{t('Dentro', 'Inside')}</span>
        <span><i aria-hidden="true" className="mr-1.5 inline-block h-2 w-4 rounded-sm bg-rule" />{t(`Banda del azar, 95 % (±${num(band, locale, 2)})`, `Chance band, 95% (±${num(band, locale, 2)})`)}</span>
      </div>
      <div className="h-[220px] w-full lg:h-[260px]" role="img" aria-label={summary}>
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={points} margin={{ top: 8, right: 0, bottom: 0, left: 14 }} barCategoryGap="25%">
            <CartesianGrid stroke="var(--rule)" vertical={false} />
            <ReferenceArea y1={-band} y2={band} fill="var(--rule)" fillOpacity={0.7} stroke="none" />
            <XAxis dataKey="lag" tick={tick} tickLine={false} axisLine={{ stroke: 'var(--rule)' }} interval={0} ticks={points.map((p) => p.lag).filter((lag) => lag % 6 === 0)} tickFormatter={(lag) => (lag === 0 ? '0' : `${signed(Number(lag), locale, 0)} h`)} />
            <YAxis orientation="right" domain={[-extent, extent]} ticks={[-extent, 0, extent]} tick={tick} tickLine={false} axisLine={false} width={68} tickFormatter={(v) => signed(Number(v), locale, 1)} />
            <ReferenceLine y={0} stroke="var(--ink-3)" />
            <Bar radius={2} dataKey="correlation" name={t('Correlación', 'Correlation')} isAnimationActive={false}>
              {points.map((p) => (
                <Cell key={p.lag} fill={outside.includes(p.lag) ? 'var(--line)' : 'var(--ink-3)'} />
              ))}
            </Bar>
            <Tooltip {...CHART_TOOLTIP} cursor={{ fill: 'var(--sunken)' }} labelFormatter={(lag) => t(`Precio de ${hours(Number(lag))}`, `Price of ${hours(Number(lag))}`)} formatter={(value, name) => [signed(Number(value), locale, 3), name]} />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <div className="mt-1 flex justify-between gap-4 pr-[68px] text-xs text-ink-2">
        <span className="whitespace-nowrap">{t('← precio antes', '← price before')}</span>
        <span className="whitespace-nowrap">{t('precio después →', 'price after →')}</span>
      </div>
      <p className="mt-3 max-w-[72ch] text-xs text-ink-3">
        {t(
          `Correlación de Pearson entre el sentimiento medio de cada hora y el retorno horario, últimos ${days} días. Horas vecinas se parecen entre sí, así que varios desfases seguidos fuera de la banda pesan menos de lo que parece.`,
          `Pearson correlation between the mean sentiment of each hour and the hourly return, last ${days} days. Neighbouring hours resemble each other, so several lags in a row outside the band mean less than they seem to.`
        )}
      </p>
    </figure>
  );
}
