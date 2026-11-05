"""Exact source-plane statistics for a half-open luma-coordinate rectangle."""
import math
import numpy as np


def region_statistics(frame, rect, *, cancel=None):
    if not frame.ok:
        raise ValueError('画面不可用')
    if len(rect) != 4 or any(type(value) is not int for value in rect):
        raise ValueError('区域坐标必须是整数')
    x, y, width, height = rect
    if x < 0 or y < 0 or width <= 0 or height <= 0 or x + width > frame.width or y + height > frame.height:
        raise ValueError('区域超出画面')
    result = []
    for component, plane in zip('YUV', frame.planes):
        ph, pw = plane.shape
        x0, y0 = x * pw // frame.width, y * ph // frame.height
        x1 = (x + width - 1) * pw // frame.width + 1
        y1 = (y + height - 1) * ph // frame.height + 1
        count, total, squares = 0, 0., 0.
        minimum, maximum = math.inf, -math.inf
        # Keep scratch memory independent of the selected rectangle's height.
        for start in range(y0, y1, 128):
            if cancel:
                cancel.raise_if_cancelled()
            chunk = plane[start:min(start + 128, y1), x0:x1]
            count += chunk.size
            minimum, maximum = min(minimum, int(chunk.min())), max(maximum, int(chunk.max()))
            total += float(np.sum(chunk, dtype=np.float64))
            squares += float(np.einsum('ij,ij->', chunk, chunk, dtype=np.float64))
        mean = total / count
        result.append(dict(component=component, rect=(x0, y0, x1-x0, y1-y0), count=count,
                           minimum=minimum, maximum=maximum, mean=mean,
                           stddev=math.sqrt(max(0., squares / count - mean * mean))))
    return result
