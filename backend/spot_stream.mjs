// Coinbase Exchange public trades and Level 2. Outputs snapshots to the parent.
const PRODUCTS = {'BTC-USD':25, 'ETH-USD':2, 'SOL-USD':.2};
const MINUTE = 60_000;
const books = new Map();
const nextMinute = time => Math.floor(time / MINUTE) * MINUTE + MINUTE;
const positive = value => Number.isFinite(value) && value > 0;

function freshState(time) {
  return {bids:new Map(),asks:new Map(),bookAt:0,heartbeat:0,lastTradeAt:0,tradeId:null,
    start:nextMinute(time),active:null,minutes:[],cvd:0,gaps:0};
}

function applyLevel(side, price, size) {
  const p=Number(price), q=Number(size);
  if (!positive(p) || !Number.isFinite(q) || q<0) return;
  if (q===0) side.delete(p);
  else side.set(p,q);
}

function finalize(state) {
  if (!state.active) return;
  state.cvd += state.active.delta;
  state.minutes.push({...state.active,cvd:state.cvd});
  state.minutes=state.minutes.slice(-60);
  state.active=null;
}

function trade(state,message,bucketSize) {
  const id=Number(message.trade_id), time=Date.parse(message.time), price=Number(message.price), size=Number(message.size);
  if (!Number.isSafeInteger(id) || !positive(time) || !positive(price) || !positive(size)
      || !['buy','sell'].includes(message.side) || (state.tradeId!==null && id<=state.tradeId)) return;
  if (state.tradeId!==null && id!==state.tradeId+1) {
    state.active=null;
    state.minutes=[];
    state.cvd=0;
    state.gaps++;
    state.start=nextMinute(time);
  }
  state.tradeId=id;
  state.lastTradeAt=time;
  if (time<state.start) return;
  const stamp=Math.floor(time/MINUTE)*MINUTE;
  if (state.active && stamp<state.active.stamp) return;
  if (state.active && stamp>state.active.stamp) finalize(state);
  state.active??={stamp,delta:0,buy:0,sell:0,profile:{},first:price,last:price,high:price,low:price,count:0};
  const row=state.active;
  // Coinbase reports the resting order's side. A resting sell means a taker buy.
  const side=message.side==='sell'?'buy':'sell';
  const value=price*size;
  row[side]+=value;
  row.delta=row.buy-row.sell;
  row.last=price;
  row.high=Math.max(row.high,price);
  row.low=Math.min(row.low,price);
  row.count++;
  const bucket=(Math.floor(price/bucketSize)*bucketSize).toFixed(2);
  const bin=row.profile[bucket]??=[0,0];
  bin[0]+=side==='buy'?value:-value;
  bin[1]+=value;
}

function topLevels(levels,ascending) {
  return [...levels].sort((a,b)=>ascending?a[0]-b[0]:b[0]-a[0]).slice(0,12);
}

function view(state,now) {
  const current=state.active;
  let anchor=null;
  let divergence=null;
  const previous={};
  for (let i=2;i<state.minutes.length-2;i++) {
    const row=state.minutes[i];
    const neighbours=state.minutes.slice(i-2,i+3).filter((_,index)=>index!==2);
    const high=neighbours.every(item=>item.high<row.high);
    const low=neighbours.every(item=>item.low>row.low);
    const kind=high?'high':low?'low':null;
    if (!kind) continue;
    const confirmedAt=state.minutes[i+2].stamp+MINUTE;
    anchor={index:i,at:row.stamp,confirmedAt};
    const prior=previous[kind];
    if (prior&&(high?row.high>prior.high&&row.cvd<prior.cvd:row.low<prior.low&&row.cvd>prior.cvd)) {
      divergence={kind,at:row.stamp,confirmedAt};
    }
    previous[kind]=row;
  }
  const profile={};
  for (const row of state.minutes.slice(anchor?.index??-20)) {
    for (const [price,value] of Object.entries(row.profile)) {
      const bin=profile[price]??=[0,0];
      bin[0]+=value[0];
      bin[1]+=value[1];
    }
  }
  const minutes=state.minutes.map(({profile:_,...row})=>row);
  let deltaZ=null;
  if (minutes.length>=21) {
    const history=minutes.slice(-21,-1).map(row=>row.delta);
    const mean=history.reduce((a,b)=>a+b,0)/history.length;
    const sd=Math.sqrt(history.reduce((a,b)=>a+(b-mean)**2,0)/history.length);
    if (sd>0) deltaZ=(minutes.at(-1).delta-mean)/sd;
  }
  return {book:state.bookAt&&now-state.heartbeat<7_000&&now-state.bookAt<30_000?
      {bids:topLevels(state.bids,false),asks:topLevels(state.asks,true),at:state.bookAt}:null,
    at:state.lastTradeAt,heartbeat:state.heartbeat,gaps:state.gaps,minutes,deltaZ,
    active:current?{delta:current.delta,buy:current.buy,sell:current.sell,price:current.last}:null,
    anchor,divergence,
    profile:Object.entries(profile).map(([p,v])=>[Number(p),v[0],v[1]]).sort((a,b)=>b[2]-a[2]).slice(0,24)};
}

let socket;
let status='connecting';
let connectedAt=0;
let attempts=0;
function connect() {
  for (const key of Object.keys(PRODUCTS)) books.set(key,freshState(Date.now()));
  status='connecting';
  connectedAt=Date.now();
  socket=new WebSocket('wss://ws-feed.exchange.coinbase.com');
  socket.addEventListener('open',()=>{
    status='live';
    attempts=0;
    socket.send(JSON.stringify({type:'subscribe',product_ids:Object.keys(PRODUCTS),channels:['matches','level2_batch','heartbeat']}));
  });
  socket.addEventListener('message',event=>{
    let value;
    try {value=JSON.parse(event.data);} catch {return;}
    if (value.type==='error') {status='feed_error';socket.close();return;}
    const book=books.get(value.product_id);
    if (!book) return;
    const now=Date.now();
    if (value.type==='heartbeat') book.heartbeat=now;
    if (value.type==='match') trade(book,value,PRODUCTS[value.product_id]);
    if (value.type==='snapshot') {
      book.bids.clear();book.asks.clear();
      for (const [p,s] of value.bids) applyLevel(book.bids,p,s);
      for (const [p,s] of value.asks) applyLevel(book.asks,p,s);
      book.bookAt=now;
    }
    if (value.type==='l2update'&&book.bookAt) {
      for (const [side,p,s] of value.changes) applyLevel(side==='buy'?book.bids:book.asks,p,s);
      book.bookAt=now;
    }
  });
  socket.addEventListener('error',()=>{status='feed_error';});
  socket.addEventListener('close',()=>{
    status='reconnecting';
    setTimeout(connect,Math.min(30_000,1_000*2**attempts++));
  });
}

connect();
process.stdout.on('error',()=>process.exit(0));
setInterval(()=>{
  const now=Date.now();
  if (status==='live'&&now-connectedAt>15_000&&[...books.values()].every(value=>now-value.heartbeat>10_000)) socket.close();
  const products=Object.fromEntries([...books].map(([key,state])=>[key,view(state,now)]));
  process.stdout.write(JSON.stringify({status,at:now,connected_at:connectedAt,products})+'\n');
},3_000);
