'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import type { Lang } from '@/lib/labels';
import { Icon } from './Icon';

export function LanguageLink({ lang, path }: { lang: Lang; path: string[] }) {
  const params = useSearchParams().toString();
  const other = lang === 'en' ? 'ar' : 'en';
  const alternate = '/' + [other, ...path].join('/') + (params ? '?' + params : '');
  return (
    <Link className="language" href={alternate} hrefLang={other} lang={other}>
      <Icon name="globe" size={16} />
      {other === 'ar' ? 'العربية' : 'English'}
    </Link>
  );
}
