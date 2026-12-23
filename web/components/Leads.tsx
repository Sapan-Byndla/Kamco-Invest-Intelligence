'use client';

import { useCallback, useEffect, useState } from 'react';
import { clock, shortDate, photoAttribution, type Lang } from '@/lib/labels';
import type { Story } from '@/lib/edition';
import { useMotion } from './useMotion';
import { Icon } from './Icon';
import { StoryLink } from './StoryLink';

export function Leads({ stories, lang }: { stories: Story[]; lang: Lang }) {
  const [slide, setSlide] = useState({ index: 0, previous: -1, direction: 1 });
  const en = lang === 'en',
    motion = useMotion(),
    n = stories.length;
  const step = useCallback((direction: number) => {
    if (n > 1) setSlide(({ index }) => ({
      previous: index % n, index: (index + direction + n) % n, direction,
    }));
  }, [n]);
  useEffect(() => {
    if (!motion.running || n < 2) return;
    const timer = window.setTimeout(() => step(1), 3000);
    return () => clearTimeout(timer);
  }, [motion.running, n, slide.index, step]);
  if (!n)
    return (
      <section className="hero blank">
        {en ? 'No lead stories in this edition.' : 'لا تتوفر قصص رئيسية في هذا العدد.'}
      </section>
    );
  return (
    <section
      className="hero"
      aria-roledescription={en ? 'carousel' : 'عرض دوّار'}
      aria-label={en ? 'Top stories' : 'أبرز الأخبار'}
      onMouseEnter={() => motion.setHover(true)}
      onMouseLeave={() => motion.setHover(false)}
      onFocus={() => motion.setFocus(true)}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget)) motion.setFocus(false);
      }}
      onKeyDown={(e) => {
        if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
          e.preventDefault();
          step((e.key === 'ArrowRight' ? 1 : -1) * (en ? 1 : -1));
        }
      }}
    >
      {[slide.previous, slide.index % n].map((i, position) => {
        const s = stories[i];
        if (!s || (position === 0 && i === slide.index % n)) return null;
        const leaving = position === 0;
        return <div key={s.id} inert={leaving} aria-hidden={leaving || undefined}
          className={'hero-panel ' + (slide.previous < 0 ? '' :
            (leaving ? 'slide-out-' : 'slide-in-') + (slide.direction > 0 ? 'forward' : 'back'))}>
      <div
        className="feature-art"
        key={s.id}
        style={s.image ? { backgroundImage: 'url(' + s.image.src + ')' } : undefined}
      />
      <div className="hero-shade" />
      <div className="hero-top">
        <span className="top-tag">
          <i aria-hidden="true" />
          {en ? 'Top stories' : 'أبرز الأخبار'}
        </span>
        {s.image && <span className="art-credit">{photoAttribution(s.image.credit, s.publisher, lang)}</span>}
      </div>
      {s.rate && (
        <div className="rate-graphic">
          <span>{en ? 'Federal funds target range' : 'النطاق المستهدف للفائدة الأميركية'}</span>
          <strong dir="ltr">
            {s.rate.low.toFixed(2)}–{s.rate.high.toFixed(2)}%
          </strong>
        </div>
      )}
      <div className="hero-content" aria-live={motion.running ? 'off' : 'polite'}>
        <p className="hero-kicker">
          {s.region}
          {s.category && <><span> / </span>{s.category}</>}
        </p>
        <h2 lang={s.language} dir="auto">
          <StoryLink story={s} locale={lang}>
            {s.title}
          </StoryLink>
        </h2>
        <StoryLink className="hero-source-link" story={s} locale={lang}>
          {s.hasLocalBody ? (en ? 'Open story' : 'افتح الخبر') : (en ? 'Read at publisher' : 'اقرأ على موقع الناشر')}
          {' '}<Icon name={s.hasLocalBody ? 'arrow' : 'external'} className="directional" size={14} />
        </StoryLink>
      </div>
      <div className="hero-foot">
        <span className="hero-meta">
          {s.publisher}
          <i />{' '}
          <time dateTime={s.issued}>
            {shortDate(s.dateOnly ? s.issued.slice(0, 10) + 'T12:00:00Z' : s.issued, lang)}
            {!s.dateOnly && ' · ' + clock(s.issued, lang)}
          </time>
        </span>
      </div>
      </div>;
      })}
      {n > 1 && (
          <div className="lead-controls">
            <button aria-label={en ? 'Previous story' : 'القصة السابقة'} onClick={() => step(-1)}>
              <Icon name="left" className="directional" />
            </button>
            <button aria-label={en ? 'Next story' : 'القصة التالية'} onClick={() => step(1)}>
              <Icon name="right" className="directional" />
            </button>
          </div>
        )}
    </section>
  );
}
