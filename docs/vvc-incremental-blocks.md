# VVC 叠加层切帧：增量块解码


后续受限 IDR 冷访问和 GPM 队列修复需要再次更新后端，见 [当前更新步骤及范围](vvc-idr-access-performance.md)。原有增量后端仍兼容顺序请求。
2026-11-10。用户在 Windows 复测 `79e2de7` 后，确认 VVC 选择叠加层再切帧仍长时间显示“正在提取块数据”。本批转向 PERF1b 的 VTM 重复预滚，暂缓尚未实施的 L1a/WIN1a.2，不将上一批调度并行当作原生提取已经解决。

## 根因与改动

上一批已经让像素与块分析并行，但 stop 模式下，未缓存的每个 VVC 目标仍由一个新 VTM 从流首解码到该帧。持续前进会反复重建参考帧，进程启动也会重复发生。旧后端不支持 stop 时还可能走全流采集。

新增 `vtm-block-session.patch` 和 Python 请求客户端：首次请求启动一个 VTM，在目标图像经过正常环路滤波、`finishPicture`、hash 和对应边界一致性检查后暂停；后续更大的原生解码序号从保存的位流位置和 DPB 继续。没有推测 GOP 访问点，也没有直接跳过依赖帧。

- 每次只采集请求帧；目标以原生解码序号识别，独立校验 POC、完成计数和末尾完成标记。
- 子进程先 flush 统计，再发送版本化 READY。客户端完成读取/落盘后才发送下一请求；子进程重置统计文件和头部，磁盘文本保留一帧，不累积整流 trace。
- 前进缓存未命中时继续解码；后退先用现有会话/provider/持久缓存，缓存也未命中才重启。取消、超时、错误或不匹配的标记会终止子进程，部分请求不会发布有效缓存。
- 一个 provider 至多保留一个块解码上下文；CODED/ALL 通道切换会退休旧上下文。GPM 的 ALL 通道仍可能增加采集成本，未宣称全部图层组合都达到同样速度。
- `clear_caches()`/`close()` 会关闭上下文，继续保留原生 provider 锁。保留旧 stop/full-stream 兼容路径，不向旧二进制发送新参数。

常驻 DPB 会增加驻留内存，换取省去重复解码；本批不等于完成 RES1 总资源预算或 L1 会话临时 ES 所有权。首次打开/首次远跳仍需依赖预滚，未实现任意帧常数时间访问。

2026-11-12 后续：已增加 [Windows 原生构建与 Widgets 端到端持续验证](windows-vvc-frame-performance.md)，包括可核对的 exe/补丁构建清单及任务排队、后台、GUI 回调与 Paint 时段。下文 2026-11-10 的 Windows 待验状态为该批历史记录；新专项实际结果单列跟踪。

2026-11-13：Windows VTM 构建、30 项原生/快照检查及 9 轮 Widgets 性能测量已完成首轮验收，含可下载的新 exe 和构建清单，见 [完整结果](windows-vvc-frame-performance.md#2026-11-13windows-专项完整通过)。历史 Linux 比例不替代该 Windows 结果，原机/长流继续另验。

## Windows 必须同步更新原生后端

**仅更新 Python 代码无法让旧 `DecoderApp.exe` 获得增量解码能力。** 程序会自动探测新通道，`doctor` 会显示是否支持按请求增量块解码；旧二进制继续兼容，但仍有重复预滚成本。

先关闭 VideoAnalyzer。在有 Git、CMake 和 Visual Studio C++ 工具链的 Developer PowerShell 中，于项目根目录执行：

```powershell
.\scripts\build_vtm.ps1
$env:VIDEO_ANALYZER_VTM_DECODER = (Resolve-Path .\vendor\vtm\DecoderApp.exe).Path

# 此路径来自用户此前已确认的环境；其他机器改为已安装本项目的 Python。
$AnalyzerPython = 'D:\p\Miniforge3\python.exe'
& $AnalyzerPython -m video_analyzer.cli.main doctor
& $AnalyzerPython .\analyze.py
```

脚本固定 VTM-23.14 / `ba166fd31acc050329d40012cd945b52023fdf57`，依次应用四份补丁，构建 Release 并检查新参数；不重置现有源码，冲突时停止。已应用最新补丁时跳过重复应用，避免后续补丁修改前置补丁上下文而误报冲突。Linux 构建使用 `bash scripts/build_vtm.sh`。

本批已在 Linux 编译运行原生补丁，并检查干净固定源码上四份补丁依次应用及最新补丁的反向检测。**Windows 构建脚本、原生 DLL/工具链、实际交互延迟仍待 Windows 实机验收**；仓库没有把 Linux 产物冒充 Windows 二进制，也没有提交未经验证的 exe。

## 测量与验证

新增命令按请求记录 provider 锁等待、提取、字段补充、原生启动数、已解帧数、持久缓存和转换耗时。支持容器输入，数字使用解码序号；测量包含会话块提取，不包含 GUI 排队、图层渲染或 GPU。

```powershell
& $AnalyzerPython .\scripts\benchmark_vvc_blocks.py 'D:\video\sample.266' --frames 0,1,2,3,1 --out artifacts/vvc-blocks.json
& $AnalyzerPython .\scripts\benchmark_vvc_blocks.py 'D:\video\sample.266' --frames 0,1,2,3,1 --mode legacy-stop --out artifacts/vvc-blocks-legacy.json
```

每次命令隔离持久块缓存，不修改个人缓存；不清操作系统文件缓存。`legacy-stop` 只在该测量进程关闭新会话路径，仍使用同一个二进制，便于比较；旧二进制可能实际走 full-stream，具体以记录的 mode 为准。选择的帧号须存在。

[原始三轮报告](benchmarks/vvc-block-session-2026-11-10.json)：同一 Linux 环境、同一重新编译的 VTM、官方 `APSLMCS_D_Dolby_1`，1920×1080/10bit/32 帧；请求为 `0,1,2,3,4,5,1,16,31`。两种模式交替运行，各轮独立会话与空持久缓存，记录源与后端 SHA-256；Python 导入在首轮之后可能已预热。生成时基线为 `79e2de7`，本批改动未提交，报告明确标记 dirty。

| 范围 | stop 每次重启 | 增量会话 |
|---|---:|---:|
| 第 1–5 帧未缓存请求，三轮合并中位耗时 | 0.890s | 0.346s |
| 第 16 帧请求，三轮中位耗时 | 2.280s | 1.522s |
| 第 31 帧请求，三轮中位耗时 | 4.016s | 1.990s |
| 每轮原生块进程启动数 | 8 | 1 |
| 每轮累计原生已解帧数 | 70 | 32 |

这是该 Linux 样本的结果，不是 Windows 提升比例或所有码流的性能承诺。首个未缓存帧仍有解析、身份指纹、原生启动、文本解析、缓存和结构转换成本。

协议测试覆盖真实管道的前进/远跳、POC 与序号不同、错误 marker/READY、提前退出、超时和取消；原生测试将增量数据与独立 stop 请求逐块比较，并覆盖后退缓存未命中、CODED/ALL 切换、退出和取消。旧 stop 的原生测试保留，防止兼容路径被新能力绕开。

最终回归 `tests/unit tests/gui tests/integration/test_cli_contract.py tests/native/test_vvc_incremental_blocks.py tests/native/test_vvc_block_cache.py`：**922 通过、22 跳过**。两前端真实 QP 图层连续前进 0→1→2→3，确认复用同一 VTM 进程且逐帧显示匹配图层。跳过项不作为所有后端/所有输入均通过的证据。

原生素材启用后还暴露一个基线可复现的旧布局问题：隐藏的 NAL 页最小高度会撑高语法搜索窗口。本批只让当前页参与垂直最小尺寸约束，保持 NAL 页激活时的原有约束；已有窗口尺寸和 NAL 切换测试通过。这项修正不等于完成 WIN1a.2 延迟面板。
