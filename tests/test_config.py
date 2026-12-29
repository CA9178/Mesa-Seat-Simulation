import json
from dataclasses import FrozenInstanceError, replace

import pytest

from seat_sim.config import load_config, validate_config


@pytest.fixture
def config():
    return dict(
        experiment_id="example", comparison_id="batch", purpose="test", seeds=[4, 5],
        metrics=[dict(name="utilization_rate", scope="main", unit="ratio", definition_version="V1.2")],
        scenarios=[dict(
            scenario_id="room", strategy_id="P0", rows=1, columns=2, T=4, L=0,
            source="课程模拟", assumptions="仅测试", generator_version="a",
            absence=dict(probability=1, duration=[[1, 1]]),
            demand=dict(periods=[dict(start=0, end=4, counts=[[0, 1], [2, 2]])],
                        study_duration=[[1, 1]], patience_minutes=[[2, 1]]),
        )],
    )


def test_json_canonical_frozen_config(config, tmp_path):
    path = tmp_path / "experiment.json"
    path.write_text(json.dumps(config, sort_keys=True), encoding="utf8")
    batch = load_config(path)
    scene = batch.scenarios[0]
    config["scenarios"][0]["demand"]["periods"] = [
        dict(start=2, end=4, counts=[[2, 1], [0, .5]]),
        dict(start=0, end=2, counts=[[2, 2], [0, 1], [2, 0]]),
    ]
    equivalent = validate_config(config).scenarios[0]
    assert equivalent == scene
    assert scene.config_id == equivalent.config_id and len(scene.config_id) == 64
    assert scene.demand_id(4) == equivalent.demand_id(4) != scene.demand_id(5)
    different = replace(scene, columns=4)
    assert different.config_id != scene.config_id
    assert different.demand_id(4) == scene.demand_id(4)
    assert replace(scene, generator_version="b").demand_id(4) != scene.demand_id(4)
    assert replace(scene, demand=replace(scene.demand, study_duration=[[3, 1]])).demand_id(4) != scene.demand_id(4)
    config["seeds"].clear()
    assert batch.seeds == (4, 5)
    with pytest.raises(FrozenInstanceError):
        scene.T = 6


def test_explicit_identity_and_validation(config):
    a = dict(student_id=1, arrival_time=0, study_duration=2, patience_minutes=1)
    b = dict(a, student_id="x")
    scene = config["scenarios"][0]
    scene["demand"] = dict(arrivals=[b, a])
    s = validate_config(config).scenarios[0]
    scene["demand"]["arrivals"].reverse()
    assert s == validate_config(config).scenarios[0]
    assert s.demand_id(4) == s.demand_id(5)
    for arrivals in ([a, a], [dict(a, arrival_time=4)], [dict(a, patience_minutes=0)]):
        scene["demand"] = dict(arrivals=arrivals)
        with pytest.raises(ValueError):
            validate_config(config)


@pytest.mark.parametrize("changes", [
    {"rows": True}, {"columns": 0}, {"L": -1}, {"T": 5}, {"strategy_id": "P1"},
    {"typo": 1}, {"absence": {"probability": 1.1, "duration": [[1, 1]]}},
    {"absence": {"probability": 0.2, "duration": [[0, 1]]}},
])
def test_invalid_scenario(config, changes):
    config["scenarios"][0].update(changes)
    with pytest.raises(ValueError):
        validate_config(config)


@pytest.mark.parametrize("changes", [
    {"study_duration": [[0, 1]]}, {"patience_minutes": [[1, -1]]},
    {"patience_minutes": [[1, float("nan")]]}, {"study_duration": [[1, 0]]},
    {"periods": [dict(start=1, end=4, counts=[[1, 1]])]}, {"arrivals": []},
])
def test_invalid_demand(config, changes):
    config["scenarios"][0]["demand"].update(changes)
    with pytest.raises(ValueError):
        validate_config(config)


@pytest.mark.parametrize("changes", [
    {"seeds": [1, 1]}, {"seeds": [True]}, {"seeds": []}, {"metrics": []},
    {"confidence_level": 1}, {"unknown": 1},
])
def test_invalid_batch(config, changes):
    with pytest.raises(ValueError):
        validate_config({**config, **changes})
