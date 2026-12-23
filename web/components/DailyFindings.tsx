import Link from 'next/link';
import type { Lang } from '@/lib/labels';
import type { Finding, Report } from '@/lib/reports';

type Props = {
  findings: Finding[];
  report: Pick<Report, 'id' | 'series'>;
  lang: Lang;
  reader?: boolean;
};

export function isDailyMarketReport(series: Report['series']) {
  return series === 456 || series === 457;
}

export function summaryTitle(series: Report['series'], lang: Lang) {
  if (isDailyMarketReport(series)) return lang === 'en' ? 'Market summary' : 'ملخص السوق';
  return lang === 'en' ? 'Smart AI summary' : 'الملخص الذكي';
}

// Keep the sign and percent symbol on the correct sides of a number in RTL text.
function prose(text: string, language: Lang) {
  if (language === 'en') return text;
  return text.split(/([+−-]?\$?\d+(?:[.,]\d+)*[%٪]?)/g).map((part, i) =>
    i % 2 ? <bdi dir="ltr" key={i}>{part}</bdi> : part
  );
}

export function DailyFindings({ findings, report, lang, reader }: Props) {
  const en = lang === 'en';
  // Even when the Arabic UI is already showing the English PDF, page
  // references still follow the English edition's pagination.
  const showSource = !en || findings.some(f => f.sourceId && f.sourceId !== report.id);
  const mena = report.series === 456;
  return (
    <>
      {(mena || showSource) && (
        <p className="daily-source-note">
          {mena && (en ? 'Figures reflect each market’s last reported trading session.' : 'تعكس الأرقام آخر جلسة تداول واردة في التقرير لكل سوق.')}
          {mena && showSource && ' '}
          {showSource && (en ? 'Page references open the English edition.' : 'تشير أرقام الصفحات إلى النسخة الإنجليزية من التقرير.')}
        </p>
      )}
      <ol className="daily-findings" lang={lang} dir={en ? 'ltr' : 'rtl'}>
        {findings.map(({ text, lead, page, pages, sourceId }, i) => {
          const source = sourceId ?? report.id;
          const prefix = lead && text.startsWith(lead) ? lead : '';
          return (
            <li key={i}>
              {prefix && <strong>{prose(prefix, lang)}</strong>}
              {prose(text.slice(prefix.length), lang)}{' '}
              <span className="daily-pages">
                {(pages?.length ? pages : [page]).map(n => {
                  const hash = '#pdf-page-' + n;
                  const label = en ? 'Open source page ' + n : 'فتح صفحة المصدر ' + n;
                  const number = (en ? 'p. ' : 'ص. ') + n;
                  return reader && source === report.id ? (
                    <a key={n} className="publication-citation" href={hash} aria-label={label}>{number}</a>
                  ) : (
                    <Link key={n} className="publication-citation" href={`/${lang}/reports/${source}${hash}`}
                      prefetch={false} aria-label={label}>{number}</Link>
                  );
                })}
              </span>
            </li>
          );
        })}
      </ol>
    </>
  );
}
