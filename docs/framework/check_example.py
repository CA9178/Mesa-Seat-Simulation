"""仅验证 Mesa 安装包自带的 Schelling 模型。"""
import json
from pathlib import Path

import pandas as pd
from mesa.examples.basic.schelling.model import Schelling, SchellingScenario

HERE = Path(__file__).parent


def run_example():
    params = json.loads((HERE / "input.json").read_text(encoding="utf-8"))
    model = Schelling(SchellingScenario(**params))
    for _ in range(5):
        if not model.running:
            break
        model.step()
    return model.datacollector.get_model_vars_dataframe()


def test_collection():
    frame = run_example()
    assert 1 < len(frame) <= 6
    assert frame.population.nunique() == 1 and frame.population.iloc[0] > 0
    assert frame.happy.between(0, frame.population).all()
    assert frame.pct_happy.between(0, 100).all()


def test_repeatability():
    pd.testing.assert_frame_equal(run_example(), run_example())


if __name__ == "__main__":
    data = run_example()
    data.to_csv(HERE / "output.csv", index_label="step")
    print(data.to_string())
