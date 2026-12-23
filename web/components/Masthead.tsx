'use client';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { navigation, type Lang } from '@/lib/labels';
import { LanguageLink } from './LanguageLink';

export function Masthead({ lang, hasLogo }: { lang: Lang; hasLogo: boolean }) {
  const path = usePathname().split('/').slice(2).filter(Boolean);
  const active = path[0] === 'stories' ? 'markets' : path[0] ?? 'home';
  const en = lang === 'en';
  return (
    <header className="mast">
      <div className="shell mast-inner">
        <Link
          href={'/' + lang}
          className="identity"
          aria-label={en ? 'Kamco Invest Intelligence home' : 'رئيسية كامكو إنفست'}
        >
          {hasLogo
            ? <img src="/brand/kamco-reverse.svg" width="139" height="43" alt="Kamco Invest" />
            : <strong>{en ? 'Kamco Invest' : 'كامكو إنفست'}</strong>}
          <span>{en ? 'Intelligence' : 'المعلومات'}</span>
        </Link>
        <nav aria-label={en ? 'Main navigation' : 'التنقل الرئيسي'}>
          {(Object.keys(navigation) as (keyof typeof navigation)[]).map((k) => (
            <Link
              key={k}
              aria-current={active === k ? 'page' : undefined}
              href={'/' + lang + (k === 'home' ? '' : '/' + k)}
            >
              {navigation[k][lang]}
            </Link>
          ))}
        </nav>
        <LanguageLink lang={lang} path={path} />
      </div>
    </header>
  );
}
