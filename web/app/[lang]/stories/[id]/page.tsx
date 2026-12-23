import Link from 'next/link';
import { notFound } from 'next/navigation';
import { EditionClock } from '@/components/EditionClock';
import { StoryVisual } from '@/components/StoryVisual';
import { Icon } from '@/components/Icon';
import { getArticle } from '@/lib/edition';
import { ReaderArticle } from '@/components/ReaderArticle';

export const dynamic = 'force-dynamic';
type Props = { params: Promise<{ lang: string; id: string }> };

async function load(params: Props['params']) {
  const { lang, id } = await params;
  if (lang !== 'en' && lang !== 'ar') notFound();
  const article = await getArticle(lang, id);
  if (!article) notFound();
  return { lang, article } as const;
}
export async function generateMetadata({ params }: Props) {
  const { article } = await load(params);
  return { title: article.story.title };
}
export default async function ArticlePage({ params }: Props) {
  const { lang, article } = await load(params);
  const { story, paragraphs, author } = article;
  const en = lang === 'en';
  return (
    <>
      <EditionClock />
      <main id="main" className="reader shell">
        <Link className="reader-back" href={'/' + lang}><Icon name="left" className="directional" size={14} />
          {en ? 'Morning briefing' : 'الموجز الصباحي'}
        </Link>
        <ReaderArticle lang={lang} bodyLanguage={lang} story={story} author={author} paragraphs={paragraphs}
          section={<>{story.region}{story.category && <><i />{story.category}</>}</>} translated={article.translated}
          visual={<StoryVisual story={story} lang={lang} />} />
      </main>
    </>
  );
}
