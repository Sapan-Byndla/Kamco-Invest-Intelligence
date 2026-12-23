import 'server-only';
import { DatabaseSync } from 'node:sqlite';
import { existsSync } from 'node:fs';
import { resolve } from 'node:path';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';

const folder = resolve('data/research');
const database = resolve(folder, 'reports.sqlite3');
const worker = resolve('../news/research_reports.py');
const python = process.env.NEWS_PYTHON || resolve('../news/.venv/bin/python');
const execute = promisify(execFile);
export type Report = { id: string; series: number | null; title: string; day: string; language: 'en' | 'ar';
  pdf: string | null; sha: string | null; pages: number | null; error: string | null; };
export type Finding = { page: number; pages?: number[]; lead?: string; text: string; sourceId?: string };
type Published = Report & { findings: string | null; sourceId: string | null; sourceError: string | null };

// Version 3 is bilingual. Both summaries cite one English original from the
// same series and issue date. The Arabic PDF can have different pagination.
const briefJoin = `
  LEFT JOIN reports src ON src.id = CASE WHEN r.series IN (456,457) AND r.language='ar'
    THEN (SELECT e.id FROM series_issues es JOIN reports e ON e.id=es.id
          WHERE es.series=r.series AND e.day=r.day AND e.language='en'
            AND es.visible<=? AND e.available<=? AND e.sha IS NOT NULL
          ORDER BY es.position,e.id DESC LIMIT 1)
    ELSE r.id END
  LEFT JOIN briefs b ON b.sha=src.sha
    AND b.version=CASE WHEN r.series IN (456,457) THEN 3 ELSE 2 END
    AND b.language=CASE WHEN r.series IN (456,457) THEN coalesce(?,r.language) ELSE r.language END`;
function readFindings({ findings, sourceId, sourceError, id }: Published): Finding[] | null {
  if (!findings) return sourceError?.startsWith('Daily summary:') ? [] : null;
  const items = JSON.parse(findings) as Finding[];
  return sourceId && sourceId !== id ? items.map(item => ({ ...item, sourceId })) : items;
}

function withDB<T>(read: (db: DatabaseSync) => T): T | undefined {
  if (!existsSync(database)) return;
  const db = new DatabaseSync(database);
  try {
    db.exec('PRAGMA busy_timeout=5000');
    return read(db);
  } finally { db.close(); }
}
function timestamp() {
  return new Date(Date.now() + 3*3600_000).toISOString().replace('Z','+03:00');
}
export function currentReports(lang: string) {
  return withDB(db => {
    const now = timestamp();
    const rows = db.prepare(`WITH ranked AS (
      SELECT r.*, s.series, row_number() OVER (
        PARTITION BY s.series ORDER BY r.day DESC, (r.language = ?) DESC, s.position, r.id DESC
      ) AS preference FROM series_issues s JOIN reports r ON r.id=s.id
      WHERE s.visible<=? AND r.available<=? AND r.sha IS NOT NULL
    ) SELECT r.*, src.id AS sourceId, src.error AS sourceError, b.findings FROM ranked r
      ${briefJoin}
      WHERE r.preference=1 ORDER BY r.day DESC, (r.language = ?) DESC, r.id DESC`)
      .all(lang,now,now,now,now,lang,lang);
    return (rows as (Published & {series: number})[])
      .map(row => ({ ...row, findings: readFindings(row) }));
  }) ?? [];
}
export type PerformanceRow = {
  key: string; dtd: string; ytd: string; session?: string; page?: number;
  unit?: string; traded?: string; averageTraded?: string;
};
export type DailyPerformance = { id: string; day: string; rows: PerformanceRow[] };

export function marketPerformance(): DailyPerformance | undefined {
  return withDB(db => {
    if (!db.prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name='market_performance'").get()) return;
    const now = timestamp();
    // Only v2 snapshots carry the PDF's original turnover units and amounts.
    const row = db.prepare(`SELECT r.id,p.day,p.payload FROM market_performance p
      JOIN reports r ON r.id=p.report_id AND r.day=p.day AND r.sha=p.sha
      JOIN series_issues s ON s.id=r.id AND s.series=456
      WHERE p.version=2 AND r.language='en' AND s.visible<=? AND r.available<=?
      ORDER BY p.day DESC,s.position,r.id DESC LIMIT 1`).get(now,now);
    if (!row) return;
    return { id: String(row.id), day: String(row.day),
      rows: JSON.parse(String(row.payload)) as PerformanceRow[] };
  });
}
export function emptySeries() {
  return withDB(db => new Set(db.prepare('SELECT series FROM series_checks WHERE empty=1').all().map(row => Number(row.series)))) ?? new Set<number>();
}
export function getReport(id: string, lang?: string) {
  if (!/^(?:\d+|[a-f0-9]{24})$/.test(id)) return;
  return withDB(db => {
    const now = timestamp();
    const report = db.prepare(`WITH issue AS (
      SELECT d.*,s.series FROM reports d LEFT JOIN series_issues s ON s.id=d.id
      WHERE d.id=? AND d.available<=?
    ) SELECT r.*, src.id AS sourceId, src.error AS sourceError, b.findings FROM issue r
      ${briefJoin}`).get(id,now,now,now,lang ?? null) as Published | undefined;
    if (!report) return;
    return { report, findings: readFindings(report) };
  });
}
export function pdfFile(sha: string | null) {
  return sha && /^[a-f0-9]{64}$/.test(sha) ? resolve(folder,'pdf',sha+'.pdf') : undefined;
}
export async function openReport(id: string, lang?: string) {
  const item = getReport(id, lang);
  if (!item) return;
  const file = pdfFile(item.report.sha);
  if (!file || !existsSync(file)) {
    try { await execute(python,[worker,'--document',id],{timeout:95000}); }
    catch { return item; }
    return getReport(id, lang);
  }
  if (!item.findings && item.report.sourceId)
    withDB(db => db.prepare('UPDATE reports SET wanted=2 WHERE id=? AND wanted=0').run(item.report.sourceId));
  return item;
}
