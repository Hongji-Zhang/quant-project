# 整数规划求解方案对比

> 编写日期: 2026-05-11
> 背景: 15-stock, KMAX=10, 整数手约束, 组合爆炸导致超时
> 当前方法: 全量子集枚举 + 整数手搜索 (brute-force)

---

## 方案一: 当前全量子集枚举 + 整数手搜索 (Baseline)

### 原理

```
for k = 1..KMAX:
  for subset in C(N, k):           # 子集枚举
    range_sizes = lot_max - lot_min + 1
    if prod(range_sizes) ≤ 50000:  # 枚举路径
      for combo in iter_combos_pruned():
        eval_sharpe(combo)
    else:                           # fallback 路径
      w_cont = SLSQP × 3            # 连续优化
      round_to_lots(w_cont)
      local_search(round, +/-1, pair_swap)
```

核心: 两层搜索 — 外层子集枚举 + 内层整数手枚举或启发式。每个组合独立评估 Sharpe + 全约束检查。

### 改动范围

无。当前代码即为实现。

### 优点

- **精确性**: 当枚举可行时，保证找到整数手全局最优
- **约束齐全**: 所有约束在 eval 中统一检查
- **零依赖**: 仅 numpy/scipy，无第三方求解器
- **小规模表现好**: N≤15, KMAX≤5 时可完成

### 缺点

- **组合爆炸不可控**: C(N, KMAX) × prod(range_sizes) 随 KMAX 指数增长
- **子集数和手数双向爆炸**: KMAX=10 时 25826 子集，乘上每子集 SLSQP×3+local_search
- **int64 溢出**: `np.prod(range_sizes)` 在 k≥8 时静默溢出，路由策略失效
- **无进度反馈**: 无法提前终止，要么跑完要么超时

### 风险

- KMAX=10 在 15-stock 下已超时
- N 增长到 50/100 时完全不可行 (C(50,10)=1e10)

### 扩展性

| 规模 | 可行性 |
|------|--------|
| 15-stock, KMAX=5 | ✅ 可完成 |
| 15-stock, KMAX=10 | ❌ 超时 |
| 50-stock, KMAX=10 | ❌ C(50,10) ≈ 1e10 |
| 100-stock, KMAX=10 | ❌ 完全不可行 |

---

## 方案二: 精确 MIQP/MILP 求解器

### 原理

将问题建模为混合整数二次规划 (MIQP):

```
变量:
  z_i ∈ {0,1}        # 是否持有股票 i
  n_i ∈ ℤ⁺           # 整数手数 (或 w_i ∈ ℝ⁺ 连续 + z_i)
  w_i = n_i × 100 × p_i / A

目标:
  max (w'μ - cost×turnover - rf) / sqrt(w'Σw)

约束:
  z_i × L ≤ w_i ≤ z_i × U         # 权重 + 选择
  Σ z_i ≤ KMAX                     # 持仓数
  Σ w_i + cash = 1                 # 预算
  w'μ + cash×rf ≥ target          # 收益
  Σ|w_i - wmap_i| ≤ TMAX          # 换手率
```

关键难点: 目标是**比率函数** (Sharpe)，不是线性也不是二次，需要变换为凸形式。常见做法是固定风险厌恶系数 λ 转为 QP，再二分搜索 λ 匹配目标。

### 改动范围

- **新增求解器接口**: `src/solver_miqp.py`
- **依赖**: `pip install gurobipy` (商业) 或 `cvxpy + mosek`
- 替换 `_optimize_integer()` 的求解核心
- 保留 `src/optimizer.py` 的入口签名

### 优点

- **全局最优保证**: Gurobi/Mosek 的 MIQP 求解器有严格最优性证明
- **分支定界效率**: 商业求解器剪枝远优于手写搜索
- **处理 KMAX=10 轻松**: 15-stock MIQP 对 Gurobi 是毫秒级问题
- **约束表达能力**: 可自然表达 z_i, n_i 混合整数

### 缺点

- **非凸目标**: Sharpe 是比率函数，MIQP 直接求解的是二次目标。需要变换为 QP (固定 λ)，外层搜索合适 λ
- **许可证成本**: Gurobi 商业授权昂贵；Mosek 学术免费但商用收费
- **部署依赖**: 增加第三方求解器 CI/CD 依赖
- **配置复杂度**: 求解器参数调优 (MIP gap, time limit, 启发式频率)
- **turnover 绝对值**: Σ|w_i - wmap_i| 需要引入辅助变量线性化，增加变量数

### 风险

- Sharpe 比率的非凸性可能需要多层变换，问题扭曲
- 求解器版本兼容性 (尤其是交叉安装环境)
- 求解时间在 N=100, KMAX=10 时可能仍不可控

### 扩展性

| 规模 | 可行性 |
|------|--------|
| 15-stock, KMAX=10 | ✅ Gurobi 亚秒级 |
| 50-stock, KMAX=10 | ✅ Gurobi 秒级 |
| 100-stock, KMAX=10 | ⚠️ 变量数 ~300, 可处理但需 time limit |
| 500-stock | ❌ MIQP 规模过大 |

---

## 方案三: Continuous-first + Integer Repair

### 原理

```
Step 1: 连续优化 (SLSQP)
  - 忽略整数约束, 解连续权重 w ∈ [L, U], Σw=1
  - 使用 dynamic weight bounds, sector, drawdown 约束
  - 无 subset 枚举, 单次 SLSQP 求解 N 维问题

Step 2: Sparse selection
  - 取 Top-KMAX 权重持仓, 其余归零
  - 或: L1 正则化让解自然稀疏
  - 或: 二次剪枝 (去掉微小权重)

Step 3: Integer repair
  - continuous w → n_i = round(w_i × A / (100 × p_i))
  - 约束修复: cash constraint → 裁最大买单
  - weight bound → 降低超额
  - 使用现有 repair_trade_orders() 逻辑
```

完全跳过子集枚举，一次连续优化 + 一次 repair。

### 改动范围

- **新增**: `src/continuous_first.py` 或 `optimizer.py` 中新增方法
- **复用**: `_solve_subset()`, `repair_trade_orders()`, `_local_search()`
- **修改**: `pipeline.py` 中 `optimize()` 调用选择方法

### 优点

- **速度极快**: 一次 SLSQP (3 init) + 一次 repair, 总耗时 < 1 秒
- **N 不敏感**: 连续优化复杂度 O(N³)，N=100 也快
- **代码复用度高**: repair_trade_orders() 已有完整约束修复逻辑
- **无组合爆炸**: 完全不枚举子集

### 缺点

- **权重→整数信息损失**: rounding 后 Top-KMAX 可能变 Top-KMAX+1 或更少
- **连续最优 ≠ 整数最优**: 连续解在边界上的整数投影可能远离整数最优
- **无法保证 KMAX**: 连续解可能有 >KMAX 个非零权重，剪枝会 suboptimal
- **局部最优风险**: SLSQP 本身是局部优化器，单次求解质量依赖初值

### 风险

- 极端情况: 连续解均匀分散在 15 只股票 → 剪枝掉 5 只 → 组合质量大幅下降
- repair_trade_orders 可能过度裁剪，卖光所有持仓

### 扩展性

| 规模 | 可行性 |
|------|--------|
| 15-stock, KMAX=10 | ✅ <1 秒 |
| 50-stock, KMAX=10 | ✅ <1 秒 |
| 100-stock, KMAX=10 | ✅ ~1 秒 |
| 500-stock | ⚠️ SLSQP 30 变量以上收敛变慢 |

---

## 方案四: Continuous Optimization + Top-K Sparse Selection

### 原理

在方案三的基础上，使连续优化本身产生稀疏解:

```
方法 A: L1 正则化 (LASSO 风格)
  max Sharpe - λ × ||w||₁
  → 增大 λ 使大多数 w_i = 0
  
方法 B: 混合范数
  max Sharpe - λ × Σ w_i / ||w||
  → 群组稀疏

方法 C: 迭代重加权
  反复求解 SLSQP, 每次去掉最小权重
  → 直到只剩 KMAX 只
```

### 改动范围

- **新增**: `src/sparse_selector.py`
- **修改**: `_solve_subset()` 或新增 `_solve_sparse()` 加入 L1 惩罚项
- **少量修改**: `optimize()` 入口

### 优点

- **自然稀疏**: 不需要后处理剪枝，优化产出的解直接 ≤ KMAX
- **速度可接受**: 迭代重加权 5-10 轮 SLSQP，总耗时 ~5 秒
- **可解释性好**: 可以追踪每轮剔除的股票和边际贡献
- **无组合爆炸**

### 缺点

- **L1 引入偏差**: 正则化项扭曲目标函数，选择结果可能异于最优
- **KMAX 控制不精确**: λ 需要调参来匹配目标 KMAX
- **局部最优累积**: 迭代重加权每轮都是局部优化，剔错不可逆
- **约束兼容**: L1 惩罚与换手率/回撤约束的相互作用难分析

### 风险

- 调参 (λ) 对结果敏感，需要 cross-validation
- 一旦剔除错误的股票(如因局部最优)，不可恢复
- 复现性: 不同初值可能产生完全不同组合

### 扩展性

| 规模 | 可行性 |
|------|--------|
| 15-stock, KMAX=10 | ✅ 2-5 秒 |
| 50-stock, KMAX=10 | ✅ 5-10 秒 |
| 100-stock, KMAX=10 | ✅ 10-20 秒 |
| 500-stock | ⚠️ 每轮 SLSQP 收敛慢 |

---

## 方案五: Greedy / Beam Search

### 原理

逐只加仓，贪心或束搜索:

```
Greedy:
  selected = []
  candidates = pool
  for pos = 1..KMAX:
    best = argmax Sharpe(selected + stock)
    selected.append(best)

Beam Search:
  beam = [empty_portfolio]
  for pos = 1..KMAX:
    new_beam = []
    for portfolio in beam:
      for stock in candidates \ portfolio:
        new = portfolio + stock
        score = eval_integer_sharpe(new)
        new_beam.append((new, score))
    beam = top_B(new_beam)  # B = beam width
  best = max(beam)
```

每步只做整数手优化（少量股票的手数枚举可行），不做连续优化。

### 改动范围

- **新增**: `src/greedy_selector.py`
- **复用**: `_enumerate_lots()` (小 k 时枚举可行)
- **复用**: `_eval_lots_obj()`

### 优点

- **可扩展性强**: 复杂度约 O(KMAX × N × B × 手数枚举)
  - Greedy: O(10 × 15) = 150 次小规模整数手枚举 → 秒级
  - Beam B=3: O(10 × 15 × 3) = 450 次 → 仍秒级
- **精确整数手**: 每步直接枚举整数手，不做连续→rounding
- **约束全保留**: 每步全量检查所有约束
- **计算可预测**: 固定步数，不爆炸

### 缺点

- **无全局最优保证**: 贪心策略可能错过"两只好股票一起持有"的协同效应
- **顺序依赖**: 先选的股票影响后续空间，不能回溯
- **相关股票问题**: 两个高相关但各自优秀的股票，贪心可能只选一个
- **beam width 调参**: 太宽退化枚举，太窄等于 greedy

### 风险

- 协方差结构中的 pairwise 效应可能被贪心遗漏
- 与当前 baseline 的结果一致性无法保证
- 需要 benchmark 验证与全局解的质量差距

### 扩展性

| 规模 | 可行性 |
|------|--------|
| 15-stock, KMAX=10 | ✅ 秒级 |
| 50-stock, KMAX=5 | ✅ 秒级 |
| 50-stock, KMAX=10 | ✅ ~5 秒 (greedy) |
| 100-stock, KMAX=10 | ✅ ~10 秒 (greedy) |
| 100-stock, KMAX=10 | ⚠️ ~30 秒 (beam B=5) |

---

## 方案六: Time Budget / Max Subsets Early Stopping

### 原理

在现有 baseline 上增加终止条件:

```
方式 A: max_subsets_limit
  max_subsets = min(C(N,1..KMAX), 5000)
  到达后终止枚举, 返回当前最优

方式 B: time_budget
  start = time()
  for subset in all_subsets:
    if time() - start > budget:
      break
    处理 subset
  返回当前最优

方式 C: two-pass
  Pass 1: 对每 k 只跑前 20% 的子集 (按某些启发式排序)
  Pass 2: 如果结果不满意, 再补充剩余

方式 D: adaptive subset ordering
  按某种评分对子集排序 (如单票 Sharpe, 因子得分)
  优先探索高潜力子集
```

### 改动范围

- **修改**: `_optimize_integer()` 和 `optimize()` 增加 `max_subsets` / `time_budget` 参数
- **新增**: `config["parameters"]["optimizer_timeout"]` 配置项
- **不增加依赖**, 不新增文件

### 优点

- **改动最小**: 几处 `if` 加一个 time check
- **渐进改进**: 随时可停止，至少返回部分结果
- **向后兼容**: 默认 unlimited = 当前行为
- **组合风险小**: 即使效果不佳，至少不破坏现有功能

### 缺点

- **不解决根本问题**: 组合爆炸仍存在，只是截断
- **截断偏差**: 提前停止的子集不是随机的，结果可能偏颇
- **无理论保证**: 无法保证截断后的解质量

### 风险

- 低。即使停止策略设计得差，回退到当前行为即可
- 主要风险是用户对 "部分搜索" 的预期管理

### 扩展性

| 规模 | 可行性 |
|------|--------|
| 15-stock, KMAX=10 | ✅ 设 30s budget 可完成 |
| 50-stock, KMAX=10 | ⚠️ 需要 aggressive 截断 |
| 100-stock, KMAX=10 | ❌ 仅靠截断不够 |

---

## 综合对比

| 方案 | 改动量 | 提速 | 全局最优 | N=15 K10 | N=50 K10 | N=100 K10 | 依赖 | 风险 |
|------|--------|------|----------|----------|----------|-----------|------|------|
| **① 当前 Baseline** | 0 | 1× | ✅枚举时 | ❌超时 | ❌ | ❌ | 无 | — |
| **② 精确 MIQP** | 大 | 100-1000× | ✅严格 | ✅秒级 | ✅秒级 | ⚠️ | Gurobi/Mosek | 许可证+部署 |
| **③ Continuous+Repair** | 中 | 100× | ❌ | ✅<1s | ✅<1s | ✅~1s | 无 | 质量不稳定 |
| **④ Sparse Selection** | 中 | 20-50× | ❌ | ✅2-5s | ✅5-10s | ✅10-20s | 无 | λ调参 |
| **⑤ Greedy/Beam** | 中 | 10-50× | ❌贪心 | ✅秒级 | ✅~5s | ✅~10s | 无 | 贪心偏差 |
| **⑥ Time Budget** | 小 | N/A(截断) | ❌ | ✅部分 | ⚠️ | ❌ | 无 | 低, 可回退 |

## 推荐优先级

### 第一优先: 方案⑥ Time Budget / Max Subsets

**理由**: 改动最小 (几行代码)，风险最低，立即解决 KMAX=10 超时问题。不改变算法逻辑，只是给当前搜索加一个 "安全阀"。

实施路径:
1. `holdings.yaml` 加 `optimizer_timeout: 60` 字段
2. `_optimize_integer()` 主循环每处理一个 subset 检查 `time() - start > timeout`
3. 超时返回当前 best_result (如果可行) 或 diagnostics (如果无解)

### 第二优先: 方案⑤ Greedy + 方案③ Continuous+Repair 混合

**理由**: KMAX=10 时 greedy 的 150 次小枚举远比 baseline 的 25826 次快。可以在 time budget 耗尽或 max_subsets 用完后自动 fallback 到 greedy。

实施路径:
1. 实现 `_solve_greedy_integer()` (新增)
2. 在 `_optimize_integer()` 中: 如果 `time_budget` 到了但未枚举完, 切换到 greedy 补全剩余 K
3. 或: KMAX ≥ 8 时默认走 greedy

### 第三优先: 方案③ Continuous-first + Integer Repair

**理由**: 当 N 增长到 50-100 时，子集枚举完全不可行。连续优先是唯一能扩展到百只候选池的路径。repair_trade_orders() 已有完善逻辑。

实施路径:
1. 新增 `optimize_continuous_first()` 函数
2. SLSQP 求解 N 维连续问题 (不加 subset 约束)
3. 用最优权重排序取 top-KMAX 作为持仓
4. 调用 `repair_trade_orders()` 做整数手修复

### 暂不推荐: 精确 MIQP

**理由**: 依赖商业求解器 (Gurobi/Mosek)，引入许可证和部署复杂性。当前规模 (15-stock, KMAX=10) 不需要精确求解器即可获得可接受解。如果后续扩展到 100+ stocks 且要求严格全局最优，再考虑。

---

## 当前实现状态 (2026-05-11)

| 方案 | 状态 | 方法名 | 说明 |
|------|------|--------|------|
| ① Baseline exhaustive | ✅ 默认 | `exhaustive` | KMAX≤5 推荐，全局最优 |
| ⑥ Time Budget | ✅ 已实现 | `time_budget_seconds: 30` | P0 安全阀 |
| ③ Continuous+Repair | ✅ 已实现 | `continuous_repair` | KMAX≥6 推荐，~23s，合规可靠 |
| ⑤ Greedy/Beam | ⚠️ experimental | `greedy_beam` | 约束验证已修复，当前配置下可能 INFEASIBLE |
| ② 精确 MIQP | ❌ 未实现 | — | 依赖商业求解器，暂缓 |
| ④ Sparse Selection | ❌ 未实现 | — | 暂缓 |

## 推荐选择

| KMAX | 推荐方法 | 理由 |
|------|---------|------|
| KMAX ≤ 5 | `exhaustive` | 全局最优，可完成 |
| KMAX ≥ 6 | `continuous_repair` | 快速、合规、可靠 |
| — | `greedy_beam` | experimental，可能 INFEASIBLE，不建议生产使用 |
