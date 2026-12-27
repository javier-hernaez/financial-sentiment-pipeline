'use client';

import Link from 'next/link';
import { LocaleProvider, useLocale } from '@/lib/i18n';

function NotFoundMessage() {
  const { t } = useLocale();
  return (
    <main className="mx-auto flex min-h-dvh max-w-[480px] flex-col items-start justify-center gap-4 px-6">
      <h1 className="display text-[32px]">{t('Esta página no existe.', 'This page does not exist.')}</h1>
      <Link className="text-ink-2 underline underline-offset-4" href="/">
        {t('Ir al inicio', 'Go to the home page')}
      </Link>
    </main>
  );
}

export default function NotFound() {
  return (
    <LocaleProvider>
      <NotFoundMessage />
    </LocaleProvider>
  );
}
