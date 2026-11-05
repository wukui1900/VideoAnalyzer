"""Bounded, atomic native-stage archives. Only session-verified snapshots are saved.

Archives contain JSON and raw little-endian planes, never pickle or executable data.
The key covers ES/backend content, schema, native frame identity and output format.
"""
from __future__ import annotations

import hashlib
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
from threading import RLock
import threading
import time
import zipfile
import zlib

import numpy as np

from video_analyzer.adapters.vtm.trace_store import cache_root, fingerprint
from video_analyzer.adapters.vtm.stages import STAGES
from video_analyzer.models.cache import LruCache
from video_analyzer.models.enums import AvailabilityState, SourceKind
from video_analyzer.models.frame import DecodedFrame

SCHEMA = 1
MAX_ENTRY_BYTES = 384 * 1024**2
_DIGESTS = LruCache(max_items=16)
_WRITE_LOCK = RLock()


@contextmanager
def _publish_lock(root, cancel):
    """Serialize eviction/publication across desktop windows and processes."""
    with _WRITE_LOCK, (root / '.publish.lock').open('a+b') as stream:
        if os.name == 'nt':
            import msvcrt
            if stream.tell() == 0:
                stream.write(b'\0')
                stream.flush()
            def lock():
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            def unlock():
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            def lock():
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            def unlock():
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        deadline = time.monotonic() + 2
        while True:
            if cancel:
                cancel.raise_if_cancelled()
            try:
                lock()
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise OSError('Stage cache publisher busy')
                threading.Event().wait(.05)
        try:
            yield
        finally:
            unlock()


def file_stamp(path):
    path = Path(path).resolve()
    s = path.stat()
    return str(path), s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def stable_digest(path, *, cancel=None):
    before = file_stamp(path)
    digest = _DIGESTS.get(before)
    if digest is None:
        digest = fingerprint(path, cancel)
        if file_stamp(path) != before:
            raise ValueError('采集输入或后端在读取时发生变化，请重新打开码流')
        _DIGESTS.put(before, digest)
    if cancel:
        cancel.raise_if_cancelled()
    return digest


def stage_cache_root():
    override = os.environ.get('VIDEO_ANALYZER_STAGE_CACHE_DIR')
    return Path(override) if override else cache_root() / 'stages'


def stage_cache_budget():
    try:
        return max(0, int(os.environ.get('VIDEO_ANALYZER_STAGE_CACHE_MB', '512'))) * 1024**2
    except ValueError:
        return 512 * 1024**2


class StageStore:
    def __init__(self, identity, *, root=None, max_bytes=None):
        self.identity = identity
        self.root = Path(root) if root is not None else stage_cache_root()
        self.max_bytes = stage_cache_budget() if max_bytes is None else max_bytes
        key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        self.path = self.root / (key + '.vastage')

    @classmethod
    def for_frame(cls, source, decoder, number, poc, final, *, signals, cancel=None):
        return cls(dict(schema=SCHEMA, source=stable_digest(source, cancel=cancel),
            decoder=stable_digest(decoder, cancel=cancel), frame=number, poc=poc,
            signals=signals, width=final.width, height=final.height, depth=final.bit_depth,
            pixel_format=final.pixel_format, shapes=[list(p.shape) for p in final.planes]))

    def discard(self):
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            pass

    def load(self, *, cancel=None):
        if not self.max_bytes:
            return None
        try:
            if not self.path.is_file():
                return None
            if self.path.stat().st_size > min(self.max_bytes, MAX_ENTRY_BYTES + 64 * 1024):
                raise ValueError('Stage archive too large')
            with zipfile.ZipFile(self.path) as archive:
                infos = archive.infolist()
                if (len(infos) > 22 or sum(p.file_size for p in infos) > MAX_ENTRY_BYTES + 16384 or
                        len({p.filename for p in infos}) != len(infos)):
                    raise ValueError('Stage archive size or duplicate member')
                if archive.getinfo('manifest.json').file_size > 16384:
                    raise ValueError('Stage manifest too large')
                meta = json.loads(archive.read('manifest.json'))
                if not isinstance(meta, dict) or not isinstance(meta.get('stages'), dict):
                    raise ValueError('Invalid stage manifest')
                if meta.get('identity') != self.identity or meta.get('complete') is not True:
                    raise ValueError('Stage archive identity or completion mismatch')
                expected = STAGES + (('prediction', 'residual') if self.identity['signals'] else ())
                if set(meta['stages']) != set(expected):
                    raise ValueError('Stage archive missing stage')
                result, names = {}, {'manifest.json'}
                for stage in expected:
                    records = meta['stages'][stage]
                    if len(records) != len(self.identity['shapes']):
                        raise ValueError('Stage archive missing component')
                    planes = []
                    for c, (record, shape) in enumerate(zip(records, self.identity['shapes'])):
                        if cancel:
                            cancel.raise_if_cancelled()
                        name = f'{stage}-{c}.raw'
                        names.add(name)
                        dtype = '<i2' if stage in ('prediction', 'residual') else '<u2'
                        size = shape[0] * shape[1] * 2
                        if not 0 < size <= MAX_ENTRY_BYTES or archive.getinfo(name).file_size != size:
                            raise ValueError('Stage plane size mismatch')
                        raw = archive.read(name)
                        if hashlib.sha256(raw).hexdigest() != record['sha256']:
                            raise ValueError('Stage plane checksum mismatch')
                        plane = np.frombuffer(raw, dtype=dtype).reshape(shape)
                        if stage != 'residual' and (int(plane.min()) < 0 or int(plane.max()) >= 1 << self.identity['depth']):
                            raise ValueError('Stage sample outside bit depth')
                        planes.append(plane)
                    result[stage] = DecodedFrame(decode_order=self.identity['frame'],
                        availability=AvailabilityState.AVAILABLE, width=self.identity['width'],
                        height=self.identity['height'], bit_depth=self.identity['depth'],
                        pixel_format=self.identity['pixel_format'], source=SourceKind.VTM_TRACE,
                        sample_domain=stage if stage in ('prediction', 'residual') else 'reconstruction', planes=tuple(planes))
                if set(archive.namelist()) != names:
                    raise ValueError('Unexpected archive members')
                if self.identity['signals']:
                    maximum = (1 << self.identity['depth']) - 1
                    if any(not np.array_equal(np.clip(p.astype(np.int32) + r, 0, maximum), target)
                           for p, r, target in zip(result['prediction'].planes, result['residual'].planes,
                                                  result['reconstruction'].planes)):
                        raise ValueError('Cached reconstruction relation mismatch')
            try:
                self.path.touch()
            except OSError:
                pass
            return result
        except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile, RuntimeError, zlib.error, EOFError):
            self.discard()
            return None

    def save(self, stages, *, cancel=None):
        """Caller must verify native completion and ALF/final equality first."""
        if not self.max_bytes:
            return False
        total = sum(p.nbytes for f in stages.values() for p in f.planes)
        if total > min(MAX_ENTRY_BYTES, self.max_bytes):
            return False
        temporary = None
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix='.stage-', suffix='.tmp', dir=self.root)
            os.close(fd)
            temporary = Path(name)
            meta = dict(identity=self.identity, complete=True, stages={})
            with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
                for stage, frame in stages.items():
                    records = []
                    for c, plane in enumerate(frame.planes):
                        if cancel:
                            cancel.raise_if_cancelled()
                        dtype = '<i2' if stage in ('prediction', 'residual') else '<u2'
                        raw = plane.astype(dtype, copy=False).tobytes()
                        archive.writestr(f'{stage}-{c}.raw', raw)
                        records.append(dict(sha256=hashlib.sha256(raw).hexdigest()))
                    meta['stages'][stage] = records
                archive.writestr('manifest.json', json.dumps(meta, sort_keys=True))
            if temporary.stat().st_size > self.max_bytes:
                return False
            with _publish_lock(self.root, cancel):
                # Make room before publication; the per-process writer lock also
                # prevents concurrent sessions from evicting one another mid-write.
                files = sorted(self.root.glob('*.vastage'), key=lambda p: p.stat().st_mtime_ns)
                used = sum(p.stat().st_size for p in files if p != self.path)
                for path in files:
                    if used + temporary.stat().st_size <= self.max_bytes:
                        break
                    if path != self.path:
                        used -= path.stat().st_size
                        path.unlink(missing_ok=True)
                if cancel:
                    cancel.raise_if_cancelled()
                os.replace(temporary, self.path)
            return True
        except OSError:
            return False  # Read-only/full storage must not disable native analysis.
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
