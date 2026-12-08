/**
 * Reusable Strict Pre-Draw Cutoff 100-Trial Backtest & Anatomy Script ("BackTest" Skill)
 * Usage:
 *   node backtest_draw.js --game 535|645|655 [--id 01044] [--trials 100]
 * Defaults to latest draw in dataset and 100 independent roll trials.
 * Strictly zero lookahead: uses ONLY draws[0 .. targetIdx - 1].
 */
const fs = require('fs');
const path = require('path');
const os = require('os');
const { Worker, isMainThread, parentPort, workerData } = require('worker_threads');

const GAMES = {
  '535': { file: 'lotto535.jsonl', name: 'Lotto 5/35', mainCount: 5, mainMax: 35, spMax: 12, gapDenom: 18, spGapDenom: 24, theoryMean: 3895584, theoryMed: 2700213 },
  '645': { file: 'mega645.jsonl',  name: 'Mega 6/45',  mainCount: 6, mainMax: 45, spMax: 0,  gapDenom: 23, spGapDenom: 0,  theoryMean: 8145060, theoryMed: 5645730 },
  '655': { file: 'power655.jsonl', name: 'Power 6/55', mainCount: 6, mainMax: 55, spMax: 0,  gapDenom: 28, spGapDenom: 0,  theoryMean: 28989675, theoryMed: 20094111 }
};

function parseArgs() {
  const args = process.argv.slice(2);
  let game = '535', drawId = null, trials = 100;
  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--game' && args[i + 1]) game = args[++i];
    else if (args[i] === '--id' && args[i + 1]) drawId = args[++i].padStart(5, '0');
    else if (args[i] === '--trials' && args[i + 1]) trials = Math.max(1, parseInt(args[++i], 10));
  }
  if (!GAMES[game]) throw new Error(`Unsupported game: ${game}`);
  return { game, drawId, trials };
}

function rollOnce(wM, wS, mainCount, mainMax, spMax, tMain, tSp, seed) {
  let s = seed >>> 0;
  let tLo = 0, tHi = 0;
  for (const n of tMain) {
    const i = n - 1;
    if (i < 30) tLo |= (1 << i); else tHi |= (1 << (i - 30));
  }
  let totM = 0;
  for (let i = 0; i < mainMax; i++) totM += wM[i];
  let totS = 0;
  if (spMax > 0) for (let i = 0; i < spMax; i++) totS += wS[i];

  let rolls = 0;
  while (true) {
    rolls++;
    if (spMax > 0) {
      s = (s + 0x6D2B79F5) >>> 0;
      let ts = Math.imul(s ^ (s >>> 15), 1 | s);
      ts = (ts + Math.imul(ts ^ (ts >>> 7), 61 | ts)) ^ ts;
      let uS = ((ts ^ (ts >>> 14)) >>> 0) / 4294967296 * totS;
      let pS = spMax - 1;
      for (let i = 0; i < spMax; i++) { uS -= wS[i]; if (uS <= 0) { pS = i; break; } }
      if (pS !== tSp - 1) continue;
    }

    let rem = totM, uLo = 0, uHi = 0, ok = true;
    for (let p = 0; p < mainCount; p++) {
      s = (s + 0x6D2B79F5) >>> 0;
      let t = Math.imul(s ^ (s >>> 15), 1 | s);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      let u = ((t ^ (t >>> 14)) >>> 0) / 4294967296 * rem;
      let ci = mainMax - 1;
      for (let i = 0; i < mainMax; i++) {
        if (i < 30 ? (uLo & (1 << i)) : (uHi & (1 << (i - 30)))) continue;
        u -= wM[i];
        if (u <= 0) { ci = i; break; }
      }
      if (!(ci < 30 ? (tLo & (1 << ci)) : (tHi & (1 << (ci - 30))))) { ok = false; break; }
      if (ci < 30) uLo |= (1 << ci); else uHi |= (1 << (ci - 30));
      rem -= wM[ci];
    }
    if (ok) return rolls;
  }
}

if (!isMainThread) {
  const { mode, trialIndices, w, ws, mainCount, mainMax, spMax, tMain, tSp, idNum } = workerData;
  const out = [];
  for (const k of trialIndices) {
    const seed = ((k + 1) * 2654435761 + idNum * 104729 + (mode === 'new' ? 0xA1B2C3D4 : 0x5E6F7890)) >>> 0;
    out.push(rollOnce(w, ws, mainCount, mainMax, spMax, tMain, tSp, seed));
  }
  parentPort.postMessage({ mode, out });
  process.exit(0);
}

(async () => {
  const { game, drawId, trials } = parseArgs();
  const cfg = GAMES[game];
  const filePath = path.join(__dirname, cfg.file);
  const raw = fs.readFileSync(filePath, 'utf-8').split(/\r?\n/).filter(Boolean);
  const draws = [];
  for (const line of raw) {
    const d = JSON.parse(line);
    const res = d.result || [];
    const needLen = game === '655' ? 7 : (cfg.spMax > 0 ? cfg.mainCount + 1 : cfg.mainCount);
    if (res.length < needLen) continue;
    const main = res.slice(0, cfg.mainCount).map(Number).sort((a, b) => a - b);
    if (new Set(main).size !== cfg.mainCount || main.some(x => x < 1 || x > cfg.mainMax)) continue;
    draws.push({ id: d.id, date: d.date, result: game === '535' ? [...main, Number(res[5])] : (game === '655' ? [...main, Number(res[6])] : main) });
  }
  draws.sort((a, b) => (a.date === b.date ? a.id.localeCompare(b.id) : a.date.localeCompare(b.date)));

  const cutoff = drawId ? draws.findIndex(d => d.id === drawId) : (draws.length - 1);
  if (cutoff <= 30) throw new Error(`Draw not found or insufficient history for ${drawId || 'latest'}`);

  const target = draws[cutoff];
  const tMain = target.result.slice(0, cfg.mainCount);
  const tSp = cfg.spMax > 0 ? target.result[cfg.mainCount] : null;
  const recentStart = Math.max(0, cutoff - 30);

  const mainFreq = new Int32Array(cfg.mainMax + 1);
  const mainRecent = new Int32Array(cfg.mainMax + 1);
  const mainLast = new Int32Array(cfg.mainMax + 1).fill(-1);
  const spFreq = cfg.spMax > 0 ? new Int32Array(cfg.spMax + 1) : null;
  const spRecent = cfg.spMax > 0 ? new Int32Array(cfg.spMax + 1) : null;
  const spLast = cfg.spMax > 0 ? new Int32Array(cfg.spMax + 1).fill(-1) : null;

  for (let i = 0; i < cutoff; i++) {
    for (let j = 0; j < cfg.mainCount; j++) {
      const v = draws[i].result[j];
      mainFreq[v]++; if (i >= recentStart) mainRecent[v]++; mainLast[v] = i;
    }
    if (cfg.spMax > 0) {
      const sv = draws[i].result[cfg.mainCount];
      spFreq[sv]++; if (i >= recentStart) spRecent[sv]++; spLast[sv] = i;
    }
  }

  const maxTot = Math.max(...mainFreq.slice(1), 1);
  const maxRec = Math.max(...mainRecent.slice(1), 1);
  const hs = new Float64Array(cfg.mainMax + 1);
  const gaps = new Int32Array(cfg.mainMax + 1);
  const wNew = new Float64Array(cfg.mainMax);
  const wOld = new Float64Array(cfg.mainMax);

  for (let v = 1; v <= cfg.mainMax; v++) {
    const g = mainLast[v] >= 0 ? (cutoff - 1 - mainLast[v]) : cutoff;
    gaps[v] = g;
    const s = 0.3 * (mainFreq[v] / maxTot) + 0.4 * (mainRecent[v] / maxRec) + 0.3 * (g === 0 ? 0.35 : Math.min(g / cfg.gapDenom, 1));
    hs[v] = s;
    wOld[v - 1] = Math.exp(s * 2.4);
    wNew[v - 1] = 0.88 + 0.20 * s + (g <= 2 ? 0.08 : 0);
  }

  const order = Array.from({ length: cfg.mainMax }, (_, i) => i + 1).sort((a, b) => hs[b] - hs[a]);
  const t1Cut = Math.floor(cfg.mainMax / 3), t2Cut = Math.floor((2 * cfg.mainMax) / 3);

  let wSpNew = null, wSpOld = null;
  if (cfg.spMax > 0) {
    const maxSpTot = Math.max(...spFreq.slice(1), 1);
    const maxSpRec = Math.max(...spRecent.slice(1), 1);
    wSpNew = new Float64Array(cfg.spMax);
    wSpOld = new Float64Array(cfg.spMax);
    for (let s = 1; s <= cfg.spMax; s++) {
      const g = spLast[s] >= 0 ? (cutoff - 1 - spLast[s]) : cutoff;
      const shs = 0.3 * (spFreq[s] / maxSpTot) + 0.4 * (spRecent[s] / maxSpRec) + 0.3 * (g === 0 ? 0.35 : Math.min(g / cfg.spGapDenom, 1));
      wSpOld[s - 1] = Math.exp(shs * 2.2);
      wSpNew[s - 1] = 0.90 + 0.20 * shs;
    }
  }

  const pad2 = n => String(n).padStart(2, '0');
  const fmt = n => Math.round(n).toLocaleString('vi-VN');
  const sum = tMain.reduce((a, b) => a + b, 0);
  const odd = tMain.filter(x => x % 2).length;
  const consec = tMain.filter((x, i) => i > 0 && x - tMain[i - 1] === 1).length;
  const prev1Set = new Set(draws[cutoff - 1].result.slice(0, cfg.mainCount));
  const prev2Set = new Set(draws[cutoff - 2].result.slice(0, cfg.mainCount));

  console.log(`=== BACKTEST ${cfg.name} #${target.id} (${target.date}) | ${trials} independent trials | Cutoff: #${draws[cutoff - 1].id} ===`);
  console.log(`Target: ${tMain.map(pad2).join(' - ')}${tSp !== null ? ' | ĐB ' + pad2(tSp) : ''} | Sum=${sum} | Odd=${odd}/${cfg.mainCount - odd} | ConsecPairs=${consec}`);
  console.log(`Repeat from prev1 (#${draws[cutoff - 1].id}): [${tMain.filter(x => prev1Set.has(x)).map(pad2).join(', ') || 'none'}] | prev2 (#${draws[cutoff - 2].id}): [${tMain.filter(x => prev2Set.has(x)).map(pad2).join(', ') || 'none'}]`);

  const tierCounts = { 'Top1/3': 0, 'Mid1/3': 0, 'Low1/3': 0 };
  for (const n of tMain) {
    const rk = order.indexOf(n) + 1;
    const tier = rk <= t1Cut ? 'Top1/3' : (rk <= t2Cut ? 'Mid1/3' : 'Low1/3');
    tierCounts[tier]++;
    console.log(`  Ball ${pad2(n)}: rank=${rk}/${cfg.mainMax} (${tier}) | gap=${gaps[n]} | all=${mainFreq[n]} | r30=${mainRecent[n]}`);
  }
  console.log(`Tiers covered: Top=${tierCounts['Top1/3']}, Mid=${tierCounts['Mid1/3']}, Low=${tierCounts['Low1/3']} (${Object.values(tierCounts).filter(x => x > 0).length}/3 tiers)`);
  if (tSp !== null) {
    const spGap = cutoff - 1 - spLast[tSp];
    console.log(`  Special ${pad2(tSp)}: gap=${spGap} | all=${spFreq[tSp]} | r30=${spRecent[tSp]} | prevSp=${draws[cutoff - 1].result[cfg.mainCount]}`);
  }

  const nWorkers = Math.min(10, os.cpus().length);
  const idNum = parseInt(target.id, 10) || 1;
  const stats = arr => {
    const s = arr.slice().sort((a, b) => a - b);
    const n = s.length;
    const mean = s.reduce((a, b) => a + b, 0) / n;
    const med = n % 2 === 1 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2;
    return {
      mean: Math.round(mean),
      median: Math.round(med),
      p25: s[Math.floor(n * 0.25)],
      p75: s[Math.floor(n * 0.75)],
      min: s[0],
      max: s[n - 1]
    };
  };

  async function runMode(mode) {
    const buckets = Array.from({ length: nWorkers }, () => []);
    for (let k = 0; k < trials; k++) buckets[k % nWorkers].push(k);
    const res = await Promise.all(buckets.filter(b => b.length).map(b => new Promise((resolve, reject) => {
      const wk = new Worker(__filename, {
        workerData: {
          mode, trialIndices: b,
          w: mode === 'new' ? wNew : wOld,
          ws: mode === 'new' ? wSpNew : wSpOld,
          mainCount: cfg.mainCount, mainMax: cfg.mainMax, spMax: cfg.spMax,
          tMain, tSp, idNum
        }
      });
      wk.on('message', resolve); wk.on('error', reject);
    })));
    return res.flatMap(x => x.out);
  }

  const t0 = Date.now();
  const rNew = await runMode('new');
  const rOld = await runMode('old');
  const sNew = stats(rNew);
  const sOld = stats(rOld);

  console.log(`\nDone ${trials}x2 trials in ${((Date.now() - t0) / 1000).toFixed(1)}s | Theory Uniform Mean=${fmt(cfg.theoryMean)} Median=${fmt(cfg.theoryMed)}`);
  console.log(`Bộ Mới (3-Tầng + Số rơi) : Median=${fmt(sNew.median)} | Mean=${fmt(sNew.mean)} | P25=${fmt(sNew.p25)} | P75=${fmt(sNew.p75)} | Min=${fmt(sNew.min)} | Max=${fmt(sNew.max)}`);
  console.log(`Bộ Cũ  (exp 2.4 co cụm)  : Median=${fmt(sOld.median)} | Mean=${fmt(sOld.mean)} | P25=${fmt(sOld.p25)} | P75=${fmt(sOld.p75)} | Min=${fmt(sOld.min)} | Max=${fmt(sOld.max)}`);
})();
