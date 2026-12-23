'use client';
import { useEffect, useLayoutEffect, useRef } from 'react';
import { shortDate, type Lang } from '@/lib/labels';
import { useMotion } from './useMotion';
import { Icon } from './Icon';
import { delayedNames, useQuoteTrial } from './DelayedQuotes';

type Tile = {
  name: string;
  ar: string;
  session: string;
  level: number;
  change: string;
  carried?: boolean;
  holiday?: boolean;
  provider?: string;
  source?: string;
  licenseUrl?: string;
  changeBasis?: string;
};
export function Ticker({ lang, quotes: closes, source, trial = false }: {
  lang: Lang; quotes: Tile[]; source: string; trial?: boolean;
}) {
  const delayed = useQuoteTrial(trial, lang);
  const quotes = delayed.ready ? closes.filter(q => !delayedNames.has(q.name)) : closes;
  const en = lang === 'en';
  const motion = useMotion();
  const viewport = useRef<HTMLDivElement>(null);
  const group = useRef<HTMLDivElement>(null);
  // The shared layout survives internal navigation. A language switch or a full
  // reload can replace it, so save the position within one copy of the ribbon.
  useLayoutEffect(() => {
    const el = viewport.current, first = group.current;
    if (!el || !first) return;
    const key = 'kamco.ticker.position';
    try {
      const fraction = Number(sessionStorage.getItem(key));
      if (fraction > 0 && fraction < 1) el.scrollLeft = first.offsetWidth * fraction;
    } catch { /* Storage can be disabled in a private window. */ }
    function save() {
      if (!el || !first?.offsetWidth) return;
      try {
        sessionStorage.setItem(key, String((el.scrollLeft % first.offsetWidth) / first.offsetWidth));
      } catch { /* Regular navigation still keeps the same ticker. */ }
    }
    window.addEventListener('pagehide', save);
    return () => {
      save();
      window.removeEventListener('pagehide', save);
    };
  }, [delayed.ready]);
  useEffect(() => {
    if (!motion.running || !quotes.length) return;
    const el = viewport.current,
      first = group.current;
    if (!el || !first) return;
    let frame = 0,
      last = 0,
      fractional = 0;
    function tick(time: number) {
      if (el && first && last) {
        fractional += Math.min(time - last, 80) * 0.027;
        const move = Math.floor(fractional);
        if (move) {
          el.scrollLeft = (el.scrollLeft + move) % first.offsetWidth;
          fractional -= move;
        }
      }
      last = time;
      frame = requestAnimationFrame(tick);
    }
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [motion.running, quotes.length]);
  function step(dir: number) {
    const el = viewport.current,
      first = group.current;
    if (!el || !first) return;
    const width = first.firstElementChild?.getBoundingClientRect().width ?? 210;
    el.scrollLeft =
      (((el.scrollLeft + dir * width) % first.offsetWidth) + first.offsetWidth) % first.offsetWidth;
  }
  const sameSession = quotes.length > 0 && quotes.every(q => q.session === quotes[0].session);
  const label = en ? 'Previous session closes' : 'إغلاقات الجلسة السابقة';
  return (
    <section
      className="ticker"
      aria-label={delayed.ready ? (en ? 'Delayed quotes and previous closes' : 'أسعار متأخرة وإغلاقات سابقة') : label}
      onMouseEnter={() => motion.setHover(true)}
      onMouseLeave={() => motion.setHover(false)}
      onFocus={() => motion.setFocus(true)}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget)) motion.setFocus(false);
      }}
    >
      <div className={delayed.ready ? 'shell ticker-inner ticker-mixed' : 'shell ticker-inner'} dir="ltr">
        {delayed.panel}
        <div className="ticker-label" dir={en ? 'ltr' : 'rtl'}>
          <span className="ticker-signal">
            <Icon name="chart" size={21} />
          </span>
          <span>
            {en ? 'Closing prices' : 'أسعار الإغلاق'}
            <small>{sameSession ? shortDate(quotes[0].session + 'T12:00:00Z', lang) : (en ? 'By trading date' : 'حسب تاريخ التداول')}</small>
            {delayed.control}
          </span>
        </div>

        <div
          className="ticker-window"
          dir="ltr"
          ref={viewport}
          tabIndex={0}
          role="group"
          aria-label={label}
          onPointerDown={() => motion.setHover(true)}
          onPointerUp={(e) => motion.setHover(e.pointerType === 'mouse')}
          onPointerCancel={() => motion.setHover(false)}
          onKeyDown={(e) => {
            if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
              e.preventDefault();
              step(e.key === 'ArrowRight' ? 1 : -1);
            }
          }}
        >
          <div className="quote-track">
            {[0, 1, 2].map((copy) => (
              <div
                className="quote-set"
                ref={copy === 0 ? group : undefined}
                key={copy}
                aria-hidden={copy ? true : undefined}
              >
                {quotes.map((q) => {
                  const change = Number(q.change);
                  const rounded = (q.changeBasis === 'reported' || !q.changeBasis) &&
                    (q.change.split('.')[1]?.length ?? 0) < 2;
                  const info = [q.provider ?? 'Kamco Invest',
                    q.holiday && (en ? 'Last session before the exchange holiday' : 'آخر جلسة قبل عطلة البورصة'),
                    q.carried && (en ? 'Last verified close' : 'آخر إغلاق موثّق'),
                    rounded && (en ? 'Rounded by source' : 'نسبة مقربة بحسب المصدر')].filter(Boolean).join(' · ');
                  return (
                    <div className="quote" title={info} key={q.name} dir={en ? 'ltr' : 'rtl'}>
                      <div className="quote-head">
                        <strong><a href={q.source ?? source} target="_blank" rel="noopener noreferrer" tabIndex={copy ? -1 : 0} aria-label={(en ? q.name : q.ar) + " · " + info}>{en ? q.name : q.ar}</a></strong>
                        {(!sameSession || q.carried || q.holiday) && <small>
                          {shortDate(q.session + 'T12:00:00Z', lang)}
                          {q.holiday && (en ? ' · Holiday' : ' · عطلة')}
                        </small>}
                      </div>
                      <div className="quote-value">
                        <b dir="ltr">
                          {q.level.toLocaleString('en-US', {
                            minimumFractionDigits: 2,
                            maximumFractionDigits: 2,
                          })}
                        </b>
                        <span
                          dir="ltr"
                          className={
                            change < 0 ? 'negative' : change > 0 ? 'positive' : 'flat'
                          }
                        >
                          {rounded ? '≈' : ''}{change > 0 ? '+' : ''}{change.toFixed(2).replace('-', '−')}%
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
