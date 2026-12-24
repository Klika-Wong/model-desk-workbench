// Keep Node's module loader unmodified. Compile all local TS/TSX dependencies once.
// Bundle the icon barrel to avoid loading the full ESM icon graph in node:test. Keep React singletons external.
import { build, stop } from 'esbuild';
import { randomUUID } from 'node:crypto';
import { writeFile, unlink } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

const cases = new URL('./contract.cases.mjs', import.meta.url);
const prepare = process.argv[2] === '--prepare';
const id = prepare ? process.argv[3] : randomUUID();
if (!/^[a-f0-9-]{36}$/.test(id)) throw new Error('Invalid bundle id');
const bundle = new URL('./.contract-' + id + '.mjs', cases);
const started = performance.now();
try {
  const result = await build({
    entryPoints: [fileURLToPath(cases)], bundle: true, write: false,
    external: ['react', 'react-dom', '@xyflow/react'], metafile: true, platform: 'node', format: 'esm', target: 'es2022',
    jsx: 'automatic', loader: { '.css': 'empty' }, logLevel: 'error',
  });
  if (result.outputFiles.length !== 1) throw new Error('Expected one test module');
  const meta = Object.values(result.metafile.outputs)[0];
  const icons = Object.keys(meta.inputs).filter(name => name.includes('lucide-react/dist/esm/icons/'));
  console.log('Bundled %d icon modules, %d bytes', icons.length, meta.bytes);
  console.log('Contract bundle ready in ' + Math.round(performance.now() - started) + ' ms');
  // The test suite resolves its source fixtures relative to import.meta.url.
  await writeFile(bundle, result.outputFiles[0].contents, { flag: 'wx' });
  if (!prepare) {
    try {
      await import(bundle.href);
    } finally {
      await unlink(bundle);
    }
  }
} finally {
  stop();
}
