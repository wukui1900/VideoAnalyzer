#!/usr/bin/env bash
# 构建带 block statistics 的 VTM DecoderApp（v0.4 VVC 逐块分析用）。
#
# **要开的宏是 ENABLE_TRACING，不是 K0149_BLOCK_STATISTICS** ——
# 后者在 TypeDef.h 里默认已是 1，而 tracing 设施默认关闭
# （源码注释自承「开启后解码慢 15%」）。block statistics 依赖 tracing，
# 故必须 -DENABLE_TRACING=ON。
#
# ⚠️ 已知限制：VTM 的统计设施遇到 IBC 或 Palette 编码的 CU 会抛异常
# （dtrace_blockstatistics.cpp 的 switch 只覆盖 MODE_INTRA/MODE_INTER）。
# 这是 VTM 自身的缺陷，不打补丁绕过 —— 详见
# specs/004-vvc-analysis/research.md §8.1。
#
# 详见 specs/004-vvc-analysis/research.md §8.2。

set -euo pipefail

REPO_URL="${VTM_REPO:-https://vcgit.hhi.fraunhofer.de/jvet/VVCSoftware_VTM.git}"
VTM_TAG="VTM-23.14"
VTM_COMMIT="ba166fd31acc050329d40012cd945b52023fdf57"
JOBS="${VTM_JOBS:-3}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="${1:-$ROOT/vendor/vtm}"
WORK="$DEST/src"
CMAKE_BIN="${CMAKE:-$ROOT/.venv/bin/cmake}"
if [ ! -x "$CMAKE_BIN" ]; then CMAKE_BIN="cmake"; fi
if ! [[ "$JOBS" =~ ^[1-9][0-9]*$ ]]; then
    echo "错误：VTM_JOBS 必须为正整数" >&2
    exit 1
fi

echo "==> 目标: $DEST"
mkdir -p "$DEST"

if [ ! -d "$WORK/.git" ]; then
    echo "==> 克隆 VTM（仓库较大，需数分钟）"
    git clone --depth 1 --branch "$VTM_TAG" "$REPO_URL" "$WORK"
fi
if [ "$(git -C "$WORK" rev-parse HEAD)" != "$VTM_COMMIT" ]; then
    echo "错误：现有 VTM 源码不是已验证的 $VTM_TAG；保留现有目录，请使用另一个目标目录。" >&2
    exit 1
fi

# Apply reviewed analysis hooks in order; never reset local source edits.
PATCHES=("$ROOT/packaging/patches/vtm-analysis-stages.patch" "$ROOT/packaging/patches/vtm-analysis-stop.patch" "$ROOT/packaging/patches/vtm-block-frame.patch" "$ROOT/packaging/patches/vtm-block-session.patch" "$ROOT/packaging/patches/vtm-idr-access.patch" "$ROOT/packaging/patches/vtm-reference-poc.patch")
# Find the latest applied hook: later hooks overlap earlier patch context.
APPLIED_COUNT=0
for ((i=${#PATCHES[@]}-1; i>=0; i--)); do
    if git -C "$WORK" apply --reverse --check "${PATCHES[$i]}" 2>/dev/null; then
        APPLIED_COUNT=$((i+1))
        break
    fi
done
for ((i=APPLIED_COUNT; i<${#PATCHES[@]}; i++)); do
    PATCH="${PATCHES[$i]}"
    if git -C "$WORK" apply --check "$PATCH"; then
        git -C "$WORK" apply "$PATCH"
    else
        echo "错误：分析补丁与现有源码冲突，保留源码。" >&2
        exit 1
    fi
done

BUILD="$WORK/_build_stats"
echo "==> CMake 配置（ENABLE_TRACING=ON）"
"$CMAKE_BIN" -S "$WORK" -B "$BUILD" \
    -DCMAKE_BUILD_TYPE=Release \
    -DENABLE_TRACING=ON \
    >/dev/null

echo "==> 编译 DecoderApp（较慢）"
"$CMAKE_BIN" --build "$BUILD" --target DecoderApp --parallel "$JOBS" >/dev/null

# 产物路径含编译器与架构（如 bin/umake/clang-17.0/arm64/release/），
# 故用 find 而非拼死路径 —— 换机器换编译器时那个路径会变
BIN="$(find "$WORK/bin" "$BUILD" -name "DecoderApp" -type f -perm -u+x -print -quit 2>/dev/null)"

if [ -z "$BIN" ]; then
    echo "错误：未找到 DecoderApp 可执行文件" >&2
    find "$WORK/bin" "$BUILD" -name "DecoderApp*" -type f 2>/dev/null | head -5 >&2
    exit 1
fi

# 自检：确认 tracing 真的编进去了。没有 --TraceRule 说明宏没生效，
# 那时逐块分析会静默失败（跑得通但没有统计输出）
HELP_STATUS=0
HELP_TEXT="$("$BIN" --help 2>&1)" || HELP_STATUS=$?
CHANNEL_STATUS=0
CHANNEL_TEXT="$("$BIN" --TraceChannelsList 2>&1)" || CHANNEL_STATUS=$?
# VTM returns 1 for successful --help; do not combine it with grep under pipefail.
if [ "$HELP_STATUS" -le 1 ] && [ "$CHANNEL_STATUS" -le 1 ] &&
   [[ "$HELP_TEXT" == *"--TraceRule"* ]] && [[ "$HELP_TEXT" == *"--VABlockSession"* ]] &&
   [[ "$CHANNEL_TEXT" == *"D_VA_STAGE"* ]] && [[ "$CHANNEL_TEXT" == *"D_VA_SIGNALS"* ]] &&
   [[ "$CHANNEL_TEXT" == *"D_VA_COMPLETE"* ]] && [[ "$CHANNEL_TEXT" == *"D_VA_BLOCK_SESSION"* ]] && [[ "$CHANNEL_TEXT" == *"D_VA_IDR_ACCESS"* ]]; then
    echo "==> 自检通过：tracing、目标帧完整停止与增量块会话已启用"
    cp "$BIN" "$DEST/"
    echo "==> 已安装: $DEST/DecoderApp"
else
    echo "错误：DecoderApp 缺少 tracing 或完整的分析/增量会话能力" >&2
    exit 1
fi
