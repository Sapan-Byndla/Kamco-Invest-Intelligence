'use client';

import Link from 'next/link';
import { useRef, useState } from 'react';
import { shortDate, type Lang } from '@/lib/labels';
import type { DailyPerformance, PerformanceRow } from '@/lib/reports';
import { Icon } from './Icon';

const benchmarks: Record<string, [string, string, string]> = {
  'kw-premier': ['Kuwait · Premier', 'Kuwait – Premier Market Index', 'الكويت – السوق الأول'],
  'kw-main50': ['Kuwait · Main 50', 'Kuwait – Main 50 Index', 'الكويت – الرئيسي 50'],
  'kw-main': ['Kuwait · Main', 'Kuwait – Main Market Index', 'الكويت – السوق الرئيسي'],
  'kw-all': ['Kuwait · All Share', 'Kuwait – All Share Index', 'الكويت – السوق العام'],
  sa: ['Saudi Arabia · TASI', 'Saudi Arabia – Tadawul All Share Index', 'السعودية – تاسي'],
  dfm: ['Dubai · DFM', 'Dubai – DFM General Index', 'دبي – المؤشر العام'],
  'nasdaq-dubai': ['Nasdaq Dubai 20', 'Dubai – FTSE NASDAQ Dubai UAE 20 Index', 'ناسداك دبي 20'],
  adx: ['Abu Dhabi · ADX', 'Abu Dhabi – FTSE ADX General Index', 'أبوظبي – المؤشر العام'],
  qa: ['Qatar · QE 20', 'Qatar – QE 20 Index', 'قطر – مؤشر 20'],
  bh: ['Bahrain All Share', 'Bahrain All Share Index', 'البحرين – المؤشر العام'],
  om: ['Oman · MSX 30', 'Oman – MSX 30 Index', 'عُمان – مسقط 30'],
  eg: ['Egypt · EGX 30', 'Egypt – EGX 30', 'مصر – EGX 30'],
  jo: ['Jordan · ASE', 'Jordan – ASE Index', 'الأردن – بورصة عمّان'],
  tn: ['Tunisia Index', 'Tunisia Index', 'مؤشر تونس'],
  ma: ['Morocco · MASI', 'Morocco – MASI', 'المغرب – مازي'],
  us: ['US · S&P 500', 'US – S&P 500', 'أمريكا – S&P 500'],
  gb: ['UK · FTSE 100', 'UK – FTSE 100', 'بريطانيا – فوتسي 100'],
  cn: ['China · SSE', 'China – SSE Composite Index', 'الصين – شنغهاي المركب'],
  jp: ['Japan · Nikkei 225', 'Japan – NIKKEI 225', 'اليابان – نيكاي 225'],
  in: ['India · SENSEX', 'India – SENSEX', 'الهند – سينسكس'],
  brent: ['Brent crude', 'Oil – Brent', 'خام برنت'],
  gold: ['Gold', 'Gold', 'الذهب'],
  silver: ['Silver', 'Silver', 'الفضة'],
  bitcoin: ['Bitcoin', 'Bitcoin', 'بيتكوين'],
  'kwd-usd': ['KWD/USD', 'KWD/USD', 'دينار كويتي / دولار'],
};

function change(raw: string) {
  const negative = raw.startsWith('-');
  return <td className={negative ? 'loss' : ''} dir="ltr">
    {negative ? '(' + raw.slice(1) + '%)' : raw + '%'}
  </td>;
}

function amounts(row: PerformanceRow, en: boolean) {
  if (['kw-main50', 'kw-main', 'kw-all'].includes(row.key)) return null;
  const span = row.key === 'kw-premier' ? 4 : 1;
  const source = row.unit && row.page && row.session
    ? [row.unit, row.session, (en ? 'Report p. ' : 'صفحة التقرير ') + row.page].join(' · ')
    : undefined;
  return <>
    <td rowSpan={span} title={source} dir="ltr">{source ? row.traded : '—'}</td>
    <td rowSpan={span} title={source} dir="ltr">{source ? row.averageTraded : '—'}</td>
  </>;
}

export function MarketPerformance({ lang, report }: { lang: Lang; report?: DailyPerformance }) {
  const en = lang === 'en';
  const modal = useRef<HTMLDialogElement>(null);
  const [expanded, setExpanded] = useState(false);
  const title = en ? 'MENA & International Markets Performance' : 'أداء أسواق الشرق الأوسط وشمال أفريقيا والأسواق العالمية';
  const dates = report?.rows.flatMap(row => row.session ? [row.session] : []) ?? [];
  const latest = dates.sort().at(-1);
  const earlier = report?.rows.filter(row => row.session && row.session !== latest) ?? [];

  function view(full: boolean) {
    const action = full ? (en ? 'Close table' : 'إغلاق الجدول') : (en ? 'Expand table' : 'تكبير الجدول');
    return <>
      <div className="performance-header">
        <div>
          {report && <time dateTime={report.day}>{shortDate(report.day + 'T12:00:00Z', lang, true)}</time>}
          <h2>{title}</h2>
        </div>
        {report && <button type="button" title={action} aria-label={action}
          onClick={() => {
            if (full) modal.current?.close();
            else { setExpanded(true); modal.current?.showModal(); }
          }}>
          <svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
            <path d={full ? 'M5 5 19 19 M19 5 5 19' : 'M3 9V3h6M15 3h6v6M21 15v6h-6M9 21H3v-6'} />
          </svg>
        </button>}
      </div>
      {report ? <>
        <div className="performance-scroll" tabIndex={0} role="region" aria-label={title}>
          <table aria-label={title}>
            <thead><tr>
              <th scope="col">{en ? 'Market' : 'السوق'}<small>{en ? 'Trading unit' : 'وحدة التداول'}</small></th>
              <th scope="col" title={en ? 'Day-to-day change' : 'التغير اليومي'}>{en ? (full ? 'DTD change' : 'DTD') : 'يومي'}</th>
              <th scope="col" title={en ? 'Year-to-date change' : 'التغير منذ بداية السنة'}>{en ? 'YTD' : 'منذ بداية السنة'}</th>
              <th scope="col">{en ? 'Value traded' : 'قيمة التداول'}</th>
              <th scope="col">{en ? (full ? 'Avg. daily YTD' : 'Avg. YTD') : 'متوسط السنة'}</th>
            </tr></thead>
            <tbody>{report.rows.map(row => {
              const names = benchmarks[row.key];
              const name = names?.[en ? (full ? 1 : 0) : 2] ?? row.key;
              return <tr key={row.key} className={row.key === 'us' || row.key === 'brent' ? 'new-group' : ''}>
                <th scope="row" title={names?.[en ? 1 : 2]}>{name}
                  {row.unit && <small className="performance-unit" dir="ltr">{row.unit}</small>}
                </th>
                {change(row.dtd)}{change(row.ytd)}
                {amounts(row, en)}
              </tr>;
            })}</tbody>
          </table>
        </div>
        <div className="performance-notes">
          <p>{en ? 'As of each market’s last session.' : 'البيانات حسب آخر جلسة لكل سوق.'}
            {earlier.map(row => <span key={row.key}> {benchmarks[row.key]?.[en ? 0 : 2]} · {shortDate(row.session + 'T12:00:00Z', lang)}</span>)}
          </p>
          <p>{en ? "Both turnover columns use the report’s units. Mn means millions and '000 means thousands. Kuwait totals cover all four indices."
            : <>تُعرض قيمة التداول ومتوسطها اليومي بوحدة التقرير لكل سوق. يشير <bdi dir="ltr">Mn</bdi> إلى الملايين و<bdi dir="ltr">'000</bdi> إلى الآلاف. تشمل قيم الكويت المؤشرات الأربعة.</>}</p>
          <div className="performance-links">
            <Link href={'/' + lang + '/reports/' + report.id} prefetch={false} onClick={() => modal.current?.close()}>
              <Icon name="file" size={13} />{en ? 'MENA Markets Daily Report' : 'التقرير اليومي لأسواق المنطقة'}
            </Link>
          </div>
        </div>
      </> : <div className="performance-notes">{en ? 'Awaiting a verified daily report.' : 'بانتظار التحقق من التقرير اليومي.'}</div>}
    </>;
  }
  return <section id="market-performance" className="market-performance" aria-label={title}>
    {view(false)}
    <dialog ref={modal} className="performance-dialog" aria-label={title} onClose={() => setExpanded(false)}
      onClick={event => { if (event.target === event.currentTarget) modal.current?.close(); }}>
      {expanded && <div className="performance-full">{view(true)}</div>}
    </dialog>
  </section>;
}
