#!/usr/bin/env python3
"""Aggregate benchmark JSON files into tables and figures.

Usage:  python3 analysis/analyze.py results/ [--out results/report]

Reads every <label>.json written by bench_qwen.py (skipping any 'warmup' folder), groups repetitions of the same
arm, and reports median and min-max across repetitions. An "arm" is the part of the label before '__'
(e.g. 'prefixaware__rag__rep2' -> arm 'prefixaware'); older labels without '__' fall back to the router name.

Outputs (in --out): runs.csv, summary.md, figures/*.png. Warnings are printed for anything that weakens a claim
(fewer than 3 repetitions, errors, missing hit rates, request imbalance).
"""
import argparse
import json
import math
import statistics as st
import sys
from pathlib import Path

import pandas as pd

METRICS = {
    "ttft_ms_p50": "TTFT p50 (ms)",
    "ttft_ms_p95": "TTFT p95 (ms)",
    "tpot_ms_p50": "TPOT p50 (ms)",
    "e2e_ms_p95": "E2E p95 (ms)",
    "out_tok_s": "Output tok/s",
    "prefix_hit_rate_pct": "Prefix hit rate (%)",
    "external_hit_pct": "LMCache external hit (%)",
    "imbalance": "Load imbalance (max/mean)",
}


def load(root: Path) -> pd.DataFrame:
    rows = []
    for p in sorted(root.rglob("*.json")):
        if "warmup" in p.parts or "report" in p.parts:
            continue
        try:
            d = json.loads(p.read_text())
            s, cfg = d["summary"], d.get("config", {})
        except Exception:
            continue
        label = s.get("label") or p.stem
        arm = label.split("__")[0] if "__" in label else (s.get("router") or label)
        per = d.get("per_replica") or {}
        done = [v.get("completed_requests") for v in per.values() if v.get("completed_requests") is not None]
        single = (s.get("replicas") in (1, "1")) or s.get("router") == "direct"   # one pod gets all traffic by design
        imbalance = (max(done) / (sum(done) / len(done))) if done and sum(done) > 0 and not single else None
        peaks = [v.get("kv_cache_peak_pct") for v in per.values() if v.get("kv_cache_peak_pct") is not None]
        rows.append(dict(
            file=str(p.relative_to(root)), experiment=p.parent.name, arm=arm, label=label,
            workload=s.get("workload"), concurrency=s.get("concurrency"), rate=s.get("rate"),
            requests=s.get("requests"), errors=s.get("errors"),
            ttft_ms_p50=s.get("ttft_ms_p50"), ttft_ms_p95=s.get("ttft_ms_p95"), ttft_ms_p99=s.get("ttft_ms_p99"),
            tpot_ms_p50=s.get("tpot_ms_p50"), e2e_ms_p95=s.get("e2e_ms_p95"),
            out_tok_s=s.get("out_tok_s"), prefix_hit_rate_pct=s.get("prefix_hit_rate_pct"),
            external_hit_pct=(s.get("external_prefix_hit_rate_pct")),
            imbalance=imbalance, kv_peak_pct=max(peaks) if peaks else None,
            start=s.get("start"),
        ))
    return pd.DataFrame(rows)


def agg(g: pd.Series):
    v = [x for x in g if x is not None and not (isinstance(x, float) and math.isnan(x))]
    if not v:
        return None
    return dict(med=st.median(v), lo=min(v), hi=max(v), n=len(v))


def fmt(a, digits=1):
    if a is None:
        return "n/a"
    if a["n"] == 1:
        return f"{a['med']:.{digits}f}"
    return f"{a['med']:.{digits}f} ({a['lo']:.{digits}f}-{a['hi']:.{digits}f})"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    root = Path(a.root)
    out = Path(a.out) if a.out else root / "report"
    df = load(root)
    if df.empty:
        sys.exit(f"no benchmark JSON files found under {root}")
    (out / "figures").mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "runs.csv", index=False)

    lines = ["# Results summary", "",
             "Values are the median across repetitions, with (min-max) when there is more than one.", ""]
    warnings = []
    keys = ["experiment", "workload", "concurrency"]
    for (exp, wl, conc), grp in df.groupby(keys, dropna=False):
        lines += [f"## {exp} | workload={wl} | concurrency={None if pd.isna(conc) else int(conc)}", "",
                  "| Arm | Reps | " + " | ".join(METRICS.values()) + " |",
                  "|---|---|" + "---|" * len(METRICS)]
        base = {}
        for arm, ag in grp.groupby("arm"):
            cells, n_runs = [], len(ag)
            for m in METRICS:
                r = agg(ag[m])
                cells.append(fmt(r, 1 if m != "prefix_hit_rate_pct" else 1))
                base[(arm, m)] = r
            lines.append(f"| {arm} | {n_runs} | " + " | ".join(cells) + " |")
            if n_runs < 3:
                warnings.append(f"{exp}/{wl}/{arm}: only {n_runs} run(s); do not claim differences smaller than run-to-run spread")
            if int(ag["errors"].fillna(0).sum()) > 0:
                warnings.append(f"{exp}/{wl}/{arm}: {int(ag['errors'].sum())} failed request(s); failures are excluded from latency stats")
            if ag["prefix_hit_rate_pct"].isna().all():
                warnings.append(f"{exp}/{wl}/{arm}: no prefix hit rate (Prometheus unreachable or caching off)")
            imb = agg(ag["imbalance"])
            if imb and imb["med"] > 1.25:
                warnings.append(f"{exp}/{wl}/{arm}: load imbalance {imb['med']:.2f}x (hot replica)")
            if "lmcache" in arm or "kvaware" in arm:
                ext = agg(ag["external_hit_pct"])
                if ext is None or ext["med"] == 0:
                    warnings.append(f"{exp}/{wl}/{arm}: LMCache external hit rate is 0 or missing: LMCache served nothing, "
                                    "so do not credit LMCache or KV-aware routing for any difference")
        arms = list(grp["arm"].unique())
        # vLLM's KV usage metric counts only blocks held by RUNNING requests; idle cached blocks show as free, so a low
        # value does not mean "no cache pressure". Pressure shows up as a hit-rate gap between routers instead.
        rr, pa = base.get(("roundrobin", "prefix_hit_rate_pct")), base.get(("prefixaware", "prefix_hit_rate_pct"))
        if rr and pa and abs(pa["med"] - rr["med"]) < 3:
            warnings.append(f"{exp}/{wl}: round-robin and prefix-aware hit rates are within 3 points: the prefix cache is "
                            "probably not under pressure, so routing cannot help (lower KV_BLOCKS or raise DOCS)")
        ref = "roundrobin" if "roundrobin" in arms else ("vllm" if "vllm" in arms else None)
        if ref and len(arms) > 1:
            lines += ["", f"Relative to `{ref}` (ratio of medians; >1 means higher):", ""]
            for arm in arms:
                if arm == ref:
                    continue
                parts = []
                for m in ("ttft_ms_p50", "ttft_ms_p95", "out_tok_s", "prefix_hit_rate_pct", "external_hit_pct"):
                    x, y = base.get((arm, m)), base.get((ref, m))
                    if x and y and y["med"]:
                        parts.append(f"{METRICS[m]} x{x['med'] / y['med']:.2f}")
                lines.append(f"- {arm}: " + ", ".join(parts))
        lines.append("")

    warnings = list(dict.fromkeys(warnings))   # de-duplicate, keep order
    if warnings:
        lines += ["## Warnings", ""] + [f"- {w}" for w in warnings] + [""]
    (out / "summary.md").write_text("\n".join(lines))

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        for (exp, wl, conc), grp in df.groupby(keys, dropna=False):
            arms = sorted(grp["arm"].unique())
            if len(arms) < 2:
                continue
            fig, axes = plt.subplots(1, 4, figsize=(15, 3.6))
            for ax, m in zip(axes, ["ttft_ms_p50", "ttft_ms_p95", "prefix_hit_rate_pct", "out_tok_s"]):
                meds, errs = [], [[], []]
                for arm in arms:
                    r = agg(grp[grp["arm"] == arm][m])
                    meds.append(r["med"] if r else 0)
                    errs[0].append(r["med"] - r["lo"] if r else 0)
                    errs[1].append(r["hi"] - r["med"] if r else 0)
                ax.bar(arms, meds, yerr=errs, capsize=4)
                ax.set_title(METRICS[m], fontsize=10)
                ax.tick_params(axis="x", rotation=25)
            fig.suptitle(f"{exp} | {wl} | concurrency {None if pd.isna(conc) else int(conc)}  (bars: median, whiskers: min-max)", fontsize=10)
            fig.tight_layout()
            name = f"{exp}_{wl}_c{'' if pd.isna(conc) else int(conc)}.png".replace("/", "_")
            fig.savefig(out / "figures" / name, dpi=130)
            plt.close(fig)
        # Concurrency sweep, if present (batching experiment)
        sweep = df[(df["concurrency"].notna()) & (df.groupby(["experiment", "arm", "workload"])["concurrency"].transform("nunique") > 2)]
        for (exp, arm, wl), grp in sweep.groupby(["experiment", "arm", "workload"]):
            g = grp.groupby("concurrency")[["out_tok_s", "ttft_ms_p50", "ttft_ms_p95"]].median().sort_index()
            fig, ax1 = plt.subplots(figsize=(6, 3.8))
            ax1.plot(g.index, g["out_tok_s"], marker="o", label="output tok/s")
            ax1.set_xscale("log", base=2); ax1.set_xlabel("concurrency"); ax1.set_ylabel("output tok/s")
            ax2 = ax1.twinx()
            ax2.plot(g.index, g["ttft_ms_p95"], marker="s", color="tab:red", label="TTFT p95 (ms)")
            ax2.set_ylabel("TTFT p95 (ms)")
            fig.suptitle(f"{exp} | {arm} | {wl}: throughput vs latency", fontsize=10)
            fig.tight_layout()
            fig.savefig(out / "figures" / f"{exp}_{arm}_{wl}_sweep.png", dpi=130)
            plt.close(fig)
    except ImportError:
        print("matplotlib not installed: skipped figures (pip install matplotlib)")

    print((out / "summary.md").read_text())
    print(f"\nWrote {out}/runs.csv, summary.md and figures/")


if __name__ == "__main__":
    main()
