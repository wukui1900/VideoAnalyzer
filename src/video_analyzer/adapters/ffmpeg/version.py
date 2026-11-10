"""FFmpeg build identity and API evidence, without loading any native library."""
from dataclasses import dataclass
import re

_BANNER = re.compile(r'^\s*(ffmpeg|ffprobe)\s+version\s+(\S+)', re.IGNORECASE)
_RELEASE = re.compile(r'^n?(\d{1,2}\.\d+(?:\.\d+)?)(?=$|[-+_~])', re.IGNORECASE)
_LIBRARY = re.compile(
    r'^\s*(libavutil|libavcodec|libavformat)\s+(\d+)\.\s*(\d+)\.\s*(\d+)\s*/\s*'
    r'(\d+)\.\s*(\d+)\.\s*(\d+)', re.MULTILINE)
_MINIMUM_APIS = {
    6: {'libavutil': 58, 'libavcodec': 60, 'libavformat': 60},
    7: {'libavutil': 59, 'libavcodec': 61, 'libavformat': 61},
    8: {'libavutil': 60, 'libavcodec': 62, 'libavformat': 62},
}


@dataclass(frozen=True)
class FfmpegVersion:
    banner: str
    build_id: str
    build_kind: str
    release_version: str | None
    # name, compiled API version, loaded API version. Keep both sides of '/'.
    libraries: tuple[tuple[str, str, str], ...] = ()

    @property
    def release_major(self):
        return int(self.release_version.split('.')[0]) if self.release_version is not None else None

    @property
    def display(self):
        return self.release_version or self.build_id

    @classmethod
    def from_contract(cls, data):
        if not isinstance(data, dict):raise ValueError('FFmpeg 版本元数据无效')
        result=cls(**{**data, 'libraries':tuple(tuple(row) for row in data.get('libraries', ()))})
        if not all(isinstance(value,str) for value in (result.banner,result.build_id,result.build_kind)):
            raise ValueError('FFmpeg 构建标识无效')
        if result.build_kind not in ('release','git','vendor'):
            raise ValueError('FFmpeg 构建类别无效')
        if result.release_version is not None and (not isinstance(result.release_version,str) or
            re.fullmatch(r'\d{1,2}\.\d+(?:\.\d+)?',result.release_version) is None):
            raise ValueError('FFmpeg 发布版本无效')
        if (result.build_kind=='release')!=(result.release_version is not None):
            raise ValueError('FFmpeg 构建类别与发布版本不一致')
        for row in result.libraries:
            if (len(row)!=3 or row[0] not in ('libavutil','libavcodec','libavformat') or
                any(not isinstance(value,str) or re.fullmatch(r'\d+\.\d+\.\d+',value) is None for value in row[1:])):
                raise ValueError('FFmpeg 库版本无效')
        return result


def parse_version(banner, *, tool):
    lines=banner.splitlines()
    match=_BANNER.match(lines[0] if lines else '')
    if match is None or match.group(1).lower()!=tool:
        raise ValueError(f'未识别出 {tool} 版本横幅')
    build_id=match.group(2)
    release=_RELEASE.match(build_id)
    kind=('release' if release else 'git' if re.match(r'^(?:git-|n-)',build_id,re.IGNORECASE) else 'vendor')
    libraries=tuple((row[0],'.'.join(row[1:4]),'.'.join(row[4:7])) for row in _LIBRARY.findall(banner))
    return FfmpegVersion(banner,build_id,kind,release.group(1) if release else None,libraries)


def check_library_api(version, minimum_release):
    """Return compatible/old/unknown; dates and commit counters are never majors."""
    expected=_MINIMUM_APIS.get(minimum_release)
    if expected is None:return 'unknown',f'未定义 FFmpeg {minimum_release} 的库 API 兼容基线'
    found={name:(compiled,loaded) for name,compiled,loaded in version.libraries}
    missing=set(expected)-set(found)
    if missing:return 'unknown','构建未提供完整库版本：'+', '.join(sorted(missing))
    for name,minimum in expected.items():
        compiled,loaded=found[name]
        compiled_major=int(compiled.split('.')[0]);loaded_major=int(loaded.split('.')[0])
        if compiled_major!=loaded_major:return 'unknown',f'{name} 编译/运行主版本不一致：{compiled} / {loaded}'
        if loaded_major<minimum:return 'old',f'{name} {loaded} 低于 FFmpeg {minimum_release} API 基线（{minimum}）'
    return 'compatible',f'库 API 满足 FFmpeg {minimum_release} 基线；构建日期不作为发布版本'
