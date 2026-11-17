"""Merged partition edges shared by screen annotations and headless exports."""


def partition_edges(overlay, *, cancel=None):
    """Draw shared collinear boundaries once, including unequal CUs/T junctions."""
    groups, paths = {}, {}
    for index, primitive in enumerate(overlay.primitives):
        if cancel is not None and index % 256 == 0:
            cancel.raise_if_cancelled()
        style = (primitive.rgba, overlay.opacity, primitive.dashed)
        for (x0, y0), (x1, y1) in zip(primitive.points, primitive.points[1:]):
            if x0 != x1 and y0 != y1:
                # Native CU rectangles are axis-aligned, but the generic path
                # model also accepts diagonals. Preserve them without merging.
                paths.setdefault(style, []).append(((x0, y0), (x1, y1)))
                continue
            axis, position, start, end = ('h', y0, x0, x1) if y0 == y1 else ('v', x0, y0, y1)
            if start != end:
                groups.setdefault((style, axis, position), []).append((min(start, end), max(start, end)))
    for index, ((style, axis, position), intervals) in enumerate(groups.items()):
        if cancel is not None and index % 256 == 0:
            cancel.raise_if_cancelled()
        edges = paths.setdefault(style, [])
        intervals.sort()
        start, end = intervals[0]
        for left, right in intervals[1:] + [(float('inf'), float('inf'))]:
            if left <= end:
                end = max(end, right)
                continue
            edges.append(((start, position), (end, position)) if axis == 'h'
                         else ((position, start), (position, end)))
            start, end = left, right
    return tuple((style, tuple(edges)) for style, edges in paths.items())
