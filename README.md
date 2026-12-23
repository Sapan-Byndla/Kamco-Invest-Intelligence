# Kamco Invest Intelligence

A bilingual market intelligence portal that brings financial news, company coverage and research reports into a single morning edition. The interface supports English and right-to-left Arabic.

**Public source edition** · This checkout includes application code, tests and a disabled configuration example. It opens with empty dashboards. Live publisher settings, employee content, brand assets, credentials, research PDFs and model weights stay outside Git.

## Inside the portal

| View | What it does |
| --- | --- |
| **Morning briefing** | Shows five lead stories, a ranked feed, sector activity by country, recent group coverage and a market performance table. |
| **Market News** | Groups duplicate coverage, ranks stories by relevance, materiality, evidence and freshness, and supports country, publisher, sector and date filters. |
| **Group News** | Combines English and Arabic search results with direct publisher checks for KIPCO, Burgan Bank, Burgan Capital and Kamco Invest. Direct sources take priority when coverage overlaps. |
| **Research** | Opens PDFs in the browser and links each summary finding to its source pages. Daily Kuwait and MENA reports have eight structured findings each. |

The shared ticker displays eight GCC benchmarks with their trading dates. An optional development widget can show delayed Kuwait quotes.

## Run the reader

Use Node.js 22.20 or a compatible newer release. From the repository root, run

```sh
cd web
npm ci
npm run dev
```

Open [English](http://127.0.0.1:3000/en) or [العربية](http://127.0.0.1:3000/ar). The server binds to the loopback interface. A fresh clone starts without the collector, a database or API keys. To preview a production build, run `npm run build` and then `npm start` in `web/`.

## How an edition is built

The configured worker starts collection at **06:00 Kuwait time** and releases the edition at **07:00**. Late sources can update after release. The reader loads saved results, so opening a story does not trigger another publisher scrape.

```text
Market feeds ──► Language checks ──► Deduplication ──► Ranking ──┐
Group search ──► Entity matching ──► Publisher selection ───────┤
                                                               ├─► Local edition ──► Next.js
Research PDFs ─► Date and table checks ─► Summaries and quotes ─┘
```

- **Reader** · Next.js App Router, TypeScript, React, Tailwind CSS and PDF.js.
- **Collection** · Python, lxml, Pillow and file-based job locks. News snapshots and permitted media live under `web/data/`.
- **Research** · SQLite stores report metadata and page references. Python reads the Kuwait and MENA tables, checks figures and generates both languages from the same English issue. For narrative reports, a local Qwen model selects numbered passages from the PDF.
- **Language** · CTranslate2 and SentencePiece handle local translation. Headline checks compare financial figures across languages.

## Test the pipelines

The worker targets macOS or Linux with Python 3.12 and curl. From the repository root, run

```sh
python3.12 -m venv news/.venv
news/.venv/bin/python -m pip install -r news/requirements.txt
news/.venv/bin/python -m unittest discover -s news
```

The tests use temporary data, simulated publisher responses and generated PDFs. Three optional replay tests skip when their original Kuwait reports are absent. No live keys are needed.

## Configure a private installation

1. Review [the disabled register example](rebuild/sources.example.json). Supply an authorized local `rebuild/sources.json` with approved endpoints, entity aliases, retention limits and permissions. The example contains no active feeds. Review the separate report collector before enabling scheduled jobs.
2. Install the translation packages with `news/.venv/bin/python news/install_translation.py`. For model-assisted features, provide a compatible llama.cpp server via `KAMCO_LLAMA_SERVER` and place the model at `reference/models/Qwen3-4B-Q4_K_M.gguf`.
3. If using Currents, supply `CURRENTS_API_KEY` to the worker through a server-side secret store. Keep credentials out of client variables and tracked files.
4. With the private register and Python environment in place, the web launcher starts the worker automatically. For separate processes, set `NEWS_WORKER=off` on the web process and run `news/.venv/bin/python news/collect.py --schedule` from the project root.

Keep the installation behind employee access controls. The application does not provide employee authentication. Do not expose a populated reader on the public internet. Publisher access, storage and redistribution rights must be established separately.

## Code map

| Area | Entry points |
| --- | --- |
| Pages and shared UI | [Routes](web/app) · [Components](web/components) |
| News | [Collector](news/collect.py) · [Ranking](news/placement.py) · [Group coverage](news/group_news.py) |
| Markets | [Closing prices](news/market_closes.py) · [Performance tables](news/market_performance.py) |
| Research | [Report worker](news/research_reports.py) · [Kuwait](news/kuwait_daily.py) · [MENA](news/mena_daily.py) |
