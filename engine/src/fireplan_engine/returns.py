"""Annual asset-class return draws: correlated Student-t with common random numbers."""

from __future__ import annotations

import functools
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from fireplan_engine.model import ASSET_CLASSES, MarketAssumptions

FloatArray = npt.NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class PathDraws:
    """Standardised annual shocks for `n_paths` x `n_years`, shared across solver iterations.

    `z` has zero mean and identity covariance per asset class (already fat-tailed and
    correlated). Simple returns for a year with the given market assumptions are
    `mean + volatility * z`; the deterministic projection uses `geometric` instead.
    """

    z: FloatArray  # (n_years, n_classes, n_paths), standardised, mean 0, cov = correlation
    market: MarketAssumptions
    seed: int
    simple: FloatArray | None = None  # cached simple returns (n_years, n_classes, n_paths)

    @property
    def n_years(self) -> int:
        return int(self.z.shape[0])

    @property
    def n_paths(self) -> int:
        return int(self.z.shape[2])

    def simple_returns(self) -> FloatArray:
        """(n_years, n_classes, n_paths) simple annual returns for this market's assumptions."""
        if self.simple is None:
            mean = np.array([self.market.returns[c].mean for c in ASSET_CLASSES])
            vol = np.array([self.market.returns[c].volatility for c in ASSET_CLASSES])
            object.__setattr__(self, "simple", mean[None, :, None] + vol[None, :, None] * self.z)
        assert self.simple is not None
        return self.simple

    def geometric_returns(self) -> FloatArray:
        geo = np.array([self.market.returns[c].geometric for c in ASSET_CLASSES])
        return np.broadcast_to(geo[:, None, None], self.z.shape)


def draw_paths(market: MarketAssumptions, n_years: int, n_paths: int, seed: int) -> PathDraws:
    """Correlated multivariate Student-t shocks, standardised to unit variance.

    One chi-square mixing variate per year *and path* (so the fat tail is common across asset
    classes within a year), applied to a Cholesky-correlated normal draw. Common random numbers:
    the same seed, shapes and correlation always give the same draws. The shocks are cached
    (read-only) per (correlation, df, shape, seed), so repeated solves skip the RNG.
    """
    z = _shocks(market.correlation, float(market.degrees_of_freedom), n_years, n_paths, seed)
    return PathDraws(z=z, market=market, seed=seed)


@functools.lru_cache(maxsize=4)
def _shocks(
    correlation: tuple[tuple[float, ...], ...],
    df: float,
    n_years: int,
    n_paths: int,
    seed: int,
) -> FloatArray:
    rng = np.random.default_rng(seed)
    chol = np.linalg.cholesky(np.asarray(correlation, dtype=np.float64))
    n = len(ASSET_CLASSES)
    z = np.empty((n_years, n, n_paths), dtype=np.float64)
    # Draw in year-major chunks to bound memory.
    for y in range(n_years):
        normal = rng.standard_normal((n, n_paths))
        correlated = chol @ normal  # (n, n_paths)
        chi2 = rng.chisquare(df, size=n_paths)
        # t_nu has variance nu/(nu-2); rescale to unit variance.
        z[y] = correlated / np.sqrt(chi2 / df) * np.sqrt((df - 2.0) / df)
    z.flags.writeable = False
    return z
