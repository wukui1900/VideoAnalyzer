# VVC 打开、索引与逐块响应优化

2026-11-10 补充：VVC 后续未缓存帧重复预滚已另做 [增量块会话修复](vvc-incremental-blocks.md)，需要同步更新 Windows `DecoderApp.exe`。下文为此前打开/索引/目标停止路径记录，不能据此判断后续帧已经复用原生上下文。

2026-11-05。针对用户反馈的 Windows / 1080p VVC 场景；本次执行环境为 Linux，Windows 实机速度尚未测量。

## 原因与改动

- 启动入口原先在显示窗口前同步检查所有可选后端。现在先显示窗口，再用独立线程池检查；打开文件和取消分析不必等待该检查，关闭窗口会取消检查并忽略晚到结果。
- 索引原先重复扫描 NAL，并为每帧全扫 NAL 表计算大小、参考标志和 POC。现在只扫描一次，用只读 mmap 和线性聚合建立索引，扫描和解析均可取消。VVC/AV1 本来就解析完整头部，现在自动模式保留实际完整映射，避免点击分析时再解析一次。显式轻量模式仍可用。
- 裸流原先整文件读入内存再写出。现在分块建立独立快照；探测及容器时间戳读取也透传取消，不减少元数据或时间戳。
- 首帧原先等待整个像素预取批次。现在解码到请求的输出帧即返回，后续请求复用同一个解码器；真实显示序和解码序映射保持不变。
- VVC 块数据原先整流解码、全量落盘并建立 SQLite 后才返回。现在通过 native decoding ordinal 只导出目标帧，在正常完成该帧后停止。必须同时通过正常退出、完成标记、停止帧、完成计数和 POC 检查才发布数据。按帧缓存与全流缓存使用不同命名空间。
- 同一帧、分量的点击详情与叠加层共用基础块提取。连续点击只替换选点，透明度和图层修改只更新渲染；切帧、分量、文件或索引版本会使旧结果失效。提取和渲染均显示可取消状态。

## Windows 后端更新

Python 修改之外，需使用重新编译的 VTM DecoderApp。固定 VTM-23.14 上依次应用：

1. `packaging/patches/vtm-analysis-stages.patch`
2. `packaging/patches/vtm-analysis-stop.patch`
3. `packaging/patches/vtm-block-frame.patch`

启用 `ENABLE_TRACING=ON`；新补丁在统计头输出前更新原生帧号，保证目标帧大于零时仍有统计头。`scripts/build_vtm.sh` 已包含三份补丁，在本环境重新编译验证。Windows 需使用本机工具链构建 `DecoderApp.exe`，并通过 `VIDEO_ANALYZER_VTM_DECODER` 指向该可执行文件。旧后端保留安全的全流兼容路径，但没有同样的延迟改善。

首次随机访问较后位置仍需解码此前的参考帧；首次磁盘缓存身份验证仍需读取输入文件。GPM/仿射使用单独的 ALL 统计通道，可能额外采集。VTM 对 IBC/Palette 块的统计限制仍存在，触发限制的目标帧明确显示不可用；不能据此将同一流中其他完整帧也判为不可用。

## 复测

同机 Linux、官方 `APSLMCS_D_Dolby_1`（1920×1080、10bit、32 帧），分别用原提交与本次 Python 代码、新会话和空块缓存测量；两者使用相同 VTM 二进制。未清空操作系统文件缓存，单次测量不代表 Windows 或长流性能：

| 操作 | 原版本 | 本次 |
|---|---:|---:|
| 打开及抽取 | 0.154s | 0.111s |
| 索引 | 0.027s | 0.024s |
| 首帧像素 | 0.809s | 0.193s |
| 首次 D0 块提取 | 4.571s | 0.704s |
| 接着请求 D1 | 0.151s | 0.967s |
| 新 provider 从磁盘返回 D0 | 0.267s | 0.230s |

首次块提取约快 6.5 倍；D1 原版本已经在首次整流采集中完成，因此接续访问更快。本次按需策略优先缩短首个请求，尚未实现常驻 VTM 的跨帧增量采集；未缓存的后续目标仍需参考帧预滚。索引小样本本来很快，线性聚合的主要收益在长流，不能将 AVC 压力测量倍率直接当作 VVC 实测倍率。

完整回归 1046 通过、185 跳过、0 失败；原生 VVC 严格门禁 53 通过且零跳过；原生块缓存/1080p 划分与共享请求专项 9 通过；叠加性能 11 通过，既有阈值未放宽。不同测试组存在重叠，不合计为独立覆盖数。

完整结果在 `artifacts/responsiveness-final/`；原生目标帧与缓存专项为 `tests/native/test_vvc_block_cache.py`，连续点击及过期结果专项为 `tests/gui/test_shared_block_requests.py`。基础块缓存由 `VIDEO_ANALYZER_TRACE_CACHE_DIR` / `VIDEO_ANALYZER_TRACE_CACHE_MB` 配置，默认上限 1024 MiB。

运行完整回归和原生门禁：

```sh
python scripts/run_checks.py --profile full --report-dir artifacts/responsiveness-final
python scripts/run_checks.py --profile vvc-native --report-dir artifacts/responsiveness-final
python -m pytest tests/native/test_vvc_block_cache.py -q
```
