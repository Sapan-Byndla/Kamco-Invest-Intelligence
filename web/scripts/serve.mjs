// Run the reader and its once-daily collector together on the local machine.
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const web = fileURLToPath(new URL('../', import.meta.url));
const news = fileURLToPath(new URL('../../news/', import.meta.url));
const defaultPython =
  news + (process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python');
const python = process.env.NEWS_PYTHON || defaultPython;
let worker;
if (process.env.NEWS_WORKER !== 'off') {
  if (!existsSync(new URL('../../rebuild/sources.json', import.meta.url))) {
    console.info('No private source register found. Starting the reader without collection.');
  } else if (existsSync(python)) {
    worker = spawn(python, [news + 'collect.py', '--schedule'], { cwd: news, stdio: 'inherit' });
    worker.on('error', (err) => console.error('News worker:', err.message));
    worker.on('exit', (code) => {
      if (code) console.error('News worker exited:', code);
    });
  } else
    console.error(
      'News worker requires the Python environment in news/.venv. See the project README.',
    );
}
const mode = process.argv[2];
const next = spawn(
  process.execPath,
  [
    web + 'node_modules/next/dist/bin/next',
    mode,
    ...(mode === 'dev' ? ['--webpack'] : []),
    '--hostname',
    '127.0.0.1',
    ...process.argv.slice(3),
  ],
  { cwd: web, stdio: 'inherit' },
);
for (const signal of ['SIGINT', 'SIGTERM'])
  process.on(signal, () => {
    worker?.kill('SIGTERM');
    next.kill(signal);
  });
next.on('exit', (code) => {
  worker?.kill('SIGTERM');
  process.exitCode = code ?? 0;
});
