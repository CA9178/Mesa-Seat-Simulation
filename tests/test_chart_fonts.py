import warnings
from pathlib import Path

from seat_sim.analysis import charts
from matplotlib import font_manager, rc_context
from matplotlib.text import Text


def test_bundled_chinese_font(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    font = Path(__file__).resolve().parents[1] / "assets/fonts/NotoSansCJKsc-Regular.otf"
    with rc_context({"font.family": "DejaVu Sans"}), warnings.catch_warnings():
        warnings.filterwarnings("error", message="Glyph .* missing from font")
        fig = charts.plot_stress_curve(
            [1, 2], {"P1": ([1, 2], [0, 0])}, metric_label="平均等待时间"
        )
        try:
            ax = fig.axes[0]
            ax.set_xticks([1, 2], ["常规", "高峰"])
            ax.text(1, 1, "座位", fontweight="bold")
            fig.canvas.draw()
            for label in fig.findobj(Text):
                if label.get_text():
                    resolved = font_manager.findfont(label.get_fontproperties(), fallback_to_default=False)
                    assert font.samefile(resolved)
        finally:
            charts.plt.close(fig)
