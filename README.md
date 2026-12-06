Trie vs Compressed Trie Research App
===============
This project is used to compare performance and efficiency metrics between a **Trie** and a **Compressed Trie**. 
Multiple different operations and metrics will be compared (see list below). The results of these tests can be used to help determine which data structure is optimal for a given use case.

-----------
## **Tests to perform**: ##
### **Operations**: ###
* Searches
  * Exact search
  * Prefix search
  * Prefix enumeration (*Time to return the first K completions*)
  * Full traversal and export 
* Insertion / Deletion
  * Single insert / delete
  * Batch insert / delete
### **Metrics**: ###
* Memory
  * Node count
  * Memory usage
  * Average branching factor (*Edge count // Node count)
* Timed operations (*Using time.perf_counter_ns()*)
  * Bulk insert
  * Bulk deletion
  * Enumerate prefix
  * Exact search
  * Prefix search
  * Full traversal/extraction
### **Work Loads**: ###
* English words
* URL / File paths (*Very long identical prefixes*)
* IP Addresses
-------------



-----------
## Findings ##

Ratios are compressed / standard, so below 1 means the compressed trie used less time or space. Each cell is the median over repeated seeded runs (5 to 10 per size), measured at the largest size of each workload. "Mixed" means the 95% bootstrap interval across runs includes 1, so the run-to-run noise is as large as the effect.

| Operation | English words (250k) | IPv4 (250k) | URLs (15k) |
|---|---|---|---|
| Exact search, hit | 1.9x slower (mixed) | 1.6x slower | 0.63x (mixed) |
| Exact search, miss | 2.5x slower | 2.5x slower (mixed) | 1.2x slower |
| Prefix search | 2.2x slower | 2.4x slower | 1.1x (mixed) |
| Prefix enumeration, per result | 0.55x (faster) | 0.41x (faster) | 0.05x (20x faster) |
| Full traversal | 0.65x (mixed) | 0.35x (faster) | 0.05x (20x faster) |
| Bulk insert | 1.3x slower (mixed) | 0.93x (mixed) | 0.11x (9x faster) |
| Bulk delete | 0.93x (mixed) | 0.70x (faster) | 0.09x (11x faster) |
| Memory | 0.42x | 0.23x | 0.05x |
| Node count | 0.43x | 0.25x | 0.017x |

![Ratios by workload](plots/ratios_by_workload.png)

What the data supports:

1. **Space is the clear win for the compressed trie.** It stores 2.3x to 60x fewer nodes and uses 2.4x to 19x less memory, and the gap grows with key length and with how much prefix the keys share. URLs (about 99 characters, long shared prefixes) see the largest saving; English words (about 9 characters, branchy) see the smallest. The standard trie's average branching factor is 1.0 to 1.3 (long single-child chains), which is exactly what compression removes.
2. **Walking many keys is faster in the compressed trie.** Enumeration and full traversal visit far fewer nodes, and the advantage grows with key length (20x on URLs).
3. **Point lookups are not faster in this implementation.** On short keys (words, IPv4) exact and prefix searches were about 1.6x to 2.5x slower in the compressed trie, because each hop scans a child list and compares an edge label instead of doing one dictionary lookup per character. On URLs the two are within noise. This is a CPython result: with a faster language the per-hop cost shrinks and the comparison could change.
4. **Insert and delete depend on the workload.** They are roughly even on words and IPv4 and much faster on URLs, where the standard trie allocates about 80 nodes per key.
5. **Read timings are noisy.** Per-query timings are a few microseconds and the min-max bands in `plots/scaling_reads.png` are wide, so only the large differences above should be trusted. The space numbers are deterministic and the same on every run.

![Read scaling](plots/scaling_reads.png)
![Build and traversal scaling](plots/scaling_build.png)
![Space](plots/space.png)

Caveats: URL sizes are capped at 15,000 keys because generating URLs is slow; the tries are pure Python, so absolute numbers say little about other languages; one machine, one Python build (recorded in every row of `results.csv`); the compressed trie's `_lcp` and lookup helpers were tuned during this work (an earlier version spent most of its time importing `os` on every hop), and an untuned version would look worse on lookups.

### Method ###

* Both tries are differentially tested against a Python `set` (`dev_tests/test_equivalence.py`, 300 seeded scenarios each, including the radix invariant). Every benchmark run also checks both tries against ground truth before any timing is recorded.
* Both tries receive identical, already de-duplicated keys; the key generation is outside the timed region, and generators are fully consumed before timing starts. Insert is reported both as the trie work only (`insert_ms`) and as the full API call including sorting and normalization (`insert_api_ms`).
* Reads use 4,000 queries per run (hits, plus near-miss keys for misses) repeated and averaged to beat the 100 ns timer resolution on Windows; the garbage collector is disabled while timing; memory is measured with `pympler.asizeof`.
* Each size is run with several seeds; the analysis reports medians and bootstrap intervals of the per-run ratios.

### History: invalid earlier results ###

The first version of this benchmark (summer 2025) reported the compressed trie as roughly ten times slower at exact search. Those numbers are wrong and are kept only in `benchmark_results/legacy_invalid/`. The compressed trie's batch insert and delete corrupted the tree, so its node count and memory were wrong, and the timing harness hid or distorted the work being measured. Both are fixed above.

### How to run ###

```
pip install -r requirements.txt
python dev_tests/test_equivalence.py     # correctness gate
python benchmarks.py                     # full run (hours; resumes if interrupted); --quick for a smoke test
python analyze.py                        # writes benchmark_results/summary.csv and plots/
```

## Credit/Sources: ##
- List of English words used for random sampling data: https://github.com/dwyl/english-words
- List of common English words for random sampling data: http://www.mit.edu/~ecprice/wordlist.10000
- Data source used for assigning probability in URL generation: https://w3techs.com/technologies
- Source for base URL Domains: [^fn1]

[^fn1]: Victor Le Pochat, Tom Van Goethem, Samaneh Tajalizadehkhoob, Maciej Korczyński, and Wouter Joosen. 2019. "Tranco: A Research-Oriented Top Sites Ranking Hardened Against Manipulation," Proceedings of the 26th Annual Network and Distributed System Security Symposium (NDSS 2019). https://doi.org/10.14722/ndss.2019.23386