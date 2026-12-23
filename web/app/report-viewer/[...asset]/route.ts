import { readFile } from 'node:fs/promises';
import { resolve } from 'node:path';
const root = resolve('node_modules/pdfjs-dist');
export async function GET(_request:Request,{params}:{params:Promise<{asset:string[]}>}) {
  const {asset} = await params;
  const name = asset.join('/');
  if (!/^(?:build\/pdf(?:\.worker)?\.min\.mjs|cmaps\/[\w-]+\.bcmap|standard_fonts\/[\w.-]+\.(?:ttf|pfb)|wasm\/[\w.-]+\.(?:wasm|js))$/.test(name))
    return new Response(null,{status:404});
  try {
    const bytes=await readFile(resolve(root,name));
    const type = /\.(mjs|js)$/.test(name)?'application/javascript':name.endsWith('.wasm')?'application/wasm':'application/octet-stream';
    return new Response(new Uint8Array(bytes),{headers:{'Content-Type':type,'Cache-Control':'public, max-age=86400','X-Content-Type-Options':'nosniff'}});
  } catch { return new Response(null,{status:404}); }
}
