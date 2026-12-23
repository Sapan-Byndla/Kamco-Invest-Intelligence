import Link from 'next/link';
import { notFound } from 'next/navigation';
import { EditionClock } from '@/components/EditionClock';
import { Leads } from '@/components/Leads';
import { SectorWatch } from '@/components/SectorWatch';
import { MarketPerformance } from '@/components/MarketPerformance';
import { StoryFeed } from '@/components/StoryFeed';
import { GroupNewsSidebar, GroupPhoto } from '@/components/GroupNews';
import { countryIds, resolveSector, shortDate, clock, navigation, type Lang } from '@/lib/labels';
import { marketPerformance } from '@/lib/reports';
import { getEdition, sectorBreakdown } from '@/lib/edition';
import { getGroupEdition, groupCompanies, groupStoryPath } from '@/lib/groupNews';

type Props = {
  params: Promise<{ lang: string; path?: string[] }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};
export default async function Page({ params, searchParams }: Props) {
  const { lang: locale, path = [] } = await params;
  if (locale !== 'en' && locale !== 'ar') notFound();
  const lang: Lang = locale,
    en = lang === 'en',
    page = path[0] ?? 'home';
  if (
    path.length > 1 ||
    path[0] === 'home' ||
    !['home', 'markets', 'group'].includes(page)
  )
    notFound();
  const group = page === 'home' || page === 'group' ? await getGroupEdition() : undefined;
  const groupStories = group?.stories ?? [];
  const edition = page === 'group'
    ? { date: group?.date, published: group?.availableAt, partial: false, today: [], archive: [], feed: [], lead: [] }
    : await getEdition(lang),
    query = await searchParams;
  const published = edition.published;
  const performance = page === 'home' ? marketPerformance() : undefined;
  const active = page as keyof typeof navigation;
  const qs = (key: string) => (typeof query[key] === 'string' ? (query[key] as string) : '');
  const country = countryIds.find((c) => c === qs('country')) ?? '',
    sector = resolveSector(qs('sector')) ?? '';
  const publisher = edition.archive.find(s => s.publisher === qs('publisher'))?.publisher ?? '';
  const period = qs('window') === '7d' ? '7d' : '24h';
  const title =
    page === 'home' ? (en ? 'The morning briefing' : 'الموجز الصباحي') : navigation[active][lang];
  const makeRows = (items: typeof edition.today) =>
    countryIds.map((country) => ({ country, ...sectorBreakdown(items, country) }));
  return (
    <>
      <EditionClock date={edition.date ?? ''} performanceDate={page === 'home' ? performance?.day ?? '' : undefined} />
      <main id="main" className="shell main-shell">
        {
          <div className="page-intro">
            <div>
              <div className="eyebrow">
                <span className="accent-line" />
                {edition.date ? (
                  <time dateTime={edition.date}>
                    {shortDate(edition.date + 'T12:00:00Z', lang, true)}
                  </time>
                ) : en ? (
                  'Awaiting first edition'
                ) : (
                  'بانتظار العدد الأول'
                )}
              </div>
              <h1>{title}</h1>
            </div>
            <div className="edition-info">
              {page !== 'home' && (page !== 'group' || !!group) && <span className="sample">
                <i />
                {edition.partial
                  ? en
                    ? 'Partial source coverage'
                    : 'تغطية جزئية للمصادر'
                  : en
                    ? 'Morning edition'
                    : 'العدد الصباحي'}
              </span>}
              <div>
                {published && (
                  <time className="edition-time" dateTime={published}>
                    {en ? 'Published' : 'صدر في'} {clock(published, lang)}{' '}
                    {en ? 'Kuwait' : 'الكويت'}
                  </time>
                )}
              </div>
            </div>
          </div>
        }
        {page === 'home' && (
          <>
            <div className="lead-grid">
              <Leads stories={edition.lead} lang={lang} />
              <SectorWatch
                lang={lang}
                day={makeRows(edition.today)}
                week={makeRows(edition.archive)}
              />
            </div>
            <div className="lower-grid">
              <StoryFeed stories={edition.feed.slice(0, 12)} lang={lang} />
              <div className="briefing-sidebar">
                <GroupNewsSidebar lang={lang} stories={groupStories.slice(0, 2)} />
                <MarketPerformance lang={lang} report={performance} />
              </div>
            </div>
          </>
        )}
        {page === 'markets' && (
          <StoryFeed
            key={[lang, country, sector, publisher, period, qs('page')].join('-')}
            initialPage={Number(qs('page')) || 1}
            standalone
            lang={lang}
            country={country}
            sector={sector}
            publisher={publisher}
            period={period}
            stories={edition.today}
            archive={edition.archive}
          />
        )}
        {page === 'group' && (
          <section className="desk-page">
            <div className="section-rule" />
            <div className="eyebrow">{en ? 'Third-party coverage' : 'تغطية صحفية مستقلة'}</div>
            <p className="section-deck">
              {en
                ? 'Worldwide coverage of KIPCO, Burgan Bank, Burgan Capital and Kamco Invest.'
                : 'تغطية عالمية لأخبار كيبكو وبنك برقان وبرقان كابيتال وكامكو إنفست.'}
            </p>
            {!groupStories.length && <p>{en
              ? 'No matching stories in the archive.' : 'لا توجد أخبار مطابقة في الأرشيف.'}</p>}
            {groupStories.map(story => (
              <article className="resource group-resource" key={story.url}>
                <GroupPhoto story={story} lang={lang} />
                <div className="group-story-copy">
                <div className="eyebrow">{story.entities.map(id => groupCompanies[id]?.[lang]).filter(Boolean).join(' · ')}</div>
                <h2 lang={story[lang] ? lang : story.language} dir="auto">
                  <Link prefetch={false} className="group-story-link" href={groupStoryPath(lang, story)}>{story[lang] ?? story.title}</Link>
                </h2>
                <p>{story.publisher} · <time dateTime={story.issued}>{shortDate(story.issued, lang, true)}</time></p>
                </div>
              </article>
            ))}
          </section>
        )}
      </main>
      <footer>
        <div className="shell foot-inner">
          <span>{en ? 'Kamco Invest Intelligence' : 'كامكو إنفست للمعلومات'}</span>
          <span>{en ? 'Employee intelligence portal' : 'بوابة المعلومات للموظفين'}</span>
        </div>
      </footer>
    </>
  );
}
