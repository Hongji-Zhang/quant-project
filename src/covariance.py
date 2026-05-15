"""
协方差矩阵估计模块
- Ledoit-Wolf (2004) 收缩估计：收缩到常相关目标矩阵
- 因子协方差：β Σ_f β' + D_ε
"""
import numpy as np


def ledoit_wolf(returns):
    """Ledoit-Wolf (2004) 收缩估计，收缩到常数相关系数矩阵。

    arXiv: Honey, I Shrunk the Sample Covariance Matrix (Ledoit & Wolf, 2004)

    Args:
        returns: (n_periods, n_assets) ndarray of asset returns

    Returns:
        shrunk: (n_assets, n_assets) 收缩后的协方差矩阵
    """
    n, p = returns.shape
    if p == 1:
        return np.cov(returns, rowvar=False, ddof=1).reshape(1, 1)

    X = returns - np.mean(returns, axis=0)
    S = np.dot(X.T, X) / (n - 1)

    var = np.diag(S).copy()
    std = np.sqrt(np.maximum(var, 1e-16))
    R = S / np.outer(std, std)

    r_bar = (np.sum(R) - p) / (p * (p - 1)) if p > 1 else 0.0

    # 常数相关系数目标矩阵
    F = r_bar * np.outer(std, std)
    np.fill_diagonal(F, var)

    # π = Σ AsyVar[√n s_ij]
    pi_sum = 0.0
    for i in range(p):
        for j in range(p):
            pi_sum += np.mean((X[:, i] * X[:, j] - S[i, j]) ** 2)

    # γ 项: 收缩目标和样本协方差之间的渐近协方差
    gamma_sum = 0.0
    for i in range(p):
        for j in range(p):
            if i == j:
                continue
            si, sj = var[i], var[j]
            if si < 1e-16 or sj < 1e-16:
                continue
            theta_ii = np.mean((X[:, i]**2 - si) * (X[:, i] * X[:, j] - S[i, j]))
            theta_jj = np.mean((X[:, j]**2 - sj) * (X[:, i] * X[:, j] - S[i, j]))
            gamma_sum += 0.5 * r_bar * (
                np.sqrt(sj / si) * theta_ii + np.sqrt(si / sj) * theta_jj
            )

    mu_sum = np.sum((F - S) ** 2)

    delta = max(0.0, min(1.0, (pi_sum - gamma_sum) / max(n * mu_sum, 1e-16)))
    return (1.0 - delta) * S + delta * F


def factor_covariance(returns, factor_exposures):
    """基于因子模型估计协方差：Σ = B Σ_f B' + D

    Args:
        returns: (n_periods, n_assets) ndarray
        factor_exposures: (n_assets, n_factors) 因子暴露矩阵 B

    Returns:
        cov: (n_assets, n_assets) 因子协方差估计
    """
    n, p = returns.shape
    K = factor_exposures.shape[1]

    # 因子收益
    B = factor_exposures
    BB_inv = np.linalg.pinv(B.T @ B)
    factor_returns = returns @ B @ BB_inv

    # 因子协方差
    F_cov = np.cov(factor_returns, rowvar=False, ddof=1)

    # 共同部分 + 特质部分
    systematic = B @ F_cov @ B.T
    residuals = returns - factor_returns @ B.T
    D = np.diag(np.var(residuals, axis=0, ddof=1))

    return systematic + D
