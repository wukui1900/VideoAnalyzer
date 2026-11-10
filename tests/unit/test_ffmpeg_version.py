from dataclasses import asdict
import json
from types import SimpleNamespace
import pytest
from video_analyzer.adapters import registry
from video_analyzer.adapters.ffmpeg.version import parse_version,check_library_api
from video_analyzer.adapters.registry import Availability,Capability
from video_analyzer.adapters.probe_process import registry_payload,registry_from_payload

LIBRARIES='''libavutil      58. 39.100 / 58. 39.100
libavcodec     60. 31.102 / 60. 31.102
libavformat    60. 16.100 / 60. 16.100'''
DECODERS='Decoders:\n V..... = Video\n VFS..D h264 H264\n VFS..D hevc HEVC\n V....D libdav1d AV1\n'
BSFS='Bitstream filters:\nh264_mp4toannexb\nhevc_mp4toannexb\n'
MUXERS='Formats:\n .E. = Muxing supported\n E h264 raw AVC\n E hevc raw HEVC\n E obu AV1\n'
HELP='\n'.join(flag+' value' for flag in ('-show_entries','-show_packets','-select_streams','-of'))


@pytest.mark.parametrize('build,kind,release',[
    ('6.1.1','release','6.1.1'),('n6.1.1-5-gabc','release','6.1.1'),
    ('N-113948-g9b86a29','git',None),('git-2024-03-08-9b86a29','git',None),
    ('vendor-build-2024','vendor',None),('2024-03-08-git','vendor',None),('2024.03.08','vendor',None),
])
def test_build_identity_is_not_a_guessed_release(build,kind,release):
    version=parse_version(f'ffmpeg version {build} Copyright\n'+LIBRARIES,tool='ffmpeg')
    assert (version.build_kind,version.release_version)==(kind,release)
    assert version.release_major==(6 if release else None)
    assert version.build_id==build
    assert check_library_api(version,6)[0]=='compatible'


@pytest.mark.parametrize('libraries,state',[
    ('','unknown'),(LIBRARIES.replace('58. 39.100','57. 39.100'),'old'),
    (LIBRARIES.replace('/ 60. 31.102','/ 61. 31.102'),'unknown'),
])
def test_missing_old_or_mismatched_libraries_never_become_latest(libraries,state):
    version=parse_version('ffmpeg version git-2024-03-08-9b86a29\n'+libraries,tool='ffmpeg')
    assert check_library_api(version,6)[0]==state


def install_tools(monkeypatch,*,build='git-2024-03-08-9b86a29',libraries=LIBRARIES,
                  decoders=DECODERS,bsfs=BSFS,muxers=MUXERS,help_text=HELP):
    calls=[]
    monkeypatch.setattr(registry.shutil,'which',lambda name:'/tools/'+name)
    def run(argv,*,timeout,cancel=None):
        calls.append(tuple(argv))
        if cancel is not None:cancel.raise_if_cancelled()
        tool=argv[0].split('/')[-1]
        outputs={'-version':f'{tool} version {build} Copyright\n'+libraries,
                 '-decoders':decoders,'-bsfs':bsfs,'-muxers':muxers,'-h':help_text}
        return SimpleNamespace(returncode=0,stdout=outputs[argv[-1]],stderr='')
    monkeypatch.setattr(registry,'_run_probe',run)
    return calls


@pytest.mark.parametrize('build',['git-2024-03-08-9b86a29','N-113948-g9b86a29','vendor-build-2024'])
def test_git_build_is_verified_from_api_and_features(monkeypatch,build):
    install_tools(monkeypatch,build=build)
    tool=registry._probe_ffmpeg_tool('ffmpeg')
    assert tool.ok and tool.version==build
    assert tool.version_details.release_major is None
    assert tool.compatibility_basis=='library_api+cli_features'
    assert {'decode:h264','decode:av1','demux:h264','demux:av1'}<=set(tool.verified_features)
    assert registry._probe_ffmpeg_tool('ffprobe').verified_features==('packet_probe',)


@pytest.mark.parametrize('build,libraries,state',[
    ('git-2024-03-08-9b86a29','',Availability.VERSION_UNVERIFIED),
    ('git-2024-03-08-9b86a29',LIBRARIES.replace('58. 39.100','57. 39.100'),Availability.VERSION_TOO_OLD),
    ('5.1.2',LIBRARIES,Availability.VERSION_TOO_OLD),
])
def test_tool_keeps_unknown_and_old_distinct(monkeypatch,build,libraries,state):
    calls=install_tools(monkeypatch,build=build,libraries=libraries)
    tool=registry._probe_ffmpeg_tool('ffmpeg')
    assert tool.availability is state and tool.detail_zh
    assert len(calls)==1  # no speculative feature work without API evidence


def test_missing_git_features_do_not_report_available(monkeypatch):
    install_tools(monkeypatch,decoders='Decoders:\n',bsfs='Bitstream filters:\n',muxers='Formats:\n')
    tool=registry._probe_ffmpeg_tool('ffmpeg')
    assert tool.availability is Availability.FEATURE_MISSING
    install_tools(monkeypatch,help_text='-show_entries value')
    assert registry._probe_ffmpeg_tool('ffprobe').availability is Availability.FEATURE_MISSING


def test_partial_build_keeps_decode_and_demux_separate_and_roundtrips(monkeypatch,capsys):
    install_tools(monkeypatch,bsfs='Bitstream filters:\n',muxers='Formats:\n')
    healthy=lambda name:registry.ToolInfo(name,'/tool','1.0',Availability.AVAILABLE)
    for helper,name in (('_probe_pyav','pyav'),('_probe_libde265','libde265'),
                        ('_probe_libaom_inspect','libaom-inspect'),('_probe_vtm','vtm-decoder')):
        monkeypatch.setattr(registry,helper,lambda name=name:healthy(name))
    result=registry.probe()
    assert result.has(Capability.DECODE) and not result.has(Capability.DEMUX)
    assert result.status(Capability.DEMUX).availability is Availability.FEATURE_MISSING
    assert result.has(Capability.BLOCK_MV) and result.has(Capability.BLOCK_QP)
    assert registry_from_payload(json.loads(json.dumps(registry_payload(result))))==result
    from video_analyzer.cli.main import cmd_doctor
    monkeypatch.setattr(registry,'probe',lambda:result)
    assert cmd_doctor(SimpleNamespace(json=True,strict=False))==0
    payload=json.loads(capsys.readouterr().out)
    assert payload['tools']['ffmpeg']['version_details']['release_version'] is None
    assert payload['tools']['ffmpeg']['verified_features']==list(result.tools['ffmpeg'].verified_features)


def test_v1_probe_payload_remains_readable():
    tools={'ffmpeg':registry.ToolInfo('ffmpeg','/tool','6.1',Availability.AVAILABLE)}
    caps={cap:registry.CapabilityStatus(cap,Availability.AVAILABLE) for cap in Capability}
    result=registry.Registry(tools,caps);payload=registry_payload(result);payload['version']=1
    for row in payload['tools'].values():
        for key in ('version_details','verified_features','compatibility_basis'):row.pop(key)
    assert registry_from_payload(payload)==result


def test_cancel_and_timeout_are_not_misreported_as_version_errors(monkeypatch):
    from video_analyzer.adapters.ffmpeg.runner import CancelToken,Cancelled,ExternalToolError
    install_tools(monkeypatch)
    token=CancelToken();token.cancel()
    with pytest.raises(Cancelled):registry._probe_ffmpeg_tool('ffmpeg',cancel=token)
    def timeout(*args,**kwargs):raise ExternalToolError('timeout',argv=['ffmpeg'])
    monkeypatch.setattr(registry,'_run_probe',timeout)
    assert registry._probe_ffmpeg_tool('ffmpeg').availability is Availability.PROBE_FAILED
