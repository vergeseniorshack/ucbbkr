// Coinbase Exchange public matches for the footprint recorder. One JSON line per event on stdout:
//   ["t", product, trade_id, time_ms, price, size, taker]   taker: "b" taker buy, "s" taker sell
//   ["h", product, last_trade_id, time_ms]                  heartbeat: every trade up to this id is published
//   ["s", status]                                            connection state
// Coinbase reports the resting (maker) order's side; a resting sell means the taker bought.
const products = process.argv.slice(2);
if (!products.length) process.exit(2);
let socket, retry = 1_000, stopped = false;
const say = row => process.stdout.write(JSON.stringify(row) + '\n');

function connect() {
  say(['s', 'connecting']);
  socket = new WebSocket('wss://ws-feed.exchange.coinbase.com');
  socket.addEventListener('open', () => {
    retry = 1_000;
    socket.send(JSON.stringify({type: 'subscribe', product_ids: products, channels: ['matches', 'heartbeat']}));
    say(['s', 'live']);
  });
  socket.addEventListener('message', event => {
    let m;
    try { m = JSON.parse(event.data); } catch { return; }
    if (m.type === 'match' || m.type === 'last_match') {
      const id = Number(m.trade_id), time = Date.parse(m.time), price = Number(m.price), size = Number(m.size);
      if (!Number.isSafeInteger(id) || !Number.isFinite(time) || !(price > 0) || !(size > 0)) return;
      if (m.side !== 'buy' && m.side !== 'sell') return;
      say(['t', m.product_id, id, time, price, size, m.side === 'sell' ? 'b' : 's']);
    } else if (m.type === 'heartbeat') {
      const id = Number(m.last_trade_id), time = Date.parse(m.time);
      if (Number.isSafeInteger(id) && Number.isFinite(time)) say(['h', m.product_id, id, time]);
    } else if (m.type === 'error') {
      say(['s', 'feed_error']);
      socket.close();
    }
  });
  socket.addEventListener('close', () => {
    say(['s', 'disconnected']);
    if (!stopped) setTimeout(connect, retry);
    retry = Math.min(retry * 2, 60_000);
  });
  socket.addEventListener('error', () => socket.close());
}

process.stdin.on('end', () => { stopped = true; socket?.close(); process.exit(0); });
process.stdin.resume();
connect();
