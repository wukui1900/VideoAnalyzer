# Windows 默认界面：HEVC 叠加层与块详情

`analyze.py` 的 HEVC 像素解码和块统计使用不同后端。FFmpeg/PyAV 能显示画面，不代表已经安装块统计库。真实 CB 划分、QP 和 MV 需要 **libde265 internal 分支 + 项目 QP 导出补丁**；普通发行版 libde265.dll 不一定包含这些接口。

## 安装或构建后端

关闭正在使用旧 DLL 的分析器。使用 64 位 Python、Git、CMake 及 Visual Studio C++ Build Tools（桌面 C++ 工作负载）。在 x64 开发者终端、仓库根目录运行：

```powershell
python -m pip install cmake
python scripts/build_libde265.py --jobs 2
va doctor
python analyze.py path\to\stream.hevc
```

构建脚本固定 internal 源码 commit `26b3b253aa74e8057f8ac3e6697cb7ef41e2e21c`，应用现有 QP 补丁，编译并验证导出接口后安装 `vendor/libde265/de265.dll`。可重复运行；已有不同 HEAD 或不兼容补丁会停止，不覆盖未知依赖改动。Windows CMake 目标为 `libde265`，Unix 为 `de265`。

如果已有兼容的 internal+QP DLL，可放入 `vendor/libde265/`，或为当前进程指定：

```powershell
$env:VIDEO_ANALYZER_LIBDE265 = "C:\tools\libde265\de265.dll"
```

同目录的依赖 DLL 也必须可加载，Python 与 DLL 架构必须一致。`va doctor` 的 HEVC 块信息、HEVC 块级 QP 应分别报告可用；只看到像素解码可用不足以证明块后端就绪。

## 打包版

先准备上述后端，再重新运行：

```powershell
pyinstaller packaging/video_analyzer.spec --noconfirm
```

配置现在收集本机 `vendor/vtm`、`vendor/libde265`、`vendor/libaom` 中已安装的原生后端及相邻库；运行时同时查找 PyInstaller 内部资源和程序旁的 vendor 目录。没有安装的后端不会自动生成。此前已生成的 exe 必须重新打包或按其 vendor 路径补齐兼容 DLL，修改 Python 源文件不会更新旧 exe。

## 界面行为

- 开启“块划分”“QP”“运动矢量”时显示加载状态；无对应数据时显示原因，不能静默留白。
- 大流的轻量索引会在首次开启图层/点击块时补全帧映射，随后重显当前帧并取块；可取消，取消后可重新请求。
- 开启分析图层或点击块会暂停播放，防止数据刚加载就被下一帧清空。再次播放时等待每帧叠加就绪后推进，实际速度可能低于码流帧率。
- 点击画面中的块，在右侧“宏块详情”查看位置、实际尺寸、QP、MV 和 libde265 来源。不可用字段保留“不可用”，不伪造数值。
- 帧内图像、零运动矢量或某些后端未导出的字段可能没有箭头；应结合块边界/QP 图层判断，不能只用箭头判断整体叠加失败。

## 验收

```powershell
python scripts/gen_fixtures.py --out tests/fixtures --only hevc
python scripts/run_checks.py --profile hevc
```

HEVC 门禁要求 native internal+QP 后端；缺失或跳过不能算通过。包含真实鼠标点击、默认 GUI 多层叠加、块级 QP 与 native 数据核对、重排帧像素位置验证。

本轮 Linux 已实际构建后端并运行 HEVC 验收；新增 Windows CI 原生构建/测试任务，但尚未在此环境执行 Windows 构建、GPU 或安装包验收。示例截图：当前工作区 `artifacts/hevc-overlay-and-detail.png`，不代表用户原始码流或 Windows 截图。

## QP patch does not apply 错误

源码与补丁的 LF/CRLF 不一致会让正向及反向检查同时失败，不能仅凭该提示断定源码版本错误。脚本现会在临时副本中按 LF 检查并应用真实补丁，成功后保留每个源文件原有换行格式写回；已完整安装时不重复修改。新克隆显式使用命令级 `core.autocrlf=false`，仓库补丁也固定为 LF，均不改变用户全局 Git 配置。

更新修复后的脚本后，直接重跑原命令，不必删除已有源码：

```powershell
python scripts/build_libde265.py --jobs 2
```

如果仍是真实冲突，脚本会显示正向/反向检查的具体 Git 错误，并保留源码不动。不要用 reset/删除目录丢弃本地改动；可备份核对，或选新的安装目录：

```powershell
python scripts/build_libde265.py --dest vendor/libde265-clean --jobs 2
$env:VIDEO_ANALYZER_LIBDE265 = (Resolve-Path "vendor/libde265-clean/de265.dll").Path
```

本次已用固定版本完整源码验证四种源码/补丁换行组合和重复应用，并验证已有 Linux 构建可重复运行、QP 导出仍可用；这不替代 Windows 编译验收。
