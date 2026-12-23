import Link from 'next/link';
import { notFound } from 'next/navigation';
import { EditionClock } from '@/components/EditionClock';
import { ReaderArticle } from '@/components/ReaderArticle';
import { GroupPhoto } from '@/components/GroupNews';
import { Icon } from '@/components/Icon';
import { getGroupEdition, groupCompanies, groupStoryId } from '@/lib/groupNews';

export const dynamic = 'force-dynamic';
type Props = { params: Promise<{ lang: string; id: string }> };

async function load(params: Props['params']) {
  const { lang, id } = await params;
  if ((lang !== 'en' && lang !== 'ar') || !/^[a-f0-9]{24}$/.test(id)) notFound();
  const edition = await getGroupEdition();
  const story = (edition?.stories ?? []).find(s => groupStoryId(s) === id || s.alternateUrls?.some(url => groupStoryId({ url }) === id));
  if (!story) notFound();
  return { lang, id, story } as const;
}

export async function generateMetadata({ params }: Props) {
  const { lang, story } = await load(params);
  return { title: story[lang] ?? story.title };
}

export default async function GroupReader({ params }: Props) {
  const { lang, story } = await load(params);
  const body = story.body;
  const bodyLanguage = body?.[lang]?.length ? lang : story.language;
  return (
    <>
      <EditionClock />
      <main id="main" className="reader shell">
        <Link className="reader-back" href={'/' + lang + '/group'}><Icon name="left" className="directional" size={14} />
          {lang === 'en' ? 'Group News' : 'أخبار المجموعة'}
        </Link>
        <ReaderArticle lang={lang} bodyLanguage={bodyLanguage}
          story={{ ...story, title: story[lang] ?? story.title, language: story[lang] ? lang : story.language, dateOnly: story.issued.length === 10 }}
          section={story.entities.map(entity => groupCompanies[entity]?.[lang]).filter(Boolean).join(' · ')}
          translated={bodyLanguage !== story.language} author={body?.author}
          paragraphs={body?.[bodyLanguage] ?? []} visual={<GroupPhoto story={story} lang={lang} />} />
      </main>
    </>
  );
}
