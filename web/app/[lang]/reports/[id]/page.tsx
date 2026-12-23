import Link from 'next/link';
import { notFound } from 'next/navigation';
import { DailyFindings, summaryTitle } from '@/components/DailyFindings';
import { EditionClock } from '@/components/EditionClock';
import { Icon } from '@/components/Icon';
import { ReportViewer } from '@/components/ReportViewer';
import { ReportRefresh } from '@/components/ReportRefresh';
import { shortDate } from '@/lib/labels';
import { openReport } from '@/lib/reports';

export const dynamic = 'force-dynamic';
export default async function ReportReader({params}:{params:Promise<{lang:string;id:string}>}) {
  const {lang,id}=await params;
  if (lang!=='en' && lang!=='ar') notFound();
  const item=await openReport(id,lang);
  if (!item) notFound();
  const {report,findings}=item, en=lang==='en';
  return <>
    <EditionClock />
    <main className="shell report-reader" id="main">
      <Link className="reader-back" href={`/${lang}/reports`}><Icon name="left" className="directional" size={14}/>{en?'Reports':'التقارير'}</Link>
      <div className="eyebrow"><span className="accent-line"/>{en?'Kamco Invest Research':'بحوث كامكو إنفست'}</div>
      <h1 dir="auto">{report.title}</h1>
      <p className="report-dateline"><time dateTime={report.day}>{shortDate(report.day+'T12:00:00Z',lang,true)}</time>
        <span>{report.language==='ar'?'العربية':'English'}</span>{report.pages && <span>{report.pages} {en?'pages':'صفحات'}</span>}</p>
      {report.sha ? <ReportViewer key={id} id={id} pages={report.pages ?? 1} title={report.title} lang={lang}/> :
        <div className="report-unavailable">{en?'The original PDF is temporarily unavailable.':'ملف التقرير غير متاح مؤقتًا.'}</div>}
      <section className="report-brief" aria-labelledby="brief-heading">
        <h2 id="brief-heading">{summaryTitle(report.series, lang)}</h2>
        {findings?.[0]?.pages ? <DailyFindings findings={findings} report={report} lang={lang} reader/>
          : findings?.length ? <ul>{findings.map((f,i)=><li key={i}>
          <span lang={report.language} dir="auto">{f.text}</span>{' '}
          <a className="report-citation" href={'#pdf-page-'+f.page}>{en?'p.':'ص.'} {f.page}</a>
        </li>)}</ul> : <p>{findings ? (en?'This PDF needs a research review before a summary can be published.':'يتطلب هذا التقرير مراجعة بحثية قبل نشر الملخص.') :
          (en?'The summary is being prepared.':'جارٍ إعداد ملخص التقرير.')}</p>}
        {!findings && <ReportRefresh/>}
      </section>
      {report.pdf && <a className="report-download" href={report.pdf} target="_blank" rel="noopener noreferrer"><Icon name="file" size={18}/>{en?'Download report':'تنزيل التقرير'}<Icon name="external" size={16}/></a>}
    </main>
  </>;
}
