"""Conservative IDR access for the full-source, header-preserving VTM reader.

This is not a byte seek or a CRA/GDR recovery model. VTM still reads the
original input and parses skipped headers and parameter sets in their order.
Only CABAC/reconstruction before a verified IDR_N_LP can be omitted.
"""
from bisect import bisect_right
from dataclasses import dataclass


def source_stamp(path):
    stat = path.stat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)


@dataclass(frozen=True)
class IdrAccessPlan:
    pocs: tuple[int, ...]
    anchors: tuple[int, ...]
    stamp: tuple

    @classmethod
    def from_index(cls, index):
        if (index is None or index.is_light or index.source_stamp is None or
                index.parse_result is None or not index.entries):
            return None
        raw = {nal.index: nal for nal in index.parse_result.raw_nals}
        pocs, anchors = [], []
        for number, entry in enumerate(index.entries):
            identity = entry.picture_identity
            if (entry.decode_order != number or identity is None or
                    identity.status != 'derived' or identity.decode_order != number or
                    identity.poc != entry.poc or identity.layer_id != 0 or
                    identity.contract != 'vvc-single-layer-embedded-ph-v1'):
                return None
            nal = raw.get(identity.nal_index)
            if nal is None or identity.nal_index not in entry.nal_indices:
                return None
            pocs.append(identity.poc)
            if (identity.access_point == 'idr' and identity.temporal_id == 0 and
                    nal.nal_type == 8 and nal.nuh_layer_id == 0 and nal.temporal_id == 0):
                anchors.append(number)
        return cls(tuple(pocs), tuple(anchors), index.source_stamp)

    def anchor(self, number):
        position = bisect_right(self.anchors, number)
        return self.anchors[position-1] if position else 0
