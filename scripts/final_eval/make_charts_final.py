import json, os, sys
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
S = sys.argv[1]
A = json.load(open(f"{S}/agent_stats.json")); R = json.load(open(f"{S}/rag_stats.json"))
INK, INK2, GRID, AXIS, SURF = "#1a1a19", "#5c5b55", "#e1e0d9", "#c3c2b7", "#fcfcfb"
C = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]
plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11, "axes.edgecolor": AXIS, "axes.labelcolor": INK2,
                     "xtick.color": INK2, "ytick.color": INK2, "figure.facecolor": SURF, "axes.facecolor": SURF, "savefig.facecolor": SURF})
OUT = os.path.expanduser("~/Downloads")
NOTE = "Macro-F1 over 140 compliance tasks; mean ± std over 4 runs, each model's recommended sampling."
def style(ax):
    ax.set_ylim(0, 1.0); ax.yaxis.grid(True, color=GRID, linewidth=0.8); ax.set_axisbelow(True)
    for s in ("top", "right", "left"): ax.spines[s].set_visible(False)
    ax.tick_params(axis="y", length=0); ax.tick_params(axis="x", length=0); ax.set_ylabel("Macro-F1")
def bar(ax, x, mv, w, color, fs=9.5):
    m, sd = mv
    ax.bar(x, m, w, color=color, edgecolor=SURF, linewidth=1.5, zorder=3)
    ax.errorbar(x, m, yerr=sd, fmt="none", ecolor=INK, elinewidth=1.1, capsize=3, zorder=4)
    ax.text(x, m + sd + 0.015, f"{m:.2f}", ha="center", va="bottom", fontsize=fs, color=INK, zorder=4)
keys = {"Qwen3.5-4B": "qwen3.5-4b", "Qwen3.5-9B": "qwen3.5-9b", "DeepSeek-V4.1-Flash": "dsv41flash"}
# Chart 1
methods = ["pi (agent)", "RAG (BM25, k=8)", "Oracle (gold sentences only)", "No retrieval"]
fig, ax = plt.subplots(figsize=(9.5, 5.2), dpi=200); w = 0.19
for i, (lab, k) in enumerate(keys.items()):
    vals = [A[f"pi + {k}"]["macro"], R[f"bm25 {k}"]["macro"], R[f"oracle {k}"]["macro"], R[f"none {k}"]["macro"]]
    for j, v in enumerate(vals): bar(ax, i + (j - 1.5) * (w + 0.02), v, w, C[j])
ax.set_xticks(range(3), list(keys), color=INK, fontsize=11.5); style(ax)
ax.legend([plt.Rectangle((0, 0), 1, 1, color=c) for c in C], methods, ncols=4, loc="upper center", bbox_to_anchor=(0.5, 1.13),
          frameon=False, fontsize=10, handlelength=1.0, columnspacing=1.4, labelcolor=INK)
ax.set_title("Pesticide label compliance: agent vs. RAG vs. oracle", loc="left", color=INK, fontsize=13.5, fontweight="bold", pad=34)
fig.text(0.01, 0.01, NOTE, fontsize=8.5, color=INK2); fig.tight_layout(rect=(0, 0.03, 1, 1))
fig.savefig(os.path.join(OUT, "compliance_methods_by_model.png"))
# Chart 2
labels = ["pi + Qwen3.5-4B", "pi + Qwen3.5-9B", "pi + DeepSeek-V4.1-Flash", "DR-Tulu2-4B\n(own harness)"]
v2 = [A[f"pi + {k}"]["macro"] for k in keys.values()] + [A["DR-Tulu2 (own harness)"]["macro"]]
fig, ax = plt.subplots(figsize=(7.5, 5.0), dpi=200)
for i, (v, c) in enumerate(zip(v2, [C[0]] * 3 + [C[2]])): bar(ax, i, v, 0.55, c)
ax.set_xticks(range(4), labels, color=INK, fontsize=10.5); style(ax)
ax.legend([plt.Rectangle((0, 0), 1, 1, color=C[0]), plt.Rectangle((0, 0), 1, 1, color=C[2])], ["pi agent", "DR-Tulu2 (search-trained, 4B)"],
          ncols=2, loc="upper center", bbox_to_anchor=(0.5, 1.12), frameon=False, fontsize=10, handlelength=1.0, labelcolor=INK)
ax.set_title("Agents: pi vs. DR-Tulu2", loc="left", color=INK, fontsize=13.5, fontweight="bold", pad=32)
fig.text(0.01, 0.01, NOTE, fontsize=8.5, color=INK2); fig.tight_layout(rect=(0, 0.03, 1, 1))
fig.savefig(os.path.join(OUT, "compliance_agents_pi_vs_drtulu2.png"))
# Chart 3
kinds = ["Scenario (n=50)", "Structured (n=50)", "Counterfactual scenario (n=20)", "Counterfactual structured (n=20)"]
fig, ax = plt.subplots(figsize=(10, 5.4), dpi=200)
for i, k in enumerate(keys.values()):
    kv = A[f"pi + {k}"]["kinds"]
    for j, kk in enumerate(("case", "struct", "cfx", "cfxstruct")): bar(ax, i + (j - 1.5) * (w + 0.02), kv[kk], w, C[j])
ax.set_xticks(range(3), [f"pi + {l}" for l in keys], color=INK, fontsize=11.5); style(ax)
ax.legend([plt.Rectangle((0, 0), 1, 1, color=c) for c in C], kinds, ncols=2, loc="upper center", bbox_to_anchor=(0.5, 1.17),
          frameon=False, fontsize=10, handlelength=1.0, columnspacing=1.6, labelcolor=INK)
ax.set_title("pi agent by input type: scenarios, structured fields, and counterfactuals", loc="left", color=INK, fontsize=13.5, fontweight="bold", pad=52)
fig.text(0.01, 0.01, "Macro-F1 per task type; mean ± std over 4 runs. Counterfactual sets are small (20 tasks), so they are noisier.", fontsize=8.5, color=INK2)
fig.tight_layout(rect=(0, 0.03, 1, 1)); fig.savefig(os.path.join(OUT, "compliance_pi_by_input_type.png"))
print("ok")
