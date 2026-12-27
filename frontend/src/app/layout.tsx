import type { Metadata, Viewport } from 'next';
import { headers } from 'next/headers';
import { GeistMono } from 'geist/font/mono';
import { GeistSans } from 'geist/font/sans';
import { PROJECT } from '@/lib/project';
import './globals.css';

const description =
  'Pipeline ELT de Javier Hernáez: extrae precios de Binance y titulares de Google News y RSS, los guarda en Parquet, los clasifica con FinBERT y los consolida en DuckDB.';

export const metadata: Metadata = {
  title: `${PROJECT.name} · ${PROJECT.author.name}`,
  description,
  authors: [{ name: PROJECT.author.name, url: PROJECT.author.github }],
  // No `icons` here: Next links app/icon.svg itself with a hash of its content in the URL,
  // so a browser holding an earlier icon fetches the new one instead of reusing its cache.
  openGraph: {
    title: `${PROJECT.name} · ${PROJECT.author.name}`,
    description,
    type: 'website',
  },
};

export const viewport: Viewport = {
  width: 'device-width',
  initialScale: 1,
  viewportFit: 'cover',
  themeColor: [
    { media: '(prefers-color-scheme: light)', color: '#0a0b0d' },
    { media: '(prefers-color-scheme: dark)', color: '#0a0b0d' },
  ],
};

// Applies the theme before first paint so there is no flash
const themeScript = `try{var t=localStorage.getItem('theme');document.documentElement.dataset.theme=t==='light'?'light':'dark';var l=localStorage.getItem('locale');if(l==='en'||l==='es')document.documentElement.lang=l}catch(e){}`;

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  // From src/proxy.ts. Reading it has the page rendered for each request, which is how Next's own scripts carry it too
  const nonce = (await headers()).get('x-nonce') ?? undefined;
  return (
    <html lang="es" data-theme="dark" className={`${GeistSans.variable} ${GeistMono.variable}`} suppressHydrationWarning>
      <head>
        {/* Browsers hide the nonce from the page, so React never finds the one it wrote */}
        <script nonce={nonce} suppressHydrationWarning dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
