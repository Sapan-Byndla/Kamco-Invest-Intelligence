type Name =
  | 'arrow'
  | 'left'
  | 'right'
  | 'pause'
  | 'play'
  | 'globe'
  | 'calendar'
  | 'external'
  | 'down'
  | 'clock'
  | 'chart'
  | 'file'
  | 'sparkle'
  | 'filter';
const paths: Record<Name, React.ReactNode> = {
  sparkle: (
    <path d="M10 4c.8 6.4 2.6 8.2 9 9-6.4.8-8.2 2.6-9 9-.8-6.4-2.6-8.2-9-9 6.4-.8 8.2-2.6 9-9ZM19 1v6m-3-3h6" />
  ),
  arrow: (
    <>
      <path d="M4 12h15m-6-6 6 6-6 6" />
    </>
  ),
  left: <path d="m14.5 6-6 6 6 6" />,
  right: <path d="m9.5 6 6 6-6 6" />,
  pause: (
    <>
      <path d="M8 6v12m8-12v12" strokeWidth="2.8" />
    </>
  ),
  play: <path d="m8 5 10 7-10 7Z" fill="currentColor" stroke="none" />,
  globe: (
    <>
      <circle cx="12" cy="12" r="9" />
      <ellipse cx="12" cy="12" rx="4" ry="9" />
      <path d="M3 12h18" />
    </>
  ),
  calendar: (
    <>
      <rect x="4" y="6" width="16" height="15" rx="2" />
      <path d="M8 3v6m8-6v6M4 11h16" />
    </>
  ),
  external: (
    <>
      <path d="M10 5H5v14h14v-5M12 4h8v8m0-8L10 14" />
    </>
  ),
  down: <path d="m6 9 6 6 6-6" />,
  clock: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 6v6l4 2" />
    </>
  ),
  chart: (
    <>
      <path d="M4 4v16h17M8 15l4-6 4 3 4-7" />
    </>
  ),
  file: (
    <>
      <path d="M5 3h9l5 5v13H5zM14 3v6h5M8 13h8m-8 4h6" />
    </>
  ),
  filter: (
    <>
      <path d="M3 7h18M6 12h12m-9 5h6" />
    </>
  ),
};
export function Icon({
  name,
  size = 18,
  className = '',
}: {
  name: Name;
  size?: number;
  className?: string;
}) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      {paths[name]}
    </svg>
  );
}
