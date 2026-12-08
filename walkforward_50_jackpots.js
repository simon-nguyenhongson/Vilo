/**
 * Strict Walk-Forward Cutoff Backtest on the 50 Most Recent Jackpots
 * for Lotto 5/35 (#00993..#01042) and Mega 6/45 (#01546..#01595),
 * plus Tomorrow (2026-12-02) Roll-to-Pick at empirical Median & Mean milestones.
 *
 * Strictly zero lookahead: for draw index `t`, ONLY `draws[0 .. t-1]` is visible.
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

/**
 * Compute ball scores strictly from history `draws[0 .. cutoffIdx - 1]`
 */
function computeCutoffWeights(draws, cutoffIdx, mainCount, mainMax, spMax) {
  const recentStart = Math.max(0, cutoffIdx - 30);
  const mainFreq = new Int32Array(mainMax + 1);
  const mainRecent = new Int32Array(mainMax + 1);
  const mainLast = new Int32Array(mainMax + 1).fill(-1);

  const spFreq = spMax > 0 ? new Int32Array(spMax + 1) : null;
  const spRecent = spMax > 0 ? new Int32Array(spMax + 1) : null;
  const spLast = spMax > 0 ? new Int32Array(spMax + 1).fill(-1) : null;

  for (let i = 0; i < cutoffIdx; i++) {
    const res = draws[i].result;
    for (let j = 0; j < mainCount; j++) {
      const v = res[j];
      mainFreq[v]++;
      if (i >= recentStart) mainRecent[v]++;
      mainLast[v] = i;
    }
    if (spMax > 0) {
      const sv = res[mainCount];
      spFreq[sv]++;
      if (i >= recentStart) spRecent[sv]++;
      spLast[sv] = i;
    }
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

    // Old concentrated model: exp(hs * 2.4)
    wOldMain[v - 1] = Math.exp(hs * 2.4);
    // Upgraded Lesson-Learned model: smooth 3-tier coverage + recent-3-draws repeat edge
    const inPrev3 = gap <= 2 ? 1.0 : 0.0;
    wNewMain[v - 1] = 0.88 + 0.20 * hs + 0.08 * inPrev3;
  }

  // Tier assignment (1=Top 1/3, 2=Mid 1/3, 3=Low 1/3) by hybridScore
  const order = Array.from({ length: mainMax }, (_, i) => i + 1).sort((a, b) => hybridScores[b] - hybridScores[a]);
  const tierByNum = new Int32Array(mainMax + 1);
  const t1 = Math.floor(mainMax / 3);
  const t2 = Math.floor((2 * mainMax) / 3);
  order.forEach((num, idx) => {
    tierByNum[num] = idx < t1 ? 1 : (idx < t2 ? 2 : 3);
  });

  let wOldSp = null, wNewSp = null;
  if (spMax > 0) {
    let maxTotSp = 1, maxRecSp = 1;
    for (let s = 1; s <= spMax; s++) {
      if (spFreq[s] > maxTotSp) maxTotSp = spFreq[s];
      if (spRecent[s] > maxRecSp) maxRecSp = spRecent[s];
    }
    wOldSp = new Float64Array(spMax);
    wNewSp = new Float64Array(spMax);
    for (let s = 1; s <= spMax; s++) {
      const gap = spLast[s] >= 0 ? (cutoffIdx - 1 - spLast[s]) : cutoffIdx;
      const fs = spFreq[s] / maxTotSp;
      const rs = spRecent[s] / maxRecSp;
      const gs = gap === 0 ? 0.35 : Math.min(gap / (spMax * 2), 1.0);
      const shs = fs * 0.30 + rs * 0.40 + gs * 0.30;
      wOldSp[s - 1] = Math.exp(shs * 2.2);
      wNewSp[s - 1] = 0.90 + 0.20 * shs;
    }
  }

  return { wOldMain, wNewMain, wOldSp, wNewSp, hybridScores, gaps, tierByNum, order };
}

/**
 * Exact roll-until-Jackpot using weighted sampling without replacement.
 * Early-exit on non-target ball preserves the EXACT roll count distribution
 * because {X_1..X_k} == TargetSet <=> every sequentially picked X_j is in TargetSet.
 */
function rollUntilJackpot(wMain, wSp, mainCount, mainMax, targetMainArr, targetSp, seed) {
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
  const spMax = wSp ? wSp.length : 0;
  if (wSp) {
    for (let i = 0; i < spMax; i++) totalSpW += wSp[i];
  }
  const targetSpIdx = targetSp !== null ? (targetSp - 1) : -1;

  let rolls = 0;
  while (true) {
    rolls++;

    // 1. If game has Special ball (Lotto 5/35), check Special ball
    if (wSp) {
      s = (s + 0x6D2B79F5) >>> 0;
      let t = Math.imul(s ^ (s >>> 15), 1 | s);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      let uSp = ((t ^ (t >>> 14)) >>> 0) / 4294967296 * totalSpW;
      let pickedSp = spMax - 1;
      for (let i = 0; i < spMax; i++) {
        uSp -= wSp[i];
        if (uSp <= 0) { pickedSp = i; break; }
      }
      if (pickedSp !== targetSpIdx) continue;
    }

    // 2. Pick mainCount balls without replacement; abort roll immediately if any picked ball not in TargetSet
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
  const { tasks, draws, mainCount, mainMax, spMax } = workerData;
  const out = [];
  for (const task of tasks) {
    const { drawIdx, seedBase } = task;
    const draw = draws[drawIdx];
    const targetMain = draw.result.slice(0, mainCount);
    const targetSp = spMax > 0 ? draw.result[mainCount] : null;
    const cw = computeCutoffWeights(draws, drawIdx, mainCount, mainMax, spMax);

    const rollsNew = rollUntilJackpot(cw.wNewMain, cw.wNewSp, mainCount, mainMax, targetMain, targetSp, seedBase ^ 0xA5A5A5A5);
    const rollsOld = rollUntilJackpot(cw.wOldMain, cw.wOldSp, mainCount, mainMax, targetMain, targetSp, seedBase ^ 0x5A5A5A5A);

    const tiersHit = new Set(targetMain.map(n => cw.tierByNum[n])).size;
    const prev3Hits = targetMain.filter(n => cw.gaps[n] <= 2).length;
    const ranks = targetMain.map(n => cw.order.indexOf(n) + 1);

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
      ranks
    });
  }
  parentPort.postMessage(out);
  process.exit(0);
}

/* ==================== MAIN THREAD ==================== */

function loadJsonl(filePath, mainCount, mainMax, spMax) {
  const raw = fs.readFileSync(filePath, 'utf-8').split(/\r?\n/).filter(Boolean);
  const rows = [];
  for (const line of raw) {
    const d = JSON.parse(line);
    const res = d.result || [];
    const needLen = spMax > 0 ? mainCount + 1 : mainCount;
    if (res.length < needLen) continue;
    const main = res.slice(0, mainCount).map(Number).sort((a, b) => a - b);
    if (new Set(main).size !== mainCount || main.some(x => x < 1 || x > mainMax)) continue;
    if (spMax > 0) {
      const sp = Number(res[mainCount]);
      if (sp < 1 || sp > spMax) continue;
      rows.push({ id: d.id, date: d.date, result: [...main, sp] });
    } else {
      rows.push({ id: d.id, date: d.date, result: main });
    }
  }
  rows.sort((a, b) => (a.date === b.date ? a.id.localeCompare(b.id) : a.date.localeCompare(b.date)));
  return rows;
}

function runParallelBacktest(draws, nRecent, mainCount, mainMax, spMax, seedTag) {
  const startIdx = draws.length - nRecent;
  const allTasks = [];
  for (let idx = startIdx; idx < draws.length; idx++) {
    allTasks.push({
      drawIdx: idx,
      seedBase: ((idx + 1) * 2654435761 + seedTag) >>> 0
    });
  }
  const nWorkers = Math.min(12, os.cpus().length, allTasks.length);
  const buckets = Array.from({ length: nWorkers }, () => []);
  allTasks.forEach((t, i) => buckets[i % nWorkers].push(t));

  return Promise.all(
    buckets.map(tasks => new Promise((resolve, reject) => {
      const w = new Worker(__filename, {
        workerData: { tasks, draws, mainCount, mainMax, spMax }
      });
      w.on('message', resolve);
      w.on('error', reject);
    }))
  ).then(chunks => chunks.flat().sort((a, b) => a.drawIdx - b.drawIdx));
}

function calcStats(arr) {
  const s = arr.slice().sort((a, b) => a - b);
  const n = s.length;
  const mean = s.reduce((a, b) => a + b, 0) / n;
  const median = n % 2 === 1 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2;
  const p25 = s[Math.floor(n * 0.25)];
  const p75 = s[Math.floor(n * 0.75)];
  const variance = s.reduce((a, b) => a + (b - mean) ** 2, 0) / n;
  return {
    mean: Math.round(mean),
    median: Math.round(median),
    p25,
    p75,
    min: s[0],
    max: s[n - 1],
    stdev: Math.round(Math.sqrt(variance))
  };
}

/**
 * Roll forward step-by-step on full current history (`draws[0..N-1]`) to pick 2 tickets
 * at `milestone1` (Median) and `milestone2` (Mean) applying Lesson-Learned filters:
 *  - >= 1 ball from last 3 draws (matches 91.5% of 5/35 & 95.3% of 6/45 draws)
 *  - spans >= 2 hybrid tiers (no single-tier clustering)
 *  - anti-split high ball (>= 1 ball > 25 for 5/35; >= 2 balls > 31 for 6/45)
 *  - Ticket 2 has 0 overlapping main balls (and distinct special ball) with Ticket 1
 */
function rollForwardForTomorrow(draws, mainCount, mainMax, spMax, milestone1, milestone2, seed) {
  const cw = computeCutoffWeights(draws, draws.length, mainCount, mainMax, spMax);
  const rng = makeRng(seed);
  const wMain = cw.wNewMain;
  const wSp = cw.wNewSp;

  let totalMainW = 0;
  for (let i = 0; i < mainMax; i++) totalMainW += wMain[i];
  let totalSpW = 0;
  if (wSp) for (let i = 0; i < spMax; i++) totalSpW += wSp[i];

  function drawOneTicket() {
    let sp = null;
    if (wSp) {
      let uSp = rng() * totalSpW;
      sp = spMax;
      for (let i = 0; i < spMax; i++) {
        uSp -= wSp[i];
        if (uSp <= 0) { sp = i + 1; break; }
      }
    }
    let remW = totalMainW;
    let usedLo = 0, usedHi = 0;
    const main = [];
    for (let p = 0; p < mainCount; p++) {
      let u = rng() * remW;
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
      if (chosenIdx < 30) usedLo |= (1 << chosenIdx);
      else usedHi |= (1 << (chosenIdx - 30));
      remW -= wMain[chosenIdx];
      main.push(chosenIdx + 1);
    }
    main.sort((a, b) => a - b);
    return { main, sp };
  }

  function passesLessonFilter(tk, prevTicket) {
    const prev3Count = tk.main.filter(n => cw.gaps[n] <= 2).length;
    if (prev3Count < 1) return false;
    const tierSet = new Set(tk.main.map(n => cw.tierByNum[n]));
    if (tierSet.size < 3) return false; // cover all 3 tiers: Top, Mid, Low!
    if (mainMax === 35) {
      if (tk.main.filter(n => n > 25).length < 1) return false;
    } else {
      if (tk.main.filter(n => n > 31).length < 2) return false;
    }
    if (prevTicket) {
      const s1 = new Set(prevTicket.main);
      if (tk.main.some(n => s1.has(n))) return false; // 0 overlap!
      if (spMax > 0 && tk.sp === prevTicket.sp) return false;
    }
    return true;
  }

  const loTarget = Math.min(milestone1, milestone2);
  const hiTarget = Math.max(milestone1, milestone2);

  let ticket1 = null, roll1 = 0;
  let ticket2 = null, roll2 = 0;

  let r = 0;
  while (!ticket2) {
    r++;
    const tk = drawOneTicket();
    if (!ticket1 && r >= loTarget && passesLessonFilter(tk, null)) {
      ticket1 = {
        ...tk,
        rollAt: r,
        prev3Balls: tk.main.filter(n => cw.gaps[n] <= 2),
        tiers: tk.main.map(n => cw.tierByNum[n])
      };
    } else if (ticket1 && r >= hiTarget && passesLessonFilter(tk, ticket1)) {
      ticket2 = {
        ...tk,
        rollAt: r,
        prev3Balls: tk.main.filter(n => cw.gaps[n] <= 2),
        tiers: tk.main.map(n => cw.tierByNum[n])
      };
    }
  }
  return { ticket1, ticket2 };
}

function backtestTicketHistory(draws, tk, game) {
  const mSet = new Set(tk.main);
  let wins = 0, totalPrize = 0, bestLabel = '—', bestRank = 0;
  const counts = {};
  for (const d of draws) {
    if (game === '535') {
      const m = d.result.slice(0, 5).filter(x => mSet.has(x)).length;
      const sp = d.result[5] === tk.sp;
      let rank = 0, prize = 0, label = null;
      if (m === 5 && sp) { rank = 7; prize = 6000000000; label = 'Độc Đắc (5+ĐB)'; }
      else if (m === 5) { rank = 6; prize = 10000000; label = 'Giải Nhất (5)'; }
      else if (m === 4 && sp) { rank = 5; prize = 5000000; label = 'Giải Nhì (4+ĐB)'; }
      else if (m === 4) { rank = 4; prize = 500000; label = 'Giải Ba (4)'; }
      else if (m === 3 && sp) { rank = 3; prize = 100000; label = 'Giải Tư (3+ĐB)'; }
      else if (m === 3) { rank = 2; prize = 30000; label = 'Giải Năm (3)'; }
      else if ((m === 2 && sp) || (m === 1 && sp) || (m === 0 && sp)) {
        rank = 1; prize = m === 2 ? 30000 : 10000; label = 'Khuyến Khích';
      }
      if (label) {
        wins++;
        totalPrize += prize;
        counts[label] = (counts[label] || 0) + 1;
        if (rank > bestRank) { bestRank = rank; bestLabel = `#${d.id} (${d.date}): ${label}`; }
      }
    } else {
      const m = d.result.slice(0, 6).filter(x => mSet.has(x)).length;
      let rank = 0, prize = 0, label = null;
      if (m === 6) { rank = 4; prize = 12000000000; label = 'Jackpot (6)'; }
      else if (m === 5) { rank = 3; prize = 10000000; label = 'Giải Nhất (5)'; }
      else if (m === 4) { rank = 2; prize = 300000; label = 'Giải Nhì (4)'; }
      else if (m === 3) { rank = 1; prize = 30000; label = 'Giải Ba (3)'; }
      if (label) {
        wins++;
        totalPrize += prize;
        counts[label] = (counts[label] || 0) + 1;
        if (rank > bestRank) { bestRank = rank; bestLabel = `#${d.id} (${d.date}): ${label}`; }
      }
    }
  }
  return { wins, totalDraws: draws.length, winRate: (100 * wins / draws.length).toFixed(2) + '%', bestLabel, counts };
}

(async () => {
  const baseDir = __dirname;
  const draws535 = loadJsonl(path.join(baseDir, 'lotto535.jsonl'), 5, 35, 12);
  const draws645 = loadJsonl(path.join(baseDir, 'mega645.jsonl'), 6, 45, 0);

  const t0 = Date.now();
  console.log(`[1/3] Running 50-draw Walk-Forward Jackpot Backtest on Lotto 5/35 (${draws535.length} draws)...`);
  const res535 = await runParallelBacktest(draws535, 50, 5, 35, 12, 0x53501);
  console.log(`      Done 5/35 in ${((Date.now() - t0) / 1000).toFixed(1)}s`);

  const t1 = Date.now();
  console.log(`[2/3] Running 50-draw Walk-Forward Jackpot Backtest on Mega 6/45 (${draws645.length} draws)...`);
  const res645 = await runParallelBacktest(draws645, 50, 6, 45, 0, 0x64501);
  console.log(`      Done 6/45 in ${((Date.now() - t1) / 1000).toFixed(1)}s`);

  const st535New = calcStats(res535.map(r => r.rollsNew));
  const st535Old = calcStats(res535.map(r => r.rollsOld));
  const st645New = calcStats(res645.map(r => r.rollsNew));
  const st645Old = calcStats(res645.map(r => r.rollsOld));

  console.log('\n=== SUMMARY LOTTO 5/35 (Last 50 Jackpots, Strict Pre-Draw Cutoff) ===');
  console.log('  Upgraded 3-Tier+Prev3 :', st535New);
  console.log('  Old Concentrated exp  :', st535Old);
  console.log('  Theory Uniform Mean   : 3,895,584 | Theory Median: 2,700,213');

  console.log('\n=== SUMMARY MEGA 6/45 (Last 50 Jackpots, Strict Pre-Draw Cutoff) ===');
  console.log('  Upgraded 3-Tier+Prev3 :', st645New);
  console.log('  Old Concentrated exp  :', st645Old);
  console.log('  Theory Uniform Mean   : 8,145,060 | Theory Median: 5,645,730');

  // [3/3] Roll forward for tomorrow 2026-12-02 (#01043 for 5/35, #01596 for 6/45)
  console.log('\n[3/3] Rolling forward on full history up to 2026-12-01 for tomorrow 2026-12-02...');
  const picks535 = rollForwardForTomorrow(draws535, 5, 35, 12, st535New.median, st535New.mean, 20261202 ^ 0x535);
  const picks645 = rollForwardForTomorrow(draws645, 6, 45, 0, st645New.median, st645New.mean, 20261202 ^ 0x645);

  const bt535_1 = backtestTicketHistory(draws535, picks535.ticket1, '535');
  const bt535_2 = backtestTicketHistory(draws535, picks535.ticket2, '535');
  const bt645_1 = backtestTicketHistory(draws645, picks645.ticket1, '645');
  const bt645_2 = backtestTicketHistory(draws645, picks645.ticket2, '645');

  const fmtSet535 = tk => `${tk.main.map(pad2).join(' - ')} | ĐB: ${pad2(tk.sp)}`;
  const fmtSet645 = tk => tk.main.map(pad2).join(' - ');

  console.log('\n=== PICKS FOR TOMORROW (02/12/2026) ===');
  console.log(`Lotto 5/35 #01043 (13:00):`);
  console.log(`  Vé 1 (Roll #${fmtInt(picks535.ticket1.rollAt)}): ${fmtSet535(picks535.ticket1)} | Sum=${picks535.ticket1.main.reduce((a,b)=>a+b,0)} | Prev3=${picks535.ticket1.prev3Balls.map(pad2).join(',')} | BT: ${bt535_1.wins}/${bt535_1.totalDraws} (${bt535_1.winRate}) [${bt535_1.bestLabel}]`);
  console.log(`  Vé 2 (Roll #${fmtInt(picks535.ticket2.rollAt)}): ${fmtSet535(picks535.ticket2)} | Sum=${picks535.ticket2.main.reduce((a,b)=>a+b,0)} | Prev3=${picks535.ticket2.prev3Balls.map(pad2).join(',')} | BT: ${bt535_2.wins}/${bt535_2.totalDraws} (${bt535_2.winRate}) [${bt535_2.bestLabel}]`);
  console.log(`Mega 6/45 #01596 (18:00):`);
  console.log(`  Vé 1 (Roll #${fmtInt(picks645.ticket1.rollAt)}): ${fmtSet645(picks645.ticket1)} | Sum=${picks645.ticket1.main.reduce((a,b)=>a+b,0)} | Prev3=${picks645.ticket1.prev3Balls.map(pad2).join(',')} | BT: ${bt645_1.wins}/${bt645_1.totalDraws} (${bt645_1.winRate}) [${bt645_1.bestLabel}]`);
  console.log(`  Vé 2 (Roll #${fmtInt(picks645.ticket2.rollAt)}): ${fmtSet645(picks645.ticket2)} | Sum=${picks645.ticket2.main.reduce((a,b)=>a+b,0)} | Prev3=${picks645.ticket2.prev3Balls.map(pad2).join(',')} | BT: ${bt645_2.wins}/${bt645_2.totalDraws} (${bt645_2.bestLabel})`);

  // Write detailed markdown report
  const md = [];
  md.push('# Báo Cáo Walk-Forward Cutoff Backtest 50 Kỳ Độc Đắc Gần Nhất (5/35 & 6/45)');
  md.push('');
  md.push('> **Phương pháp kiểm định nghiêm ngặt (Zero Data Leakage):** Với mỗi kỳ mở thưởng thứ `t` trong 50 kỳ gần nhất, mô hình **chỉ được phép nhìn dữ liệu lịch sử từ đầu tới kỳ `t - 1`** (cutoff ngay trước giờ quay kỳ `t`), sau đó roll liên tục không giới hạn cho tới khi trúng chính xác bộ Độc Đắc của kỳ `t`.');
  md.push('');
  md.push('## 1. Tổng Hợp Thống Kê Số Lần Roll Tới Độc Đắc (50 Kỳ Gần Nhất)');
  md.push('');
  md.push('| Đài & Mô hình Roll | Trung vị (Median - 50%) | Trung bình (Mean) | P25 (25% đầu) | P75 (75%) | Nhanh nhất (Min) | Lâu nhất (Max) | Lý thuyết ngẫu nhiên đều |');
  md.push('|---|---|---|---|---|---|---|---|');
  md.push(`| **Lotto 5/35 — Bộ Mới (3-Tầng + Số rơi 1–3 kỳ)** | **${fmtInt(st535New.median)}** | **${fmtInt(st535New.mean)}** | ${fmtInt(st535New.p25)} | ${fmtInt(st535New.p75)} | ${fmtInt(st535New.min)} | ${fmtInt(st535New.max)} | Trung vị: 2.700.213 / TB: 3.895.584 |`);
  md.push(`| Lotto 5/35 — Bộ Cũ (\`exp(2.4)\` co cụm) | ${fmtInt(st535Old.median)} | ${fmtInt(st535Old.mean)} | ${fmtInt(st535Old.p25)} | ${fmtInt(st535Old.p75)} | ${fmtInt(st535Old.min)} | ${fmtInt(st535Old.max)} | Trung vị: 2.700.213 / TB: 3.895.584 |`);
  md.push(`| **Mega 6/45 — Bộ Mới (3-Tầng + Số rơi 1–3 kỳ)** | **${fmtInt(st645New.median)}** | **${fmtInt(st645New.mean)}** | ${fmtInt(st645New.p25)} | ${fmtInt(st645New.p75)} | ${fmtInt(st645New.min)} | ${fmtInt(st645New.max)} | Trung vị: 5.645.730 / TB: 8.145.060 |`);
  md.push(`| Mega 6/45 — Bộ Cũ (\`exp(2.4)\` co cụm) | ${fmtInt(st645Old.median)} | ${fmtInt(st645Old.mean)} | ${fmtInt(st645Old.p25)} | ${fmtInt(st645Old.p75)} | ${fmtInt(st645Old.min)} | ${fmtInt(st645Old.max)} | Trung vị: 5.645.730 / TB: 8.145.060 |`);
  md.push('');
  md.push('## 2. Bộ Số Roll Cho Ngày Mai (02/12/2026) Theo Mốc Trung Vị & Trung Bình Của 50 Kỳ');
  md.push('');
  md.push(`### 🍀 Lotto 5/35 — Kỳ \`#01043\` (13:00 Thứ 4, 02/12/2026)`);
  md.push(`- **Vé 1 (Chốt tại lượt roll \`#${fmtInt(picks535.ticket1.rollAt)}\` — Mốc Median 50 kỳ):** \`${fmtSet535(picks535.ticket1)}\` *(Tổng ${picks535.ticket1.main.reduce((a,b)=>a+b,0)}, giữ số rơi 3 kỳ gần: \`${picks535.ticket1.prev3Balls.map(pad2).join(', ')}\`, phủ đủ 3 tầng điểm | Backtest ${bt535_1.totalDraws} kỳ: trúng ${bt535_1.wins} kỳ = ${bt535_1.winRate}, cao nhất ${bt535_1.bestLabel})*`);
  md.push(`- **Vé 2 (Chốt tại lượt roll \`#${fmtInt(picks535.ticket2.rollAt)}\` — Mốc Mean 50 kỳ, 0 trùng Vé 1):** \`${fmtSet535(picks535.ticket2)}\` *(Tổng ${picks535.ticket2.main.reduce((a,b)=>a+b,0)}, giữ số rơi 3 kỳ gần: \`${picks535.ticket2.prev3Balls.map(pad2).join(', ')}\`, phủ đủ 3 tầng điểm | Backtest ${bt535_2.totalDraws} kỳ: trúng ${bt535_2.wins} kỳ = ${bt535_2.winRate}, cao nhất ${bt535_2.bestLabel})*`);
  md.push('');
  md.push(`### 🎱 Mega 6/45 — Kỳ \`#01596\` (18:00 Thứ 4, 02/12/2026)`);
  md.push(`- **Vé 1 (Chốt tại lượt roll \`#${fmtInt(picks645.ticket1.rollAt)}\` — Mốc Median 50 kỳ):** \`${fmtSet645(picks645.ticket1)}\` *(Tổng ${picks645.ticket1.main.reduce((a,b)=>a+b,0)}, giữ số rơi 3 kỳ gần: \`${picks645.ticket1.prev3Balls.map(pad2).join(', ')}\`, phủ đủ 3 tầng điểm | Backtest ${bt645_1.totalDraws} kỳ: trúng ${bt645_1.wins} kỳ = ${bt645_1.winRate}, cao nhất ${bt645_1.bestLabel})*`);
  md.push(`- **Vé 2 (Chốt tại lượt roll \`#${fmtInt(picks645.ticket2.rollAt)}\` — Mốc Mean 50 kỳ, 0 trùng Vé 1):** \`${fmtSet645(picks645.ticket2)}\` *(Tổng ${picks645.ticket2.main.reduce((a,b)=>a+b,0)}, giữ số rơi 3 kỳ gần: \`${picks645.ticket2.prev3Balls.map(pad2).join(', ')}\`, phủ đủ 3 tầng điểm | Backtest ${bt645_2.totalDraws} kỳ: trúng ${bt645_2.wins} kỳ = ${bt645_2.winRate}, cao nhất ${bt645_2.bestLabel})*`);
  md.push('');
  md.push('## 3. Chi Tiết 50 Kỳ Độc Đắc Gần Nhất — Lotto 5/35 (`#00993` → `#01042`)');
  md.push('');
  md.push('| Kỳ | Ngày | Kết Quả Độc Đắc | Số Rơi 3 Kỳ Trước | Số Tầng Phủ | Roll Bộ Mới | Roll Bộ Cũ (`exp`) |');
  md.push('|---|---|---|---|---|---|---|');
  for (const r of res535.slice().reverse()) {
    md.push(`| #${r.id} | ${r.date} | \`${r.main.map(pad2).join(' - ')} | ĐB ${pad2(r.sp)}\` | ${r.prev3Hits} số | ${r.tiersHit}/3 tầng | **${fmtInt(r.rollsNew)}** | ${fmtInt(r.rollsOld)} |`);
  }
  md.push('');
  md.push('## 4. Chi Tiết 50 Kỳ Độc Đắc Gần Nhất — Mega 6/45 (`#01546` → `#01595`)');
  md.push('');
  md.push('| Kỳ | Ngày | Kết Quả Jackpot | Số Rơi 3 Kỳ Trước | Số Tầng Phủ | Roll Bộ Mới | Roll Bộ Cũ (`exp`) |');
  md.push('|---|---|---|---|---|---|---|');
  for (const r of res645.slice().reverse()) {
    md.push(`| #${r.id} | ${r.date} | \`${r.main.map(pad2).join(' - ')}\` | ${r.prev3Hits} số | ${r.tiersHit}/3 tầng | **${fmtInt(r.rollsNew)}** | ${fmtInt(r.rollsOld)} |`);
  }
  md.push('');
  md.push('> ⚠️ **Lưu ý:** Xổ số là trò chơi hoàn toàn ngẫu nhiên. Kết quả walk-forward backtest trên dữ liệu lịch sử chỉ mang tính thống kê tham khảo và **KHÔNG** đảm bảo trúng thưởng ở kỳ tương lai. Hãy chơi có trách nhiệm.');

  fs.writeFileSync(path.join(baseDir, 'walkforward_50_report.md'), md.join('\n'), 'utf-8');
  console.log('\nSaved full report to walkforward_50_report.md');
})();
