"""TrieBench harness (v2): standard trie vs compressed (radix) trie.

Run:  python benchmarks.py                      # full suite, appends to benchmark_results/results.csv
      python benchmarks.py --workloads words    # one workload type
      python benchmarks.py --quick              # tiny smoke test, writes to a temp results file

Design choices (each one fixes a flaw in the first version of this harness):
- Every run builds FRESH tries, so no state leaks between runs.
- Both tries get identical keys and identical queries, and the order in which the two tries
  are measured is shuffled for every operation.
- Reads are timed as a batch of thousands of queries (ns per query), median of several passes,
  with the garbage collector paused. A single operation of a few microseconds is below the
  timer's resolution (100 ns on Windows).
- Prefix enumeration and full traversal are CONSUMED. The iterators are generators, so
  creating one without iterating it does no work.
- Insert and delete are timed on pre-sorted input with normalization off, so the sort/dedup/
  casefold work that both tries share does not drown out the trie work. The full API call
  (sort + dedup + casefold + insert) is recorded separately as `insert_api_ms`.
- Words come from the full ~370k-word dictionary, sampled WITHOUT replacement, so a workload of
  N keys really contains N distinct keys.
- Searches include misses, not just hits.
- Before anything is timed, both tries are checked against ground truth for every query type.
  A mismatch aborts the run, so a broken trie can never produce benchmark numbers.
- Seeds, Python version, platform and code version are stored with every row.
"""

import argparse
import datetime
import gc
import os
import platform
import random
import statistics
import subprocess
import sys
import time
from bisect import bisect_left
from collections import deque

import pandas as pd
from pympler import asizeof

from components.work_loads import WorkLoad
from tries.compressed_trie import CompressedTrie
from tries.standard_trie import Trie

HARNESS_VERSION = 2
BASE_SEED = 20260607
RESULTS_FILE = os.path.join("benchmark_results", "results.csv")

# Workload sizes (distinct keys) and runs per size. Each run uses its own seed.
WORKLOADS = {
    "words": {"sizes": [10_000, 50_000, 100_000, 250_000], "runs": 10, "big_runs": 5},
    "ips":   {"sizes": [10_000, 50_000, 100_000, 250_000], "runs": 10, "big_runs": 5},
    "urls":  {"sizes": [5_000, 10_000, 15_000],            "runs": 6,  "big_runs": 6},
}
BIG = 250_000            # sizes at or above this use `big_runs` and fewer repetitions
RAW_URLS = 16_500        # URL generation is slow and ~4% of URLs repeat; generate a bit extra
QUERIES = 4_000          # point queries per read operation
ENUM_QUERIES = 50        # prefixes enumerated per run
READ_REPS = 5            # timed passes per read operation (median reported)

TRIES = {"Standard Trie": Trie, "Compressed Trie": CompressedTrie}


# ------------------------------------------------------------------ helpers

def code_version():
    try:
        out = subprocess.run(["git", "describe", "--always", "--dirty"], capture_output=True, text=True, check=True)
        return out.stdout.strip()
    except Exception:
        return "unknown"


def timed(fn, reps):
    """Median wall time of fn() in ns, with one untimed warm-up pass and the GC paused."""
    fn()
    gc.collect()
    gc.disable()
    try:
        samples = []
        for _ in range(reps):
            t0 = time.perf_counter_ns()
            fn()
            samples.append(time.perf_counter_ns() - t0)
    finally:
        gc.enable()
    return statistics.median(samples)


def time_once(fn):
    gc.collect()
    gc.disable()
    try:
        t0 = time.perf_counter_ns()
        out = fn()
        return time.perf_counter_ns() - t0, out
    finally:
        gc.enable()


def generate_keys(kind, max_size, seed):
    """Return distinct keys in random order (at least `max_size` of them)."""
    wl = WorkLoad(seed)
    if kind == "words":
        return wl.distinct_words(max_size)
    if kind == "ips":
        raw = wl.ips(int(max_size * 1.01) + 100)
    else:
        raw = wl.urls(RAW_URLS)
    return list(dict.fromkeys(raw))


def near_miss(key, keyset, rng):
    """A key that is NOT stored but shares all but its last character with a stored key."""
    chars = sorted(set(key)) or ["a"]
    for _ in range(20):
        cand = key[:-1] + rng.choice(chars + ["~"])
        if cand not in keyset:
            return cand
    return key + "~~"


def build_queries(keys, rng):
    keyset = set(keys)
    hits = [rng.choice(keys) for _ in range(QUERIES)]
    misses = [near_miss(rng.choice(keys), keyset, rng) for _ in range(QUERIES)]
    prefixes = [k[:rng.randint(1, len(k))] for k in hits]
    enum_prefixes = []
    for k in rng.sample(keys, min(ENUM_QUERIES, len(keys))):
        hi = max(2, len(k) // 2)
        enum_prefixes.append(k[:min(len(k), rng.randint(2, hi))])
    return {"hits": hits, "misses": misses, "prefixes": prefixes, "enum": enum_prefixes, "keyset": keyset}


def consume(gen):
    deque(gen, maxlen=0)


def truth_for_prefix(sorted_keys, p):
    lo = bisect_left(sorted_keys, p)
    hi = bisect_left(sorted_keys, p + chr(0x10FFFF))
    return sorted_keys[lo:hi]


def verify(name, trie, q, sorted_keys):
    """Check the trie against ground truth for every query type. Raises on any mismatch."""
    s, ps = trie.search, trie.prefix_search
    keyset = q["keyset"]
    for k in q["hits"][:1000]:
        assert s(k, None) is not None, f"{name}: stored key not found: {k!r}"
    for k in q["misses"][:1000]:
        assert s(k, None) is None, f"{name}: absent key reported present: {k!r}"
    for p in q["prefixes"][:1000]:
        r = ps(p, None)
        found = r[0] is not None if isinstance(r, tuple) else r is not None
        assert found, f"{name}: prefix of a stored key not found: {p!r}"
    total = 0
    for p in q["enum"]:
        got = sorted(trie.enumerate_prefix(p, None, None))
        want = truth_for_prefix(sorted_keys, p)
        assert got == want, f"{name}: enumerate_prefix({p!r}) returned {len(got)} keys, expected {len(want)}"
        total += len(got)
    full = sum(1 for _ in trie.enumerate_prefix("", None, None))
    assert full == len(sorted_keys), f"{name}: full traversal returned {full} keys, expected {len(sorted_keys)}"
    return total


# ------------------------------------------------------------------ one experiment

def run_experiment(kind, keys, run, seed, rng):
    size = len(keys)
    sorted_keys = sorted(keys)
    q = build_queries(keys, rng)
    reps = READ_REPS if size < BIG else 3
    build_reps = 3 if size < BIG else 1
    names = list(TRIES)
    rows = {n: {} for n in names}

    def in_random_order():
        order = names[:]
        rng.shuffle(order)
        return order

    # 1. Full API insert (sort + dedup + casefold + insert) on a fresh trie each time.
    shuffled = keys[:]
    for n in in_random_order():
        samples = []
        for _ in range(build_reps):
            t = TRIES[n]()
            ns, _ = time_once(lambda: t.batch_insert(shuffled))
            samples.append(ns)
            del t
        rows[n]["insert_api_ms"] = statistics.median(samples) / 1e6

    # 2. Trie-only insert (pre-sorted, no normalization). The last build is kept for the reads.
    tries = {}
    for n in in_random_order():
        samples = []
        for i in range(build_reps):
            t = TRIES[n]()
            ns, _ = time_once(lambda: t.batch_insert(sorted_keys, normalize=None, dedup=False, presorted=True))
            samples.append(ns)
            if i < build_reps - 1:
                del t
        tries[n] = t
        rows[n]["insert_ms"] = statistics.median(samples) / 1e6

    # 3. Correctness against ground truth, before anything else is measured.
    enum_results = {}
    for n in names:
        enum_results[n] = verify(n, tries[n], q, sorted_keys)
    assert len(set(enum_results.values())) == 1, "tries returned different result counts"
    total_enum = enum_results[names[0]]

    # 4. Read operations, each timed as a batch.
    def op_exact(qs, normalize):
        def make(trie):
            s = trie.search
            if normalize:
                return lambda: [s(x) for x in qs]
            return lambda: [s(x, None) for x in qs]
        return make

    def op_prefix(trie):
        ps = trie.prefix_search
        return lambda: [ps(x, None) for x in q["prefixes"]]

    def op_enum(trie):
        en = trie.enumerate_prefix
        return lambda: [consume(en(p, None, None)) for p in q["enum"]]

    def op_full(trie):
        en = trie.enumerate_prefix
        return lambda: consume(en("", None, None))

    ops = [
        ("exact_hit_ns",          op_exact(q["hits"], False),   len(q["hits"]),   reps),
        ("exact_hit_casefold_ns", op_exact(q["hits"], True),    len(q["hits"]),   reps),
        ("exact_miss_ns",         op_exact(q["misses"], False), len(q["misses"]), reps),
        ("prefix_search_ns",      op_prefix,                    len(q["prefixes"]), reps),
        ("enumerate_ns_per_call", op_enum,                      len(q["enum"]),   max(3, reps - 2)),
        ("full_traversal_ms",     op_full,                      1e6,              3),
    ]
    for col, make, divisor, r in ops:
        for n in in_random_order():
            rows[n][col] = timed(make(tries[n]), r) / divisor
    for n in names:
        rows[n]["enumerate_ns_per_result"] = rows[n]["enumerate_ns_per_call"] * len(q["enum"]) / max(1, total_enum)
        rows[n]["enumerate_results"] = total_enum

    # 5. Structure and memory.
    for n in in_random_order():
        t = tries[n]
        rows[n]["node_count"] = t.count_nodes()
        rows[n]["avg_branching_factor"] = t.count_nodes(get_avg_branch_factor=True)
        gc.collect()
        rows[n]["memory_bytes"] = asizeof.asizeof(t)

    # 6. Delete every key (pre-sorted, no normalization); the trie must end up empty.
    for n in in_random_order():
        t = tries[n]
        ns, res = time_once(lambda: t.batch_delete(sorted_keys, normalize=None, dedup=False, presorted=True))
        assert res == (len(sorted_keys), 0), f"{n}: delete returned {res}"
        assert t.count_nodes() == 1, f"{n}: {t.count_nodes()} nodes left after deleting everything"
        rows[n]["delete_ms"] = ns / 1e6

    meta = {
        "workload": kind, "workload_size": size, "run": run, "seed": seed,
        "avg_key_len": sum(map(len, keys)) / size,
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(), "platform": platform.platform(),
        "code_version": code_version(), "harness_version": HARNESS_VERSION,
    }
    return [{**meta, "trie_type": n, **rows[n]} for n in names]


# ------------------------------------------------------------------ driver

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workloads", nargs="+", default=list(WORKLOADS), choices=list(WORKLOADS))
    ap.add_argument("--quick", action="store_true", help="tiny smoke test; writes to a temp file")
    ap.add_argument("--out", default=RESULTS_FILE)
    args = ap.parse_args()

    cfg = {k: dict(v) for k, v in WORKLOADS.items()}
    out = args.out
    if args.quick:
        for k in cfg:
            cfg[k].update(sizes=[2_000, 5_000] if k != "urls" else [500, 1_000], runs=2, big_runs=2)
        out = os.path.join(os.environ.get("TEMP", "."), "triebench_quick.csv")
        if os.path.exists(out):
            os.remove(out)
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)

    done = set()
    if os.path.exists(out):
        prev = pd.read_csv(out)
        done = set(zip(prev.workload, prev.workload_size, prev.run))

    for kind in args.workloads:
        sizes, runs_n = cfg[kind]["sizes"], cfg[kind]["runs"]
        for run in range(runs_n):
            todo = [s for s in sizes
                    if (kind, s, run) not in done and (s < BIG or run < cfg[kind]["big_runs"])]
            if not todo:
                continue
            seed = BASE_SEED + run
            t0 = time.time()
            all_keys = generate_keys(kind, max(sizes), seed)
            print(f"[{kind}] run {run} seed {seed}: generated {len(all_keys):,} distinct keys in {time.time() - t0:.0f}s", flush=True)
            for size in todo:
                if len(all_keys) < size:
                    print(f"  skip size {size}: only {len(all_keys)} distinct keys", flush=True)
                    continue
                t1 = time.time()
                rng = random.Random(seed * 1_000_003 + size)
                rows = run_experiment(kind, all_keys[:size], run, seed, rng)
                pd.DataFrame(rows).to_csv(out, mode="a", header=not os.path.exists(out), index=False)
                print(f"  size {size:>7,} done in {time.time() - t1:.0f}s", flush=True)
    print(f"results: {out}")


if __name__ == "__main__":
    main()
