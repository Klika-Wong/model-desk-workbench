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


process.stdout.on('error', () => process.exit(0));
function frame(message) {
  try {
    return process.stdout.write(JSON.stringify(message) + '\n');
  } catch {
    return false;
  }
}
// Each stream has at most one 16 KiB frame awaiting its upstream writer.
const pendingData = new Map();
function sendNext(id, socket) {
  const data = pendingData.get(id);
  if (!data?.length) {
    pendingData.delete(id);
    socket.resume();
    return;
  }
  socket.pause();
  pendingData.set(id, data.subarray(16384));
  frame({ id, data: data.subarray(0, 16384).toString('base64') });
}
server.on('connect', (req, socket, head) => {
  if (!auth || req.headers['proxy-authorization'] !== auth || head.length > 65536 || sockets.size >= 24) {
    socket.end('HTTP/1.1 403 Forbidden\r\nConnection: close\r\nContent-Length: 0\r\n\r\n');
    return;
  }
  const id = ++nextId;
  sockets.set(id, socket);
  if (head.length) pendingData.set(id, head);
  socket.pause();
  socket.on('error', () => socket.destroy());
  socket.on('close', () => { sockets.delete(id); pendingData.delete(id); frame({ id, close: true }); });
  socket.setTimeout(120000, () => socket.destroy());
  socket.on('data', data => { pendingData.set(id, data); sendNext(id, socket); });
  frame({ id, open: req.url });
});
const input = readline.createInterface({ input: process.stdin });
input.on('close', () => process.exit(0));
input.on('line', line => {
  let msg;
  try { msg = JSON.parse(line); } catch { return; }
  if (!msg || typeof msg !== 'object') return;
  if (!auth) {
    if (typeof msg.key !== 'string' || !msg.key) return;
    auth = 'Basic ' + Buffer.from('workbench:' + msg.key).toString('base64');
    server.listen(0, '127.0.0.1', () => frame({ port: server.address().port }));
    return;
  }
  const s = sockets.get(msg.id);
  if (!s) return;
  if (msg.ok) {
    s.write('HTTP/1.1 200 Connection Established\r\n\r\n');
    sendNext(msg.id, s);
  } else if (msg.received) {
    sendNext(msg.id, s);
  } else if (typeof msg.data === 'string') {
    const acknowledge = () => frame({ id: msg.id, drained: true });
    if (s.write(Buffer.from(msg.data, 'base64'))) acknowledge();
    else s.once('drain', acknowledge);
  } else if (msg.end) {
    s.end();
  } else {
    s.destroy();
  }
});
