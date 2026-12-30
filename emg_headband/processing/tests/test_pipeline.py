"""Pipeline tests on SYNTHETIC data. Run: python -m pytest tests"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from emgproc import filters as flt  # noqa: E402
from emgproc import load  # noqa: E402
from emgproc.evaluate import evaluate  # noqa: E402
from emgproc.stream import parse  # noqa: E402
from emgproc.synthetic import MIX, make_session  # noqa: E402

FS = 4000.0


def test_block_processing_matches_whole_file():
    """Stateful filters give the same result in live-sized blocks as in one go."""
    x = np.random.default_rng(1).normal(0, 10, (8000, 3))
    for make in (lambda: flt.Preprocess(FS, 3), lambda: flt.RectLP(FS, 3), lambda: flt.MovingRMS(FS, 3, 0.05),
                 lambda: flt.TKEO(FS, 3)):
        whole = make().process(x)
        blocks = flt.run(make(), x, block=37)
        assert np.allclose(whole, blocks, atol=1e-9)


def test_moving_rms_of_sine():
    t = np.arange(8000) / FS
    x = np.column_stack([100 * np.sin(2 * np.pi * 100 * t)] * 3)
    y = flt.MovingRMS(FS, 3, 0.1).process(x)
    assert abs(y[-1, 0] - 100 / np.sqrt(2)) < 0.5


def test_preprocess_removes_mains_and_drift():
    t = np.arange(int(4 * FS)) / FS
    x = (50 * np.sin(2 * np.pi * 60 * t) + 5000 * np.sin(2 * np.pi * 0.2 * t))[:, None]
    y = flt.run(flt.Preprocess(FS, 1, 60.0), x)[int(2 * FS):]
    assert y.std() < 1.0


def test_session_roundtrip(tmp_path):
    s = make_session(seed=3, reps=1)
    s.save(tmp_path / "x")
    r = load(tmp_path / "x")
    assert r.synthetic and r.fs == s.fs and r.labels == s.labels
    assert np.allclose(r.uv, s.uv, atol=1e-2)


def test_evaluate_recovers_synthetic_structure():
    s = make_session(seed=0, reps=3)
    rep, _ = evaluate(s)
    assert rep.synthetic
    for g, row in MIX.items():            # crosstalk matrix comes back
        assert np.allclose(rep.crosstalk[g], row, atol=0.06), (g, rep.crosstalk[g])
        assert rep.best_channel[g] == int(np.argmax(row))
    for e in rep.envelopes:                 # every onset found, with a sane delay
        assert e["detected"] == f"{len(s.labels)}/{len(s.labels)}"
        assert 0 < e["onset_delay_ms_median"] < 150
    assert rep.classification["all"]["balanced_accuracy"] > 0.85


def test_stream_parse():
    frames = b""
    for i in range(3):
        body = i.to_bytes(4, "little") + bytes([0, 0]) + b"".join(
            (v & 0xFFFFFF).to_bytes(3, "little") for v in (-5, 7, 1 << 20))
        x = 0
        for b in body:
            x ^= b
        frames += b"\xa5\x5a" + body + bytes([x])
    idx, loff, cnt, rest, bad = parse(b"junk" + frames + b"\xa5")
    assert idx == [0, 1, 2] and cnt[0] == [-5, 7, 1 << 20] and bad == 0 and rest == b"\xa5"


def test_simstream_follows_intent():
    """The SYNTHETIC real-time board goes quiet at rest and lights the right channel on intent."""
    import time
    from emgproc.simsource import SimStream
    st = SimStream(seed=1)
    try:
        time.sleep(1.0); st.read()
        time.sleep(0.6); rest_uv, _ = st.read()
        st.set_intent("jaw", "strong")
        time.sleep(1.2); act_uv, _ = st.read()
    finally:
        st.close()
    pre = flt.Preprocess(st.fs, 3)
    flt.run(pre, rest_uv)
    act = flt.run(pre, act_uv)[int(0.6 * st.fs):]
    assert act.std(axis=0)[2] > 50 * 0.5            # jaw lands on CH3
    assert np.argmax(act.std(axis=0)) == 2
    assert st.missing == 0 and len(rest_uv) > 0.4 * st.fs


def test_pedal_mapper_debounces_and_scales():
    from emgproc.pedal import GatedMapper
    m = GatedMapper(["brow", "jaw"], {"brow": 0, "jaw": 2}, np.zeros(3), np.full(3, 100.0), hold=3)
    env = np.array([50.0, 0, 0])
    _, v = m.step("brow", env); assert v[0] == 0           # one window is not enough
    m.step("brow", env); a, v = m.step("brow", env)
    assert a == "brow" and 0 < v[0] <= 0.5 and v[1] == 0
    for _ in range(40):
        _, v = m.step("brow", env)
    assert abs(v[0] - 0.5) < 0.01
