"""Generate six clean, publication-quality figures (300 DPI PNG, SVG, PDF) for analysis/blog/REPORT.md."""
from pathlib import Path

import matplotlib as mpl
mpl.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch
from matplotlib.ticker import PercentFormatter
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
FIGURES = HERE / "figures"

PAIRS = pd.read_csv(DATA / "pairs.csv")
CLAUDE = PAIRS[PAIRS.cohort == "Claude"]
GPT = PAIRS[PAIRS.cohort.isin(["Astra", "Sol pilot", "Sol horizon"])]

# Restrained, colorblind-safe publication palette
FULL = "#3b526b"
BARE = "#0d8a7e"
WARN = "#c0563c"
INK = "#162230"
MUTED = "#526575"
SHADE = "#f3f6f9"
GRID = "#e6ebf0"
SPINE = "#8f9eab"
DIVIDER = "#d5dde5"

mpl.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Arial", "Helvetica", "DejaVu Sans"],
    "font.size": 10,
    "text.color": INK,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.spines.left": False,
    "axes.edgecolor": SPINE,
    "axes.linewidth": 0.9,
    "axes.axisbelow": True,
    "axes.titlepad": 10,
    "axes.titlesize": 10.6,
    "axes.titleweight": "bold",
    "legend.frameon": False,
    "xtick.color": MUTED,
    "ytick.color": INK,
    "ytick.major.size": 0,
    "xtick.major.size": 0,
    "xtick.major.pad": 5,
    "ytick.major.pad": 7,
    "grid.color": GRID,
    "grid.linewidth": 0.75,
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
    "svg.hashsalt": "research-eval-blog",
})

CLAUDE_ORDER = [
    ("opus-5-5", "Opus 5.5"),
    ("sonnet-5-5", "Sonnet 5.5"),
    ("haiku-5-5", "Haiku 5.5"),
    ("opus-4-5", "Opus 4.5"),
    ("sonnet-4-6", "Sonnet 4.6"),
    ("haiku-4-5", "Haiku 4.5"),
]

GPT_ORDER = [
    ("gpt-6.3-astra", "GPT-6.3 Astra"),
    ("gpt-6.2-sol", "GPT-6.2 Sol"),
    ("gpt-6-sol", "GPT-6 Sol"),
]


def save(fig, name):
    FIGURES.mkdir(parents=True, exist_ok=True)
    for ext in ("png", "svg", "pdf"):
        kwargs = dict(bbox_inches="tight", pad_inches=0.18)
        if ext == "png":
            kwargs["dpi"] = 300
            kwargs["metadata"] = {"Date": None}
        elif ext == "svg":
            kwargs["metadata"] = {"Date": None}
        fig.savefig(FIGURES / f"{name}.{ext}", **kwargs)
    plt.close(fig)


def frontier_overview():
    """Figure 1: Side-by-side Full vs. Bare verifier scores (A) and token change (B)."""
    items = []
    for key, label in CLAUDE_ORDER:
        items.append(("row", label, CLAUDE[CLAUDE.model == key]))
    items.append(("gap", None, None))
    for key, label in GPT_ORDER:
        items.append(("row", label, GPT[GPT.model == key]))

    y_pos = []
    cur = 0.0
    for kind, _, _ in items:
        y_pos.append(cur)
        cur += 0.50 if kind == "gap" else 0.96

    fig, (left, right) = plt.subplots(
        1, 2, figsize=(8.8, 5.25),
        gridspec_kw={"width_ratios": [1.55, 1.0], "wspace": 0.14},
    )
    fig.subplots_adjust(left=0.19, right=0.97, top=0.80, bottom=0.11)
    fig.text(0.015, 0.965, "Full vs. bare performance and token usage", ha="left", va="top",
             fontsize=13, fontweight="bold", color=INK)
    handles = [Patch(color=FULL, label="Full"), Patch(color=BARE, label="Bare")]
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.01, 0.910),
               ncol=2, handlelength=1.1, handleheight=0.75, columnspacing=1.4, fontsize=9.4)
    shown = pd.concat([CLAUDE, GPT])
    fig.text(0.97, 0.880, f"n = {len(shown)} paired runs \u00b7 {shown.task.nunique()} tasks", ha="right",
             va="center", fontsize=9.4, color=MUTED)

    for ax, title in zip((left, right), ("A  Mean verifier score", "B  Token change")):
        ax.set_ylim(cur - 0.35, -0.55)
        ax.set_title(title, loc="left", fontsize=10.4, pad=10)
        ax.grid(axis="x")
        ax.xaxis.set_major_formatter(PercentFormatter(100, decimals=0))

    left.set_xlim(0, 105)
    left.set_xticks(range(0, 101, 25))
    right.set_xlim(-66, 3)
    right.set_xticks([-60, -40, -20, 0])
    right.set_yticks([])
    right.axvline(0, color=INK, lw=1.0, zorder=3)

    yticks, ylabels = [], []
    for yi, (kind, label, d) in zip(y_pos, items):
        if kind == "gap":
            left.axhline(yi, color=DIVIDER, lw=0.9, ls="--", zorder=0)
            right.axhline(yi, color=DIVIDER, lw=0.9, ls="--", zorder=0)
        else:
            yticks.append(yi)
            ylabels.append(label)
            for arm, color, offset in [("full", FULL, -0.165), ("bare", BARE, 0.165)]:
                val = 100.0 * d["frac_" + arm].mean()
                left.barh(yi + offset, val, 0.29, color=color, edgecolor="none", zorder=2)
            chg = 100.0 * (d.tokens_bare.sum() / d.tokens_full.sum() - 1.0)
            right.barh(yi, chg, 0.46, color=BARE, edgecolor="none", zorder=2)

    left.set_yticks(yticks, ylabels)
    left.set_xlabel("Mean verifier score (%)", fontsize=9.2, color=MUTED, labelpad=6)
    right.set_xlabel("Token change (%)", fontsize=9.2, color=MUTED, labelpad=6)

    save(fig, "frontier_overview")


def token_breakdown():
    """Figure 3: Clean mean input vs. output tokens per run."""
    astra = PAIRS[PAIRS.cohort == "Astra"]
    groups = [
        ("Claude", CLAUDE, [3.0, 2.05]),
        ("GPT-6.3 Astra", astra, [0.75, -0.20]),
    ]

    fig, ax = plt.subplots(figsize=(8.0, 3.65))
    fig.subplots_adjust(left=0.22, right=0.95, top=0.77, bottom=0.16)
    fig.text(0.02, 0.96, "Mean tokens per run", ha="left", va="top",
             fontsize=13, fontweight="bold", color=INK)
    handles = [Patch(color=FULL, label="Input"), Patch(color=BARE, label="Output")]
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.015, 0.88),
               ncol=2, handlelength=1.1, handleheight=0.75, columnspacing=1.4, fontsize=9.5)

    ax.grid(axis="x")
    ax.set_xlim(0, 495000)
    ax.set_xticks(np.arange(0, 400001, 100000), ["0", "100k", "200k", "300k", "400k"])
    ax.set_ylim(-0.75, 3.55)

    ytick_pos, ytick_lbl = [], []
    for gname, d, ypos in groups:
        for arm, yi in zip(("full", "bare"), ypos):
            ytick_pos.append(yi)
            ytick_lbl.append(f"{gname} \u00b7 {arm.capitalize()}")
            in_v = d["in_tok_" + arm].mean()
            out_v = d["out_tok_" + arm].mean()
            ax.barh(yi, in_v, 0.54, color=FULL, zorder=2)
            ax.barh(yi, out_v, 0.54, left=in_v, color=BARE, zorder=2)

        in_save = d.in_tok_full.mean() - d.in_tok_bare.mean()
        tot_save = d.tokens_full.mean() - d.tokens_bare.mean()
        share = 100.0 * in_save / tot_save
        bx = 380000
        y_top, y_bot = ypos[0], ypos[1]
        ax.plot([bx - 8000, bx, bx, bx - 8000], [y_top, y_top, y_bot, y_bot],
                color=BARE, lw=1.25, zorder=3)
        ax.text(bx + 10000, 0.5 * (y_top + y_bot), f"{share:.0f}% input",
                va="center", ha="left", fontsize=9.5, fontweight="bold", color=BARE)

    ax.axhline(1.40, color=DIVIDER, lw=0.9, ls="--", zorder=0)
    ax.set_yticks(ytick_pos, ytick_lbl)
    ax.set_xlabel("Mean tokens per run", fontsize=9.4, color=MUTED, labelpad=6)

    save(fig, "token_breakdown")


def component_ablations():
    """Figure 4: Clean single-panel leave-one-out component ablations on Claude."""
    comp = pd.read_csv(DATA / "components.csv")
    order = [
        ("full", "Full"),
        ("no_truncate", "\u2212 Truncate"),
        ("no_tips", "\u2212 Tips"),
        ("no_plan", "\u2212 Plan"),
        ("no_verify", "\u2212 Verify"),
        ("bare", "Bare"),
    ]
    full_tok = comp[comp.config == "full"].tokens.sum()
    y = np.array([0.0, 1.05, 1.95, 2.85, 3.75, 4.80])
    pcts = [100.0 * (comp[comp.config == cfg].tokens.sum() / full_tok - 1.0) for cfg, _ in order]
    scores = [100.0 * comp[comp.config == cfg].frac.mean() for cfg, _ in order]

    fig, ax = plt.subplots(figsize=(7.6, 4.15))
    fig.subplots_adjust(left=0.18, right=0.94, top=0.83, bottom=0.15)
    fig.text(0.02, 0.96, "Component ablations on Claude", ha="left", va="top",
             fontsize=13, fontweight="bold", color=INK)

    ax.set_ylim(5.35, -0.75)
    ax.set_xlim(-50, 16)
    ax.set_xticks([-40, -20, 0])
    ax.xaxis.set_major_formatter(PercentFormatter(100, decimals=0))
    ax.set_yticks(y, [lbl for _, lbl in order])
    ax.get_yticklabels()[0].set_weight("bold")
    ax.get_yticklabels()[-1].set_weight("bold")
    ax.grid(axis="x")
    ax.axvline(0, color=INK, lw=1.0, zorder=3)
    ax.axhline(0.52, color=DIVIDER, lw=0.8, ls="--", zorder=0)
    ax.axhline(4.28, color=DIVIDER, lw=0.8, ls="--", zorder=0)

    for yi, (cfg, _), v, sc in zip(y, order, pcts, scores):
        if cfg != "full":
            ax.barh(yi, v, 0.50, color=BARE, edgecolor="none", zorder=2)
        ax.text(3.2, yi, f"{sc:.0f}%", va="center", ha="left",
                fontsize=9.3, fontweight="bold" if cfg in ("full", "bare") else "normal", color=INK)

    ax.text(3.2, -0.58, "Score", fontsize=8.9, fontweight="bold", color=MUTED, va="bottom", ha="left")
    ax.set_xlabel("Token change vs. full (%)", fontsize=9.4, color=MUTED, labelpad=6)

    save(fig, "component_ablations")


def opencode_ablations():
    """Figure 5: Instruction ablations in OpenCode's native prompt (GPT-6.2 Sol)."""
    df = pd.read_csv(DATA / "opencode_phase2.csv")
    df = df[(df.model == "gpt-6.2-sol") & (df.arm != "native")].copy()
    labels = {
        "M24": "\u2212 Mistake correction",
        "R44_M24": "\u2212 Recovery & correction",
        "toggle_p": "\u2212 Persistence",
        "R44": "\u2212 Blocker recovery",
        "V55": "\u2212 Verification",
        "toggle_p_remove_q": "\u2212 Persistence & parallel",
        "ALL": "\u2212 All five",
        "remove_q": "\u2212 Parallel tool calls",
    }
    df["label"] = df.arm.map(labels)
    df = df.sort_values("tok_change").reset_index(drop=True)

    y = np.arange(len(df), dtype=float)
    fig, ax = plt.subplots(figsize=(7.8, 4.45))
    fig.subplots_adjust(left=0.28, right=0.95, top=0.80, bottom=0.14)
    fig.text(0.02, 0.965, "Instruction ablations in OpenCode (GPT-6.2 Sol)", ha="left", va="top",
             fontsize=13, fontweight="bold", color=INK)
    handles = [
        Patch(color=BARE, label="Fewer tokens"),
        Patch(color=WARN, label="More tokens"),
    ]
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.015, 0.90),
               ncol=2, handlelength=1.1, handleheight=0.75, columnspacing=1.4, fontsize=9.4)

    ax.set_ylim(len(df) - 0.40, -0.75)
    ax.set_xlim(-35, 45)
    ax.set_xticks([-30, -15, 0, 15, 30])
    ax.xaxis.set_major_formatter(PercentFormatter(100, decimals=0))
    ax.set_yticks(y, df["label"])
    ax.grid(axis="x")
    ax.axvline(0, color=INK, lw=1.0, zorder=3)

    colors = [BARE if v < 0 else WARN for v in df.tok_change]
    ax.barh(y, df.tok_change, 0.52, color=colors, edgecolor="none", zorder=2)

    ax.text(35.5, -0.58, "Solved", fontsize=8.9, fontweight="bold", color=MUTED, va="bottom", ha="left")
    for yi, r in zip(y, df.itertuples()):
        ax.text(35.5, yi, f"{int(r.passes)}/{int(r.n)}", va="center", ha="left", fontsize=9.3, color=INK)

    ax.set_xlabel("Token change vs. native (%)", fontsize=9.4, color=MUTED, labelpad=6)

    save(fig, "opencode_ablations")


def open_weights():
    """Figure 6: Clean Pre-RL vs. Modern RL comparison on local coding tasks."""
    runs = pd.read_csv(DATA / "open_weights.csv")
    wide = runs.pivot(index=["era", "model", "task"], columns="config", values=["score", "tokens"])
    assert len(wide) == 56 and not wide.isna().any().any()
    wide.columns = [("frac" if k == "score" else k) + "_" + arm for k, arm in wide.columns]

    items = [
        ("row", "Pre-RL", wide.loc["pre_rl"], True),
        ("row", "Llama 3.1 8B", wide.loc["pre_rl"].loc["llama-3.1-8b"], False),
        ("row", "Qwen2.5 7B", wide.loc["pre_rl"].loc["qwen2.5-7b"], False),
        ("row", "Gemma 2 9B", wide.loc["pre_rl"].loc["gemma-2-9b"], False),
        ("gap", None, None, False),
        ("row", "Modern RL", wide.loc["modern_rl"], True),
        ("row", "Qwen3 4B (2507)", wide.loc["modern_rl"].loc["qwen3-4b-2507"], False),
        ("row", "Qwen3.5 4B", wide.loc["modern_rl"].loc["qwen3.5-4b"], False),
        ("row", "Qwen3.5 9B", wide.loc["modern_rl"].loc["qwen3.5-9b"], False),
        ("row", "Gemma 4 E4B", wide.loc["modern_rl"].loc["gemma-4-e4b"], False),
    ]

    y_pos = []
    cur = 0.0
    for kind, _, _, _ in items:
        y_pos.append(cur)
        cur += 0.50 if kind == "gap" else 0.98

    fig, (left, right) = plt.subplots(
        1, 2, figsize=(8.8, 5.55),
        gridspec_kw={"width_ratios": [1.55, 1.0], "wspace": 0.14},
    )
    fig.subplots_adjust(left=0.19, right=0.97, top=0.80, bottom=0.10)
    fig.text(0.015, 0.965, "Pre-RL vs. Modern RL on local coding tasks", ha="left", va="top",
             fontsize=13, fontweight="bold", color=INK)
    handles = [
        Patch(color=FULL, label="Full"),
        Patch(color=BARE, label="Bare"),
        Patch(color=WARN, label="Higher tokens"),
    ]
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.01, 0.910),
               ncol=3, handlelength=1.1, handleheight=0.75, columnspacing=1.3, fontsize=9.3)

    for ax, title in zip((left, right), ("A  Mean verifier score", "B  Token change")):
        ax.set_ylim(cur - 0.35, -0.55)
        ax.set_title(title, loc="left", fontsize=10.4, pad=10)
        ax.grid(axis="x")
        ax.xaxis.set_major_formatter(PercentFormatter(100, decimals=0))

    left.set_xlim(0, 100)
    left.set_xticks(range(0, 101, 25))
    right.set_xlim(-66, 16)
    right.set_xticks([-50, -25, 0])
    right.set_yticks([])
    right.axvline(0, color=INK, lw=1.0, zorder=3)

    yticks, ylabels, bold_flags = [], [], []
    for yi, (kind, label, d, pooled) in zip(y_pos, items):
        if kind == "gap":
            left.axhline(yi, color=DIVIDER, lw=0.9, ls="--", zorder=0)
            right.axhline(yi, color=DIVIDER, lw=0.9, ls="--", zorder=0)
        else:
            yticks.append(yi)
            ylabels.append(label)
            bold_flags.append(pooled)
            if pooled:
                left.axhspan(yi - 0.44, yi + 0.44, color=SHADE, zorder=-2)
                right.axhspan(yi - 0.44, yi + 0.44, color=SHADE, zorder=-2)
            for arm, color, offset in [("full", FULL, -0.17), ("bare", BARE, 0.17)]:
                val = 100.0 * d["frac_" + arm].mean()
                left.barh(yi + offset, val, 0.29, color=color, edgecolor="none", zorder=2)
                if pooled:
                    left.text(val + 1.6, yi + offset, f"{val:.0f}%", va="center", ha="left",
                              fontsize=9.1, fontweight="bold", color=INK)

            chg = 100.0 * (d.tokens_bare.sum() / d.tokens_full.sum() - 1.0)
            right.barh(yi, chg, 0.46, color=BARE if chg < 0 else WARN, edgecolor="none", zorder=2)
            if pooled:
                right.text(chg - 1.6, yi, f"\u2212{abs(chg):.0f}%", va="center", ha="right",
                           fontsize=9.2, fontweight="bold", color=INK)

    left.set_yticks(yticks, ylabels)
    for tick, is_bold in zip(left.get_yticklabels(), bold_flags):
        if is_bold:
            tick.set_weight("bold")
    left.set_xlabel("Mean verifier score (%)", fontsize=9.2, color=MUTED, labelpad=6)
    right.set_xlabel("Token change (%)", fontsize=9.2, color=MUTED, labelpad=6)

    save(fig, "open_weights")


def native_codex():
    """Figure 5: Native Codex CLI, stock (full) vs. stripped (bare), across four GPT models."""
    pairs = pd.read_csv(DATA / "native_codex.csv")
    items = [("All native Codex", pairs, True)] + [
        (label, pairs[pairs.model == key], False)
        for key, label in [("gpt-6.3-astra", "GPT-6.3 Astra"), ("gpt-6.2-sol", "GPT-6.2 Sol"),
                           ("gpt-6.1-terra", "GPT-6.1 Terra"), ("gpt-6-luna", "GPT-6 Luna")]
    ]
    y_pos = [0.0] + [1.15 + 0.98 * i for i in range(len(items) - 1)]
    cur = y_pos[-1] + 0.98

    fig, (left, right) = plt.subplots(
        1, 2, figsize=(8.8, 4.35),
        gridspec_kw={"width_ratios": [1.55, 1.0], "wspace": 0.14},
    )
    fig.subplots_adjust(left=0.19, right=0.97, top=0.76, bottom=0.13)
    fig.text(0.015, 0.965, "Native Codex CLI: full vs. bare", ha="left", va="top",
             fontsize=13, fontweight="bold", color=INK)
    handles = [
        Patch(color=FULL, label="Full"),
        Patch(color=BARE, label="Bare"),
    ]
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.01, 0.895),
               ncol=2, handlelength=1.1, handleheight=0.75, columnspacing=1.3, fontsize=9.3)
    fig.text(0.97, 0.862, f"n = {len(pairs)} paired runs", ha="right", va="center",
             fontsize=9.4, color=MUTED)

    for ax, title in zip((left, right), ("A  Mean verifier score", "B  Token change")):
        ax.set_ylim(cur - 0.35, -0.55)
        ax.set_title(title, loc="left", fontsize=10.4, pad=10)
        ax.grid(axis="x")
        ax.xaxis.set_major_formatter(PercentFormatter(100, decimals=0))
    left.set_xlim(0, 105)
    left.set_xticks(range(0, 101, 25))
    right.set_xlim(-66, 3)
    right.set_xticks([-60, -40, -20, 0])
    right.set_yticks([])
    right.axvline(0, color=INK, lw=1.0, zorder=3)
    for ax in (left, right):
        ax.axhline(0.62, color=DIVIDER, lw=0.9, ls="--", zorder=0)

    for yi, (label, d, pooled) in zip(y_pos, items):
        if pooled:
            left.axhspan(yi - 0.44, yi + 0.44, color=SHADE, zorder=-2)
            right.axhspan(yi - 0.44, yi + 0.44, color=SHADE, zorder=-2)
        for arm, color, offset in [("full", FULL, -0.165), ("bare", BARE, 0.165)]:
            val = 100.0 * d["frac_" + arm].mean()
            left.barh(yi + offset, val, 0.29, color=color, edgecolor="none", zorder=2)
            if pooled:
                left.text(val + 1.6, yi + offset, f"{val:.0f}%", va="center", ha="left",
                          fontsize=9.1, fontweight="bold", color=INK)
        chg = 100.0 * (d.tokens_bare.sum() / d.tokens_full.sum() - 1.0)
        right.barh(yi, chg, 0.46, color=BARE, edgecolor="none", zorder=2)
        if pooled:
            right.text(chg - 1.6, yi, f"\u2212{abs(chg):.0f}%", va="center", ha="right",
                       fontsize=9.1, fontweight="bold", color=INK)

    left.set_yticks(y_pos, [label for label, _, _ in items])
    left.get_yticklabels()[0].set_weight("bold")
    left.set_xlabel("Mean verifier score (%)", fontsize=9.2, color=MUTED, labelpad=6)
    right.set_xlabel("Token change (%)", fontsize=9.2, color=MUTED, labelpad=6)

    save(fig, "native_codex")


if __name__ == "__main__":
    frontier_overview()
    token_breakdown()
    component_ablations()
    opencode_ablations()
    open_weights()
    native_codex()
