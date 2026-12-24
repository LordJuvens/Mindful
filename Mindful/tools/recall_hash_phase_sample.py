"""Synthetic exact recall phase profiler. Never run on live data or with a model."""
from __future__ import annotations

import argparse
import collections
import contextlib
import functools
import hashlib
import json
import math
import os
from pathlib import Path
import random
import statistics
import sys
import tempfile
import time
from urllib.parse import urlsplit, unquote
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SEED = 38097
DIMS = 384
OLD_CAP = 16 * 1024 * 1024
NEW_CAP = 48 * 1024 * 1024


class Phases:
    """Nested exclusive durations plus inclusive duration, counts and byte totals."""
    def __init__(self):
        self.stack = []
        self.inclusive = collections.Counter()
        self.exclusive = collections.Counter()
        self.calls = collections.Counter()
        self.bytes = collections.Counter()
        self.rows = collections.Counter()

    @contextlib.contextmanager
    def span(self, name):
        frame = [time.perf_counter_ns(), 0, name]
        self.stack.append(frame)
        try:
            yield
        finally:
            elapsed = time.perf_counter_ns() - frame[0]
            self.stack.pop()
            self.inclusive[name] += elapsed
            self.exclusive[name] += max(0, elapsed-frame[1])
            self.calls[name] += 1
            if self.stack:
                self.stack[-1][1] += elapsed

    def wrap(self, name, fn):
        @functools.wraps(fn)
        def timed(*args, **kwargs):
            with self.span(name):
                return fn(*args, **kwargs)
        return timed

    def record(self):
        return {key: {'calls': self.calls[key], 'inclusive_ms': self.inclusive[key]/1e6,
                      'exclusive_ms': self.exclusive[key]/1e6, 'bytes': self.bytes[key], 'rows':self.rows[key]}
                for key in sorted(self.calls)}


class Cursor:
    def __init__(self, real, phase, tracker):
        self.real, self.phase, self.tracker = real, phase, tracker

    def _row(self, row):
        if row is not None and self.phase in ('sql.active', 'sql.one'):
            self.tracker.bytes[self.phase] += len(row[4])
            self.tracker.rows[self.phase]+=1
        return row

    def __iter__(self):
        cursor = iter(self.real)
        while True:
            with self.tracker.span(self.phase):
                try:
                    row = self._row(next(cursor))
                except StopIteration:
                    return
            yield row

    def fetchone(self):
        with self.tracker.span(self.phase):
            return self._row(self.real.fetchone())

    def fetchall(self):
        with self.tracker.span(self.phase):
            return [self._row(row) for row in self.real.fetchall()]

    def __getattr__(self, name):
        return getattr(self.real, name)


class Connection:
    def __init__(self, real, tracker, recall):
        self.real, self.tracker, self.recall = real, tracker, recall

    def execute(self, sql, *args, **kwargs):
        phase = ('sql.active' if sql == self.recall._ACTIVE else
                 'sql.one' if sql == self.recall._ONE else
                 'sql.count' if sql.startswith('SELECT COUNT(*)') else
                 'sql.transaction' if sql.startswith(('BEGIN', 'PRAGMA data_version')) else
                 'sql.other')
        with self.tracker.span(phase):
            cursor = self.real.execute(sql, *args, **kwargs)
        return Cursor(cursor, phase, self.tracker)

    def __enter__(self):
        self.real.__enter__()
        return self

    def __exit__(self, *args):
        with self.tracker.span('sql.transaction'):
            return self.real.__exit__(*args)

    def rollback(self):
        with self.tracker.span('sql.transaction'):
            return self.real.rollback()

    def __getattr__(self, name):
        return getattr(self.real, name)


@contextlib.contextmanager
def instrument(tracker, recall, retriever, bridge, erasure, corrections, owner_updates, before_take=None):
    """Patch only benchmark-local process, restore functions on every exit."""
    with contextlib.ExitStack() as stack:
        def install(obj, attr, name):
            original = getattr(obj, attr)
            stack.enter_context(patch.object(obj, attr, tracker.wrap(name, original)))
        connect = retriever.get_connection
        def open_conn(*args, **kwargs):
            with tracker.span('sql.connect'):
                return Connection(connect(*args, **kwargs), tracker, recall)
        stack.enter_context(patch.object(retriever, 'get_connection', open_conn))
        for attr, name in (('_read','read'), ('_decode','decode'),
                           ('_limits','dot.bounds'), ('_best','rank'), ('_distinct','rank.group'),
                           ('_version','version')):
            install(recall,attr,name)
        hash_fn=recall._print
        def timed_hash(text):
            phase='hash.read' if any(frame[2]=='read' for frame in tracker.stack) else 'hash.revalidate'
            with tracker.span(phase):
                tracker.bytes[phase]+=len(text)
                return hash_fn(text)
        stack.enter_context(patch.object(recall,'_print',timed_hash))
        take=recall._take
        def timed_take(*args, **kwargs):
            if before_take is not None:
                with tracker.span('mutation_hook'):
                    before_take()
            with tracker.span('take'):
                return take(*args, **kwargs)
        stack.enter_context(patch.object(recall,'_take',timed_take))
        for attr,name in (('cosine_similarity','rank.exact'),('_get_one_hop_associations','association'),
                          ('_get_memory_row','fetch.memory'),('_update_access','journal.access'),('_log_retrieval','journal.log')):
            install(retriever,attr,name)
        for obj,attr,name in ((bridge.MINDBridge,'_read','bridge.read'),(erasure.Erasure,'holds','journal.holds'),
                              (erasure.Erasure,'visible','journal.erasure_visible'),
                              (corrections.Corrections,'hides','journal.correction_hides'),
                              (corrections.Corrections,'visible','journal.correction_visible'),
                              (owner_updates,'current','owner.filter')):
            # Class methods are ordinary instance functions here; no production wrappers.
            install(obj, attr, name)
        yield


def normalized(rng):
    a=[rng.gauss(0,1) for _ in range(DIMS)]
    n=math.sqrt(sum(i*i for i in a))
    return [i/n for i in a]


def corpus(count):
    """Fixed dense pseudo-embeddings, distinct normalized anchors and background."""
    rng=random.Random(SEED)
    anchors=[normalized(rng) for _ in range(16)]
    def rows():
        for i in range(1,count+1):
            vec=anchors[i-1] if i<=len(anchors) else normalized(rng)
            yield i, f'synthetic recall fixture {i}',vec
    return anchors,rows()


def percentile(data,p):
    ordered=sorted(data)
    return ordered[max(0,math.ceil(p*len(ordered))-1)]


def native_process_names():
    """Independent Windows process-name inventory; never ignore an unknown PID."""
    if os.name!='nt':
        return {}
    import ctypes
    from ctypes import wintypes
    class Entry(ctypes.Structure):
        _fields_=[('dwSize',wintypes.DWORD),('cntUsage',wintypes.DWORD),('th32ProcessID',wintypes.DWORD),
                  ('th32DefaultHeapID',ctypes.c_size_t),('th32ModuleID',wintypes.DWORD),('cntThreads',wintypes.DWORD),
                  ('th32ParentProcessID',wintypes.DWORD),('pcPriClassBase',wintypes.LONG),('dwFlags',wintypes.DWORD),
                  ('szExeFile',wintypes.WCHAR*260)]
    k32=ctypes.WinDLL('kernel32',use_last_error=True)
    create=k32.CreateToolhelp32Snapshot;create.argtypes=[wintypes.DWORD,wintypes.DWORD];create.restype=wintypes.HANDLE
    first=k32.Process32FirstW;first.argtypes=[wintypes.HANDLE,ctypes.POINTER(Entry)];first.restype=wintypes.BOOL
    nxt=k32.Process32NextW;nxt.argtypes=first.argtypes;nxt.restype=wintypes.BOOL
    close=k32.CloseHandle;close.argtypes=[wintypes.HANDLE];close.restype=wintypes.BOOL
    h=create(2,0)
    if h in (None,ctypes.c_void_p(-1).value):
        raise RuntimeError('native process inventory unavailable')
    try:
        entry=Entry();entry.dwSize=ctypes.sizeof(entry)
        if not first(h,ctypes.byref(entry)):
            raise RuntimeError('native process inventory unreadable')
        result={int(entry.th32ProcessID):entry.szExeFile}
        while nxt(h,ctypes.byref(entry)):
            result[int(entry.th32ProcessID)]=entry.szExeFile
        if ctypes.get_last_error()!=18:
            raise RuntimeError('native process inventory incomplete')
        return result
    finally:
        close(h)

def guard(heavy, deadline, game_names=()):
    if time.monotonic() > deadline:
        raise TimeoutError('profile time limit reached at query boundary')
    if not heavy:
        return
    import psutil
    watched={x.casefold() for x in game_names} | {'marvelrivals.exe','bannerlord.exe','gta5.exe','fivem.exe','vrchat.exe'}
    names=[]
    native=native_process_names() if os.name=='nt' else {}
    for proc in psutil.process_iter(['name']):
        name=proc.info.get('name') or native.get(proc.pid)
        if not name:
            raise RuntimeError('cannot confirm process/game state')
        names.append(name.casefold())
    names.extend(name.casefold() for name in native.values() if name)
    if any(n in watched for n in names):
        raise RuntimeError('known game running; profile aborted')
    if psutil.cpu_percent(interval=.15) >= 65 or psutil.virtual_memory().available < 4*1024**3:
        raise RuntimeError('resource headroom insufficient')


def report_arm(count, queries, cap, deadline, heavy, game_names, modules):
    bench, recall, retriever, bridge, erasure, corrections, owner_updates=modules
    import psutil
    process=psutil.Process()
    private_samples=[]
    def sample_private():
        info=process.memory_info()
        private=getattr(info,'private',None)
        if private is not None:
            private_samples.append(private)
    timings=[]; phases=[]; answers=[]
    recall.forget()
    recall._check_version(retriever)
    import numpy  # import outside either cold timer
    with patch.object(recall,'KEEP_BYTES',cap),bench.world() as w:
        anchors,rows=corpus(count)
        def guarded_rows():
            for i,row in enumerate(rows):
                if i%250==0:
                    guard(heavy,deadline,game_names)
                yield row
        started=time.perf_counter();w.remember(guarded_rows());build_ms=(time.perf_counter()-started)*1000
        w.change('INSERT INTO associations (memory_id_a,memory_id_b,strength) VALUES (?,?,?)', [(1,count-1,.8),(2,count-2,.7)])
        guard(heavy,deadline,game_names)
        sample_private()
        def ask(index, tag, instrumented=True, before_take=None, expected=None, forbidden=()):
            guard(heavy,deadline,game_names)
            tracker=Phases()
            ctx=instrument(tracker,recall,retriever,bridge,erasure,corrections,owner_updates,before_take) if instrumented else contextlib.nullcontext()
            captured=[]
            original=w.bridge.retrieve_for_context
            def capture(*args,**kwargs):
                result=original(*args,**kwargs)
                captured.extend((row['id'],row['_score'],bool(row.get('_via_association'))) for row in result)
                return result
            with patch.object(w.bridge,'retrieve_for_context',capture),ctx:
                with tracker.span('total'):
                    found=w.search('synthetic anchor question', anchors[index],8)
            if [x[0] for x in captured]!=found:
                raise AssertionError('captured exact score IDs differ')
            sample_private()
            expected=index+1 if expected is None else expected
            if expected not in found or set(forbidden)&set(found):
                raise AssertionError(f'quality/exposure failure in synthetic case {tag}')
            rec=tracker.record()
            if instrumented and not rec.get('read',{}).get('calls'):
                raise AssertionError('optimized recall was not exercised')
            return captured,rec
        cold_answer,cold=ask(0,'cold')
        if count-1 not in [id for id,_,_ in cold_answer]:
            raise AssertionError('synthetic association did not reach result')
        # 200 warm queries in heavy profiles. Uninstrumented control is separate and
        # not included in the instrumented p95, to quantify wrapper overhead.
        for i in range(queries):
            found,rec=ask(i%16,'warm')
            timings.append(rec['total']['inclusive_ms']);phases.append(rec);answers.append(found)
        control=[]
        for i in range(min(queries,20)):
            found,rec=ask(i%16,'control',False)
            if found!=answers[i]:
                raise AssertionError('instrumentation changed exact order/scores')
            control.append(rec['total']['inclusive_ms'])
        # Deterministic separate-connection mutation after ranking, before take.
        # Same id and timestamp; winner outside original candidate set moves to top.
        mutation_id=count
        done=[]
        def mutate():
            if not done:
                done.append(True)
                w.change('UPDATE memory_embeddings SET embedding=? WHERE memory_id=?',[(json.dumps(anchors[0]),mutation_id)])
                w.change("UPDATE memories SET status='ARCHIVED' WHERE id=?",[(1,)])
        _,mutation=ask(0,'mutation',True,mutate,expected=mutation_id,forbidden=(1,))
        if mutation['take']['calls']<2:
            raise AssertionError('transaction validation did not retry concurrent mutation')
        # Real erasure journal gate and restart in this synthetic DB only.
        outcome=w.erasure.start('synthetic profiler erase',[mutation_id])
        if outcome.status not in ('done','unclean'):
            raise AssertionError(f'synthetic erasure did not finish: {outcome.status} / {outcome.reason}')
        w.restart()
        # Query another known fact and forbid both removed ids.
        expected=next(id for id,_,_ in answers[0] if id not in (1,mutation_id))
        _,erased=ask(0,'after erase/restart',expected=expected,forbidden=(1,mutation_id))
        before_correction,_=ask(2,'before correction')
        expected_corrected=next(id for id,_,_ in before_correction if id not in (1,3,mutation_id))
        w.book.add('synthetic recall fixture 3','synthetic corrected replacement')
        w.bridge.apply_corrections()
        _,corrected=ask(2,'after correction',expected=expected_corrected,forbidden=(1,3,mutation_id))
        cache_counts=[]
        for row in phases:
            hashes=row.get('hash.read',{}).get('calls',0)
            misses=row.get('decode',{}).get('calls',0)
            if misses>hashes:
                raise AssertionError('decoder calls exceed current row hashes')
            cache_counts.append((hashes,misses,hashes-misses))
        summary={}
        for name in sorted({k for row in phases for k in row}):
            samples=[row.get(name,{}) for row in phases]
            summary[name]={metric: {'median':statistics.median([s.get(metric,0) for s in samples]),
                                   'sample_max':max(s.get(metric,0) for s in samples)}
                           for metric in ('inclusive_ms','exclusive_ms','calls','bytes','rows')}
        kept=recall._kept
        return {'cap_bytes':cap,'rows':count,'queries':queries,'build_ms':build_ms,
                'cold':cold,'warm_median_ms':statistics.median(timings),'warm_sample_max_ms':max(timings),'unprofiled_control_median_ms':statistics.median(control),'unprofiled_control_sample_max_ms':max(control),'unprofiled_control_count':len(control),
                'warm_phases':summary,'mutation':mutation,'after_erasure_restart':erased, 'after_correction':corrected,
                'cache_median':dict(zip(('live_row_hashes','decode_misses','numeric_hits'), (statistics.median(c) for c in zip(*cache_counts)))),
                'private_bytes_sampled_max':max(private_samples) if private_samples else None,
                'numeric_cache_bytes_after_gates':kept.matrix.nbytes if kept is not None else 0,
                'answers':answers,'quality':'all warm anchors, exact IDs/scores/association flags, mutation retry, erasure/restart and correction passed'}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--size',type=int,choices=(64,5000,25000),default=64)
    p.add_argument('--queries',type=int,default=None)
    p.add_argument('--timeout',type=int,default=None)
    p.add_argument('--allow-heavy',action='store_true')
    p.add_argument('--confirm-idle',action='store_true')
    p.add_argument('--game-process',action='append',default=[])
    args=p.parse_args(argv);heavy=args.size!=64
    if heavy and not (args.allow_heavy and args.confirm_idle and args.game_process):
        p.error('large profiles require explicit allow-heavy, confirm-idle and watched game process names')
    queries=args.queries if args.queries is not None else (200 if heavy else 5)
    timeout=args.timeout if args.timeout is not None else (900 if heavy else 30)
    if (heavy and not 10<=queries<=20) or not (1<=queries<=200 and 1<=timeout<=1800):
        p.error('controlled sample heavy profiles require 10 to 20 queries, timeout 1 to 1800 seconds')
    if not all(name.lower().endswith('.exe') and Path(name).name==name for name in args.game_process):
        p.error('game process must be an executable basename')
    if not heavy and queries>20:
        p.error('tiny fixture is capped at 20 queries')
    # This script runs in a fresh source-only sibling snapshot. Explicitly confine
    # every SQLite connection, and reject even an attempted socket/subprocess.
    if os.environ.get('OPENBLAS_NUM_THREADS')!='1' or os.environ.get('OMP_NUM_THREADS')!='1':
        p.error('set OPENBLAS_NUM_THREADS=1 and OMP_NUM_THREADS=1 before launch')
    marker=ROOT.parent/'RECALL_PROFILE_SOURCE_ONLY'
    if not marker.is_file() or marker.read_text(encoding='ascii').strip()!='generated source-only recall snapshot':
        p.error('requires the separately prepared source-only snapshot marker')
    if any((folder/name).exists() for folder in (ROOT,ROOT.parent/'MIND') for name in ('.env','data')):
        p.error('refuse snapshot with settings or data directory')
    with tempfile.TemporaryDirectory(prefix='recall-phase-profile-') as folder:
        safe=Path(folder).resolve();violations=[]
        def audit(event,values):
            if event=='sqlite3.connect':
                try:
                    raw=str(values[0])
                    if raw.startswith('file:'):
                        u=urlsplit(raw)
                        if u.netloc or u.query!='mode=rw' or u.fragment:
                            raise ValueError('not an approved local SQLite URI')
                        raw=unquote(u.path)
                        if os.name=='nt' and len(raw)>2 and raw[0]=='/' and raw[2]==':':
                            raw=raw[1:]
                    allowed=Path(raw).resolve().is_relative_to(safe)
                except (TypeError,ValueError,OSError):
                    allowed=False
                if not allowed:
                    violations.append(event);print('guard rejected SQLite', file=sys.stderr);raise RuntimeError('outside synthetic SQLite root')
            if (event.startswith('socket.') and event!='socket.__new__') or event.startswith('subprocess.') or event in {'os.system','os.startfile','os.posix_spawn','os.spawn','os.exec','webbrowser.open'}:
                violations.append(event);print('guard rejected '+event,file=sys.stderr);raise RuntimeError('offline profiler forbids network or child process')
        import socket
        socket.has_ipv6=False
        sys.addaudithook(audit)
        tempfile.tempdir=str(safe)
        os.environ['MINDFUL_DB_PATH']=str(safe/'unused-own.db')
        os.environ['MINDFUL_NEST_DIR']=str(safe/'unused-nest')
        sys.path.insert(0,str(ROOT))
        import recall_bench as bench
        from mindful.memory import recall, bridge, erasure, corrections, owner_updates
        from mind.retrieval import retriever
        modules=(bench,recall,retriever,bridge,erasure,corrections,owner_updates)
        # Refuse a pre-imported/live source module or .env file.
        if not Path(recall.__file__).resolve().is_relative_to(ROOT) or not Path(retriever.__file__).resolve().is_relative_to(ROOT.parent/'MIND'):
            raise RuntimeError('not running against isolated sibling source snapshot')
        deadline=time.monotonic()+timeout
        guard(heavy,deadline,args.game_process)
        expected=os.environ.get('MINDFUL_EXPECT_HASH_BACKEND')
        if expected not in ('blake2b-128','blake3-256') or recall._HASH_BACKEND!=expected:
            raise RuntimeError('requested fixed process backend unavailable')
        arm=report_arm(args.size,queries,NEW_CAP,deadline,heavy,args.game_process,modules)
        if violations:
            raise RuntimeError('offline guard recorded an attempted violation')
        fingerprints={label:hashlib.sha256(Path(path).read_bytes()).hexdigest()
                      for label,path in (('recall',recall.__file__),('retriever',retriever.__file__),
                                         ('bridge',bridge.__file__),('erasure',erasure.__file__),('profiler',__file__))}
        print(json.dumps({'profile':'controlled synthetic exact recall hash sample, not a p95 qualification',
                          'seed':SEED,'dimensions':DIMS,'source_sha256':fingerprints,
                          'backend':recall._HASH_BACKEND,'offline_guard_attempts':len(violations),
                          'arm':arm},indent=2))
    return 0

if __name__=='__main__':
    raise SystemExit(main())