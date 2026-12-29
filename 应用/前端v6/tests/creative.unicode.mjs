// Optional cross-runtime check. Test actual validation including supplementary characters,
// unpaired surrogates and whitespace inside non-empty text, without a browser or clipboard.
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import '../public/creative/description.js';

const limit = 0x110000;
const backend = execFileSync(process.env.WORKBENCH_PYTHON || (process.platform === 'win32' ? 'python' : 'python3'), ['-B', '-c', `
import sys
from creative_copy import _field

def accepted(cp):
    try:
        _field("镜" + chr(cp))
        return 1
    except ValueError:
        return 0

sys.stdout.buffer.write(bytes(accepted(cp) for cp in range(0x110000)))
`], {cwd: new URL('../../协作核心/', import.meta.url), maxBuffer: limit + 1024});
assert.equal(backend.length, limit);
for (let cp = 0; cp < limit; ++cp) {
  let allowed = 1;
  try { CreativeDescription.validateStep('镜' + String.fromCodePoint(cp)); }
  catch { allowed = 0; }
  if (allowed !== backend[cp]) assert.fail('Validation mismatch at U+' + cp.toString(16));
}
console.log('Preview and copy agree on all ' + limit + ' code points.');
