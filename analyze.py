"""Summarize benchmark_results/results.csv and draw the charts in plots/.

Run:  python analyze.py [results.csv]

Writes benchmark_results/summary.csv (medians, compressed/standard ratios and bootstrap 95%
intervals across runs) and four PNG charts. Ratios are always compressed / standard, so a
ratio below 1 means the compressed trie used less time or space.
"""

import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

RESULTS = sys.argv[1] if len(sys.argv) > 1 else os.path.join("benchmark_results", "results.csv")
SUMMARY = os.path.join("benchmark_results", "summary.csv")
PLOTS = "plots"
STD, CMP = "Standard Trie", "Compressed Trie"
COLORS = {STD: "#0072B2", CMP: "#E69F00"}
WORKLOAD_TITLES = {"words": "English words", "ips": "IPv4 addresses", "urls": "URLs"}

# column -> (label, unit divisor for display, lower is better)
METRICS = {
    "exact_hit_ns":            "Exact search (hit)",
    "exact_miss_ns":           "Exact search (miss)",
    "prefix_search_ns":        "Prefix search",
    "enumerate_ns_per_result": "Prefix enumeration, per result",
    "full_traversal_ms":       "Full traversal",
    "insert_ms":               "Bulk insert (trie work only)",
    "insert_api_ms":           "Bulk insert (full API call)",
    "delete_ms":               "Bulk delete",
    "memory_bytes":            "Memory",
    "node_count":              "Node count",
}
RATIO_ORDER = ["exact_hit_ns", "exact_miss_ns", "prefix_search_ns", "enumerate_ns_per_result",
               "full_traversal_ms", "insert_ms", "insert_api_ms", "delete_ms", "memory_bytes", "node_count"]

plt.rcParams.update({
    "figure.dpi": 150, "savefig.dpi": 150, "font.size": 10, "axes.spines.top": False,
    "axes.spines.right": False, "axes.grid": True, "grid.alpha": 0.25, "axes.titleweight": "bold",
})


def bootstrap_ci(values, n=4000, seed=0):
    values = np.asarray(values, dtype=float)
    if len(values) < 2:
        return float(values[0]), float(values[0])
    rng = np.random.default_rng(seed)
    meds = np.median(rng.choice(values, size=(n, len(values)), replace=True), axis=1)
    return float(np.percentile(meds, 2.5)), float(np.percentile(meds, 97.5))


def load():
    df = pd.read_csv(RESULTS)
    keys = ["workload", "workload_size", "run"]
    std = df[df.trie_type == STD].set_index(keys)
    cmp_ = df[df.trie_type == CMP].set_index(keys)
    common = std.index.intersection(cmp_.index)
    return df, std.loc[common], cmp_.loc[common]


def summarize(std, cmp_):
    rows = []
    for (wl, size), idx in std.groupby(level=["workload", "workload_size"]).groups.items():
        for col in list(METRICS) + ["avg_branching_factor"]:
            s, c = std.loc[idx, col], cmp_.loc[idx, col]
            ratio = (c / s).values
            lo, hi = bootstrap_ci(ratio)
            rows.append({
                "workload": wl, "workload_size": size, "metric": col, "runs": len(idx),
                "standard_median": s.median(), "compressed_median": c.median(),
                "ratio_median": float(np.median(ratio)), "ratio_ci_low": lo, "ratio_ci_high": hi,
            })
    out = pd.DataFrame(rows)
    out.to_csv(SUMMARY, index=False)
    return out


def chart_ratios(summary):
    workloads = [w for w in WORKLOAD_TITLES if w in summary.workload.unique()]
    fig, axes = plt.subplots(1, len(workloads), figsize=(5.2 * len(workloads), 5.6), sharey=True)
    axes = np.atleast_1d(axes)
    for ax, wl in zip(axes, workloads):
        sub = summary[summary.workload == wl]
        size = sub.workload_size.max()
        sub = sub[(sub.workload_size == size)].set_index("metric").loc[RATIO_ORDER]
        y = np.arange(len(sub))[::-1]
        for yi, (m, r) in zip(y, sub.iterrows()):
            good = r.ratio_median < 1
            color = "#2a9d5c" if good else "#c0392b"
            ax.plot([r.ratio_ci_low, r.ratio_ci_high], [yi, yi], color=color, lw=2, alpha=0.6)
            ax.plot(r.ratio_median, yi, "o", color=color, ms=7)
            ax.text(r.ratio_ci_high * 1.12, yi, f"{r.ratio_median:.2f}x", va="center", fontsize=8.5, color=color)
        ax.axvline(1, color="#333", lw=1)
        ax.set_xscale("log")
        ax.set_xlim(0.008, 60)
        ax.set_yticks(y)
        ax.set_yticklabels([METRICS[m] for m in sub.index])
        ax.set_title(f"{WORKLOAD_TITLES[wl]} ({size:,} keys)")
        ax.set_xlabel("compressed / standard (log scale)")
        ax.text(0.5, -0.17, "<- compressed uses less   |   compressed uses more ->", transform=ax.transAxes,
                ha="center", va="top", fontsize=7.5, color="#555")
    fig.suptitle("Compressed trie vs standard trie: ratio of time or space at the largest size (median across runs, 95% interval)",
                 fontsize=11, fontweight="bold", y=1.0)
    fig.tight_layout()
    fig.savefig(os.path.join(PLOTS, "ratios_by_workload.png"), bbox_inches="tight")
    plt.close(fig)


def scaling_chart(df, cols, titles, fname, suptitle, logy=True):
    workloads = [w for w in WORKLOAD_TITLES if w in df.workload.unique()]
    fig, axes = plt.subplots(len(workloads), len(cols), figsize=(3.6 * len(cols), 2.9 * len(workloads)), squeeze=False)
    for i, wl in enumerate(workloads):
        for j, col in enumerate(cols):
            ax = axes[i][j]
            for trie in (STD, CMP):
                g = df[(df.workload == wl) & (df.trie_type == trie)].groupby("workload_size")[col]
                x = g.median().index.values
                ax.plot(x, g.median().values, "-o", color=COLORS[trie], ms=4, label=trie)
                ax.fill_between(x, g.min().values, g.max().values, color=COLORS[trie], alpha=0.15, lw=0)
            ax.set_xscale("log")
            if logy:
                ax.set_yscale("log")
            if i == 0:
                ax.set_title(titles[j], fontsize=9.5)
            if j == 0:
                ax.set_ylabel(WORKLOAD_TITLES[wl])
            if i == len(workloads) - 1:
                ax.set_xlabel("keys stored")
    h, l = axes[0][0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper right", ncol=2, frameon=False)
    fig.suptitle(suptitle, fontsize=11, fontweight="bold", x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(os.path.join(PLOTS, fname), bbox_inches="tight")
    plt.close(fig)


def chart_space(df):
    d = df.copy()
    d["bytes_per_key"] = d.memory_bytes / d.workload_size
    d["nodes_per_key"] = d.node_count / d.workload_size
    scaling_chart(d, ["bytes_per_key", "nodes_per_key", "avg_branching_factor"],
                  ["Memory per key (bytes)", "Nodes per key", "Average branching factor"],
                  "space.png", "Space: the compressed trie stores far fewer nodes and bytes per key", logy=False)


def main():
    os.makedirs(PLOTS, exist_ok=True)
    df, std, cmp_ = load()
    summary = summarize(std, cmp_)
    chart_ratios(summary)
    scaling_chart(df, ["exact_hit_ns", "exact_miss_ns", "prefix_search_ns", "enumerate_ns_per_result"],
                  ["Exact search, hit (ns/query)", "Exact search, miss (ns/query)", "Prefix search (ns/query)",
                   "Enumeration (ns/result)"],
                  "scaling_reads.png", "Read operations as the key count grows (median line, min-max band)")
    scaling_chart(df, ["insert_ms", "delete_ms", "full_traversal_ms"],
                  ["Bulk insert, trie work only (ms)", "Bulk delete (ms)", "Full traversal (ms)"],
                  "scaling_build.png", "Build, tear-down and traversal as the key count grows (median line, min-max band)")
    chart_space(df)
    print(f"wrote {SUMMARY} and charts in {PLOTS}/")
    pd.set_option("display.width", 220, "display.max_columns", 20)
    big = summary[summary.groupby("workload").workload_size.transform("max") == summary.workload_size]
    print(big[["workload", "workload_size", "metric", "standard_median", "compressed_median", "ratio_median",
               "ratio_ci_low", "ratio_ci_high", "runs"]].round(3).to_string(index=False))


if __name__ == "__main__":
    main()
