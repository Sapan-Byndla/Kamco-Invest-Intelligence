import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { getEdition } from '@/lib/edition';

export const dynamic = 'force-dynamic';
export async function GET(_request: Request, { params }: { params: Promise<{ asset: string }> }) {
  const { asset } = await params;
  if (!/^[a-f0-9]{64}\.(?:jpg|png|webp)$/.test(asset)) return new Response(null, { status: 404 });
  const edition = await getEdition('en');
  if (!edition.archive.some((s) => s.image?.src === '/news-media/' + asset))
    return new Response(null, { status: 404 });
  for (const folder of ['reader-media', 'media']) {
    try {
      const image = await readFile(resolve('data', folder, asset));
      const type = asset.endsWith('.jpg') ? 'jpeg' : asset.split('.').at(-1);
      return new Response(new Uint8Array(image), {
        headers: { 'Content-Type': 'image/' + type, 'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'private, no-store' },
      });
    } catch (err) {
      if ((err as NodeJS.ErrnoException).code !== 'ENOENT') throw err;
    }
  }
  return new Response(null, { status: 404 });
}
