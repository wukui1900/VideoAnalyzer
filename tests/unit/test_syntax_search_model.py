import pytest

from video_analyzer.adapters.ffmpeg.runner import CancelToken,Cancelled
from video_analyzer.core.syntax_search import search_syntax,value_preview
from video_analyzer.models.enums import ParseState,SourceKind
from video_analyzer.models.syntax import NalUnit,SyntaxNode


def node(name,value=0,children=(),**kw):
    return SyntaxNode(name=name,value=value,children=list(children),bit_offset=83,bit_length=5,descriptor='ue(v)',**kw)


def nal(number,children,au=7):
    return NalUnit(index=number,au_index=au,nal_type=1,nal_ref_idc=1,byte_offset=0,payload_offset=1,
        length_bytes=50,parse_state=ParseState.PARSED,
        syntax_root=node('slice_header',None,children))


def test_literal_casefold_and_terms_preserve_duplicate_field_paths_and_zero_values():
    n=nal(3,[node('branch',None,[node('qp_delta[0]',-2),node('qp_delta[0]',0)])])
    result=search_syntax((n,nal(9,[node('qp_delta[0]',0)])),'QP_DELTA[ 0')
    assert [(h.nal_index,h.path,h.value) for h in result.hits]==[(3,(0,0),'-2'),(3,(0,1),'0'),(9,(0,),'0')]
    assert len(search_syntax((n,),'QP_DELTA[ -2').hits)==1
    assert result.hits[0].breadcrumb=='AU 7 / NAL #3 / slice_header / branch / qp_delta[0]'
    assert result.hits[0].as_dict()['bit_offset']==83
    assert search_syntax((n,),'.*').hits==()


@pytest.mark.parametrize('kwargs',[{'descriptor':'derived'},{'source':SourceKind.DERIVED},{'bit_length':0}])
def test_derived_or_zero_width_nodes_do_not_advertise_a_byte_location(kwargs):
    field=node('poc',4).model_copy(update=kwargs)
    report=search_syntax((nal(1,[field]),),'poc').hits[0].as_dict()
    assert report['locatable'] is False and report['bit_offset'] is None and report['rbsp_bit_offset'] is None


def test_result_node_and_depth_limits_are_explicit_not_false_complete_counts():
    n=nal(0,[node('poc',i) for i in range(20)])
    result=search_syntax((n,),'poc',max_results=3)
    assert len(result.hits)==3 and 'results' in result.limits
    result=search_syntax((n,),'not-present',max_nodes=2)
    assert result.visited_nodes==2 and result.limits==('nodes',)
    tree=nal(0,[node('group',None,[node('inner',None,[node('poc',1)])])])
    result=search_syntax((tree,),'poc',max_depth=2)
    assert not result.hits and result.limits==('depth',)


def test_empty_query_is_not_a_whole_tree_scan_and_missing_parses_are_counted():
    skipped=nal(2,[]).model_copy(update={'syntax_root':None,'parse_state':ParseState.SKIPPED_UNKNOWN})
    result=search_syntax((nal(0,[node('poc')]),skipped),'  ')
    assert result.visited_nodes==0 and result.parsed_nals==1 and result.unparsed_nals==1
    assert not search_syntax((skipped,),'poc').hits


def test_large_byte_and_array_values_are_bounded_and_marked_as_previews():
    for value in (bytes(range(256))*100,list(range(10000))):
        preview,shortened=value_preview(value)
        assert len(preview)<=257 and shortened
        result=search_syntax((nal(0,[node('payload',value)]),),'payload')
        assert result.hits[0].value_truncated


def test_cancellation_propagates_before_any_partial_result_is_returned():
    token=CancelToken()
    token.cancel()
    with pytest.raises(Cancelled):
        search_syntax((nal(0,[node('poc')]),),'poc',cancel=token)
    class Midway(CancelToken):
        checks=0
        def raise_if_cancelled(self):
            self.checks+=1
            if self.checks==5:
                self.cancel()
            super().raise_if_cancelled()
    with pytest.raises(Cancelled):
        search_syntax((nal(0,[node('poc',i) for i in range(100)]),),'poc',cancel=Midway())


@pytest.mark.parametrize('query,options',[('a'*257,{}),('x',{'max_results':0}),('x',{'max_nodes':50001}),('x',{'max_depth':129})])
def test_invalid_queries_or_unbounded_budgets_are_rejected(query,options):
    with pytest.raises(ValueError):
        search_syntax((),query,**options)
