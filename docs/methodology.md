# Load Envelope 方法学与实验协议

本文定义 `load-envelope` schema v2 的证据语义，并说明 schema v1 的兼容边界。核心问题是：在预先声明的离散目标负载网格、offered-request 分层、联合 SLO 和重复实验集合上，哪些网格点在所提供证据中位于连续的观察通过前缀；若另外启用 run 级统计推断，哪些点同时通过更严格的置信区间门槛。

这不是连续容量曲线、峰值搜索或生产保证。分析器不在网格点之间插值，不向未测速率外推，也不把客户端 dispatch 当成服务端收到请求的证据。方法背景与适用边界见 [文献与方法映射](literature.md)。文献只支持设计原则，不支持本仓库的实现正确性、任何本地运行结果或任一被测系统的性能结论。

## 1. 预注册设计与证据来源

一次 study 在采集前固定以下设计量：

- `model`、`workload`、`protocol` 和声明性的 `evidence`；
- 待比较的 `systems`；
- 离散且唯一的 `rates_mrps`；
- 至少两个唯一的重复实验 `blocks`；
- `arrival_tolerance_bps`、`min_attempts_per_stratum` 与请求级 `target_pass_bps`；
- `strata` 的 offered-request 定义、mix 占比边界和逐类 SLO；
- schema v2 的 `dispatch_lag_budget_ms`。

`rate_mrps` 的单位是千分之一请求/秒，因此 `1000 mrps = 1 request/s`。所有 basis-point 字段以 `10_000` 为 100%。设计在看到结果后不得重写；若模型、tokenizer、请求集、服务参数、到达过程、超时规则、硬件或测量时钟发生变化，应使用新的 `protocol`，而不是把不可比的 run 追加到原 study。

`protocol` 是采集者提供的精确标识符。默认检查每个 run 的 `protocol` 与 `design.protocol` 完全相等。可复核的协议记录至少应固定：软件与硬件版本、模型与 tokenizer 身份、请求语料及摘要、采样参数、到达过程与随机种子、预热与缓存规则、测量窗口、drain、超时、错误归类、时钟与整数毫秒量化、客户端并发上限，以及 run 的随机化或时间顺序。

显式提供 `--plan` 时，分析器在排序前的原始设计上核对 `schema_version`、`design` 的全部值及数组顺序。`--environment` 另行核对本地实验记录：去掉顶层 `environment_sha256` 和 `protocol`，按键排序、紧凑分隔、ASCII 转义的 JSON 计算 SHA-256，与记录中的摘要及研究的 `env-` 协议标签交叉检查。若含 `design_sha256`，还要复算去掉 `protocol` 的原始设计摘要，避免循环引用。这些检查验证记录的一致性，不证明实际执行符合协议、文件来源可信或实验已经独立预注册。

`evidence` 只能是 `synthetic` 或 `measured`。它只是 provenance 声明，程序不会验证真实性。合成输入可以测试计算路径，但不得表述为实测容量；默认 gate 不接受它，除非显式使用 `--allow-synthetic-gate`。该开关只改变 gate 行为，不改变证据性质。

schema v1 仅按 `scheduled_attempts` 和请求行数检查窗口平均速率，报告 `arrival_evidence == "scheduled_rows_only"`。schema v2 增加逐请求计划与客户端 dispatch 证据，报告 `arrival_evidence == "client_dispatch_offsets"`。对 `measured` 证据，默认 gate 要求 v2；`--allow-legacy-scheduled-only` 只是显式放宽这一要求，不能补出缺失的 dispatch 证据。

## 2. 开放环计划、客户端 dispatch 与服务端收到请求

容量实验采用开放环计划：每个请求的计划到达时刻由预注册协议和目标 `rate_mrps` 决定，不得等待先前请求完成后再安排下一请求。闭环发生器会在系统变慢时自动降低 offered load，从而把过载效应隐藏在较低的实际请求率中。开放环与闭环差异的原始论证见 [Schroeder、Wierman 与 Harchol-Balter（NSDI 2006）](https://www.usenix.org/conference/nsdi-06/presentation/open-versus-closed-cautionary-tale)。

schema v2 的每个请求含两个相对 run 起点的整数毫秒字段：

- `arrival_offset_ms` 是计划到达时刻，必须位于 `[0, window_ms - 1]`；
- `dispatch_offset_ms` 是客户端实际开始 dispatch 的时刻，必须不早于计划到达；只有 `status == "error"` 时才允许为 `null`。

这两个字段必须分开解释。`arrival_offset_ms` 是调度计划，不是实际发送；非空 `dispatch_offset_ms` 是客户端侧 dispatch 证据，不是网络对端、网关、队列或推理服务收到、解析或接纳请求的时刻。离线分析器没有服务端 receipt 时间戳，因而不能从 schedule 或 client dispatch 推断 server receipt，也不能把二者之间未知的网络与服务端排队时间补为零。

令 \(D_{\mathrm{in}}\) 为 `dispatch_offset_ms < window_ms` 的请求数。schema v2 用于 offered-rate 覆盖检查的客户端窗口内 dispatch rate 使用精确有理数计算：

$$
\hat\lambda_{\mathrm{mrps}}
=\frac{D_{\mathrm{in}}\times1{,}000{,}000}{\texttt{window\_ms}}.
$$

schema v1 才使用请求行数 \(N\) 代替 \(D_{\mathrm{in}}\)。对目标 \(\lambda\) 与容差 \(\tau=\texttt{arrival\_tolerance\_bps}\)，覆盖条件为

$$
|\hat\lambda-\lambda|\times10{,}000
\le \lambda\times\tau.
$$

等号通过。`actual_rate_mrps_floor` 只是该有理数向下取整的展示值，覆盖判断不使用展示值。

schema v2 还逐请求检查 dispatch lag：

- `dispatch_offset_ms == null`；
- `dispatch_offset_ms >= window_ms`；或
- `dispatch_offset_ms - arrival_offset_ms > dispatch_lag_budget_ms`

任一情况都会使该 run 产生 `missing_or_late_dispatch`。第二种情况即使 lag 未超过预算也仍然失败，因为 dispatch 已落在到达窗口之外。任何缺失或迟发都不会用计划时刻替代，也不会依据其他请求估算。`dispatch_lag_ms.p95_nearest_rank` 是所有非空 lag 排序后的 nearest-rank 95 百分位，`dispatch_lag_ms.max` 是其最大值；没有非空 dispatch 时二者为 `null`。它们是客户端调度诊断量，不是服务端到达延迟。

若窗口内 dispatch 速率超出容差，产生 `arrival_rate_outside_tolerance`。只要存在任一 gap，就不计算该 run 的 mix 极值。工具只评价已记录的窗口与离散目标点：不把计划速率外推为实际 dispatch 速率，不把 dispatch 外推为 server receipt，不用较高负载点补较低负载缺口，也不从相邻网格点推断中间速率。

平均速率仍不足以完整描述到达过程。协议必须固定间隔分布、突发性、种子和客户端排队规则。分析器会检查速率与最大调度落后，但不会检验到达过程是否服从 Poisson、Gamma 或其他声明分布。真实工作负载可能显著突发；[BurstGPT](https://doi.org/10.1145/3711896.3737413) 只为记录和复现突发结构提供动机，并不证明任一合成 schedule 代表生产流量。

## 3. 工作负载分层基于 offered request

每个 `stratum` 必须在 dispatch 前依据 offered request 的属性确定，例如 prompt token 区间、最大生成 token 预算、任务或端点类型。分层边界应互斥且穷尽，并在所有 `systems`、`rates_mrps` 和 `blocks` 中保持不变。

不得依据实际输出长度、最终延迟、成功状态或错误类型事后改变 `request.stratum`。这些量受服务行为和负载影响；用它们反向分层会把结果带入样本定义。`output_tokens` 只参与合规判断，`min_output_tokens` 只防止截断或过短响应被算作通过。

每个 `design.strata.<id>` 精确包含：

- `min_share_bps` 与 `max_share_bps`；
- `max_ttft_ms`、`max_e2e_ms` 与 `max_tpot_ms`；
- `min_output_tokens`。

对每个类 \(k\)，占比边界满足 \(0\le l_k\le10{,}000\)、\(1\le u_k\le10{,}000\)、\(l_k\le u_k\)，并且

$$
\sum_k l_k\le10{,}000\le\sum_k u_k.
$$

每个 run 的每个类还必须至少有 `min_attempts_per_stratum` 次尝试，否则产生 `insufficient_stratum:<id>`。这是数据覆盖门槛，不是精度、功效或置信度保证。

## 4. 逐请求联合 SLO

每个计划尝试都必须保留一行，包括客户端无法 dispatch、服务错误、超时、拒绝与传输失败；不得静默删除。分析器先把请求计入所属类的 `attempts`，再按以下规则判断：

1. `status == "error"` 时，`ttft_ms`、`e2e_ms` 和 `output_tokens` 必须全为 `null`。该行进入分母和 `errors`，但不进入 `compliant`。
2. `status == "ok"` 时，三项观测必须是合法整数。采集协议应把 TTFT 和 E2E 定义为客户端 dispatch 后到首 token、完整响应的耗时；分析器只验证值域与相互关系，不能从 JSON 证明采集时钟确实采用了该起点。
3. 记 TTFT 为 \(T_f\)，E2E 为 \(T_e\)，输出 token 数为 \(O\)。仅当下列条件同时成立时，请求合规：

$$
\begin{aligned}
T_f &\le \texttt{max\_ttft\_ms},\\
T_e &\le \texttt{max\_e2e\_ms},\\
T_e-T_f &\le \texttt{max\_tpot\_ms}(O-1) && \text{当 }O>1,\\
O &\ge \texttt{min\_output\_tokens}.
\end{aligned}
$$

阈值相等时通过。对 \(O=1\)，TPOT 条件不触发；其余条件仍适用。实现采用乘法不等式，避免浮点除法。该 TPOT 是首 token 之后的平均每输出 token 时间 \((T_e-T_f)/(O-1)\)，不是逐 token 间隔。

任一 TTFT、E2E、TPOT 或短输出失配都会使请求不合规。对类 \(k\)，run 内观测联合通过率是精确有理数

$$
q_k=\frac{C_k}{A_k},
$$

其中 \(A_k\) 是全部尝试数，\(C_k\) 是同时满足所有条件的请求数。`ttft_misses`、`e2e_misses`、`tpot_misses` 和 `short_outputs` 可重叠，不能相加作为失败请求总数。DistServe 对 TTFT/TPOT 与 SLO goodput 的区分以及 vLLM serving benchmark 的指标实现是量定义背景，详见 [文献映射](literature.md)；它们不验证这里的采集正确性。

## 5. 有界 mix 的精确线性极值

只有 run 不含 `gaps` 时才计算 mix。令 \(w_k\) 是类 \(k\) 的 basis-point 占比，可行域为

$$
\mathcal W=\left\{w:l_k\le w_k\le u_k,\ \sum_k w_k=10{,}000\right\}.
$$

固定该 run 的类通过率 \(q_k\) 后，线性投影为

$$
P(w)=\sum_k w_kq_k.
$$

由于占比和为 `10_000`，\(P(w)\) 的数值单位就是 pass basis points。实现使用 `Fraction`，只在输出 `pass_bps_floor` 时向下取整。

`extreme_mix` 对该有界线性问题执行确定性贪心：先将每类设为下界；`worst_mix` 按 `(q_k, id)` 升序把剩余份额填至上界，`best_mix` 按 `(-q_k, id)` 升序填充。`id` 是相同比率时的平手键。线性目标下，若较差比率的类尚未到上界却把份额给了较好类，交换份额不会增大最小化目标；反复交换即得上述极值，最大化同理。

这两个结果都是条件重加权，不是另一次流量实验；报告以 `mix_method == "conditional_reweighting_not_retested"` 明示。投影假定在总负载固定时，各类条件通过率对 mix 变化保持不变。batching、队列和类间干扰会破坏该假定，因此投影必须与实测计数分栏呈现。

## 6. 重复观测与连续前缀

对每个 `(system, rate_mrps)`，只有所有预注册 `blocks` 都存在且都无 `gaps` 时，网格点才完整。完整点先在每个 block 内计算 `worst_mix.pass_bps_floor`，再跨 block 取最小值：

$$
P_{\mathrm{point}}=\min_b P_b^{\mathrm{worst}}.
$$

同值时按 block 字符串确定 `limiting_block`。只有 \(P_{\mathrm{point}}\ge\texttt{target\_pass\_bps}\) 时点状态为 `pass`；完整但不足为 `fail`；缺 block 或存在 gap 为 `incomplete`。取最小值只是对已收集重复的保守汇总，不代表未来最坏情形，也不是统计置信区间。

每个 system 按升序遍历 `rates_mrps`，并执行：

```text
prefix = prefix and (point.status == "pass")
```

只有 prefix 仍为 true 时才更新 `observed_grid_rate_mrps`。首个 `fail` 或 `incomplete` 会永久中断该 system 的观察通过前缀；更高负载即使单点通过，也不能跨过该点。`observed_grid_rate_mrps` 因而只是预注册网格上连续观察通过前缀的最后一点，不是连续容量估计。gate 只能选择网格内的精确速率，且目标以下所有点都必须保持完整并位于该前缀。

## 7. run 级可靠性层：更严格的置信区间门槛

启用 `--block-reliability-bps` 后，可靠性层把一个完整 block 视为一次 Bernoulli 试验。该试验的成功事件是：该 block 的 `worst_mix.pass_bps_floor` 达到请求级 `target_pass_bps`。因此有两个不同目标：

- `target_pass_bps` 是一个 run 内经条件重加权后的请求联合 SLO 门槛；
- `--block-reliability-bps` 是重复 run 成功概率的门槛。

请求不是这一层的独立试验，不能用请求数扩大 \(n\)。对每个 system-rate 单元，\(n\) 是完整 blocks 数，\(k\) 是成功 blocks 数。实现对二项尾概率使用整数与 `Fraction`，将 Clopper–Pearson 端点向外取整到 basis points。`--family-alpha-bps` 被分配到所有 `planned_cells` 的双侧尾部：

$$
\alpha_{\mathrm{tail}}
=\frac{\texttt{family\_alpha\_bps}}
{10{,}000\times2\times\texttt{planned\_cells}}.
$$

这是 Bonferroni 同时区间：下界达到 run 级目标才为 `pass`，上界低于目标才为 `fail`，其余为 `inconclusive`。`min_all_pass_repeats_within_200` 只是“所有重复都成功”情形下的样本量规划下限，不承诺实际结果或检验功效。

该推断必须明确假设：同一 system-rate 单元的 block 级成功事件是独立同分布的 Bernoulli 变量，成功概率在重复期间保持不变。CLI 要求显式传入 `--assume-independent-repeats`，报告写入 `independence == "caller_assumed_not_verified"`；程序不能验证独立性、同分布、平稳性、无时间漂移或无选择性缺失。若重复共享服务状态、缓存、数据、时间趋势或故障源，该二项解释可能失效。Clopper–Pearson 的“exact”只指二项尾概率反演，不消除模型假设；由于离散性，实际覆盖率通常保守，NIST 的说明见 [文献映射](literature.md)。

schema v2 为每个 run 要求唯一 `capture_id`。分析器还计算 `capture_fingerprint`：对 `window_ms` 与按值排序的逐请求 `(arrival, dispatch, stratum, ttft, e2e, output_tokens)` 规范化元组做 SHA-256；错误或缺失值使用实现中的哨兵表示。它忽略 request ID、run 标签和输入行顺序。实测数据在整个 study 中检查完全相同的 fingerprint，所有涉及的块标为 `reused_capture_payload`，不进入有效样本，不产生该点的可靠性区间，也不能跨过该点放行；原计划单元仍计入误差预算。合成对照可重复构造相同输入，但有重复时拒绝统计推断。

这些检查只能发现唯一 ID 复用与完全相同的规范化 payload。不同的 `capture_id` 可以由同一输入随意填写；不同 fingerprint 也可能来自近似克隆、同一底层请求、同一随机流或同一故障域。因此“ID 唯一”和“未发现完全相同 payload”都不是 IID、真实独立采集或无重复使用的证明。

可靠性层另建连续的 `reliability_grid_rate_mrps` 前缀。组合 gate 先要求目标以下所有点完整并通过观察前缀，再要求相同前缀中的可靠性状态全为 `pass`；任何观察失败仍为失败，任何可靠性 `fail` 为失败，任何 `inconclusive` 使 gate 不通过并返回不确定状态。可靠性层只能加严，不能挽救观察失败或跨过 incomplete 点。

## 8. 留出 mix 校验及其非因果边界

`mix_validate.compare` 要求 schema v2，并比较两个不同的 system 标签 `reference` 与 `validation`。对同一 rate 和 block，只有两侧 run 都存在、无 gaps、capture fingerprint 在比较的两臂之间及各臂内部均未复用，且计划到达时间多重集完全一致时才进入计算。计划匹配并不要求客户端延迟或服务端接收时刻一致。令 validation run 的实测类占比为

$$
\tilde w_k=10{,}000\frac{A_{k,\mathrm{validation}}}
{\sum_j A_{j,\mathrm{validation}}}.
$$

若任一 \(\tilde w_k\) 超出设计的 share 边界，该 pair 为 `incomplete`。否则工具用 reference 的类条件通过率和 validation 的实测占比计算

$$
P_{\mathrm{projected}}
=\sum_k \tilde w_k
\frac{C_{k,\mathrm{reference}}}{A_{k,\mathrm{reference}}},
$$

并与 validation 中直接汇总的

$$
P_{\mathrm{observed}}
=10{,}000\frac{\sum_k C_{k,\mathrm{validation}}}
{\sum_k A_{k,\mathrm{validation}}}
$$

比较。`false_passes` 只统计“投影达到请求级门槛而 validation 观测未达到”的已评估 pairs；它不是假阳性概率，也不是误差率估计。报告还给每类条件通过率变化、两个配比的总变差距离，以及超过 `--max-optimism-bps` 的对数。超限使用精确 `projected − observed > limit`，不使用取整值。完整且无 false-pass 或超限返回 `0`，有则 `1`，未完成配对为 `2`（优先）。容许误差应预先声明。

若 `validation` 确实由预先隔离、未参与建模的独立采集产生，这是一项留出预测检查；程序只靠 v2 归属字段和完全相同 fingerprint 拒绝明显复用，不能证明真正留出或独立。更重要的是，这不是因果估计：两个 system 标签之间可能同时改变硬件、服务配置、时间、缓存、请求内容、随机种子或负载状态；工具不随机分配、不建立可交换性，也不隔离“仅 mix 改变”的处理效应。投影误差只能描述这两个观测 arm 的预测一致性，不能归因于 mix，更不能证明重加权可迁移到新环境。

## 9. 相同负载配对对照

`load_envelope.paired` 与 mix 留出不同：要求同一 block 的两侧 `(计划到达时刻, 分层标签)` 多重集完全一致，不能只靠总数或类别直方图配对。比较未重加权的实际联合 SLO 通过率差值，报告所有配对、缺口和中位差，而非只报告单向改善。可选符号检验对非零 pair 差值计正负；在零假设下假定非零符号独立且等概率，平手不计，双侧概率按全部预设速率做 Bonferroni 校正。不能用该检验证明两系统等价；也不能从单一模型、单机配置推及整个推理栈。若配对缺失，不计算该点的 p 值。

## 10. 实验执行清单

### 采集前

- 冻结 design、`protocol`、到达分布、网格、blocks、系统配置、SLO 和 share 边界；
- 按 offered request 固定分层规则，并固定重试、超时、drain 与整数毫秒量化；
- 说明 block 如何形成、如何排序或随机化，以及为何 IID 假设在目标解释下可接受；
- 若计划可靠性分析，先固定 run 级目标、family alpha、单元数与重复数，不按中途结果选择停止；
- 若计划 mix 留出校验，先固定 reference/validation 的采集隔离与唯一预期差异。

### 每个 schema v2 run

- 记录唯一 `capture_id`、精确的 `system`、`rate_mrps`、`block`、`protocol`、`window_ms` 与 `scheduled_attempts`；
- 窗口内每个计划到达保留唯一 `request.id`，并满足 `scheduled_attempts == len(requests)`；
- dispatch 前写入 `stratum` 和 `arrival_offset_ms`；实际客户端 dispatch 时写入 `dispatch_offset_ms`，无法 dispatch 的错误行保持 `null`；
- 成功请求按协议记录 `ttft_ms`、`e2e_ms` 和 `output_tokens`，错误请求三项全为 `null`；
- 单独保存 server receipt、服务端排队或 admission 日志；不要用 client dispatch 字段冒充这些事件。

### 归档与报告

- 在受控位置安全归档原始输入、采集日志、命令、环境和协议；对外只发布经脱敏且确认可分享的数据；
- 随报告保留 `evidence`、`protocol`、study SHA-256、所有 gaps、逐类计数、dispatch 诊断、每个 block 与限制 block；
- 将实测请求结果、条件 mix 投影、观察通过前缀、run 级区间与留出比较分栏标注；
- 报告所有 `fail`、`incomplete` 与 `inconclusive`，不得只展示最高通过点；
- 不把 schema v1 的 schedule-only 速率、v2 client dispatch、server receipt 或生产到达率混为同一种证据。

本文不报告任何本地 GPU 性能数值。尚未完成、未归档或未通过上述完整性检查的运行，不能用于方法结论。
