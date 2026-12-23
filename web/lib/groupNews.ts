import { createHash } from 'node:crypto';
import { cache } from 'react';
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import type { Lang } from './labels';

export const groupCompanies: Record<string, Record<Lang, string>> = {
  kipco: { en: 'KIPCO', ar: 'كيبكو' },
  'burgan-bank': { en: 'Burgan Bank', ar: 'بنك برقان' },
  'burgan-capital': { en: 'Burgan Capital', ar: 'برقان كابيتال' },
  'kamco-invest': { en: 'Kamco Invest', ar: 'كامكو إنفست' },
};

export type GroupStory = {
  url: string;
  title: string;
  language: Lang;
  en?: string;
  ar?: string;
  publisher: string;
  issued: string;
  entities: string[];
  alternateUrls?: string[];
  body?: { en?: string[]; ar?: string[]; source: string; expiresAt: string; author?: string };
  image?: { src: string; width: number; height: number; alt?: string; credit?: string; source?: string; expiresAt?: string };
};
type GroupEdition = { date: string; availableAt: string; stories: GroupStory[] };

export const groupStoryId = (story: Pick<GroupStory, 'url'>) => createHash('sha256').update(story.url).digest('hex').slice(0, 24);
export const groupStoryPath = (lang: Lang, story: GroupStory) => '/' + lang + '/group/' + groupStoryId(story);

export const getGroupEdition = cache(async () => {
  try {
    const editions: GroupEdition[] = JSON.parse(await readFile(resolve('data/group-news.json'), 'utf8'));
    const now = new Date();
    const edition = editions.filter(item => Date.parse(item.availableAt) <= now.getTime()).at(-1);
    if (!edition || !edition.stories.some(story => story.image || story.body)) return edition;
    type Source = { id: string; enabled: boolean; grant_expires_on?: string; permissions: Record<string, string>;
      morning_reader?: { content?: { photo?: boolean; body?: boolean } } };
    const { sources }: { sources: Source[] } = JSON.parse(await readFile(resolve('../rebuild/sources.json'), 'utf8'));
    const day = now.toLocaleDateString('sv-SE', { timeZone: 'Asia/Kuwait' });
    const active = new Map(sources.filter(s => s.enabled && (!s.grant_expires_on || s.grant_expires_on >= day)).map(s => [s.id, s]));
    function granted(id: string | undefined, kind: 'photo' | 'body', fields: string[]) {
      const source = active.get(id ?? '');
      return source?.morning_reader?.content?.[kind] && fields.every(field =>
        ['owner_reported', 'documented'].includes(source.permissions[field]));
    }
    for (const story of edition.stories) {
      if (story.body && !(Date.parse(story.body.expiresAt) > now.getTime() &&
          granted(story.body.source, 'body', ['collect_article', 'store_body', 'display_body']))) delete story.body;
      const image = story.image;
      if (image && !(granted(image.source, 'photo', ['collect_article', 'fetch_photo', 'cache_photo', 'display_photo']) && Date.parse(image.expiresAt ?? '') > now.getTime() &&
          /^\/group-media\/[a-f0-9]{64}\.jpg$/.test(image.src))) delete story.image;
    }
    return edition;
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code !== 'ENOENT') throw err;
  }
});
