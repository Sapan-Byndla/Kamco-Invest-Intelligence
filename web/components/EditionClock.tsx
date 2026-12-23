'use client';
import { createContext, useContext, useEffect } from 'react';
import { useRouter } from 'next/navigation';

export const TickerStatus = createContext<{ tickerDate?: string; tickerPending: boolean }>({
  tickerPending: false,
});

// Refresh an open reader at 07:00 Kuwait (04:00 UTC), including after the browser wakes.
export function EditionClock({ date, performanceDate }: { date?: string; performanceDate?: string }) {
  const { tickerDate, tickerPending } = useContext(TickerStatus);
  const router = useRouter();
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    function check() {
      clearTimeout(timer);
      const now = new Date();
      const release = new Date(now);
      release.setUTCHours(4, 0, 0, 0);
      const today = now.toISOString().slice(0, 10);
      // Individual story and PDF readers only track the shared ticker.
      const awaitingEdition = date !== undefined && date !== today;
      const awaitingTicker = tickerDate !== today || tickerPending;
      const awaitingPerformance = performanceDate !== undefined && performanceDate !== today;
      if (now >= release && (awaitingEdition || awaitingTicker || awaitingPerformance)) {
        if (!document.hidden) router.refresh();
        timer = setTimeout(check, 5 * 60_000);
      } else {
        if (release <= now) release.setUTCDate(release.getUTCDate() + 1);
        timer = setTimeout(check, release.getTime() - now.getTime() + 100);
      }
    }
    check();
    document.addEventListener('visibilitychange', check);
    return () => {
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', check);
    };
  }, [date, performanceDate, tickerDate, tickerPending, router]);
  return null;
}
