"""Synthetic exact recall phase profiler. Never run on live data or with a model."""
from __future__ import annotations

import argparse
import collections
import contextlib
import functools
import hashlib
import heapq
from contextlib import closing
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


def reference(w, anchors, count, retriever, deadline, heavy, game_names):
    """Independent exhaustive MIND score oracle over the current synthetic DB.

    Unique fixture texts, active owner-stated episodic rows, no corrections yet.
    Score every vector for every anchor using MIND's exact float64 function;
    bounded top-8 heaps preserve score and ID tie ordering. No approximate filter.
    """
    heaps=[[] for _ in anchors]
    visited=0
    with closing(retriever.get_connection(w.mind)) as c,c:
        c.execute('BEGIN')
        for number,kind,source,encoded in c.execute("SELECT m.id,m.type,m.source,me.embedding FROM memory_embeddings me JOIN memories m ON me.memory_id=m.id WHERE m.status='ACTIVE' ORDER BY m.id"):
            if visited%250==0:
                guard(heavy,deadline,game_names)
            vector=json.loads(encoded)
            for i,anchor in enumerate(anchors):
                raw=retriever.cosine_similarity(anchor,vector)
                score=retriever._apply_weight(raw,{'type':kind,'source':source},'GENERAL')
                entry=(score,-number)
                h=heaps[i]
                if len(h)<8:heapq.heappush(h,entry)
                elif entry>h[0]:heapq.heapreplace(h,entry)
            visited+=1
        if visited!=count:
            raise AssertionError('authoritative synthetic reference did not score every active row')
        results=[]
        for h in heaps:
            selected=[(-number,score,False) for score,number in sorted(h,reverse=True)]
            ids={r[0] for r in selected}
            for association in retriever._get_one_hop_associations(c,selected[0][0],ids):
                selected.append((association,0.0,True))
                if len(selected)>=11:break
            results.append(selected)
    return results,visited*len(anchors)


def report_arm(count, queries, cap, deadline, heavy, game_names, modules):
    bench, recall, retriever, bridge, erasure, corrections, owner_updates=modules
    import psutil
    import numpy  # outside measured queries
    process=psutil.Process()
    private_samples=[]
    def sample_private():
        info=process.memory_info();private=getattr(info,'private',None)
        if private is not None:private_samples.append(private)
    timings=[];answers=[]
    recall.forget();recall._check_version(retriever)
    with patch.object(recall,'KEEP_BYTES',cap),bench.world() as w:
        anchors,rows=corpus(count)
        def guarded_rows():
            for i,row in enumerate(rows):
                if i%250==0:guard(heavy,deadline,game_names)
                yield row
        started=time.perf_counter();w.remember(guarded_rows());build_ms=(time.perf_counter()-started)*1000
        w.change('INSERT INTO associations (memory_id_a,memory_id_b,strength) VALUES (?,?,?)', [(1,count-1,.8),(2,count-2,.7)])
        guard(heavy,deadline,game_names)
        started=time.perf_counter();oracle,scored=reference(w,anchors,count,retriever,deadline,heavy,game_names);oracle_ms=(time.perf_counter()-started)*1000
        # Compare all ten prior measured reference arrays where this exact fixture exists.
        previous_matches=0
        if count==25000:
            previous=json.loads((ROOT/'hash-profile-25000-native.json').read_text(encoding='utf-8-sig'))
            if previous['seed']!=SEED or previous['dimensions']!=DIMS or previous['arm']['rows']!=count or previous['source_sha256']['recall']!=hashlib.sha256(Path(recall.__file__).read_bytes()).hexdigest():
                raise AssertionError('recorded reference is not this candidate fixture')
            for idx,prior in enumerate(previous['arm']['answers']):
                if [list(r) for r in oracle[idx]]!=prior:
                    raise AssertionError('authoritative exhaustive reference differs from prior matched sample')
                previous_matches+=1
            if previous_matches!=10:
                raise AssertionError('missing prior exact comparison samples')
        print(f'{count}: built authoritative exact oracle for {len(anchors)} anchors x {count} vectors',file=sys.stderr,flush=True)
        recall.forget();sample_private()
        def ask(index,tag,/,instrumented=False,before_take=None,expected=None,forbidden=(),compare_oracle=False):
            guard(heavy,deadline,game_names)
            tracker=Phases()
            ctx=instrument(tracker,recall,retriever,bridge,erasure,corrections,owner_updates,before_take) if instrumented else contextlib.nullcontext()
            captured=[];original=w.bridge.retrieve_for_context
            def capture(*args,**kwargs):
                result=original(*args,**kwargs)
                captured.extend((row['id'],row['_score'],bool(row.get('_via_association'))) for row in result)
                return result
            with patch.object(w.bridge,'retrieve_for_context',capture),ctx:
                started=time.perf_counter_ns()
                found=w.search('synthetic anchor question',anchors[index],8)
                elapsed=(time.perf_counter_ns()-started)/1e6
            if [x[0] for x in captured]!=found:
                raise AssertionError('captured exact score IDs differ')
            expected=index+1 if expected is None else expected
            if expected not in found or set(forbidden)&set(found):
                raise AssertionError(f'quality/exposure failure in synthetic case {tag}')
            if compare_oracle and captured!=oracle[index]:
                raise AssertionError(f'exact full score/association result differs from authoritative oracle at {tag}')
            rec=tracker.record()
            if instrumented and not rec.get('read',{}).get('calls'):
                raise AssertionError('optimized recall was not exercised')
            sample_private()
            return captured,elapsed,rec
        cold_answer,cold,_=ask(0,'cold after oracle',compare_oracle=True)
        if count-1 not in [id for id,_,_ in cold_answer]:
            raise AssertionError('synthetic association did not reach result')
        sequence=[i%16 for i in range(queries)];random.Random(99173).shuffle(sequence)
        # Exactly 200 warm, no phase timing wrappers. Only capture returned IDs,
        # scores and association flags; all CPU/RAM guards and private samples are outside timing.
        for pos,index in enumerate(sequence,1):
            found,elapsed,_=ask(index,'warm',compare_oracle=True)
            timings.append(elapsed);answers.append(found)
            if pos%20==0:print(f'{count}: usable exact warm samples {pos}/{queries}',file=sys.stderr,flush=True)
        if len(timings)!=200:
            raise AssertionError('200 usable warm queries required for qualification')
        mutation_id=count;done=[]
        def mutate():
            if not done:
                done.append(True)
                w.change('UPDATE memory_embeddings SET embedding=? WHERE memory_id=?',[(json.dumps(anchors[0]),mutation_id)])
                w.change("UPDATE memories SET status='ARCHIVED' WHERE id=?",[(1,)])
        _,_,mutation=ask(0,'mutation',instrumented=True,before_take=mutate,expected=mutation_id,forbidden=(1,))
        if mutation['take']['calls']<2:
            raise AssertionError('transaction validation did not retry concurrent mutation')
        outcome=w.erasure.start('synthetic profiler erase',[mutation_id])
        if outcome.status not in ('done','unclean'):
            raise AssertionError('synthetic erasure did not finish')
        w.restart()
        expected=next(id for id,_,_ in oracle[0] if id not in (1,mutation_id))
        _,_,erased=ask(0,'after erase/restart',instrumented=True,expected=expected,forbidden=(1,mutation_id))
        before_correction,_,_=ask(2,'before correction')
        expected_corrected=next(id for id,_,_ in before_correction if id not in (1,3,mutation_id))
        w.book.add('synthetic recall fixture 3','synthetic corrected replacement');w.bridge.apply_corrections()
        _,_,corrected=ask(2,'after correction',instrumented=True,expected=expected_corrected,forbidden=(1,3,mutation_id))
        target=500 if count==25000 else 250
        p95=percentile(timings,.95)
        return {'cap_bytes':cap,'rows':count,'queries':queries,'usable_samples':len(timings),
                'build_ms':build_ms,'oracle_ms':oracle_ms,'oracle_exact_scores_computed':scored,
                'prior_exact_matches':previous_matches,'exact_oracle_matches':len(answers),'query_sequence':sequence,
                'cold_after_reference_ms':cold,'warm_ms':timings,'warm_p50_ms':statistics.median(timings),
                'warm_p95_ms':p95,'warm_max_ms':max(timings),'target_ms':target,'target_met':p95<=target,
                'mutation_take_calls':mutation['take']['calls'],'after_erasure_restart':True,'after_correction':True,
                'private_bytes_sampled_max':max(private_samples) if private_samples else None,
                'quality':'all 200 warm IDs/order/exact scores/association flags equal exhaustive current-row MIND oracle; mutation retry, erasure/restart and correction passed'}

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
    if (heavy and queries!=200) or not (1<=queries<=200 and 1<=timeout<=1800):
        p.error('qualification requires exactly 200 warm queries, timeout 1 to 1800 seconds')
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
        if expected!='blake3-256' or recall._HASH_BACKEND!=expected:
            raise RuntimeError('requested fixed process backend unavailable')
        arm=report_arm(args.size,queries,NEW_CAP,deadline,heavy,args.game_process,modules)
        if violations:
            raise RuntimeError('offline guard recorded an attempted violation')
        fingerprints={label:hashlib.sha256(Path(path).read_bytes()).hexdigest()
                      for label,path in (('recall',recall.__file__),('retriever',retriever.__file__),
                                         ('bridge',bridge.__file__),('erasure',erasure.__file__),('profiler',__file__))}
        print(json.dumps({'profile':'controlled 200-warm synthetic exact recall qualification',
                          'seed':SEED,'dimensions':DIMS,'source_sha256':fingerprints,
                          'backend':recall._HASH_BACKEND,'offline_guard_attempts':len(violations),
                          'arm':arm},indent=2))
    return 0

if __name__=='__main__':
    raise SystemExit(main())