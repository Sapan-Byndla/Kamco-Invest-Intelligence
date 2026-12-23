'use client';

import { useEffect, useState } from 'react';
import type { Lang } from '@/lib/labels';
import indices from '@/lib/ticker-indices.json';
import { Icon } from './Icon';

// Only instruments that returned a delayed price in the hosted widget.
// The provider renders and updates the numbers inside its own origin.
const supported = indices.filter(index => index.tradingView);
export const delayedNames = new Set(supported.map(index => index.en));

function widgetUrl(lang: Lang, narrow: boolean) {
  // The fixed widget drops the second symbol when narrow. Use a moving tape there.
  const widget = narrow ? 'ticker-tape' : 'tickers';
  const settings = {
    symbols: supported.map(index => ({ proName: index.tradingView, title: index[lang] })),
    showSymbolLogo: false,
    colorTheme: 'light',
    isTransparent: true,
    displayMode: 'compact',
    width: '100%',
    height: 86,
    utm_medium: 'widget_new',
    utm_campaign: widget,
  };
  return 'https://www.tradingview-widget.com/embed-widget/' + widget +
    '/?locale=' + lang + '#' + encodeURIComponent(JSON.stringify(settings));
}

export function useQuoteTrial(enabled: boolean, lang: Lang) {
  const [requested, setRequested] = useState(false);
  const [narrow, setNarrow] = useState(false);
  const [loaded, setLoaded] = useState('');
  const [failed, setFailed] = useState(false);
  const url = requested ? widgetUrl(lang, narrow) : '';
  const ready = Boolean(url && loaded === url);

  useEffect(() => {
    if (!enabled) return;
    const media = window.matchMedia('(max-width: 660px)');
    const resize = () => setNarrow(media.matches);
    const offline = () => { setFailed(true); setLoaded(''); setRequested(false); };
    resize();
    let start = true;
    try { start = sessionStorage.getItem('kamco.ticker.mode') !== 'closes'; } catch {}
    if (start && !navigator.onLine) offline();
    else setRequested(start);
    media.addEventListener('change', resize);
    window.addEventListener('offline', offline);
    return () => {
      media.removeEventListener('change', resize);
      window.removeEventListener('offline', offline);
    };
  }, [enabled]);

  function fail() {
    setLoaded('');
    setRequested(false);
    setFailed(true);
  }

  useEffect(() => {
    if (!url || ready) return;
    const timer = window.setTimeout(fail, 60000);
    return () => window.clearTimeout(timer);
  }, [url, ready]);

  function toggle() {
    setFailed(false);
    setLoaded('');
    setRequested(!requested);
    try { sessionStorage.setItem('kamco.ticker.mode', requested ? 'closes' : 'delayed'); } catch {}
  }

  const en = lang === 'en';
  const action = failed ? (en ? 'Retry delayed' : 'إعادة المحاولة')
    : requested ? (en ? 'All 8 closes' : 'جميع الإغلاقات')
    : (en ? 'Try delayed' : 'أسعار متأخرة');
  const status = failed ? (en ? 'Delayed feed unavailable' : 'الأسعار المتأخرة غير متاحة')
    : requested && !ready ? (en ? 'Loading TradingView…' : 'جارٍ تحميل TradingView…') : null;

  return {
    ready,
    control: enabled && (
      <>
        {status && <small role="status">{status}</small>}
        <button type="button" className="ticker-mode" onClick={toggle}>{action}</button>
      </>
    ),
    panel: url && (
      <div className={ready ? 'ticker-delayed' : 'ticker-delayed ticker-loading'} aria-hidden={!ready}>
        <div className="ticker-provider" dir={en ? 'ltr' : 'rtl'}>
          <span><Icon name="clock" size={14} />{en ? '15 min delay' : 'تأخير ١٥ دقيقة'}</span>
          <a href="https://www.tradingview.com/" target="_blank" rel="noopener noreferrer">
            TradingView <Icon name="external" size={11} />
          </a>
        </div>
        <iframe key={url} src={url} title={en ? 'Kuwait indices · 15 min delay' : 'مؤشرات الكويت · تأخير ١٥ دقيقة'}
          sandbox="allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox"
          referrerPolicy="no-referrer" tabIndex={ready ? 0 : -1}
          onLoad={() => setLoaded(url)} onError={fail} />
      </div>
    ),
  };
}
