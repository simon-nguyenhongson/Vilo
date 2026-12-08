"""Mô phỏng roll Lotto 5/35 ngẫu nhiên đến khi ra đúng 1 bộ (5 số chính + ĐB), lặp N lần."""
import sys, time, statistics
import numpy as np

N_TRIALS = int(sys.argv[1]) if len(sys.argv) > 1 else 100
rng = np.random.default_rng()
target = np.array([4, 6, 26, 28, 32])
tsp = 9
BATCH = 1_000_000


def roll_until_hit():
    total = 0
    while True:
        keys = rng.random((BATCH, 35), dtype=np.float32)
        picks = np.argpartition(keys, 5, axis=1)[:, :5] + 1
        sp = rng.integers(1, 13, BATCH)
        match = np.isin(picks, target).sum(axis=1)
        hit = np.where((match == 5) & (sp == tsp))[0]
        if len(hit):
            return total + int(hit[0]) + 1
        total += BATCH


results = []
t0 = time.time()
for i in range(1, N_TRIALS + 1):
    n = roll_until_hit()
    results.append(n)
    print(f"Run {i}/{N_TRIALS}: {n:,} rolls | elapsed {time.time()-t0:.0f}s", flush=True)

results.sort()
mean = statistics.mean(results)
print("=== SUMMARY ===", flush=True)
print(f"runs={len(results)} mean={mean:,.0f} median={statistics.median(results):,.0f} "
      f"min={results[0]:,} max={results[-1]:,} stdev={statistics.pstdev(results):,.0f}", flush=True)
print(f"theory mean={324632*12:,}", flush=True)
