'use client';
import { useEffect, useState } from 'react';

export function useMotion() {
  const [prefersStill, setPrefersStill] = useState(true);
  const [hidden, setHidden] = useState(false);
  const [hover, setHover] = useState(false);
  const [focus, setFocus] = useState(false);
  useEffect(() => {
    const media = window.matchMedia('(prefers-reduced-motion: reduce)');
    const update = () => setPrefersStill(media.matches);
    const visibility = () => setHidden(document.hidden);
    update();
    visibility();
    media.addEventListener('change', update);
    document.addEventListener('visibilitychange', visibility);
    return () => {
      media.removeEventListener('change', update);
      document.removeEventListener('visibilitychange', visibility);
    };
  }, []);
  return {
    running: !prefersStill && !hover && !focus && !hidden,
    setHover,
    setFocus,
  };
}
