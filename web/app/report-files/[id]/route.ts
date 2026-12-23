import { open } from 'node:fs/promises';
import { getReport, openReport, pdfFile } from '@/lib/reports';
export const dynamic = 'force-dynamic';
type Context = { params: Promise<{id: string}> };

async function serve(request: Request, context: Context) {
  const {id} = await context.params;
  let item = getReport(id);
  if (!item) return new Response(null,{status:404});
  async function file() {
    const path = pdfFile(item?.report.sha ?? null);
    return path ? open(path,'r').catch(() => undefined) : undefined;
  }
  let fd = await file();
  if (!fd) { item = await openReport(id); fd = await file(); }
  if (!fd) return new Response(null,{status:503,headers:{'Retry-After':'60'}});
  try {
    const size = (await fd.stat()).size;
    const headers = new Headers({'Content-Type':'application/pdf','Content-Disposition':'inline; filename="kamco-'+id+'.pdf"',
      'Accept-Ranges':'bytes','Cache-Control':'private, no-cache','X-Content-Type-Options':'nosniff','X-Frame-Options':'SAMEORIGIN'});
    const range = request.headers.get('range');
    let first = 0, last = size-1;
    if (range) {
      const match = /^bytes=(\d*)-(\d*)$/.exec(range);
      if (match && (match[1] || match[2])) {
        first = match[1] ? Number(match[1]) : Math.max(0,size-Number(match[2]));
        if (match[1] && match[2]) last = Math.min(last,Number(match[2]));
      } else first = size;
      if (!Number.isSafeInteger(first) || first>last || first>=size)
        return new Response(null,{status:416, headers:{'Content-Range':`bytes */${size}`}});
      headers.set('Content-Range',`bytes ${first}-${last}/${size}`);
    }
    headers.set('Content-Length',String(last-first+1));
    const status = range ? 206 : 200;
    if (request.method==='HEAD') return new Response(null,{status,headers});
    const bytes = new Uint8Array(last-first+1);
    let done=0;
    while (done<bytes.length) {
      const result=await fd.read(bytes,done,bytes.length-done,first+done);
      if (!result.bytesRead) throw new Error('Incomplete cached PDF');
      done+=result.bytesRead;
    }
    return new Response(bytes,{status,headers});
  } finally { await fd.close(); }
}
export {serve as GET, serve as HEAD};
