import Link from 'next/link';
import type { ComponentProps } from 'react';
import type { Story } from '@/lib/edition';
import type { Lang } from '@/lib/labels';

type Props = Omit<ComponentProps<'a'>, 'href' | 'target' | 'rel' | 'lang'> & {
  story: Story;
  locale: Lang;
};

export function StoryLink({ story, locale, children, ...props }: Props) {
  if (story.hasLocalBody)
    return <Link {...props} prefetch={false} href={`/${locale}/stories/${story.id}`}>{children}</Link>;
  return (
    <a {...props} href={story.url} target="_blank" rel="external noopener noreferrer">
      {children}
      <span className="sr-only">{locale === 'en' ? ' (opens publisher in a new tab)' : ' (يفتح موقع الناشر في علامة تبويب جديدة)'}</span>
    </a>
  );
}
