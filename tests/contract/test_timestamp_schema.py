import copy
import json

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from video_analyzer.core.session import AnalysisSession
from video_analyzer.export.json_export import build_report


def test_new_timing_fields_and_unverified_null_invariant(fixture_path, contract_dir):
    with AnalysisSession.open(fixture_path('basic.mp4')) as session:
        session.build_index()
        report=build_report(session)
    names=('stream-analysis.v1.schema.json','coding-tools.v1.schema.json','block-info.v1.schema.json')
    schemas={name:json.loads((contract_dir/name).read_text()) for name in names}
    registry=Registry().with_resources([(name,Resource.from_contents(schema)) for name,schema in schemas.items()])
    validator=Draft202012Validator(schemas[names[0]],registry=registry)
    assert not list(validator.iter_errors(report))
    assert report['schema_version'] == '1.4'
    lineage=report['elementary_stream']['extraction_lineage']
    assert lineage['status'] == 'recorded'
    no_lineage=copy.deepcopy(report);no_lineage['elementary_stream'].pop('extraction_lineage')
    assert list(validator.iter_errors(no_lineage))
    no_lineage['schema_version']='1.2'
    assert not list(validator.iter_errors(no_lineage))
    bad_lineage=copy.deepcopy(report)
    bad_lineage['elementary_stream']['extraction_lineage']['spans']=[]
    assert list(validator.iter_errors(bad_lineage))
    bad_lineage=copy.deepcopy(report)
    bad_lineage['elementary_stream']['extraction_lineage']['status']='unavailable'
    assert list(validator.iter_errors(bad_lineage))
    missing=copy.deepcopy(report);missing['elementary_stream']['timestamps'].pop('records')
    assert list(validator.iter_errors(missing))
    wrong=copy.deepcopy(report);wrong['frame_index'][0].update(pts=0,timestamp_status='unverified')
    assert list(validator.iter_errors(wrong))
    no_proof=copy.deepcopy(report);no_proof['frame_index'][0]['timestamp_association']=None
    assert list(validator.iter_errors(no_proof))
    no_values=copy.deepcopy(report)
    no_values['frame_index'][0].pop('pts');no_values['frame_index'][0].pop('dts')
    assert list(validator.iter_errors(no_values))
    old_proof=copy.deepcopy(report);old_proof['schema_version']='1.3'
    for row in old_proof['frame_index']:row.pop('timestamp_association')
    assert not list(validator.iter_errors(old_proof))
    # Historical reports remain readable as their declared versions; validation
    # does not upgrade their old timestamp claims to verified facts.
    for version in ('1.0','1.1'):
        old=copy.deepcopy(report);old['schema_version']=version
        old['elementary_stream']['timestamps']={'availability':'available','time_base':'1/25'}
        for row in old['frame_index']:
            row.pop('timestamp_status');row.pop('timestamp_reason_zh');row.pop('legacy_timestamp_claim');row.pop('timestamp_association')
        old['frame_index'][0]['pts']=0
        assert not list(validator.iter_errors(old))
