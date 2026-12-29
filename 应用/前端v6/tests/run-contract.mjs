// Compile outside node:test, so compiler workers finish before the suite starts.
// The shared deadline includes native shutdown. A summary alone cannot certify success.
import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { unlinkSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const started = performance.now();
const deadline = started + 45000;
const id = randomUUID();
const script = fileURLToPath(new URL('./contract.test.mjs', import.meta.url));
const bundle = fileURLToPath(new URL('./.contract-' + id + '.mjs', import.meta.url));

function run(phase, args) {
  const start = performance.now();
  const result = spawnSync(process.execPath, args, {
    encoding: 'utf8', windowsHide: true, maxBuffer: 4 * 1024 * 1024,
    timeout: Math.max(1, Math.floor(deadline - start)), killSignal: 'SIGKILL',
  });
  const elapsed = Math.round(performance.now() - start);
  const timeout = result.error?.code === 'ETIMEDOUT';
  const outcome = result.error?.code ?? result.signal ?? '0x' + (result.status >>> 0).toString(16).padStart(8, '0');
  console.error('[contract] %s %s pid=%s outcome=%s elapsed=%dms', process.version, phase, result.pid, outcome, elapsed);
  if (result.stdout) process.stdout.write(result.stdout);
  if (result.stderr) process.stderr.write(result.stderr);
  if (result.error || result.signal || result.status !== 0) {
    process.exitCode = timeout ? 124 : 1;
    return false;
  }
  if (phase === 'test') {
    const stats = key => Number(result.stdout.match(new RegExp('^# ' + key + ' (\\d+)\\s*$', 'm'))?.[1]);
    // Node reports an empty module as one successful file-level test.
    if (!(stats('tests') >= 25 && result.stdout.includes('workbench-contract-suite-complete') && stats('pass') === stats('tests') && stats('fail') === 0)) {
      console.error('Missing or incomplete contract results');
      process.exitCode = 1;
      return false;
    }
  }
  return true;
}

try {
  if (run('compile', ['--jitless', script, '--prepare', id])) {
    // Node 22's built-in Response requires WebAssembly, which --jitless hides.
    // Keep the compile phase unchanged and use the same in-process test isolation.
    const flags = process.versions.node.split('.')[0] === '22'
      ? ['--no-opt', '--experimental-test-isolation=none']
      : ['--jitless', '--test-isolation=none'];
    run('test', [...flags, '--test', '--test-reporter=tap', bundle]);
  }
} finally {
  try { unlinkSync(bundle); } catch (error) { if (error.code !== 'ENOENT') throw error; }
}
