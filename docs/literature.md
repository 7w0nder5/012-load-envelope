# 文献与方法映射

本页记录 `load-envelope` 方法设计所依据的一手资料，以及每项资料不能支持的结论。引用用于限定术语和实验设计，不构成本工具实现、任何本地运行结果或任一推理系统性能的外部验证。

## 一手资料

### DistServe：SLO goodput、TTFT 与 TPOT

- 原文：Yinmin Zhong 等，*DistServe: Disaggregating Prefill and Decoding for Goodput-optimized Large Language Model Serving*，OSDI 2024。[USENIX 论文页](https://www.usenix.org/conference/osdi24/presentation/zhong-yinmin) · [论文 PDF](https://www.usenix.org/system/files/osdi24-zhong-yinmin.pdf)
- 本项目采用的启发：容量问题应与延迟 SLO attainment 绑定；TTFT 与 TPOT 对应不同阶段，不能只报告总吞吐量。
- 不支持：DistServe 的实验结果不能证明 `load-envelope` 的采集器、联合 SLO、mix 重加权或本地被测系统正确，也不能移植为本项目的性能数值。

### Sarathi-Serve：吞吐—延迟权衡与调度交互

- 原文：Amey Agrawal 等，*Taming Throughput-Latency Tradeoff in LLM Inference with Sarathi-Serve*，OSDI 2024。[USENIX 论文页](https://www.usenix.org/conference/osdi24/presentation/agrawal) · [论文 PDF](https://www.usenix.org/system/files/osdi24-agrawal.pdf) · [arXiv:2403.02310](https://arxiv.org/abs/2403.02310)
- 本项目采用的启发：prefill、decode、batching 与调度会共同改变吞吐和延迟，因此类条件通过率不应被无条件假设为对 mix 不变。
- 不支持：该论文没有验证本项目的线性重加权假设，也没有给出本项目任何网格点的观测结果。

### Open Versus Closed：开放环与闭环负载

- 原文：Bianca Schroeder、Adam Wierman、Mor Harchol-Balter，*Open Versus Closed: A Cautionary Tale*，NSDI 2006。[USENIX 论文页](https://www.usenix.org/conference/nsdi-06/presentation/open-versus-closed-cautionary-tale) · [全文](https://www.usenix.org/legacy/event/nsdi06/tech/full_papers/schroeder/schroeder_html/)
- 本项目采用的启发：闭环发生器会因响应变慢而降低请求注入，开放环实验必须按外部 schedule 安排请求，并单独检查实际 client dispatch。
- 不支持：开放环 schedule 不等于按时 dispatch，client dispatch 也不等于 server receipt；论文不能替代这两层证据。

### BurstGPT：真实流量的突发性

- 原文：Yuxin Wang 等，*BurstGPT: A Real-World Workload Dataset to Optimize LLM Serving Systems*，KDD 2025，DOI [`10.1145/3711896.3737413`](https://doi.org/10.1145/3711896.3737413)。
- 本项目采用的启发：平均请求率不能描述全部到达结构，协议需要固定并保存突发性、时间尺度、请求属性和到达过程。
- 不支持：该数据集不能证明任一 Poisson、Gamma、等间隔或其他合成 schedule 代表特定生产环境，也不能证明本项目的 workload strata 与其分布一致。

### Kalibera 与 Jones：重复实验和多层变异

- 原文：Tomas Kalibera、Richard Jones，*Rigorous Benchmarking in Reasonable Time*，ISMM 2013，DOI [`10.1145/2464157.2464160`](https://doi.org/10.1145/2464157.2464160)。
- 本项目采用的启发：系统性能实验必须识别变异层级，采用独立的高层重复，并在采集前规划重复数与汇总方法。
- 不支持：引用重复实验方法不能自动建立 IID。`capture_id` 唯一或 fingerprint 不同也不能排除共享缓存、共同故障、时间漂移、选择性缺失或底层样本复用。

### Clopper–Pearson 与 NIST：二项区间

- 原文：C. J. Clopper、E. S. Pearson，*The Use of Confidence or Fiducial Limits Illustrated in the Case of the Binomial*，*Biometrika* 26(4)，1934，DOI [`10.1093/biomet/26.4.404`](https://doi.org/10.1093/biomet/26.4.404)。
- 实务说明：NIST/SEMATECH，[Proportion Confidence Limits](https://www.itl.nist.gov/div898/software/dataplot/refman1/auxillar/propconf.htm)。
- 本项目采用的启发：对 run 级 Bernoulli 成功数反演二项尾概率，并用 Bonferroni 将 family alpha 分配到预先声明的单元和双侧尾部。
- 限制：“exact”指按二项分布计算尾概率，不代表名义覆盖率在离散样本下恰好相等，也不消除 IID、恒定成功概率和无选择性缺失等模型假设。NIST 明确指出这类区间可能保守。

### vLLM serving benchmark：开放环参数与指标实现

- 一手资料：[vLLM Benchmark CLI 文档](https://docs.vllm.ai/en/stable/benchmarking/cli/) · [`serve.py` 源码](https://github.com/vllm-project/vllm/blob/main/vllm/benchmarks/serve.py)
- 本项目采用的启发：有限 request rate 的开放环发生、到达突发参数，以及以客户端请求起点计算 E2E、用首 token 后时间除以后续 token 数计算平均 TPOT 的实现参照。
- 不支持：vLLM 的参数、导出或源码不能证明已按本项目 schema v2 记录每个计划 arrival、实际 client dispatch、失败分母和 server receipt；原生输出仍需按预注册协议核对。

## 证据到结论的边界

对于本地对照的运行顺序与发布记录，还参考了：

- [Mytkowicz 等，Producing Wrong Data Without Doing Anything Obviously Wrong!](https://doi.org/10.1145/1508244.1508275)：即使被测程序未改，实验布置也可能产生系统性偏差。因此两个配置在 block 内用事先固定的随机顺序交错，并记录启动与测量方式。随机顺序不能消除共享热状态或系统后台活动。
- [Hoefler 与 Belli，Scientific Benchmarking of Parallel Computing Systems](https://doi.org/10.1145/2807591.2807644)：把测量定义、重复、系统参数和可复核数据视为性能结论的一部分。因此保留逐请求指标、原始失败、完整档位，以及不能支持结论的证据缺口。
- [ACM Artifact Review and Badging](https://www.acm.org/publications/policies/artifact-review-and-badging-current)：用可执行、可核对、文档与程序一致作为内部发布检查项。项目没有获得 ACM badge，也没有经过外部设施的独立复现。

| 证据 | 可以支持 | 不能支持 |
| --- | --- | --- |
| schema v2 `arrival_offset_ms` | 客户端计划 schedule | 实际 dispatch、server receipt |
| schema v2 非空 `dispatch_offset_ms` | 客户端开始 dispatch 的记录 | 网络对端收到、服务端 admission |
| 无 gaps 的离散网格点 | 该点的联合 SLO 与条件 mix 计算 | 相邻速率插值、网格外外推 |
| 观察通过前缀 | 已测网格上的连续通过范围 | 持续容量或未来保证 |
| run 级 Clopper–Pearson 区间 | 在声明 IID 二项模型下的同时区间门槛 | 对 IID 的验证、请求级独立性 |
| 不同 `capture_id` 与 fingerprint | 拒绝 ID 复用和完全相同规范化 payload | 证明真实独立、排除近似克隆或共同故障 |
| reference/validation 留出比较 | 条件重加权对单独观测 arm 的预测误差 | mix 的因果效应或跨环境可迁移性 |

## 元数据核验说明

DistServe、Sarathi-Serve 与 Open Versus Closed 使用会议主办方 USENIX 的论文页和 PDF。BurstGPT、Kalibera–Jones 与 Clopper–Pearson 的 DOI 元数据已通过 Crossref 查询核对；NIST 链接是其官方统计工程页面。本次检索未把仍在运行的本地实验或仓库生成结果作为文献证据。
