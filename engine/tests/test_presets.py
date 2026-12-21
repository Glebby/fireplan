from __future__ import annotations

import numpy as np
import pytest
from fireplan_engine.model import ASSET_CLASSES
from fireplan_engine.presets import PRESET_NAMES, build_market, preset_geometric, presets
from fireplan_engine.returns import draw_paths


def test_presets_cover_every_asset_class_and_order() -> None:
    all_presets = presets()
    assert set(all_presets) == set(PRESET_NAMES)
    for name in PRESET_NAMES:
        m = all_presets[name]
        assert m.name == name
        assert set(m.returns) == set(ASSET_CLASSES)
        assert m.degrees_of_freedom == pytest.approx(5.0)
        for cls, r in m.returns.items():
            assert r.volatility > 0.0
            assert r.mean > r.geometric + 0.0
            # Arithmetic - geometric ≈ variance / 2 (small correction for the exact formula).
            assert r.mean - r.geometric == pytest.approx(r.volatility**2 / 2.0, rel=0.15), cls


def test_presets_ordered_cautious_average_optimistic() -> None:
    low = preset_geometric("cautious")
    mid = preset_geometric("average")
    high = preset_geometric("optimistic")
    for cls in ASSET_CLASSES:
        assert low[cls] < mid[cls] < high[cls]
        assert mid[cls] - low[cls] == pytest.approx(0.01)
        assert high[cls] - mid[cls] == pytest.approx(0.01)


def test_correlation_matrix_is_valid() -> None:
    m = build_market("average")
    c = np.array(m.correlation, dtype=float)
    assert c.shape == (len(ASSET_CLASSES), len(ASSET_CLASSES))
    assert np.allclose(c, c.T)
    assert np.allclose(np.diag(c), 1.0)
    assert np.all(np.abs(c) <= 1.0)
    eig = np.linalg.eigvalsh(c)
    assert eig.min() > 0.0, f"correlation not positive definite: min eig {eig.min()}"
    np.linalg.cholesky(c)


def test_draws_shape_and_reproducibility() -> None:
    m = build_market("average")
    a = draw_paths(m, n_years=3, n_paths=50, seed=123)
    b = draw_paths(m, n_years=3, n_paths=50, seed=123)
    c = draw_paths(m, n_years=3, n_paths=50, seed=124)
    assert a.z.shape == (3, len(ASSET_CLASSES), 50)
    assert np.array_equal(a.z, b.z)
    assert not np.array_equal(a.z, c.z)
    assert a.simple_returns().shape == (3, len(ASSET_CLASSES), 50)
    # simple returns = mean + vol * z
    for i, cls in enumerate(ASSET_CLASSES):
        r = m.returns[cls]
        assert np.allclose(a.simple_returns()[0, i], r.mean + r.volatility * a.z[0, i])


def test_draws_have_correct_correlation_and_fat_tails() -> None:
    m = build_market("average")
    a = draw_paths(m, n_years=16, n_paths=4000, seed=7)
    z = a.z[:, :, :]
    z = np.transpose(z, (0, 2, 1)).reshape(-1, len(ASSET_CLASSES))
    z = z - z.mean(axis=0)
    corr = np.corrcoef(z, rowvar=False)
    expected = np.array(m.correlation, dtype=float)
    assert np.max(np.abs(corr - expected)) < 0.08
    # Standardised to unit variance.
    assert np.allclose(z.std(axis=0), 1.0, atol=0.05)
    assert np.allclose(z.mean(axis=0), 0.0, atol=0.05)
    # Fat tails: Student-t(5) excess kurtosis = 6 (vs normal 0); sample should be well above 0.
    kurt = float(np.mean(((z - z.mean(axis=0)) / z.std(axis=0)) ** 4, axis=0).mean())
    assert kurt > 4.0


def test_simple_returns_reproduce_means_and_vols() -> None:
    m = build_market("average")
    a = draw_paths(m, n_years=16, n_paths=4000, seed=11)
    ret = a.simple_returns()
    ret = np.transpose(ret, (0, 2, 1)).reshape(-1, len(ASSET_CLASSES))
    for i, cls in enumerate(ASSET_CLASSES):
        r = m.returns[cls]
        assert abs(ret[:, i].mean() - r.mean) < 0.03
        assert abs(ret[:, i].std() - r.volatility) < 0.05 * r.volatility + 0.005
