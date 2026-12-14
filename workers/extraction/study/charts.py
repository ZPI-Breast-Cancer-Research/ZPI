"""The charts of the report. Colour belongs to the model, values are written on the marks."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

BLUE, DARK, LIGHT = "#257de0", "#0d366b", "#cde2fb"
KINDS = {
    "pominięte": ("#1c5cab", "white"),
    "nadmiarowe": ("#5598e7", "white"),
    "złe wartości": ("#b7d3f6", "#191919"),
}
INK, SOFT, GRID = "#191919", "#666666", "#e7e7e7"
plt.rcParams.update(
    {
        "font.family": "DejaVu Sans",
        "font.size": 9,
        "text.color": INK,
        "axes.edgecolor": GRID,
        "axes.labelcolor": SOFT,
        "xtick.color": SOFT,
        "ytick.color": INK,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.spines.left": False,
        "axes.grid": True,
        "axes.grid.axis": "x",
        "axes.axisbelow": True,
        "grid.color": GRID,
    }
)


def comma(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", ",").replace("-", "−")


def save(figure, directory: Path, name: str) -> None:
    """Without dates inside, so the same results give the same files."""
    figure.savefig(directory / f"{name}.png", dpi=200, bbox_inches="tight")
    figure.savefig(directory / f"{name}.pdf", bbox_inches="tight", metadata={"CreationDate": None})
    plt.close(figure)


def differences(rows: list[tuple[str, float, float, float]], directory: Path, name: str) -> None:
    """Label, difference, low, high: points with intervals around zero."""
    figure, axis = plt.subplots(figsize=(6.4, 0.6 * len(rows) + 1))
    for y, (_, value, low, high) in enumerate(rows):
        axis.plot([low, high], [y, y], color=BLUE, lw=2, solid_capstyle="round")
        axis.plot(value, y, "o", ms=8, color=BLUE, mec="white", mew=1.5)
        axis.annotate(comma(value), (value, y), (0, 8), textcoords="offset points", ha="center")
    axis.axvline(0, color=SOFT, lw=1)
    axis.set_yticks(range(len(rows)), [r[0] for r in rows])
    axis.set_ylim(len(rows) - 0.4, -0.7)
    axis.tick_params(length=0)
    axis.xaxis.set_major_formatter(lambda v, _: comma(v))
    axis.set_xlabel("różnica dokładności pól (na prawo od zera: lepszy pierwszy model)")
    save(figure, directory, name)


def errors(rows: list[tuple[str, int, int, int]], directory: Path, name: str) -> None:
    """Model, missed, spurious, wrong: stacked bars."""
    figure, axis = plt.subplots(figsize=(6.4, 0.6 * len(rows) + 1.1))
    longest = max(sum(r[1:]) for r in rows)
    left = [0] * len(rows)
    for i, (kind, (color, ink)) in enumerate(KINDS.items(), start=1):
        sizes = [r[i] for r in rows]
        axis.barh(range(len(rows)), sizes, 0.5, left=left, color=color, ec="white", lw=1.5)
        axis.barh(0, 0, color=color, label=kind)
        for y, size in enumerate(sizes):
            if size > 0.05 * longest:
                axis.text(left[y] + size / 2, y, size, ha="center", va="center", color=ink)
        left = [a + b for a, b in zip(left, sizes, strict=True)]
    for y, total in enumerate(left):
        axis.annotate(
            str(total),
            (total, y),
            (5, 0),
            textcoords="offset points",
            va="center",
            fontweight="bold",
        )
    axis.set_yticks(range(len(rows)), [r[0] for r in rows])
    axis.invert_yaxis()
    axis.tick_params(length=0)
    axis.set_xlabel("liczba błędów (pogrubiona: razem)")
    axis.legend(ncols=3, frameon=False, loc="lower left", bbox_to_anchor=(0, 1), labelcolor=SOFT)
    save(figure, directory, name)


def spread(rows: list[tuple[str, list[float]]], directory: Path, name: str) -> None:
    """Similarity of all pairs in each set: box plots on one scale."""
    figure, axis = plt.subplots(figsize=(6.4, 0.5 * len(rows) + 1))
    axis.boxplot(
        [r[1] for r in rows],
        vert=False,
        widths=0.45,
        patch_artist=True,
        whis=(0, 100),
        boxprops={"facecolor": LIGHT, "edgecolor": BLUE},
        medianprops={"color": DARK, "lw": 2},
        whiskerprops={"color": BLUE},
        capprops={"color": BLUE},
    )
    axis.set_yticks(range(1, len(rows) + 1), [r[0] for r in rows])
    axis.invert_yaxis()
    axis.tick_params(length=0)
    axis.set_xlim(0, 1)
    axis.xaxis.set_major_formatter(lambda v, _: comma(v, 1))
    axis.set_xlabel("podobieństwo dwóch opisów (0: nic wspólnego, 1: identyczne)")
    save(figure, directory, name)


def errors_left(shares: list[float], directory: Path, name: str) -> None:
    """Share of errors left after the k most uncertain reports are checked."""
    n = len(shares) - 1
    figure, axis = plt.subplots(figsize=(6.4, 3.2))
    axis.grid(True, axis="y")
    axis.plot([0, n], [1, 0], color=SOFT, lw=1.2, ls="--", label="losowa kolejność")
    axis.plot(range(n + 1), shares, color=BLUE, lw=2, label="od najbardziej niepewnych")
    axis.legend(frameon=False, labelcolor=SOFT, loc="upper right")
    axis.yaxis.set_major_formatter(lambda v, _: f"{v:.0%}")
    axis.set_ylim(0, 1.02)
    axis.set_xlim(0, n)
    axis.set_xlabel("liczba sprawdzonych opisów")
    axis.set_ylabel("błędy, które zostały")
    save(figure, directory, name)
