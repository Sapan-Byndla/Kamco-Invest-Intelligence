import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { getGroupEdition } from '@/lib/groupNews';

export const dynamic = 'force-dynamic';
export async function GET(_request: Request, { params }: { params: Promise<{ asset: string }> }) {
  const { asset } = await params;
  if (!/^[a-f0-9]{64}\.jpg$/.test(asset)) return new Response(null, { status: 404 });
  const edition = await getGroupEdition();
  if (!edition?.stories.some(story => story.image?.src === '/group-media/' + asset))
    return new Response(null, { status: 404 });
  try {
    const bytes = await readFile(resolve('data/group-media', asset));
    return new Response(new Uint8Array(bytes), { headers: {
      'Content-Type': 'image/jpeg', 'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
    } });
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code === 'ENOENT') return new Response(null, { status: 404 });
    throw err;
  }
}
