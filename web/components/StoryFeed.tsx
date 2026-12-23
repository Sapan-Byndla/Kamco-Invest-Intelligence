'use client';
import { StoryVisual } from './StoryVisual';
import { StoryLink } from './StoryLink';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import {
  clock,
  shortDate,
  countries,
  sectors,
  countryIds,
  sectorIds,
  type Lang,
} from '@/lib/labels';
import type { Story } from '@/lib/edition';
import { Icon } from './Icon';

type Props = {
  stories: Story[];
  lang: Lang;
  country?: string;
  sector?: string;
  publisher?: string;
  archive?: Story[];
  period?: string;
  standalone?: boolean;
  initialPage?: number;
};
export function StoryFeed({
  stories,
  archive,
  lang,
  country: market = '',
  sector: industry = '',
  publisher: outlet = '',
  period: windowSize = '24h',
  standalone = false,
  initialPage = 1,
}: Props) {
  const router = useRouter();
  const en = lang === 'en';
  const periodStories = windowSize === '7d' && archive ? archive : stories;
  const publishers = !standalone ? [] : [...new Set([...(archive ?? stories).map(s => s.publisher), ...stories.map(s => s.publisher)])]
    .sort((a, b) => a.localeCompare(b, lang));
  const rows = !standalone ? stories : periodStories.filter(
    (s) => (!market || s.markets.some((c) => c === market)) && (!industry || s.sector === industry) && (!outlet || s.publisher === outlet),
  );
  const pages = Math.ceil(rows.length / 12);
  const page = standalone ? Math.max(1, Math.min(pages, Math.floor(initialPage))) : 1;
  const visible = rows.slice((page - 1) * 12, page * 12);
  const first = Math.max(2, Math.min(page - 2, pages - 5));
  const numbers = Array.from({ length: pages }, (_, i) => i + 1)
    .filter(i => i === 1 || i === pages || (i >= first && i < first + 5));
  function href(changes: Record<string, string>) {
    const query = new URLSearchParams();
    const values = { country: market, sector: industry, publisher: outlet, window: windowSize, ...changes };
    for (const [key, value] of Object.entries(values))
      if (value && !(key === 'window' && value === '24h') && !(key === 'page' && value === '1')) query.set(key, value);
    return '/' + lang + '/markets' + (query.size ? '?' + query : '');
  }
  function update(key: string, value: string) {
    router.push(href({ [key]: value }), { scroll: false });
  }
  function clear() {
    router.push(href({ country: '', sector: '', publisher: '' }), { scroll: false });
  }
  function select(
    label: string,
    value: string,
    onChange: (v: string) => void,
    options: [string, string][],
  ) {
    return (
      <label className="select-wrap">
        <span className="sr-only">{label}</span>
        <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
          {options.map(([k, v]) => (
            <option value={k} key={k}>
              {v}
            </option>
          ))}
        </select>
        <Icon name="down" size={13} />
      </label>
    );
  }
  return (
    <section className="feed" aria-label={en ? 'Market news feed' : 'موجز أخبار الأسواق'}>
      <div className="feed-head">
        {standalone ? (
          <h2 className="subheading">{en ? 'Browse stories' : 'تصفّح القصص'}</h2>
        ) : (
          <h2>{en ? 'Market news' : 'أخبار الأسواق'}</h2>
        )}
        {standalone && <div className="feed-filters">
          {archive &&
            select(en ? 'Time period' : 'الفترة', windowSize, (v) => update('window', v), [
              ['24h', en ? 'This edition' : 'هذا العدد'],
              ['7d', en ? 'Last 7 days' : 'آخر ٧ أيام'],
            ])}
          {select(
            en ? 'Filter by country' : 'تصفية حسب الدولة',
            market,
            (v) => update('country', v),
            [
              ['', en ? 'All markets' : 'جميع الأسواق'],
              ...countryIds.map((c) => [c, countries[c][lang]] as [string, string]),
            ],
          )}
          {select(
            en ? 'Filter by sector' : 'تصفية حسب القطاع',
            industry,
            (v) => update('sector', v),
            [
              ['', en ? 'All sectors' : 'جميع القطاعات'],
              ...sectorIds.map((s) => [s, sectors[s][lang]] as [string, string]),
            ],
          )}
          {select(en ? 'Filter by publisher' : 'تصفية حسب الناشر', outlet, (v) => update('publisher', v), [
            ['', en ? 'All publishers' : 'جميع الناشرين'],
            ...publishers.map(name => [name, name] as [string, string]),
          ])}
        </div>}
      </div>
      <div className="feed-count">
        <span>{en ? 'Highest score first' : 'الأعلى تقييماً أولاً'}</span>
        <span aria-live="polite">
          {standalone ? rows.length : visible.length} {en ? (rows.length === 1 ? 'story' : 'stories') : 'قصص'}
        </span>
      </div>
      <div className="story-grid">
        {visible.map((s, i) => (
          <article className={!standalone && i === 0 && s.image ? 'story-card featured-story' : 'story-card'} key={s.id}>
            <StoryVisual story={s} lang={lang} />
            <div className="card-copy">
              <p className="feed-meta">{s.region}{s.category && <><i />{s.category}</>}</p>
              <h3 lang={s.language} dir="auto">
                <StoryLink story={s} locale={lang}>
                  {s.title}{!s.hasLocalBody && <> <Icon name="external" size={13} /></>}
                </StoryLink>
              </h3>
              <div className="card-credit">
                <span>{s.publisher}</span>
                <time dateTime={s.issued}>
                  {shortDate(s.dateOnly ? s.issued.slice(0, 10) + 'T12:00:00Z' : s.issued, lang)}
                  {!s.dateOnly && ' · ' + clock(s.issued, lang)}
                </time>
              </div>
            </div>
          </article>
        ))}
      </div>
      {!rows.length && (
        <div className="empty">
          <p>{standalone
            ? (en ? 'No stories match these filters.' : 'لا توجد قصص تطابق هذه الخيارات.')
            : (en ? 'No market stories in this edition.' : 'لا توجد أخبار للأسواق في هذا العدد.')}</p>
          {standalone && (market || industry || outlet) && (
            <button className="text-link" onClick={clear}>
              {en ? 'Clear filters' : 'مسح خيارات التصفية'}
            </button>
          )}
        </div>
      )}
      {standalone && pages > 1 && (
        <nav className="pagination" aria-label={en ? 'News pages' : 'صفحات الأخبار'}>
          {page > 1 && <Link href={href({ page: String(page - 1) })} aria-label={en ? 'Previous page' : 'الصفحة السابقة'}><Icon name="left" className="directional" /></Link>}
          {numbers.map((number, i) => (
            <span key={number}>
              {i > 0 && number - numbers[i - 1] > 1 && <span className="page-gap">…</span>}
              <Link href={href({ page: String(number) })} aria-current={number === page ? 'page' : undefined}>{number}</Link>
            </span>
          ))}
          {page < pages && <Link href={href({ page: String(page + 1) })} aria-label={en ? 'Next page' : 'الصفحة التالية'}><Icon name="right" className="directional" /></Link>}
        </nav>
      )}
    </section>
  );
}
