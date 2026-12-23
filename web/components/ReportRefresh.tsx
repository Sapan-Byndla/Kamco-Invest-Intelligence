'use client';
import { useRouter } from 'next/navigation';
import { useEffect } from 'react';
export function ReportRefresh() {
  const router=useRouter();
  useEffect(()=>{
    const tick=setInterval(()=>{ if (!document.hidden) router.refresh(); },15000);
    return ()=>clearInterval(tick);
  },[router]);
  return null;
}
