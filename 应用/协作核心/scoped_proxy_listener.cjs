// Runs with the project's AppContainer identity. The desktop validates each destination.
'use strict';
const http = require('node:http');
const readline = require('node:readline');
const sockets = new Map();
const server = http.createServer({ maxHeaderSize: 4096 }, (_, res) => {
  res.writeHead(405, { Connection: 'close' }).end();
});
server.maxConnections = 32;
server.headersTimeout = 10000;
let nextId = 0;
let auth;

function frame(message) {
  return process.stdout.write(JSON.stringify(message) + '\n');
}
server.on('connect', (req, socket, head) => {
  if (!auth || req.headers['proxy-authorization'] !== auth || head.length || sockets.size >= 24) {
    socket.end('HTTP/1.1 403 Forbidden\r\nConnection: close\r\nContent-Length: 0\r\n\r\n');
    return;
  }
  const id = ++nextId;
  sockets.set(id, socket);
  socket.pause();
  socket.on('error', () => socket.destroy());
  socket.on('close', () => { sockets.delete(id); frame({ id, close: true }); });
  socket.setTimeout(120000, () => socket.destroy());
  socket.on('data', data => {
    let drained = true;
    for (let pos = 0; pos < data.length; pos += 16384) {
      if (!frame({ id, data: data.subarray(pos, pos + 16384).toString('base64') })) drained = false;
    }
    if (!drained) { socket.pause(); process.stdout.once('drain', () => socket.resume()); }
  });
  frame({ id, open: req.url });
});
const input = readline.createInterface({ input: process.stdin });
input.on('close', () => process.exit(0));
input.on('line', line => {
  const msg = JSON.parse(line);
  if (!auth) {
    auth = 'Basic ' + Buffer.from('workbench:' + msg.key).toString('base64');
    server.listen(0, '127.0.0.1', () => frame({ port: server.address().port }));
    return;
  }
  const s = sockets.get(msg.id);
  if (!s) return;
  if (msg.ok) { s.write('HTTP/1.1 200 Connection Established\r\n\r\n'); s.resume(); }
  else if (msg.data && s.writableLength < 2 * 1024 * 1024) s.write(Buffer.from(msg.data, 'base64'));
  else if (msg.end) s.end();
  else s.destroy();
});
