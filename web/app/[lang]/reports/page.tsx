import Link from 'next/link';
import { notFound } from 'next/navigation';
import { DailyFindings, isDailyMarketReport, summaryTitle } from '@/components/DailyFindings';
import { EditionClock } from '@/components/EditionClock';
import { Icon } from '@/components/Icon';
import { ReportRefresh } from '@/components/ReportRefresh';
import { currentReports, emptySeries } from '@/lib/reports';
import catalog from '@/lib/report-series.json';
import { shortDate, type Lang } from '@/lib/labels';

export const dynamic = 'force-dynamic';

type Issue = ReturnType<typeof currentReports>[number];
type Series = (typeof catalog)[number]['series'][number];

function ReportCard({ issue, series, lang }: { issue: Issue; series: Series; lang: Lang }) {
  const en = lang === 'en';
  const { findings, language, day, pages } = issue;
  const href = '/' + lang + '/reports/' + issue.id;
  const issueTitle = issue.title.replace(/[\s_-]+(?:en|ar)$/i, '').trim();
  const showTitle = ![series.en, series.ar].some(name => name.toLowerCase() === issueTitle.toLowerCase());
  const daily = findings?.[0]?.pages;
  const sharedPage = !daily && findings?.length && findings.every(f => f.page === findings[0].page)
    ? findings[0].page : undefined;

  function citation(page: number) {
    return (
      <Link className="publication-citation" href={href + '#pdf-page-' + page} prefetch={false}
        lang={lang} dir={en ? 'ltr' : 'rtl'}
        aria-label={en ? 'Open source page ' + page : 'فتح صفحة المصدر ' + page}>
        {en ? 'p.' : 'ص.'} {page}
      </Link>
    );
  }

  return (
    <article className="publication">
      <div className="publication-date">
        <Icon name="file" size={17} />
        <time dateTime={day}>{shortDate(day + 'T12:00:00Z', lang, true)}</time>
      </div>
      <h3><Link className="publication-link" href={href} prefetch={false}>{series[lang]}</Link></h3>
      {showTitle && <p className="issue-title" dir="auto">{issueTitle}</p>}
      <div className="publication-summary">
        <div className="publication-summary-head">
          <h4><Icon name={isDailyMarketReport(series.id) ? 'chart' : 'sparkle'} size={17} />{summaryTitle(series.id, lang)}</h4>
          {sharedPage && citation(sharedPage)}
        </div>
        {daily && findings ? (
          <DailyFindings findings={findings} report={issue} lang={lang} />
        ) : findings?.length ? (
          <ul lang={language} dir={language === 'ar' ? 'rtl' : 'ltr'}>
            {findings.map((finding, index) => (
              <li key={index}>
                <span>{finding.text}</span>
                {!sharedPage && <>{' '}{citation(finding.page)}</>}
              </li>
            ))}
          </ul>
        ) : (
          <p>{findings
            ? (en ? 'This report needs review before a summary can be published.' : 'يتطلب هذا التقرير مراجعة قبل نشر الملخص.')
            : (en ? 'The summary is being prepared.' : 'جارٍ إعداد ملخص التقرير.')}</p>
        )}
      </div>
      <div className="publication-bottom">
        <span>
          <bdi>{language === 'ar' ? 'العربية' : 'English'}</bdi> · PDF
          {pages && <> · {pages} {en ? (pages === 1 ? 'page' : 'pages') : 'صفحة'}</>}
        </span>
        <span className="publication-open" aria-hidden="true">
          {en ? 'Open report' : 'فتح التقرير'} <Icon name="arrow" size={17} className="directional" />
        </span>
      </div>
    </article>
  );
}

export default async function ReportsPage({ params }: { params: Promise<{ lang: string }> }) {
  const { lang } = await params;
  if (lang !== 'en' && lang !== 'ar') notFound();
  const en = lang === 'en';
  const issues = currentReports(lang);
  const bySeries = new Map(issues.map(report => [report.series, report]));
  const empty = emptySeries();
  return (
    <>
      <EditionClock date={issues[0]?.day ?? ''} />
      {issues.some(issue => issue.findings === null) && <ReportRefresh />}
      <main className="shell main-shell report-library" id="main">
        <div className="eyebrow"><span className="accent-line" />{en ? 'Kamco Invest Research' : 'بحوث كامكو إنفست'}</div>
        <h1>{en ? 'Reports' : 'التقارير'}</h1>
        <nav className="report-sections" aria-label={en ? 'Report sections' : 'أقسام التقارير'}>
          {catalog.map(g => <a key={g.en} href={'#section-' + g.series[0].id}>{g[lang]}</a>)}
        </nav>
        <div className="report-groups">
          {catalog.map(group => (
            <section className="report-section" key={group.en} aria-labelledby={'section-' + group.series[0].id}>
              <h2 id={'section-' + group.series[0].id}>{group[lang]}</h2>
              <div className="report-grid">
                {group.series.map(series => {
                  const issue = bySeries.get(series.id);
                  if (issue) return <ReportCard key={series.id} issue={issue} series={series} lang={lang} />;
                  return (
                    <article className="publication publication-empty" key={series.id}>
                      <h3>{series[lang]}</h3>
                      <p>{empty.has(series.id)
                        ? (en ? 'No report listed by Kamco Invest.' : 'لم تُدرج كامكو إنفست تقريرًا لهذا القسم.')
                        : (en ? 'Awaiting the latest report.' : 'بانتظار أحدث تقرير.')}</p>
                    </article>
                  );
                })}
              </div>
            </section>
          ))}
        </div>
      </main>
    </>
  );
}
