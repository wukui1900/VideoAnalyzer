"""Atomic, content-addressed on-disk frame index for VTM statistics.

Only one frame of text is held while indexing. SQLite payloads are compressed
text, never pickle. Ordinals are distinct from POC (POCs may reset). Partial
last frames remain explicitly invalid. A failed build never publishes a cache.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
import re
from pathlib import Path
import sqlite3
import tempfile
import zlib

from video_analyzer.adapters.vtm.vtmbms import parse_data_line, parse_header, VtmbmsError

SCHEMA = 1
MAX_FRAME_BYTES = 256 * 1024 * 1024
DEFAULT_BUDGET = 1024 * 1024 * 1024


class TraceCacheError(ValueError):
    pass


def cache_root():
    override = os.environ.get('VIDEO_ANALYZER_TRACE_CACHE_DIR')
    if override:
        return Path(override)
    base = os.environ.get('LOCALAPPDATA') if os.name == 'nt' else os.environ.get('XDG_CACHE_HOME')
    if base:
        return Path(base) / 'video-analyzer' / 'vtm'
    return Path(tempfile.gettempdir()) / f'video-analyzer-{getattr(os, "getuid", lambda: "user")()}' / 'vtm'


def cache_budget():
    try:
        return max(1, int(os.environ.get('VIDEO_ANALYZER_TRACE_CACHE_MB', '1024'))) * 1024 * 1024
    except ValueError:
        return DEFAULT_BUDGET


def fingerprint(path, cancel=None):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            if cancel is not None:
                cancel.raise_if_cancelled()
            digest.update(chunk)
    return digest.hexdigest()


def read_uncached_frame(path, number, *, clean, reason='', cancel=None):
    """Storage failure fallback: scan text, retain only the requested frame."""
    header, stats = [], []
    current = None
    ordinal = -1
    selected_poc = None
    retained = 0
    with Path(path).open(encoding='utf-8', errors='replace') as stream:
        for i, line in enumerate(stream):
            if cancel is not None and i % 1024 == 0:
                cancel.raise_if_cancelled()
            if current is None and line.startswith('#'):
                header.append(line.rstrip('\n'))
                continue
            stat = parse_data_line(line)
            if stat is None:
                continue
            if stat.poc != current:
                if ordinal == number:
                    parse_header(header)
                    return dict(header=header, reason=reason, frames=ordinal + 2), selected_poc, stats
                ordinal += 1
                current = stat.poc
            if ordinal == number:
                selected_poc = current
                stats.append(stat)
                retained += len(line.encode('utf-8'))
                if retained > MAX_FRAME_BYTES:
                    raise TraceCacheError('A trace frame exceeds the parse limit')
    parse_header(header)
    metadata = dict(header=header, reason=reason, frames=ordinal + 1)
    if ordinal < number or (ordinal == number and not clean):
        return metadata, selected_poc, None
    return metadata, selected_poc, stats


class TraceStore:
    def __init__(self, root, key, *, max_bytes=DEFAULT_BUDGET):
        self.root = Path(root)
        self.key = key
        self.max_bytes = max_bytes
        self.path = self.root / (hashlib.sha256(key.encode()).hexdigest() + '.sqlite')

    @classmethod
    def for_stream(cls, source, decoder, channel, *, cancel=None):
        key = json.dumps([SCHEMA, fingerprint(source, cancel), fingerprint(decoder, cancel), channel])
        return cls(cache_root(), key, max_bytes=cache_budget())

    def for_frame(self, number):
        """A completed native frame has its own identity and local ordinal zero.

        Never publish a filtered trace as the stream index: its only row would
        otherwise impersonate frame zero and assert that later frames lack data.
        """
        if number < 0:
            raise ValueError('Native frame number must be nonnegative')
        key = json.dumps(['completed-native-frame-v1', self.key, number])
        return TraceStore(self.root, key, max_bytes=self.max_bytes)

    def load(self, number, *, cancel=None):
        if not self.path.is_file():
            return None
        try:
            with closing(sqlite3.connect(f'{self.path.resolve().as_uri()}?mode=ro', uri=True)) as db:
                metadata = json.loads(db.execute('SELECT value FROM metadata').fetchone()[0])
                if metadata['key'] != self.key or metadata['schema'] != SCHEMA:
                    raise TraceCacheError('Trace cache identity mismatch')
                row = db.execute('SELECT poc, valid, text FROM frames WHERE ordinal=?', (number,)).fetchone()
            # A ready index also records the absence of out-of-range frames.
            if row is None:
                return metadata, None, None
            poc, valid, compressed = row
            if not valid:
                return metadata, poc, None
            inflate = zlib.decompressobj()
            body = inflate.decompress(compressed, MAX_FRAME_BYTES + 1)
            if len(body) > MAX_FRAME_BYTES or not inflate.eof:
                raise TraceCacheError('Trace cache frame exceeds limit or is incomplete')
            stats = []
            for i, line in enumerate(body.decode('utf-8').splitlines()):
                if cancel is not None and i % 1024 == 0:
                    cancel.raise_if_cancelled()
                stat = parse_data_line(line)
                if stat is not None:
                    if stat.poc != poc:
                        raise TraceCacheError('Trace cache POC mismatch')
                    stats.append(stat)
            parse_header(metadata['header'])
            try:
                self.path.touch()
            except OSError:
                pass
            return metadata, poc, stats
        except (sqlite3.Error, ValueError, KeyError, TypeError, IndexError, zlib.error) as exc:
            raise TraceCacheError(f'Invalid trace cache: {exc}') from exc

    def discard(self):
        self.path.unlink(missing_ok=True)

    def build(self, trace, *, clean, reason='', cancel=None):
        def write_rows(db, staging):
            header, lines = [], []
            current = None
            ordinal = 0
            frame_bytes = 0
            def flush():
                nonlocal ordinal
                if current is None:
                    return
                payload = zlib.compress(''.join(lines).encode('utf-8'), level=3)
                db.execute('INSERT INTO frames VALUES (?, ?, 1, ?)', (ordinal, current, payload))
                ordinal += 1
                if ordinal % 16 == 0:
                    db.commit()
                if staging.stat().st_size > self.max_bytes:
                    raise TraceCacheError('Trace cache disk quota exceeded')
            with Path(trace).open(encoding='utf-8', errors='replace') as stream:
                for i, line in enumerate(stream):
                    if cancel is not None and i % 1024 == 0:
                        cancel.raise_if_cancelled()
                    if current is None and line.startswith('#'):
                        header.append(line.rstrip('\n'))
                        continue
                    stat = parse_data_line(line)
                    if stat is None:
                        continue
                    if current is not None and stat.poc != current:
                        flush()
                        lines, frame_bytes = [], 0
                    current = stat.poc
                    lines.append(line if line.endswith('\n') else line + '\n')
                    frame_bytes += len(line.encode('utf-8')) + 1
                    if frame_bytes > MAX_FRAME_BYTES:
                        raise TraceCacheError('A trace frame exceeds the configured parse limit')
            flush()
            parse_header(header)
            if not clean and ordinal:
                db.execute('UPDATE frames SET valid=0 WHERE ordinal=?', (ordinal - 1,))
            metadata = dict(schema=SCHEMA, key=self.key, header=header, clean=clean,
                            reason=reason, frames=ordinal)
            db.execute('INSERT INTO metadata VALUES (?)', (json.dumps(metadata),))
        self._write_index(write_rows, cancel=cancel)

    def build_completed_frame(self, number, data, *, cancel=None):
        """Persist text captured during successful native completion validation.

        No trace file is reread or reparsed. The private compressed payload is
        emitted only by read_completed_frame after all endpoint checks pass.
        Always use the native-frame namespace, never the stream EOF namespace.
        """
        metadata, poc, stats = data
        payload = metadata.get('_compressed_stats')
        if (metadata.get('frames') != 1 or metadata.get('reason') or not stats or
                not isinstance(payload, bytes) or not payload):
            raise TraceCacheError('Missing validated completed-frame payload')
        target = self.for_frame(number)
        if len(payload) > self.max_bytes:
            raise TraceCacheError('Trace cache disk quota exceeded')
        header = metadata['header']
        parse_header(header)
        def write_rows(db, staging):
            db.execute('INSERT INTO frames VALUES (0, ?, 1, ?)', (poc, payload))
            stored = dict(schema=SCHEMA, key=target.key, header=header, clean=True, reason='', frames=1)
            db.execute('INSERT INTO metadata VALUES (?)', (json.dumps(stored),))
        target._write_index(write_rows, cancel=cancel)

    def _write_index(self, write_rows, *, cancel=None):
        if cancel is not None:cancel.raise_if_cancelled()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor, temporary = tempfile.mkstemp(prefix='index-', suffix='.tmp', dir=self.root)
        os.close(descriptor)
        staging = Path(temporary)
        try:
            with closing(sqlite3.connect(staging)) as db:
                db.execute('CREATE TABLE metadata(value TEXT NOT NULL)')
                db.execute('CREATE TABLE frames(ordinal INTEGER PRIMARY KEY, poc INTEGER NOT NULL, valid INTEGER NOT NULL, text BLOB NOT NULL)')
                write_rows(db, staging)
                db.commit()
            if staging.stat().st_size > self.max_bytes:
                raise TraceCacheError('Trace cache disk quota exceeded')
            if cancel is not None:
                cancel.raise_if_cancelled()
            # Best-effort LRU eviction of caches only, never source files.
            others = []
            for old in self.root.glob('*.sqlite'):
                if old == self.path or old.is_symlink() or not re.fullmatch(r'[0-9a-f]{64}\.sqlite', old.name):
                    continue
                try:
                    stat = old.stat()
                    others.append((stat.st_mtime, old, stat.st_size))
                except OSError:
                    continue
            total = sum(size for _, _, size in others) + staging.stat().st_size
            for _, old, size in sorted(others):
                if total <= self.max_bytes:
                    break
                try:
                    old.unlink()
                    total -= size
                except OSError:
                    continue
            if total > self.max_bytes:
                raise TraceCacheError('Trace cache quota cannot be reclaimed')
            if cancel is not None:cancel.raise_if_cancelled()
            os.replace(staging, self.path)
        except sqlite3.Error as exc:
            raise TraceCacheError(f'Trace cache write failed: {exc}') from exc
        finally:
            staging.unlink(missing_ok=True)
