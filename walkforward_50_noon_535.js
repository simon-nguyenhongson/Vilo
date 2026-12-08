/**
 * Strict Walk-Forward Cutoff Backtest on the 50 Most Recent NOON (13:00) Draws
 * of Lotto 5/35 (#00943..#01041, odd/first draw of each 2-draw day),
 * plus Noon Today (2026-12-02 13:00, #01043) Roll-to-Pick at empirical Median & Mean.
 */
const fs = require('fs');
const path = require('path');
const os = require('os');
const { Worker, isMainThread, parentPort, workerData } = require('worker_threads');

const pad2 = n => String(n).padStart(2, '0');
const fmtInt = n => Math.round(n).toLocaleString('vi-VN');

function makeRng(seed) {
  let s = seed >>> 0;
  return function () {
    s = (s + 0x6D2B79F5) >>> 0;
    let t = Math.imul(s ^ (s >>> 15), 1 | s);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function computeCutoffWeights(draws, cutoffIdx) {
  const mainCount = 5, mainMax = 35, spMax = 12;
  const recentStart = Math.max(0, cutoffIdx - 30);
  const mainFreq = new Int32Array(mainMax + 1);
  const mainRecent = new Int32Array(mainMax + 1);
  const mainLast = new Int32Array(mainMax + 1).fill(-1);

  const spFreq = new Int32Array(spMax + 1);
  const spRecent = new Int32Array(spMax + 1);
  const spLast = new Int32Array(spMax + 1).fill(-1);

  for (let i = 0; i < cutoffIdx; i++) {
    const res = draws[i].result;
    for (let j = 0; j < mainCount; j++) {
      const v = res[j];
      mainFreq[v]++;
      if (i >= recentStart) mainRecent[v]++;
      mainLast[v] = i;
    }
    const sv = res[mainCount];
    spFreq[sv]++;
    if (i >= recentStart) spRecent[sv]++;
    spLast[sv] = i;
  }

  let maxTotalMain = 1, maxRecentMain = 1;
  for (let v = 1; v <= mainMax; v++) {
    if (mainFreq[v] > maxTotalMain) maxTotalMain = mainFreq[v];
    if (mainRecent[v] > maxRecentMain) maxRecentMain = mainRecent[v];
  }

  const gapDenom = Math.max(15, Math.round(mainMax / 2));
  const hybridScores = new Float64Array(mainMax + 1);
  const gaps = new Int32Array(mainMax + 1);
  const wOldMain = new Float64Array(mainMax);
  const wNewMain = new Float64Array(mainMax);

  for (let v = 1; v <= mainMax; v++) {
    const gap = mainLast[v] >= 0 ? (cutoffIdx - 1 - mainLast[v]) : cutoffIdx;
    gaps[v] = gap;
    const freqScore = mainFreq[v] / maxTotalMain;
    const recentScore = mainRecent[v] / maxRecentMain;
    const gapScore = gap === 0 ? 0.35 : Math.min(gap / gapDenom, 1.0);
    const hs = freqScore * 0.30 + recentScore * 0.40 + gapScore * 0.30;
    hybridScores[v] = hs;

    wOldMain[v - 1] = Math.exp(hs * 2.4);
    const inPrev3 = gap <= 2 ? 1.0 : 0.0;
    wNewMain[v - 1] = 0.88 + 0.20 * hs + 0.08 * inPrev3;
  }

  const order = Array.from({ length: mainMax }, (_, i) => i + 1).sort((a, b) => hybridScores[b] - hybridScores[a]);
  const tierByNum = new Int32Array(mainMax + 1);
  const t1 = Math.floor(mainMax / 3);
  const t2 = Math.floor((2 * mainMax) / 3);
  order.forEach((num, idx) => {
    tierByNum[num] = idx < t1 ? 1 : (idx < t2 ? 2 : 3);
  });

  let maxTotSp = 1, maxRecSp = 1;
  for (let s = 1; s <= spMax; s++) {
    if (spFreq[s] > maxTotSp) maxTotSp = spFreq[s];
    if (spRecent[s] > maxRecSp) maxRecSp = spRecent[s];
  }
  const wOldSp = new Float64Array(spMax);
  const wNewSp = new Float64Array(spMax);
  for (let s = 1; s <= spMax; s++) {
    const gap = spLast[s] >= 0 ? (cutoffIdx - 1 - spLast[s]) : cutoffIdx;
    const fs = spFreq[s] / maxTotSp;
    const rs = spRecent[s] / maxRecSp;
    const gs = gap === 0 ? 0.35 : Math.min(gap / (spMax * 2), 1.0);
    const shs = fs * 0.30 + rs * 0.40 + gs * 0.30;
    wOldSp[s - 1] = Math.exp(shs * 2.2);
    wNewSp[s - 1] = 0.90 + 0.20 * shs;
  }

  return { wOldMain, wNewMain, wOldSp, wNewSp, hybridScores, gaps, tierByNum, order };
}

function rollUntilJackpot(wMain, wSp, targetMainArr, targetSp, seed) {
  const mainCount = 5, mainMax = 35, spMax = 12;
  let s = seed >>> 0;
  let tLo = 0, tHi = 0;
  for (const num of targetMainArr) {
    const idx = num - 1;
    if (idx < 30) tLo |= (1 << idx);
    else tHi |= (1 << (idx - 30));
  }

  let totalMainW = 0;
  for (let i = 0; i < mainMax; i++) totalMainW += wMain[i];
  let totalSpW = 0;
  for (let i = 0; i < spMax; i++) totalSpW += wSp[i];
  const targetSpIdx = targetSp - 1;

  let rolls = 0;
  while (true) {
    rolls++;

    s = (s + 0x6D2B79F5) >>> 0;
    let ts = Math.imul(s ^ (s >>> 15), 1 | s);
    ts = (ts + Math.imul(ts ^ (ts >>> 7), 61 | ts)) ^ ts;
    let uSp = ((ts ^ (ts >>> 14)) >>> 0) / 4294967296 * totalSpW;
    let pickedSp = spMax - 1;
    for (let i = 0; i < spMax; i++) {
      uSp -= wSp[i];
      if (uSp <= 0) { pickedSp = i; break; }
    }
    if (pickedSp !== targetSpIdx) continue;

    let remW = totalMainW;
    let usedLo = 0, usedHi = 0;
    let allMatch = true;

    for (let p = 0; p < mainCount; p++) {
      s = (s + 0x6D2B79F5) >>> 0;
      let t = Math.imul(s ^ (s >>> 15), 1 | s);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      let u = ((t ^ (t >>> 14)) >>> 0) / 4294967296 * remW;

      let chosenIdx = -1;
      for (let i = 0; i < mainMax; i++) {
        const isUsed = i < 30 ? (usedLo & (1 << i)) : (usedHi & (1 << (i - 30)));
        if (isUsed) continue;
        u -= wMain[i];
        if (u <= 0) { chosenIdx = i; break; }
      }
      if (chosenIdx < 0) {
        for (let i = mainMax - 1; i >= 0; i--) {
          const isUsed = i < 30 ? (usedLo & (1 << i)) : (usedHi & (1 << (i - 30)));
          if (!isUsed) { chosenIdx = i; break; }
        }
      }

      const inTarget = chosenIdx < 30 ? (tLo & (1 << chosenIdx)) : (tHi & (1 << (chosenIdx - 30)));
      if (!inTarget) {
        allMatch = false;
        break;
      }

      if (chosenIdx < 30) usedLo |= (1 << chosenIdx);
      else usedHi |= (1 << (chosenIdx - 30));
      remW -= wMain[chosenIdx];
    }

    if (allMatch) return rolls;
  }
}

if (!isMainThread) {
  const { tasks, draws } = workerData;
  const out = [];
  for (const task of tasks) {
    const { drawIdx, seedBase } = task;
    const draw = draws[drawIdx];
    const targetMain = draw.result.slice(0, 5);
    const targetSp = draw.result[5];
    const cw = computeCutoffWeights(draws, drawIdx);

    const rollsNew = rollUntilJackpot(cw.wNewMain, cw.wNewSp, targetMain, targetSp, seedBase ^ 0x1300A5);
    const rollsOld = rollUntilJackpot(cw.wOldMain, cw.wOldSp, targetMain, targetSp, seedBase ^ 0x13005A);

    const tiersHit = new Set(targetMain.map(n => cw.tierByNum[n])).size;
    const prev3Hits = targetMain.filter(n => cw.gaps[n] <= 2).length;
    const prevNoonSet = new Set(draws[drawIdx - 2].result.slice(0, 5));
    const prevNoonHits = targetMain.filter(n => prevNoonSet.has(n)).length;

    out.push({
      drawIdx,
      id: draw.id,
      date: draw.date,
      main: targetMain,
      sp: targetSp,
      rollsNew,
      rollsOld,
      tiersHit,
      prev3Hits,
      prevNoonHits
    });
  }
  parentPort.postMessage(out);
  process.exit(0);
}

function loadNoonIndices(draws) {
  const byDate = new Map();
  draws.forEach((d, idx) => {
    if (!byDate.has(d.date)) byDate.set(d.date, []);
    byDate.get(d.date).push(idx);
  });
  const noon = [];
  for (const [, idxs] of Array.from(byDate.entries()).sort((a, b) => a[0].localeCompare(b[0]))) {
    if (idxs.length === 2) noon.push(idxs[0]);
  }
  return noon;
}

function calcStats(arr) {
  const s = arr.slice().sort((a, b) => a - b);
  const n = s.length;
  const mean = s.reduce((a, b) => a + b, 0) / n;
  const median = n % 2 === 1 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2;
  return {
    mean: Math.round(mean),
    median: Math.round(median),
    p25: s[Math.floor(n * 0.25)],
    p75: s[Math.floor(n * 0.75)],
    min: s[0],
    max: s[n - 1]
  };
}

function rollForwardNoonToday(draws, milestone1, milestone2, seed) {
  const cw = computeCutoffWeights(draws, draws.length);
  const rng = makeRng(seed);
  const wMain = cw.wNewMain;
  const wSp = cw.wNewSp;
  const prevNoonSet = new Set(draws[draws.length - 2].result.slice(0, 5)); // #01041 (yesterday noon)

  let totalMainW = 0;
  for (let i = 0; i < 35; i++) totalMainW += wMain[i];
  let totalSpW = 0;
  for (let i = 0; i < 12; i++) totalSpW += wSp[i];

  function drawOneTicket() {
    let uSp = rng() * totalSpW;
    let sp = 12;
    for (let i = 0; i < 12; i++) {
      uSp -= wSp[i];
      if (uSp <= 0) { sp = i + 1; break; }
    }
    let remW = totalMainW;
    let usedLo = 0, usedHi = 0;
    const main = [];
    for (let p = 0; p < 5; p++) {
      let u = rng() * remW;
      let chosenIdx = -1;
      for (let i = 0; i < 35; i++) {
        const isUsed = i < 30 ? (usedLo & (1 << i)) : (usedHi & (1 << (i - 30)));
        if (isUsed) continue;
        u -= wMain[i];
        if (u <= 0) { chosenIdx = i; break; }
      }
      if (chosenIdx < 0) {
        for (let i = 34; i >= 0; i--) {
          const isUsed = i < 30 ? (usedLo & (1 << i)) : (usedHi & (1 << (i - 30)));
          if (!isUsed) { chosenIdx = i; break; }
        }
      }
      if (chosenIdx < 30) usedLo |= (1 << chosenIdx);
      else usedHi |= (1 << (chosenIdx - 30));
      remW -= wMain[chosenIdx];
      main.push(chosenIdx + 1);
    }
    main.sort((a, b) => a - b);
    return { main, sp };
  }

  function passesNoonFilter(tk, prevTicket) {
    const prev3Count = tk.main.filter(n => cw.gaps[n] <= 2).length;
    const prevNoonCount = tk.main.filter(n => prevNoonSet.has(n)).length;
    if (prev3Count < 1 || prevNoonCount < 1) return false;
    const tierSet = new Set(tk.main.map(n => cw.tierByNum[n]));
    if (tierSet.size < 3) return false;
    if (tk.main.filter(n => n > 25).length < 1) return false;
    if (prevTicket) {
      const s1 = new Set(prevTicket.main);
      if (tk.main.some(n => s1.has(n))) return false;
      if (tk.sp === prevTicket.sp) return false;
    }
    return true;
  }

  const loTarget = Math.min(milestone1, milestone2);
  const hiTarget = Math.max(milestone1, milestone2);
  let ticket1 = null, ticket2 = null, r = 0;
  while (!ticket2) {
    r++;
    const tk = drawOneTicket();
    if (!ticket1 && r >= loTarget && passesNoonFilter(tk, null)) {
      ticket1 = {
        ...tk,
        rollAt: r,
        prev3Balls: tk.main.filter(n => cw.gaps[n] <= 2),
        prevNoonBalls: tk.main.filter(n => prevNoonSet.has(n))
      };
    } else if (ticket1 && r >= hiTarget && passesNoonFilter(tk, ticket1)) {
      ticket2 = {
        ...tk,
        rollAt: r,
        prev3Balls: tk.main.filter(n => cw.gaps[n] <= 2),
        prevNoonBalls: tk.main.filter(n => prevNoonSet.has(n))
      };
    }
  }
  return { ticket1, ticket2 };
}

function backtest535History(draws, tk) {
  const mSet = new Set(tk.main);
  let wins = 0, bestLabel = '—', bestRank = 0;
  for (const d of draws) {
    const m = d.result.slice(0, 5).filter(x => mSet.has(x)).length;
    const sp = d.result[5] === tk.sp;
    let rank = 0, label = null;
    if (m === 5 && sp) { rank = 7; label = 'Độc Đắc (5+ĐB)'; }
    else if (m === 5) { rank = 6; label = 'Giải Nhất (5)'; }
    else if (m === 4 && sp) { rank = 5; label = 'Giải Nhì (4+ĐB)'; }
    else if (m === 4) { rank = 4; label = 'Giải Ba (4)'; }
    else if (m === 3 && sp) { rank = 3; label = 'Giải Tư (3+ĐB)'; }
    else if (m === 3) { rank = 2; label = 'Giải Năm (3)'; }
    else if (sp) { rank = 1; label = 'Khuyến Khích'; }
    if (label) {
      wins++;
      if (rank > bestRank) { bestRank = rank; bestLabel = `#${d.id} (${d.date}): ${label}`; }
    }
  }
  return { wins, total: draws.length, rate: (100 * wins / draws.length).toFixed(2) + '%', bestLabel };
}

(async () => {
  const baseDir = __dirname;
  const draws = fs.readFileSync(path.join(baseDir, 'lotto535.jsonl'), 'utf-8')
    .split(/\r?\n/).filter(Boolean).map(l => JSON.parse(l))
    .sort((a, b) => (a.date === b.date ? a.id.localeCompare(b.id) : a.date.localeCompare(b.date)));

  const noonIdx = loadNoonIndices(draws);
  const last50Noon = noonIdx.slice(-50);

  const tasks = last50Noon.map(idx => ({
    drawIdx: idx,
    seedBase: ((idx + 1) * 2654435761 + 0x1300) >>> 0
  }));

  const nWorkers = Math.min(12, os.cpus().length, tasks.length);
  const buckets = Array.from({ length: nWorkers }, () => []);
  tasks.forEach((t, i) => buckets[i % nWorkers].push(t));

  const t0 = Date.now();
  const res = (await Promise.all(
    buckets.map(ts => new Promise((resolve, reject) => {
      const w = new Worker(__filename, { workerData: { tasks: ts, draws } });
      w.on('message', resolve);
      w.on('error', reject);
    }))
  )).flat().sort((a, b) => a.drawIdx - b.drawIdx);

  console.log(`Done 50 Noon draws (#${draws[last50Noon[0]].id}..#${draws[last50Noon[49]].id}) in ${((Date.now() - t0) / 1000).toFixed(1)}s`);
  const stNew = calcStats(res.map(r => r.rollsNew));
  const stOld = calcStats(res.map(r => r.rollsOld));
  console.log('Noon 50-draw Bộ Mới :', stNew);
  console.log('Noon 50-draw Bộ Cũ  :', stOld);

  const picks = rollForwardNoonToday(draws, stNew.median, stNew.mean, 20261202 ^ 0x1300);
  const bt1 = backtest535History(draws, picks.ticket1);
  const bt2 = backtest535History(draws, picks.ticket2);

  console.log(`\n=== NOON TODAY 2026-12-02 13:00 (#01043) ===`);
  console.log(`Vé 1 (Roll #${fmtInt(picks.ticket1.rollAt)}): ${picks.ticket1.main.map(pad2).join(' - ')} | ĐB: ${pad2(picks.ticket1.sp)} | Sum=${picks.ticket1.main.reduce((a,b)=>a+b,0)} | PrevNoon=${picks.ticket1.prevNoonBalls.map(pad2).join(',')} | BT=${bt1.wins}/${bt1.total} (${bt1.rate}) [${bt1.bestLabel}]`);
  console.log(`Vé 2 (Roll #${fmtInt(picks.ticket2.rollAt)}): ${picks.ticket2.main.map(pad2).join(' - ')} | ĐB: ${pad2(picks.ticket2.sp)} | Sum=${picks.ticket2.main.reduce((a,b)=>a+b,0)} | PrevNoon=${picks.ticket2.prevNoonBalls.map(pad2).join(',')} | BT=${bt2.wins}/${bt2.total} (${bt2.rate}) [${bt2.bestLabel}]`);

  const md = [];
  md.push('# Backtest 50 Phiên Trưa (13:00) Lotto 5/35 Gần Nhất (`#00943` → `#01041`)');
  md.push('');
  md.push('> Chỉ sử dụng dữ liệu quá khứ cutoff tới trước kỳ đang xét (`0 .. t - 1`).');
  md.push('');
  md.push('| Mô hình Roll (50 phiên trưa) | Trung vị (Median) | Trung bình (Mean) | P25 | P75 | Min | Max |');
  md.push('|---|---|---|---|---|---|---|');
  md.push(`| **Bộ Mới (3-Tầng + Số rơi)** | **${fmtInt(stNew.median)}** | **${fmtInt(stNew.mean)}** | ${fmtInt(stNew.p25)} | ${fmtInt(stNew.p75)} | ${fmtInt(stNew.min)} | ${fmtInt(stNew.max)} |`);
  md.push(`| Bộ Cũ (\`exp(2.4)\`) | ${fmtInt(stOld.median)} | ${fmtInt(stOld.mean)} | ${fmtInt(stOld.p25)} | ${fmtInt(stOld.p75)} | ${fmtInt(stOld.min)} | ${fmtInt(stOld.max)} |`);
  md.push('');
  md.push('## Bộ Số Phiên Trưa Hôm Nay (`#01043` — 13:00 Thứ 4, 02/12/2026)');
  md.push(`- **Vé 1 (Roll #${fmtInt(picks.ticket1.rollAt)} — Mốc Median trưa):** \`${picks.ticket1.main.map(pad2).join(' - ')} | ĐB: ${pad2(picks.ticket1.sp)}\` *(Tổng ${picks.ticket1.main.reduce((a,b)=>a+b,0)}, giữ số trưa hôm qua: \`${picks.ticket1.prevNoonBalls.map(pad2).join(', ')}\`, phủ 3/3 tầng | BT ${bt1.wins}/${bt1.total} = ${bt1.rate}, cao nhất ${bt1.bestLabel})*`);
  md.push(`- **Vé 2 (Roll #${fmtInt(picks.ticket2.rollAt)} — Mốc Mean trưa, 0 trùng Vé 1):** \`${picks.ticket2.main.map(pad2).join(' - ')} | ĐB: ${pad2(picks.ticket2.sp)}\` *(Tổng ${picks.ticket2.main.reduce((a,b)=>a+b,0)}, giữ số trưa hôm qua: \`${picks.ticket2.prevNoonBalls.map(pad2).join(', ')}\`, phủ 3/3 tầng | BT ${bt2.wins}/${bt2.total} = ${bt2.rate}, cao nhất ${bt2.bestLabel})*`);
  md.push('');
  md.push('## Chi Tiết 50 Phiên Trưa Gần Nhất');
  md.push('| Kỳ | Ngày | Kết Quả Trưa (13:00) | Trùng Trưa Trước | Trùng 3 Kỳ Gần | Tầng Phủ | Roll Bộ Mới | Roll Bộ Cũ |');
  md.push('|---|---|---|---|---|---|---|---|');
  for (const r of res.slice().reverse()) {
    md.push(`| #${r.id} | ${r.date} | \`${r.main.map(pad2).join(' - ')} | ĐB ${pad2(r.sp)}\` | ${r.prevNoonHits} số | ${r.prev3Hits} số | ${r.tiersHit}/3 | **${fmtInt(r.rollsNew)}** | ${fmtInt(r.rollsOld)} |`);
  }
  fs.writeFileSync(path.join(baseDir, 'walkforward_50_noon_535_report.md'), md.join('\n'), 'utf-8');
})();
