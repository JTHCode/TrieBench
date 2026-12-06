# Differential tests: both tries are checked against a plain Python set.
# Run from the repo root:  python dev_tests/test_equivalence.py
# Exits non-zero on the first failing scenario, so it can gate a benchmark run.

import os
import random
import string
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tries.compressed_trie import CompressedTrie  # noqa: E402
from tries.standard_trie import Trie  # noqa: E402


def rand_word(rng, alpha, lo=1, hi=9):
    return "".join(rng.choice(alpha) for _ in range(rng.randint(lo, hi)))


def check_radix_invariant(trie):
    """Compressed form: every non-root, non-terminal node must branch (>= 2 children)."""
    stack = [(trie.root, True)]
    while stack:
        node, is_root = stack.pop()
        if not is_root and not node.is_terminal and node._degree() < 2:
            return False
        for label, child in node._iter_edges():
            if not label:
                return False
            stack.append((child, False))
    return True


def contents(trie):
    return set(trie.enumerate_prefix(""))


def run_scenario(T, seed):
    rng = random.Random(seed)
    alpha = rng.choice(["ab", "abc", string.ascii_lowercase])
    model = set()
    trie = T()

    def verify(step):
        assert contents(trie) == model, f"{step}: enumerate_prefix('') != model"
        for w in rng.sample(sorted(model), min(len(model), 40)):
            assert trie.search(w), f"{step}: stored word not found: {w!r}"
        for _ in range(40):
            w = rand_word(rng, alpha, 1, 10)
            assert bool(trie.search(w)) == (w in model), f"{step}: search({w!r}) wrong"
        for _ in range(15):
            p = rand_word(rng, alpha, 1, 3)
            want = {w for w in model if w.startswith(p)}
            assert set(trie.enumerate_prefix(p)) == want, f"{step}: enumerate_prefix({p!r}) wrong"
            assert (trie.prefix_search(p) not in (None, (None, ""))) == bool(want), f"{step}: prefix_search({p!r}) wrong"
        if T is CompressedTrie:
            assert check_radix_invariant(trie), f"{step}: radix invariant broken"

    for rnd in range(4):
        # batch insert (with duplicates), then a few single inserts
        batch = [rand_word(rng, alpha) for _ in range(rng.randint(1, 250))]
        trie.batch_insert(batch)
        model.update(w.casefold() for w in batch)
        for _ in range(10):
            w = rand_word(rng, alpha)
            trie.single_insert(w)
            model.add(w)
        verify(f"round {rnd} insert")

        # batch delete: half the words plus some that are absent
        if model:
            gone = rng.sample(sorted(model), len(model) // 2)
            absent = [w + "q" for w in gone[:5] if w + "q" not in model]
            deleted, missing = trie.batch_delete(gone + absent)
            assert (deleted, missing) == (len(gone), len(set(absent))), f"round {rnd}: delete counts {deleted},{missing}"
            model.difference_update(gone)
            verify(f"round {rnd} batch_delete")

        # single deletes
        for w in rng.sample(sorted(model), min(len(model), 10)):
            assert trie.single_delete(w), f"single_delete({w!r}) returned False"
            model.discard(w)
        assert not trie.single_delete("zzzzzzzzzzzz")
        verify(f"round {rnd} single_delete")

    # empty the trie completely: only the root should remain
    if model:
        trie.batch_delete(sorted(model))
    assert trie.count_nodes() == 1, f"nodes left after deleting everything: {trie.count_nodes()}"


def main():
    failures = 0
    for T in (Trie, CompressedTrie):
        bad = 0
        for seed in range(300):
            try:
                run_scenario(T, seed)
            except AssertionError as e:
                bad += 1
                if bad <= 3:
                    print(f"[FAIL] {T.__name__} seed={seed}: {e}")
        print(f"{T.__name__}: {300 - bad}/300 scenarios passed")
        failures += bad
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
