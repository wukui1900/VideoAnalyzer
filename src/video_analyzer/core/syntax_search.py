"""Bounded literal search with stable NAL/child-path identities. No Qt or decoding."""
from dataclasses import dataclass

from video_analyzer.models.syntax import NalUnit
from video_analyzer.models.enums import SourceKind

MAX_QUERY = 256
MAX_RESULTS = 200
MAX_NODES = 50000
MAX_DEPTH = 128


def value_preview(value, limit=256):
    if value is None:
        return '', False
    if isinstance(value, bytes):
        count = max(1, limit // 3)
        return value[:count].hex(' ') + ('…' if len(value) > count else ''), len(value) > count
    if isinstance(value, list):
        text = '[' + ', '.join(str(n) for n in value[:16]) + (', …' if len(value) > 16 else '') + ']'
        return text[:limit], len(value) > 16 or len(text) > limit
    text = str(value)
    return text[:limit] + ('…' if len(text) > limit else ''), len(text) > limit


@dataclass(frozen=True)
class SyntaxHit:
    au_index: int
    nal_index: int
    path: tuple[int, ...]
    name: str
    value: str
    value_truncated: bool
    breadcrumb: str
    bit_offset: int | None
    bit_length: int
    rbsp_bit_offset: int | None
    descriptor: str
    source: str

    def as_dict(self):
        return dict(au_index=self.au_index, nal_index=self.nal_index, child_path=self.path,
            name=self.name, value_preview=self.value, value_truncated=self.value_truncated,
            breadcrumb=self.breadcrumb, bit_offset=self.bit_offset, bit_length=self.bit_length,
            rbsp_bit_offset=self.rbsp_bit_offset, descriptor=self.descriptor, source=self.source,
            coordinate_system='es-absolute-bits', locatable=self.bit_offset is not None)


@dataclass(frozen=True)
class SyntaxSearchResult:
    hits: tuple[SyntaxHit, ...]
    visited_nodes: int
    parsed_nals: int
    unparsed_nals: int
    limits: tuple[str, ...] = ()


def search_syntax(nals: tuple[NalUnit, ...], query: str, *, cancel=None,
                  max_results=MAX_RESULTS, max_nodes=MAX_NODES, max_depth=MAX_DEPTH):
    if not isinstance(query, str) or len(query) > MAX_QUERY:
        raise ValueError('搜索词最多 256 个字符')
    if not 1 <= max_results <= MAX_RESULTS or not 1 <= max_nodes <= MAX_NODES or not 1 <= max_depth <= MAX_DEPTH:
        raise ValueError('语法搜索预算无效')
    if cancel:
        cancel.raise_if_cancelled()
    parsed = sum(n.syntax_root is not None for n in nals)
    terms = query.strip().casefold().split()
    if not terms:
        return SyntaxSearchResult((), 0, parsed, len(nals)-parsed)
    hits, limits = [], set()
    visited = 0
    for nal in nals:
        root = nal.syntax_root
        if root is None:
            continue
        # Iterator stacks stay bounded even when a node has a million siblings.
        # The root is represented by the NAL row in Widgets, not a separate field.
        stack = [(iter(enumerate(root.children)), (), (root.name[:256],))]
        while stack:
            if cancel:
                cancel.raise_if_cancelled()
            children, parent_path, ancestors = stack[-1]
            try:
                ordinal, node = next(children)
            except StopIteration:
                stack.pop()
                continue
            if visited >= max_nodes:
                limits.add('nodes')
                return SyntaxSearchResult(tuple(hits), visited, parsed, len(nals)-parsed, tuple(sorted(limits)))
            visited += 1
            path = (*parent_path, ordinal)
            value, shortened = value_preview(node.value)
            descriptor = node.descriptor or ''
            text = f'{node.name[:512]} {value} {descriptor[:128]}'.casefold()
            if all(term in text for term in terms):
                if len(hits) == max_results:
                    limits.add('results')
                    return SyntaxSearchResult(tuple(hits), visited, parsed, len(nals)-parsed, tuple(sorted(limits)))
                raw = descriptor != 'derived' and node.source is not SourceKind.DERIVED and node.bit_length > 0
                breadcrumb = (f'AU {nal.au_index} / NAL #{nal.index} / ' +
                              ' / '.join((*ancestors, node.name[:256])))
                hits.append(SyntaxHit(nal.au_index, nal.index, path, node.name[:512], value, shortened,
                    breadcrumb[:1024], node.bit_offset if raw else None, node.bit_length,
                    node.rbsp_bit_offset if raw else None, descriptor[:128], node.source.value))
            if node.children:
                if len(path) >= max_depth:
                    limits.add('depth')
                else:
                    stack.append((iter(enumerate(node.children)), path, (*ancestors, node.name[:256])))
    return SyntaxSearchResult(tuple(hits), visited, parsed, len(nals)-parsed, tuple(sorted(limits)))
