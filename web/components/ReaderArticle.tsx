import type { ReactNode } from 'react';
import { clock, shortDate, type Lang } from '@/lib/labels';
import { Icon } from './Icon';

type Props = {
  lang: Lang;
  bodyLanguage: string;
  section: ReactNode;
  story: { title: string; language: string; publisher: string; issued: string; dateOnly: boolean; url: string };
  paragraphs: string[];
  author?: string;
  translated: boolean;
  visual: ReactNode;
};

export function ReaderArticle({ lang, bodyLanguage, story, section, paragraphs, author, translated, visual }: Props) {
  const en = lang === 'en';
  return (
    <article>
      <header className="reader-heading">
        <p className="feed-meta">{section}</p>
        <h1 dir="auto" lang={story.language}>{story.title}</h1>
        <p className="reader-byline">
          <strong>{story.publisher}</strong>
          {translated && <span>{en ? 'Machine translation' : 'ترجمة آلية'}</span>}
          {author && author !== story.publisher && <span dir="auto">{author}</span>}
          <time dateTime={story.issued}>
            {shortDate(story.dateOnly ? story.issued.slice(0, 10) + 'T12:00:00Z' : story.issued, lang, true)}
            {!story.dateOnly && ' · ' + clock(story.issued, lang) + (en ? ' Kuwait' : ' الكويت')}
          </time>
        </p>
      </header>
      {visual}
      {paragraphs.length ? (
        <div className="reader-body" lang={bodyLanguage} dir="auto">
          {paragraphs.map((p, i) => <p key={i}>{p}</p>)}
        </div>
      ) : (
        <p className="reader-note">{en ? 'Read the full story on the publisher’s website.' : 'يمكنك قراءة الخبر كاملاً على موقع الناشر.'}</p>
      )}
      <div className="reader-source">
        <span>{en ? 'Original source' : 'المصدر الأصلي'}</span>
        <a href={story.url} target="_blank" rel="external noopener noreferrer">{story.publisher} <Icon name="external" size={15} /></a>
      </div>
    </article>
  );
}
