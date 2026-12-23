import sectors from './sectors.json';
export { sectors };
export type Lang = 'en' | 'ar';
export const pair = (en: string, ar: string) => ({ en, ar });
export const countries = {
  KW: pair('Kuwait', 'الكويت'),
  SA: pair('Saudi Arabia', 'السعودية'),
  AE: pair('United Arab Emirates', 'الإمارات'),
  QA: pair('Qatar', 'قطر'),
  BH: pair('Bahrain', 'البحرين'),
  OM: pair('Oman', 'عُمان'),
  EG: pair('Egypt', 'مصر'),
  JO: pair('Jordan', 'الأردن'),
  MA: pair('Morocco', 'المغرب'),
  US: pair('USA', 'الولايات المتحدة'),
  GB: pair('UK', 'المملكة المتحدة'),
  CN: pair('China', 'الصين'),
  GL: pair('Global', 'عالمي'),
};
export type Country = keyof typeof countries;
export type Sector = keyof typeof sectors;
// Global remains a story label. Only individual countries are selectable.
export const countryIds = (Object.keys(countries) as Country[]).filter((code) => code !== 'GL');
export const sectorIds = Object.keys(sectors) as Sector[];
// Keep saved sector filter links and snapshots from the first portal readable.
const legacySectorIds: Record<string, Sector> = {
  infrastructure: 'industrials', transport: 'industrials', industry: 'industrials',
  banking: 'banks', property: 'real-estate', capital: 'financial-services',
};
export function resolveSector(value?: string | null): Sector | undefined {
  if (!value) return;
  if (Object.hasOwn(sectors, value)) return value as Sector;
  if (Object.hasOwn(legacySectorIds, value)) return legacySectorIds[value];
}
export const navigation = {
  home: pair('Home', 'الرئيسية'),
  markets: pair('Market News', 'أخبار الأسواق'),
  reports: pair('Reports', 'التقارير'),
  group: pair('Group News', 'أخبار المجموعة'),
};
export const shortDate = (iso: string, lang: Lang, full = false) =>
  new Intl.DateTimeFormat(lang === 'en' ? 'en-GB' : 'ar-KW', {
    timeZone: 'Asia/Kuwait',
    day: 'numeric',
    month: full ? 'long' : 'short',
    ...(full ? ({ weekday: 'long', year: 'numeric' } as const) : {}),
  }).format(new Date(iso));
export const clock = (iso: string, lang: Lang) =>
  new Intl.DateTimeFormat(lang === 'en' ? 'en-GB' : 'ar-KW', {
    timeZone: 'Asia/Kuwait',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).format(new Date(iso));

export function photoAttribution(credit: string, publisher: string, lang: Lang) {
  return credit || (lang === 'en' ? 'Via ' : 'عبر ') + publisher;
}
