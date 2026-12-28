"""Reuse verified, empty daily file results across starts of the separate desktop.
No source paths, events, usage readings or account fields are written to disk.
"""
from __future__ import annotations
from datetime import datetime, time, date, timedelta
from pathlib import Path
import hashlib
import os
import tempfile
import company_usage as native

# Keep the index out of the HTTP root and the formal installation.
STORE = Path(__file__).resolve().parent.parent / '.room-meter'
try:
    READER = hashlib.sha256(Path(native.__file__).read_bytes()).digest()
except (OSError, TypeError):
    READER = None


def _tag(path, signature):
    # Match the reader's existing (file identity, length, nanosecond mtime)
    # cache key. The date interval is checked separately before reuse.
    if not signature[0] or not READER:
        return None
    if path.suffix != '.jsonl':
        return None
    h = hashlib.sha256(READER)
    h.update(os.fsencode(str(path)))
    h.update(repr(signature).encode('ascii'))
    h.update(str(native.ZONE).encode('utf-8'))
    return h.digest()


def _read_index(store):
    try:
        file = store / 'empty.v2'
        if store.is_symlink() or getattr(store,'is_junction',lambda:False)() or file.is_symlink():
            return None, set()
        with file.open('rb') as src:
            data = src.read(4194305)
        if len(data)<40 or len(data)>4194304 or (len(data)-40)%32 or hashlib.sha256(data[32:]).digest()!=data[:32]:
            return None, set()
        dates = tuple(date.fromordinal(int.from_bytes(data[i:i+4],'little')) for i in (32,36))
        if not 0 < (dates[1]-dates[0]).days <= 31:
            return None, set()
        return dates, {data[i:i+32] for i in range(40,len(data),32)}
    except (OSError,ValueError,OverflowError):
        return None, set()


def _save_index(store, dates, tags):
    if len(tags) > 100000:
        return
    path = None
    try:
        store.mkdir(exist_ok=True)
        if store.is_symlink() or getattr(store,'is_junction',lambda:False)():
            return
        data = b''.join(d.toordinal().to_bytes(4,'little') for d in dates)+b''.join(sorted(tags))
        with tempfile.NamedTemporaryFile(dir=store, delete=False) as stream:
            path = Path(stream.name)
            stream.write(hashlib.sha256(data).digest())
            stream.write(data)
        path.replace(store / 'empty.v2')
    except OSError:
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


class _DailyFiles(dict):
    """Only fill misses. The native reader still validates its own stat result."""
    def __init__(self, store):
        self.store = store
        self.period, self.tags = _read_index(store)
        self.dirty = False
        self.span = None
        self.hits = 0

    def get(self, path, default=None):
        if path in self or not self.tags or not self.span or not self.period or path.suffix != '.jsonl':
            return super().get(path, default)
        if not (self.period[0] <= self.span[0] and self.span[1] <= self.period[1]):
            return super().get(path, default)
        try:
            stat = path.stat()
            signature = stat.st_ino, stat.st_size, stat.st_mtime_ns
            if _tag(path,signature) in self.tags:
                native._unlinked(path)
                self.hits += 1
                return signature, {}
        except (ValueError, OSError):
            pass
        return default

    def __setitem__(self,key,value):
        if super().get(key) is not value:
            self.dirty = True
        super().__setitem__(key,value)

    def save(self):
        if not self.span or not self.dirty:
            return
        current = set()
        for path,(signature,records) in self.items():
            if not records:
                tag = _tag(path,signature)
                if tag:
                    current.add(tag)
        if current != self.tags or self.period != self.span:
            _save_index(self.store,self.span,current)
            self.period, self.tags = self.span,current
        self.dirty = False


class RoomCompanyUsage(native.CompanyUsage):
    def __init__(self,*args,store=STORE,**kwargs):
        super().__init__(*args,**kwargs)
        self.files = _DailyFiles(store)

    def _records(self,first,until):
        # Extend the native file-cache horizon, never the requested report.
        # Its normal scan reads the entire local file, then the native merger
        # filters rows by the requested day. Only a file with no readings in
        # the entire horizon is eligible for reuse on later days.
        files = self.files
        files.span = None
        if until-first==timedelta(days=1) and first>=datetime.now(native.ZONE).date() and first.toordinal()<=date.max.toordinal()-31:
            limit = files.period[1] if files.period and files.period[0]<=first<files.period[1] else first+timedelta(days=31)
            files.span = first,limit
            bounds = tuple(datetime.combine(d,time.min,native.ZONE) for d in files.span)
            if self._file_range != bounds:
                files.clear()
                self._file_range = bounds
                files.dirty = True
        result = super()._records(first,until)
        files.save()
        return result