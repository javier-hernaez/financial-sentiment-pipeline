'use client';

import { CHECK_LABELS } from './content';
import { IconCheck, IconX } from '../Icons';
import { ErrorNote, Skeleton } from '../ui';
import { ApiState } from '@/lib/useApi';
import { useLocale } from '@/lib/i18n';
import { num } from '@/lib/format';
import { DataCheck } from '@/types';

function Mark({ status }: { status: DataCheck['status'] }) {
  if (status === 'ok') return <IconCheck className="mt-[3px] h-4 w-4 text-ok" />;
  if (status === 'error') return <IconX className="mt-[3px] h-4 w-4 text-bad" />;
  return <span className={`mt-[7px] h-1.5 w-1.5 justify-self-center rounded-full ${status === 'warning' ? 'bg-warn' : 'bg-ink-3'}`} aria-hidden="true" />;
}

/** Rules evaluated on the warehouse when the page loads. The same ones run at the end of every execution. */
export function DataChecks({ checks }: { checks: ApiState<DataCheck[]> }) {
  const { t, locale } = useLocale();
  if (!checks.data) {
    if (checks.error) return <ErrorNote message={checks.error} onRetry={checks.reload} />;
    return <Skeleton className="h-60 w-full" />;
  }

  const word = { ok: t('Correcto', 'Passed'), warning: t('Aviso', 'Warning'), error: t('Error', 'Error'), no_data: t('Sin datos', 'No data') };
  const detail = (c: DataCheck) => {
    if (c.status === 'no_data') return t('Todavía no hay nada que revisar', 'Nothing to look at yet');
    if (c.status === 'ok') return t(`${num(c.examined, locale)} revisados`, `${num(c.examined, locale)} examined`);
    const count = t(`${num(c.violations, locale)} de ${num(c.examined, locale)}`, `${num(c.violations, locale)} of ${num(c.examined, locale)}`);
    return c.sample ? `${count}: ${c.sample}` : count;
  };

  return (
    <ul className="grid gap-x-8 lg:grid-cols-2">
      {checks.data.map((c) => (
        <li key={c.name} className="grid grid-cols-[18px_1fr_auto] gap-2.5 border-b border-rule py-2.5 text-sm">
          <Mark status={c.status} />
          <span className="min-w-0 font-medium">
            {CHECK_LABELS[c.name]?.[locale] ?? c.name}
            <small className="block wrap-break-word text-xs font-normal text-ink-3">{detail(c)}</small>
          </span>
          <span className="text-xs text-ink-2">{word[c.status]}</span>
        </li>
      ))}
    </ul>
  );
}
