'use client';
import { useEffect, useRef, useState } from 'react';
import type { PDFDocumentProxy, RenderTask } from 'pdfjs-dist';
import type { Lang } from '@/lib/labels';
import { Icon } from './Icon';

export function ReportViewer({id,pages,title,lang}:{id:string;pages:number;title:string;lang:Lang}) {
  const en=lang==='en';
  const holder=useRef<HTMLDivElement>(null);
  const [pdf,setPdf]=useState<PDFDocumentProxy>();
  const [number,setNumber]=useState(1);
  const [width,setWidth]=useState(0);
  const [failed,setFailed]=useState(false);
  const [pageText,setPageText]=useState('');
  const [drawn,setDrawn]=useState(0);
  useEffect(()=>{
    let active=true;
    let task: ReturnType<typeof import('pdfjs-dist').getDocument> | undefined;
    const entry='/report-viewer/build/pdf.min.mjs';
    async function load(){
      const lib: typeof import('pdfjs-dist')=await import(/* webpackIgnore: true */ entry);
      if (!active) return;
      lib.GlobalWorkerOptions.workerSrc='/report-viewer/build/pdf.worker.min.mjs';
      task=lib.getDocument({url:'/report-files/'+id,cMapUrl:'/report-viewer/cmaps/',cMapPacked:true,
        standardFontDataUrl:'/report-viewer/standard_fonts/',wasmUrl:'/report-viewer/wasm/',isEvalSupported:false});
      const document=await task.promise;
      if (active) setPdf(document);
    }
    load().catch(()=>{if(active) setFailed(true);});
    return ()=>{active=false; void task?.destroy();};
  },[id]);
  useEffect(()=>{
    const host=holder.current;
    if (!host) return;
    const observer=new ResizeObserver(()=>setWidth(host.clientWidth));
    observer.observe(host);
    return ()=>observer.disconnect();
  },[]);
  useEffect(()=>{
    function jump(){
      const match=/^#pdf-page-(\d+)$/.exec(window.location.hash);
      if(match) {
        setNumber(Math.max(1,Math.min(pages,Number(match[1]))));
        window.document.getElementById('report-document')?.scrollIntoView();
      }
    }
    jump();
    window.addEventListener('hashchange',jump);
    return ()=>window.removeEventListener('hashchange',jump);
  },[pages]);
  useEffect(()=>{
    if(!pdf || width<1) return;
    const document=pdf;
    let active=true;
    let job:RenderTask|undefined;
    async function draw(){
      const page=await document.getPage(number);
      if(!active) return;
      const natural=page.getViewport({scale:1});
      const scale=width/natural.width;
      const viewport=page.getViewport({scale:scale*Math.min(window.devicePixelRatio||1,2)});
      const canvas=window.document.createElement('canvas');
      canvas.width=Math.ceil(viewport.width); canvas.height=Math.ceil(viewport.height);
      canvas.style.width='100%'; canvas.style.height='auto';
      canvas.setAttribute('aria-hidden','true');
      job=page.render({canvas,viewport});
      await job.promise;
      if(!active) return;
      holder.current?.replaceChildren(canvas);
      setDrawn(number);
      const content=await page.getTextContent();
      if(active) setPageText(content.items.map(i=>'str' in i?i.str:'').join(' '));
    }
    draw().catch(()=>{if(active)setFailed(true);});
    return ()=>{active=false;job?.cancel();};
  },[pdf,number,width]);
  const count=pdf?.numPages??pages;
  return <section className="report-viewer" id="report-document" aria-label={title}>
    <div className="pdf-toolbar" id={'pdf-page-'+number}>
      <button aria-label={en?'Previous page':'الصفحة السابقة'} disabled={number<=1} onClick={()=>setNumber(number-1)}><Icon name="left" className="directional"/></button>
      <span aria-live="polite">{en?'Page':'صفحة'} {number} / {count}</span>
      <button aria-label={en?'Next page':'الصفحة التالية'} disabled={number>=count} onClick={()=>setNumber(number+1)}><Icon name="right" className="directional"/></button>
    </div>
    {failed ? <iframe title={title} src={'/report-files/'+id+'#page='+number}/> : <>
      {!drawn && <p className="pdf-loading">{en?'Loading report…':'جارٍ تحميل التقرير…'}</p>}
      <div className="pdf-paper" ref={holder} aria-busy={drawn!==number}/>
      <span className="sr-only" dir="auto">{pageText}</span>
    </>}
  </section>;
}
