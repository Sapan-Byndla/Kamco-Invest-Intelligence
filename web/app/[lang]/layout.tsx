import { existsSync } from 'node:fs';
import type { Metadata } from 'next';
import { notFound } from 'next/navigation';
import { Masthead } from '@/components/Masthead';
import { Ticker } from '@/components/Ticker';
import { TickerStatus } from '@/components/EditionClock';
import { getCloseReport } from '@/lib/edition';
import '../globals.css';
export const metadata: Metadata = {
  title: { default: 'Kamco Invest Intelligence', template: '%s | Kamco Invest Intelligence' },
  description: 'Employee market intelligence and the daily Kuwait morning edition.',
  robots: { index: false, follow: false },
};
export default async function Layout({
  children,
  params,
}: {
  children: React.ReactNode;
  params: Promise<{ lang: string }>;
}) {
  const { lang } = await params;
  if (lang !== 'en' && lang !== 'ar') notFound();
  const closes = await getCloseReport();
  // Trial on this development server only. The existing report-only ribbon remains the production default.
  const trial = process.env.NODE_ENV === 'development' && process.env.KAMCO_TICKER_TRIAL !== 'off';
  // A snapshot can carry every close forward even after its retry deadline clears.
  const pending = Boolean(closes?.retryUntil || closes?.quotes.every(q => q.carried));
  return (
    <html lang={lang} dir={lang === 'ar' ? 'rtl' : 'ltr'}>
      <body>
        <a className="skip" href="#main">
          {lang === 'en' ? 'Skip to content' : 'انتقل إلى المحتوى'}
        </a>
        <Masthead lang={lang} hasLogo={existsSync('public/brand/kamco-reverse.svg')} />
        {closes && <Ticker lang={lang} quotes={closes.quotes} source={closes.source} trial={trial} />}
        <TickerStatus value={{ tickerDate: closes?.date, tickerPending: pending }}>
          {children}
        </TickerStatus>
      </body>
    </html>
  );
}
