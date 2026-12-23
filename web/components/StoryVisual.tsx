import type { Story } from '@/lib/edition';
import { photoAttribution, type Lang } from '@/lib/labels';

export function StoryVisual({ story, lang }: { story: Story; lang: Lang }) {
  if (story.image)
    return (
      <figure className="news-photo">
        <img loading="lazy" src={story.image.src} alt={story.image.alt || ''} />
        <figcaption>{photoAttribution(story.image.credit, story.publisher, lang)}</figcaption>
      </figure>
    );
  if (!story.graphic) return null;
  const { year, values } = story.graphic,
    en = lang === 'en';
  const labels = en
    ? ['Seaports', 'Airports', 'Land ports']
    : ['الموانئ', 'المطارات', 'المنافذ البرية'];
  return (
    <figure className="release-chart">
      <figcaption>
        {en ? 'Customs clearance licences' : 'تراخيص التخليص الجمركي'} · {year}
      </figcaption>
      {values.map((v, i) => (
        <div key={i}>
          <span>{labels[i]}</span>
          <span className="plot">
            <i style={{ width: (100 * v) / Math.max(...values) + '%' }} />
          </span>
          <b>{v.toLocaleString(en ? 'en-US' : 'ar-KW')}</b>
        </div>
      ))}
      <small>{en ? 'Source: GASTAT' : 'المصدر: الهيئة العامة للإحصاء'}</small>
    </figure>
  );
}
