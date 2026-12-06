# Legacy results (do not use)

These files come from the first version of the benchmark harness. They are kept only for
history, because they are not valid measurements:

- The compressed trie's `batch_insert` was broken. It stored most words wrongly, so the
  compressed trie's memory, node count and timings describe a corrupted structure.
- Prefix enumeration and full traversal were timed without consuming the generators, so those
  columns measured creating a generator object, not walking the trie.
- Each read was a single operation of a few microseconds, below the timer's 100 ns resolution.
- "100,000 word" workloads sampled a 10,000-word list with replacement.

The corrected harness (`benchmarks.py`) writes `benchmark_results/results.csv`.
