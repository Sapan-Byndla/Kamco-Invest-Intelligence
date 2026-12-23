import Link from 'next/link';
import { navigation, shortDate, type Lang } from '@/lib/labels';
import { Icon } from './Icon';
import { groupStoryPath, type GroupStory } from '@/lib/groupNews';

export function GroupPhoto({ story, lang }: { story: GroupStory; lang: Lang }) {
  const image = story.image;
  if (!image) return null;
  return <figure className="group-photo">
    <img src={image.src} loading="lazy" width={image.width} height={image.height} alt={image.alt || ''} />
    <figcaption dir="auto">{image.credit || ((lang === 'en' ? 'Via ' : 'عبر ') + story.publisher)}</figcaption>
  </figure>;
}

export function GroupNewsSidebar({ lang, stories }: { lang: Lang; stories: GroupStory[] }) {
  const en = lang === 'en';
  return (
    <aside id="group-news" aria-labelledby="group-news-title">
      <div className="group-heading">
        <h2 id="group-news-title">{navigation.group[lang]}</h2>
        <Link href={'/' + lang + '/group'} prefetch={false}>
          {en ? 'View all' : 'عرض الكل'} <Icon name="arrow" className="directional" size={16} />
        </Link>
      </div>
      {!stories.length && <p>{en ? 'No matching stories in the archive.' : 'لا توجد أخبار مطابقة في الأرشيف.'}</p>}
      <div className="group-highlights">
        {stories.map(story => (
          <article key={story.url} className="story-card group-card">
            <GroupPhoto story={story} lang={lang} />
            <div className="card-copy">
              <h3 lang={story[lang] ? lang : story.language} dir="auto">
                <Link href={groupStoryPath(lang, story)} prefetch={false}>{story[lang] ?? story.title}</Link>
              </h3>
              <div className="card-credit">
                <span dir="auto">{story.publisher}</span>
                <time dateTime={story.issued}>{shortDate(story.issued, lang)}</time>
              </div>
            </div>
          </article>
        ))}
      </div>
    </aside>
  );
}
