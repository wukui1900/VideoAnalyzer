import copy
import json

import pytest
from jsonschema import Draft202012Validator
from referencing import Registry,Resource

from video_analyzer.core.session import AnalysisSession
from video_analyzer.export.json_export import build_report


@pytest.fixture
def validator(contract_dir):
    names=('stream-analysis.v1.schema.json','coding-tools.v1.schema.json','block-info.v1.schema.json')
    schemas={n:json.loads((contract_dir/n).read_text()) for n in names}
    registry=Registry().with_resources([(n,Resource.from_contents(s)) for n,s in schemas.items()])
    return Draft202012Validator(schemas[names[0]],registry=registry)


def test_hevc_report_vps_and_association_contract(validator,fixture_path):
    with AnalysisSession.open(fixture_path('hevc_basic.mp4')) as s:
        s.build_index();report=build_report(s)
    assert not list(validator.iter_errors(report))
    assert {p['kind'] for p in report['parameter_sets']}=={'vps','sps','pps'}
    for change in ('missing_vps','wrong_contract','wrong_version','wrong_tools','legacy_report'):
        bad=copy.deepcopy(report)
        proof=bad['frame_index'][0]['timestamp_association']
        if change=='missing_vps':proof['vps_ref']=None
        elif change=='wrong_contract':proof['verification_contract']='h264-full-progressive-v1'
        elif change=='wrong_version':proof['schema_version']='1.0'
        elif change=='wrong_tools':bad['coding_tools']['codec']='h264'
        else:bad['schema_version']='1.4'
        assert list(validator.iter_errors(bad)),change


def test_legacy_avc_14_proof_without_vps_field_remains_valid(validator,fixture_path):
    with AnalysisSession.open(fixture_path('basic.mp4')) as s:
        s.build_index();report=build_report(s)
    report['schema_version']='1.4'
    for row in report['frame_index']:
        row['timestamp_association']['schema_version']='1.0'
        row['timestamp_association'].pop('vps_ref')
    assert not list(validator.iter_errors(report))
