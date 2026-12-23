'use client';
import Link from 'next/link';
import { useState } from 'react';
import { countries, sectors, type Country, type Sector, type Lang } from '@/lib/labels';
import { Icon } from './Icon';

export type CountryRow = { country: Country; total: number; top: [Sector, number][] };
export function SectorWatch({
  lang,
  week,
  day,
}: {
  lang: Lang;
  week: CountryRow[];
  day: CountryRow[];
}) {
  const [period, setPeriod] = useState<'7d' | '24h'>('7d');
  const en = lang === 'en',
    rows = period === '7d' ? week : day;
  return (
    <aside className="sector-watch" aria-labelledby="sector-heading">
      <div className="sector-head">
        <div className="sector-title">
          <h2 id="sector-heading">{en ? 'Countries Sector Watch' : 'متابعة القطاعات حسب الدولة'}</h2>
          <div
            className="periods"
            role="group"
            aria-label={en ? 'Coverage period' : 'فترة التغطية'}
          >
            {(['24h', '7d'] as const).map((p) => (
              <button key={p} onClick={() => setPeriod(p)} aria-pressed={period === p}>
                {en ? (p === '7d' ? '7D' : '24H') : p === '7d' ? '٧ أيام' : '٢٤س'}
              </button>
            ))}
          </div>
        </div>
        <p>
          {en
            ? 'Top sectors by distinct stories in each market.'
            : 'القطاعات الأكثر وروداً في قصص كل سوق.'}
        </p>
      </div>
      <div
        className="country-list"
        tabIndex={0}
        role="region"
        aria-label={en ? 'Country sector rankings' : 'ترتيب قطاعات الدول'}
      >
        {rows.map((row) => (
          <div className="country-row" key={row.country}>
            <div className="country-top">
              <b>
                <span className="country-code" dir="ltr">
                  {row.country}
                </span>
                {countries[row.country][lang]}
              </b>
              <span>
                {row.total} {en ? (row.total === 1 ? 'story' : 'stories') : 'قصص'}
              </span>
            </div>
            <div className="sector-links">
              {row.top.map(([s, count]) => (
                <Link
                  key={s}
                  href={
                    '/' +
                    lang +
                    '/markets?country=' +
                    row.country +
                    '&sector=' +
                    s +
                    '&window=' +
                    period
                  }
                  aria-label={
                    countries[row.country][lang] + ' · ' + sectors[s][lang] + ' (' + count + ')'
                  }
                >
                  {sectors[s][lang]} <small>{count}</small>
                </Link>
              ))}
              {row.total > 0 && !row.top.length && <small>{en ? 'No sector-specific stories' : 'لا توجد قصص تخص قطاعًا بعينه'}</small>}
              {!row.total && <small>{en ? 'No qualifying stories' : 'لا توجد قصص مؤهلة'}</small>}
            </div>
          </div>
        ))}
      </div>
      <div className="sector-foot">
        <span className="scope-dot" />
        {en ? `${rows.length} countries` : `${rows.length.toLocaleString('ar-KW')} دولة`}
        <span className="sector-scroll">
          {en ? 'Scroll to explore' : 'مرّر للمزيد'} <Icon name="down" size={13} />
        </span>
      </div>
    </aside>
  );
}
