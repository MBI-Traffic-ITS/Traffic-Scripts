"""Shared matplotlib styling: validated categorical palette + recessive axes."""

import matplotlib as mpl
import matplotlib.pyplot as plt

# Categorical slots, fixed order (validated for CVD-safe adjacent pairs).
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#4a3aa7", "#e34948"]
BLUE, ORANGE, AQUA, YELLOW, MAGENTA, GREEN, VIOLET, RED = SERIES
# Sequential blue ramp (light -> dark) for magnitude encodings.
SEQ_BLUE = ["#cde2fb", "#b7d3f6", "#9ec5f4", "#86b6ef", "#6da7ec", "#5598e7",
            "#3987e5", "#2a78d6", "#256abf", "#1c5cab", "#184f95", "#104281", "#0d366b"]
SEQ_CMAP = mpl.colors.LinearSegmentedColormap.from_list("seq_blue", SEQ_BLUE)
TEXT, TEXT2, MUTED, GRID, SURFACE = "#0b0b0b", "#52514e", "#8a8985", "#e6e5e1", "#fcfcfb"


def _patch_savefig_retry(tries: int = 6, wait: float = 0.8) -> None:
    """Retry Figure.savefig on OSError.

    On this Windows box freshly written PNGs are sometimes briefly locked by a
    scanner / sync client, which surfaces as OSError(22, 'Invalid argument').
    """
    import time
    from matplotlib.figure import Figure

    if getattr(Figure, "_njt_retry_patched", False):
        return
    orig = Figure.savefig

    def savefig(self, *args, **kwargs):
        for i in range(tries):
            try:
                return orig(self, *args, **kwargs)
            except OSError as e:
                if i == tries - 1:
                    raise
                time.sleep(wait * (i + 1))
    Figure.savefig = savefig
    Figure._njt_retry_patched = True


def apply() -> None:
    _patch_savefig_retry()
    plt.rcParams.update({
        "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
        "axes.edgecolor": GRID, "axes.linewidth": 0.8, "axes.spines.top": False,
        "axes.spines.right": False, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6,
        "axes.axisbelow": True, "axes.titleweight": "semibold", "axes.titlesize": 11,
        "axes.titlelocation": "left", "axes.labelcolor": TEXT2, "axes.labelsize": 9,
        "xtick.color": TEXT2, "ytick.color": TEXT2, "xtick.labelsize": 8.5, "ytick.labelsize": 8.5,
        "text.color": TEXT, "legend.frameon": False, "legend.fontsize": 8.5,
        "lines.linewidth": 2, "font.size": 9, "figure.dpi": 130, "savefig.dpi": 160,
        "savefig.bbox": "tight", "axes.prop_cycle": mpl.cycler(color=SERIES),
    })


def bars(ax, x, height, color=BLUE, **kw):
    """Thin bars with a surface-colored gap between neighbours."""
    return ax.bar(x, height, width=0.8, color=color, edgecolor=SURFACE, linewidth=1.5, **kw)


def hbars(ax, y, width, color=BLUE, **kw):
    return ax.barh(y, width, height=0.8, color=color, edgecolor=SURFACE, linewidth=1.5, **kw)
