# Load Envelope 方法学与实验协议

本文定义 `load-envelope` 版本 1 的证据语义。它回答的是一个受限问题：在预先声明的离散目标负载网格、工作负载分层、SLO 和重复实验集合上，哪些网格点获得了保守的通过证据。它不生成流量，不运行推理服务，不把离散结果拟合成连续容量曲线，也不提供生产保证或统计置信区间。

方法借鉴了两项一手资料的测量框架，但不继承其结果：DistServe 将 goodput 表述为达到 SLO attainment 目标时可承载的最大请求率，并区分 TTFT 与 TPOT；vLLM 的官方 serving benchmark 文档给出了有限 `request-rate` 的开放环到达模式，其当前源码还明确了 TPOT 与 E2E 的计算含义。参见 [DistServe（OSDI 2024）](https://www.usenix.org/conference/osdi24/presentation/zhong-yinmin)、[vLLM benchmark CLI 文档](https://docs.vllm.ai/en/stable/benchmarking/cli/) 和 [vLLM serving benchmark 源码](https://github.com/vllm-project/vllm/blob/main/vllm/benchmarks/serve.py)。这些引用只是方法背景，不是对本工具或任何被测系统的背书。

## 1. 预注册的研究设计

一次 study 在采集前固定以下设计量：

- `model`、`workload` 与 `protocol`；
- 待比较的 `systems`；
- 离散且唯一的 `rates_mrps`；
- 至少两个唯一的重复实验 `blocks`；
- `arrival_tolerance_bps`、`min_attempts_per_stratum` 与 `target_pass_bps`；
- `strata` 的定义、混合占比边界和逐类 SLO。

`rate_mrps` 的单位是千分之一请求/秒，因此 `1000 mrps = 1 request/s`。所有 basis points 字段以 `10_000` 为 100%。设计在看到结果后不得重写；若模型、数据集、tokenizer、服务参数、到达过程、超时规则或测量时钟发生变化，应使用新的 `protocol`，而不是继续追加到原 study。

`protocol` 只是由采集者提供的标识符。分析器只检查每个 run 的 `protocol` 与 `design.protocol` 完全相等，不会证明采集器确实遵守了该协议。可复核的协议记录至少应固定：软硬件版本、模型与 tokenizer 身份、请求语料及其摘要、采样参数、到达过程与随机种子、预热策略、测量窗口、超时与错误归类、时间戳起点，以及是否存在客户端并发上限或队列。

`evidence` 只能声明为 `synthetic` 或 `measured`。这是声明性的 provenance，程序不会核验其真实性。合成数据必须继续标为 `synthetic`；它可以测试分析流程，但不能被描述为实测容量。默认 gate 也不会接受合成证据，除非调用者显式启用 `--allow-synthetic-gate`，而该开关不会改变证据性质。

## 2. 开放环负载协议

容量实验采用开放环目标速率：请求的计划到达时刻由协议和 `rate_mrps` 决定，不得等待先前请求完成后再安排下一请求。否则，慢系统会自动降低其获得的 offered load，所得结果是闭环并发实验而不是目标请求率实验。

目标速率本身不足以完整描述到达过程。协议必须固定到达间隔分布、随机种子以及是否允许客户端排队。vLLM 官方文档说明，有限 `--request-rate` 可与 Gamma 到达间隔结合，`burstiness = 1` 时为 Poisson 过程；这说明同一平均速率仍可能对应不同突发性。本工具不读取逐请求到达时间，也不验证 Poisson、Gamma 或其他调度器；这些事实必须由外部采集记录和 `protocol` 约束。

每个 run 的 `window_ms` 表示该 run 用来计算 offered rate 的到达窗口，`scheduled_attempts` 是窗口内计划到达的请求数，且必须与 `requests` 的行数完全相等。每个计划到达都必须保留一行，包括启动失败、服务错误、超时、拒绝、传输失败或采集器无法取得完成响应的情况；此时写为 `status == "error"`，而不是静默删除。窗口结束时仍在途的请求可以在 drain 阶段完成或超时，但 drain 时长不得加入 `window_ms`。预热请求不得混入该数组。令请求行数为 \(N\)，分析器用精确有理数计算

$$
\hat\lambda_{\mathrm{mrps}}=\frac{N\times 1{,}000{,}000}{\texttt{window\_ms}}.
$$

若目标为 \(\lambda\)，容差为 \(\tau=\texttt{arrival\_tolerance\_bps}\)，则仅当

$$
|\hat\lambda-\lambda|\times 10{,}000
\le \lambda\times\tau
$$

时通过速率覆盖检查；等号通过。否则该 run 产生 `arrival_rate_outside_tolerance`，不计算 mix 上界或下界。输出中的 `actual_rate_mrps_floor` 只是上述有理数向下取整后的展示值，覆盖检查不使用这个展示值。

该检查只能验证窗口平均尝试数，不能证明每个请求按计划时刻发出。采集器还应保存计划与实际发送时间，以识别客户端调度落后；这些时间戳目前不属于版本 1 study JSON，因而不能由离线分析器复核。

## 3. 工作负载分层必须基于 offered request

每个 `stratum` 必须在请求发出前，依据 offered request 的属性确定，例如 prompt token 区间、请求的最大生成 token 预算、任务或端点类型。分层边界应互斥且穷尽，并在所有 systems、rates 和 blocks 中保持不变。

严禁依据实际输出长度、最终延迟、成功状态或错误类型事后改变 `request.stratum`。实际输出长度受服务行为、停止条件、错误与负载影响；用它反向分层会把结果变量带入样本定义，产生选择偏差。`output_tokens` 只用于合规判定，`min_output_tokens` 只是防止截断或过短响应被算作通过，不参与分层。

每个 `design.strata.<id>` 精确包含：

- `min_share_bps` 与 `max_share_bps`：该类在投影 mix 中允许的占比区间；
- `max_ttft_ms`、`max_e2e_ms` 与 `max_tpot_ms`：逐请求延迟上限；
- `min_output_tokens`：成功响应的最小输出 token 数。

`strata` 必须包含 1–40 个类。对每个类 \(k\)，边界分别满足 \(0\le l_k\le10{,}000\)、\(1\le u_k\le10{,}000\) 和 \(l_k\le u_k\)，且整体必须满足

$$
\sum_k l_k\le10{,}000\le\sum_k u_k.
$$

每个有效 run 还必须在每个类中至少包含 `min_attempts_per_stratum` 次尝试；不足时产生 `insufficient_stratum:<id>`。这是样本覆盖门槛，不是统计精度或置信度保证。

## 4. 逐请求联合 SLO

每个请求先计入所属类的 `attempts`，然后按以下规则判定：

1. `status == "error"` 时，`ttft_ms`、`e2e_ms` 和 `output_tokens` 必须全为 `null`。该请求计入 `errors` 和分母，但不计入 `compliant`。
2. `status == "ok"` 时，三项观测必须为合法整数。按照版本 1 采集合同，TTFT 和 E2E 都从客户端实际 dispatch 时刻开始：TTFT 终止于收到首个 token，E2E 终止于收到完整响应。dispatch 之前相对计划到达的客户端调度延迟不包含在这两个量中，必须在外部调度日志中另行审计。记 TTFT 为 \(T_f\)，E2E 为 \(T_e\)，输出 token 数为 \(O\)。
3. 仅当以下条件同时成立时，请求才合规：

$$
\begin{aligned}
T_f &\le \texttt{max\_ttft\_ms},\\
T_e &\le \texttt{max\_e2e\_ms},\\
T_e-T_f &\le \texttt{max\_tpot\_ms}\,(O-1) && \text{当 }O>1,\\
O &\ge \texttt{min\_output\_tokens}.
\end{aligned}
$$

阈值相等时通过。对 \(O=1\) 的成功请求，TPOT 条件不触发；它仍须满足 TTFT、E2E 和最小输出数条件。实现使用乘法不等式而不是浮点除法，因此对应的平均 TPOT 为 \((T_e-T_f)/(O-1)\)，且不会引入浮点舍入。这个 TPOT 是首 token 之后的平均每输出 token 时间，不是逐 token 间隔（ITL）。

一个请求只要发生任一 TTFT、E2E、TPOT 或短输出失配，就不计入 `compliant`。错误请求也不会从分母删除。对类 \(k\)，run 内观测联合通过率为精确有理数

$$
q_k=\frac{C_k}{A_k},
$$

其中 \(A_k\) 是全部尝试数，\(C_k\) 是同时满足所有条件的请求数。`ttft_misses`、`e2e_misses`、`tpot_misses` 和 `short_outputs` 是可重叠的诊断计数，不能相加后当作失败请求总数。

这一定义比只对成功请求计算延迟分位数更严格。vLLM 当前源码将 E2E 定义为客户端发送请求到收到完整响应的时间，并以 \((\mathrm{E2E}-\mathrm{TTFT})/(O-1)\) 计算多 token 请求的 TPOT；本工具沿用这些量的关系，但明确把采集失败作为联合 SLO 的不通过项。

## 5. 有界 mix 的精确最差与最好投影

只有 run 不含任何 `gaps` 时才计算 mix。令 \(w_k\) 为类 \(k\) 的 basis-point 占比，可行域为

$$
\mathcal W=\left\{w:\ l_k\le w_k\le u_k,\ \sum_k w_k=10{,}000\right\}.
$$

固定该 run 的类通过率 \(q_k\) 后，线性投影值为

$$
P(w)=\sum_k w_kq_k.
$$

由于占比总和为 `10_000`，\(P(w)\) 的数值单位就是 pass basis points。实现全程使用 `Fraction`，只在输出 `pass_bps_floor` 时向下取整，不向上舍入。

`extreme_mix` 对这个有界线性问题给出精确最优解：

1. 先令每类 \(w_k=l_k\)，剩余质量为 \(R=10{,}000-\sum_k l_k\)；
2. 求 `worst_mix` 时按 `(q_k, id)` 升序，将剩余质量依次填到各类上界；
3. 求 `best_mix` 时按 `(-q_k, id)` 升序，即按通过率降序填充；
4. 每次分配 \(\min(R,u_k-w_k)\)，直到 \(R=0\)。类 `id` 是通过率相等时的确定性平手键。

该贪心法是精确的：若最小化解中仍有质量放在较高 \(q\) 的未固定类上，同时较低 \(q\) 的类尚未到上界，把质量交换到较低类不会增加目标值；重复交换即得到上述顺序。最大化同理反向。因此这里没有数值优化近似。

`worst_mix` 与 `best_mix` 都是基于同一 run 的线性重加权投影，不是额外实测。报告以 `mix_method == "conditional_reweighting_not_retested"` 明示这一点。它隐含“固定总负载下，类条件通过率在允许占比变化时保持不变”的假设；实际系统的 batching、排队和类间干扰可能使该假设失效。因此报告必须把 block 原始实测计数与 mix 投影分栏呈现，不能把 `best_mix` 或 `worst_mix` 伪装成一次真实混合流量实验。

## 6. 重复实验的保守聚合

对每个 `(system, rate_mrps)`，只有所有预注册 `blocks` 都存在且每个 block 都没有 `gaps` 时，该网格点才是 complete。每个 `(system, rate_mrps, block)` 只能出现一次。

完整点先在每个 block 内求 `worst_mix.pass_bps_floor`，再跨 block 取最小值：

$$
P_{\mathrm{point}}=\min_b P^{\mathrm{worst}}_b.
$$

若数值相同，block 字符串的词典序决定 `limiting_block`，只用于确定性报告。只有 \(P_{\mathrm{point}}\ge\texttt{target\_pass\_bps}\) 时点状态为 `pass`；完整但不足时为 `fail`；缺 block 或有 gap 时为 `incomplete`。

跨 block 不取均值，也不挑最好一次。这里的“保守”仅表示取预注册重复中的最差观测，不代表未来最坏情形，不产生置信区间、显著性、误差条或分布外保证。若需要统计推断，必须另行预注册抽样模型和推断方法，不能从当前报告反推。

## 7. 仅保留连续的观察通过前缀

每个 system 的 `rates_mrps` 按数值升序遍历。观察通过前缀状态从 true 开始；每个点执行：

```text
prefix = prefix and (point.status == "pass")
```

只有 `prefix` 仍为 true 时，当前 `rate_mrps` 才更新 `observed_grid_rate_mrps`。因此：

- 首个 `fail` 或 `incomplete` 会永久中断该 system 的观察通过前缀；
- 更高负载即使单点状态重新变为 `pass`，`in_observed_pass_prefix` 仍为 false；
- 首个点未通过时，`observed_grid_rate_mrps` 为 `null`；
- gate 只能检查预注册网格中的精确速率。

这项规则防止跨过低负载异常去挑选高负载通过点。工具不在相邻点之间插值，不在最高点之外外推，不强制修复单调性，也不运行自适应二分搜索。`observed_grid_rate_mrps` 只能表述为“在该 study、protocol、SLO、mix 边界与完整 block 集合下，位于连续观察通过前缀中的最高目标速率”，不能简写成系统的真实或持续容量。

## 8. 采集与报告清单

### 采集前

- 冻结完整 design 和 `protocol` 说明；
- 固定系统配置、模型、tokenizer、语料摘要、采样参数、重试语义、整数毫秒量化规则和超时；
- 固定 offered-request 分层规则、share 边界和所有 SLO；
- 固定开放环到达过程、种子、预热、窗口、网格和 block 顺序；
- 确保采集器不会因响应变慢而降低计划到达率。

### 每个 run

- 记录精确的 `system`、`rate_mrps`、`block`、`protocol`、`window_ms` 和 `scheduled_attempts`；
- 为窗口内每个计划到达保留唯一 `request.id`，并确保 `scheduled_attempts == len(requests)`；不得删除失败或超时；
- 在发送前写入 `request.stratum`；
- 成功请求按客户端 dispatch 起点记录 `ttft_ms`、`e2e_ms`、`output_tokens`，错误请求三项均写 `null`；
- 保存分析器之外的调度日志，以审计开放环发送是否落后。

### 报告

- 在受控位置安全归档未修改的原始输入、命令和环境记录；对外只发布经过脱敏且确认可分享的数据，并随报告公开 `evidence`、`protocol` 与 study SHA-256；
- 同时报告 `gaps`、逐类 attempts/compliant/errors/miss 计数、每个 block 的 mix 投影和限制 block；
- 将实测计数、线性 mix 投影和 grid-prefix 观察通过结果分开标注；
- 不把 `best_mix` 当作 gate 依据，不隐藏中间失败或 incomplete 点；
- 不使用“统计显著”“置信度”或“生产保证”等当前方法未计算的表述。

本文不包含任何实测性能数值。仓库中的演示若标为 `synthetic`，仅用于验证确定性计算和 gate 行为，不能作为模型、硬件或推理系统的性能证据。
