import { cache } from 'react';
import tickerIndices from './ticker-indices.json';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { countries, resolveSector, sectorIds, sectors, type Lang, type Country, type Sector } from './labels';

type DisplayPhoto = { src: string; credit: string; alt?: string };
type Article = {
  id: string;
  url: string;
  source: string;
  publisher: string;
  markets: string[];
  sector: Sector | null;
  title: string;
  issued: string;
  dateOnly: boolean;
  score?: number;
  language: string;
  rate?: { low: number; high: number };
  image?: DisplayPhoto;
  graphic?: { year: string; values: number[] };
};
export type Story = Omit<Article, 'markets'> & { markets: Country[]; region: string; category: string; hasLocalBody: boolean };
type Snapshot = {
  date: string;
  availableAt: string;
  cutoff: string;
  lead: string[];
  today: string[];
  archive: string[];
  duplicateOf?: Record<string, string>;
  translatedHeadlines?: Record<string, string | null>;
  checks: Record<string, { ok: boolean }>;
};
type Store = { version: number; editions: Snapshot[]; items: Record<string, Article> };

type Policy = { body: boolean; photo: boolean; basis: string };
type Source = { id: string; enabled: boolean; permissions: Record<string, string>; grant_expires_on?: string; morning_reader?: { cache_days: number; content?: Policy } };
type Copy = { source: string; url: string; policy: Policy; image?: Article['image']; author?: string; paragraphs?: string[] };

async function optionalJson<T>(path: string): Promise<T | undefined> {
  try {
    return JSON.parse(await readFile(resolve(path), 'utf8')) as T;
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code !== 'ENOENT') throw err;
  }
}

// React memoizes this only for the current server render, including its metadata.
const load = cache(async () => {
  const [store, copies, translations, register] = await Promise.all([
    optionalJson<Store>('data/news.json'),
    optionalJson<Record<string, Copy>>('data/reader.json'),
    optionalJson<Record<string, {source: string; en?: string; ar?: string}>>('data/translations.json'),
    optionalJson<{ sources: Source[] }>('../rebuild/sources.json'),
  ]);
  if (store && store.version !== 1) throw Error('Unsupported news snapshot');
  const now = new Date();
  const day = now.toLocaleDateString('sv-SE', { timeZone: 'Asia/Kuwait' });
  const sources = new Map((register?.sources ?? []).filter(s => s.enabled && s.morning_reader &&
    (!s.grant_expires_on || s.grant_expires_on >= day)).map(s => [s.id, s]));
  const snap = store?.editions.filter(s => Date.parse(s.availableAt) <= now.getTime()).at(-1);
  return { store, copies, translations, sources, snap, now };
});

function articleView(data: Awaited<ReturnType<typeof load>>, id: string, lang: Lang, full = false) {
  const a = data.store?.items[id];
  const source = a && data.sources.get(a.source);
  const reader = source?.morning_reader;
  if (!a || !reader) return;
  // Older editions can mention retired markets. Keep any other applicable
  // markets, without reclassifying a retired market as Global.
  const markets = a.markets.filter((code): code is Country => Object.hasOwn(countries, code));
  if (!markets.length) return;
  const raw = data.copies?.[id];
  const granted = (fields: string[]) => fields.every(k =>
    ['owner_reported', 'documented'].includes(source?.permissions?.[k] ?? ''));
  const policy = reader.content && {
    ...reader.content,
    body: reader.content.body && granted(['collect_article', 'store_body', 'display_body']),
    photo: reader.content.photo && granted(['collect_article', 'fetch_photo', 'cache_photo', 'display_photo']),
  };
  const unexpired = data.now.getTime() < Date.parse(a.issued) + reader.cache_days * 86_400_000;
  const copy = unexpired && raw?.source === a.source && raw.url === a.url && policy &&
    JSON.stringify(raw.policy) === JSON.stringify(policy) ? raw : undefined;
  const localPhoto = unexpired && policy?.photo ? copy?.image ?? a.image : undefined;
  function localize(text: string) {
    const key = createHash('sha256').update(text).digest('hex');
    const entry = data.translations?.[key];
    return { text: entry?.[lang] ?? text, translated: !!entry?.[lang], language: entry?.[lang] ? lang : entry?.source };
  }
  const publishedTitle = lang !== a.language && data.snap?.translatedHeadlines?.[
    createHash('sha256').update(a.title).digest('hex')
  ];
  const headline = publishedTitle
    ? { text: publishedTitle, translated: true, language: lang }
    : { text: a.title, translated: false, language: a.language };
  const sector = resolveSector(a.sector) ?? null;
  const story: Story = {
    id, score: a.score, source: a.source, publisher: a.publisher, title: headline.text, url: a.url,
    hasLocalBody: Boolean(policy?.body && copy?.paragraphs?.length),
    markets, sector, issued: a.issued, dateOnly: a.dateOnly,
    language: headline.language ?? a.language, rate: a.rate, graphic: a.graphic,
    image: localPhoto && { src: localPhoto.src, credit: localize(localPhoto.credit || '').text, alt: localPhoto.alt && localize(localPhoto.alt).text },
    region: markets.map(m => countries[m][lang]).join(' · '),
    category: sector ? sectors[sector][lang] : '',
  };
  const body = (full && policy?.body ? copy?.paragraphs ?? [] : []).map(localize);
  return { story, paragraphs: body.map(p => p.text), translated: headline.translated || body.some(p => p.translated), author: policy?.body ? copy?.author : undefined };
}

export async function getArticle(lang: Lang, id: string) {
  if (!/^[a-f0-9]{24}$/.test(id)) return;
  const data = await load();
  const canonical = data.snap?.duplicateOf?.[id] ?? id;
  if (!data.snap?.archive.includes(canonical)) return;
  return articleView(data, canonical, lang, true);
}

export async function getEdition(lang: Lang) {
  const data = await load();
  const { snap } = data;
  function resolveItems(ids: string[] = []): Story[] {
    return ids.flatMap(id => {
      const article = articleView(data, id, lang);
      return article ? [article.story] : [];
    });
  }
  function ranked(rows: Story[]) {
    return rows.sort((a, b) => (b.score ?? 0) - (a.score ?? 0) ||
      Date.parse(b.issued) - Date.parse(a.issued) || a.id.localeCompare(b.id));
  }
  const lead = resolveItems(snap?.lead),
    today = ranked(resolveItems(snap?.today));
  const ids = new Set(lead.map((s) => s.id));
  return {
    lead,
    today,
    archive: ranked(resolveItems(snap?.archive)),
    feed: today.filter((s) => !ids.has(s.id)),
    published: snap?.availableAt,
    date: snap?.date,
    partial: snap && Object.values(snap.checks).some((s) => !s.ok),
  };
}
type CloseReport = {
  date: string; source: string; version: number; availableAt?: string; retryUntil?: string | null;
  quotes: { name: string; ar: string; session: string; level: number; change: string;
    carried?: boolean; holiday?: boolean; provider?: string; source?: string; changeBasis?: string; licenseUrl?: string }[];
};
export async function getCloseReport() {
  const reports = await optionalJson<Record<string, CloseReport>>('data/market-closes.json');
  const now = Date.now();
  const report = Object.entries(reports ?? {}).filter(([edition, r]) =>
    (r.version === 2 || r.version === 3) && Date.parse(r.availableAt ?? (edition + 'T07:00:00+03:00')) <= now)
    .sort(([a], [b]) => b.localeCompare(a))[0]?.[1];
  if (!report) return;
  // Older snapshots include extra markets. Apply the same order and labels on every page.
  const quotes = tickerIndices.flatMap(index => {
    const quote = report.quotes.find(q => q.name === index.name);
    return quote ? [{ ...quote, name: index.en, ar: index.ar }] : [];
  });
  return quotes.length ? { ...report, quotes } : undefined;
}
export function sectorBreakdown(stories: Story[], country: Country) {
  const rows = stories.filter((s) => s.markets.includes(country));
  const counts = new Map<Sector, number>();
  for (const { sector } of rows) {
    if (sector) counts.set(sector, (counts.get(sector) ?? 0) + 1);
  }
  return {
    total: rows.length,
    top: [...counts]
      .sort(([a, x], [b, y]) => y - x || sectorIds.indexOf(a) - sectorIds.indexOf(b))
      .slice(0, 3),
  };
}
