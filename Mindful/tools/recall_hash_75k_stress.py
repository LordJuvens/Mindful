"""One 75k synthetic build, two bounded fixed-cap exact feasibility arms."""
from __future__ import annotations
import contextlib
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
from unittest.mock import patch
from urllib.parse import urlsplit,unquote

import psutil
import recall_hash_qualification as q

ROOT=Path(__file__).resolve().parents[1]
ROWS=75000
CAPS=(120*1024*1024,48*1024*1024)
GAMES=('Bannerlord.exe','Bannerlord.Native.exe','TaleWorlds.MountAndBlade.Launcher.exe','MarvelRivals.exe','Marvel-Win64-Shipping.exe','VRChat.exe','LethalCompany.exe','Lethal Company.exe')
DESIRED=(0,1,2,7,13)
SPACE=8*1024**3
DEADLINE=time.monotonic()+455


def main():
    if len(sys.argv)!=1:
        raise RuntimeError('only authorized fixed 75k feasibility profile supported')
    if os.environ.get('OPENBLAS_NUM_THREADS')!='1' or os.environ.get('OMP_NUM_THREADS')!='1' or os.environ.get('MINDFUL_RECALL_BLAKE3')!='1':
        raise RuntimeError('one thread and explicit BLAKE3 opt-in required')
    marker=ROOT.parent/'RECALL_PROFILE_SOURCE_ONLY'
    if not marker.is_file() or marker.read_text(encoding='ascii').strip()!='generated source-only recall snapshot':
        raise RuntimeError('requires source-only snapshot marker')
    if any((folder/name).exists() for folder in (ROOT,ROOT.parent/'MIND') for name in ('.env','data')):
        raise RuntimeError('source snapshot includes data/settings')
    with tempfile.TemporaryDirectory(prefix='recall-75k-feasibility-') as folder:
        safe=Path(folder).resolve();violations=[]
        def audit(event,values):
            if event=='sqlite3.connect':
                try:
                    raw=str(values[0])
                    if raw.startswith('file:'):
                        uri=urlsplit(raw)
                        if uri.netloc or uri.query!='mode=rw' or uri.fragment:raise ValueError('unapproved URI')
                        raw=unquote(uri.path)
                        if os.name=='nt' and len(raw)>2 and raw[0]=='/' and raw[2]==':':raw=raw[1:]
                    allowed=Path(raw).resolve().is_relative_to(safe)
                except (TypeError,ValueError,OSError):allowed=False
                if not allowed:
                    violations.append(event);raise RuntimeError('outside synthetic SQLite root')
            if (event.startswith('socket.') and event!='socket.__new__') or event.startswith('subprocess.') or event in {'os.system','os.startfile','os.posix_spawn','os.spawn','os.exec','webbrowser.open'}:
                violations.append(event);raise RuntimeError('offline profiler forbids network or child process')
        import socket
        socket.has_ipv6=False;sys.addaudithook(audit)
        tempfile.tempdir=str(safe)
        os.environ['MINDFUL_DB_PATH']=str(safe/'unused-own.db');os.environ['MINDFUL_NEST_DIR']=str(safe/'unused-nest')
        sys.path.insert(0,str(ROOT))
        import recall_bench as bench
        from mindful.memory import recall,bridge,erasure,corrections,owner_updates
        from mind.retrieval import retriever
        import numpy # no timed import
        if recall._HASH_BACKEND!='blake3-256' or not Path(recall.__file__).resolve().is_relative_to(ROOT) or not Path(retriever.__file__).resolve().is_relative_to(ROOT.parent/'MIND'):
            raise RuntimeError('backend or isolated source mismatch')
        original_guard=q.guard
        def guarded(heavy,deadline,game_names):
            original_guard(heavy,deadline,game_names)
            if shutil.disk_usage(safe).free<SPACE:
                raise RuntimeError('synthetic temp volume free space below 8 GiB')
        q.guard=guarded
        def check():guarded(True,DEADLINE,GAMES)
        check();initial_free=shutil.disk_usage(safe).free
        process=psutil.Process()
        def db_bytes(paths):
            return sum(p.stat().st_size for base in paths for suffix in ('','-wal','-shm') if (p:=Path(str(base)+suffix)).is_file())
        def private_sample(values):
            mem=getattr(process.memory_info(),'private',None)
            if mem is not None:values.append(mem)
        def backup(src,dst):
            last=time.monotonic()
            def progress(status,remaining,total):
                nonlocal last
                if time.monotonic()-last>1.5:
                    check();last=time.monotonic()
            with contextlib.closing(sqlite3.connect(src)) as a,contextlib.closing(sqlite3.connect(dst)) as b:
                a.backup(b,pages=512,progress=progress,sleep=.05)
            check()
        with bench.world() as original:
            anchors,rows=q.corpus(ROWS)
            def guarded_rows():
                for i,row in enumerate(rows):
                    if i%250==0:check()
                    if i and i%10000==0:print(f'generated {i}/{ROWS} synthetic embeddings',file=sys.stderr,flush=True)
                    yield row
            start=time.perf_counter();original.remember(guarded_rows());build_ms=(time.perf_counter()-start)*1000
            original.change('INSERT INTO associations (memory_id_a,memory_id_b,strength) VALUES (?,?,?)', [(1,ROWS-1,.8),(2,ROWS-2,.7)])
            baseline=Path(tempfile.mkdtemp(prefix='baseline-'))
            # Preserve a clean synthetic SQLite snapshot before either arm's accesses or mutations.
            start=time.perf_counter()
            backup(original.mind,baseline/'mind.db');backup(original.own,baseline/'own.db')
            backup_ms=(time.perf_counter()-start)*1000
            baseline_bytes=db_bytes((baseline/'mind.db',baseline/'own.db'))
            current_bytes=db_bytes((original.mind,original.own))
            check();print(f'baseline SQLite copy verified, bytes={baseline_bytes}',file=sys.stderr,flush=True)
            start=time.perf_counter();known,scored=q.reference(original,[anchors[i] for i in DESIRED],ROWS,retriever,DEADLINE,True,GAMES);oracle_ms=(time.perf_counter()-start)*1000
            oracle=dict(zip(DESIRED,known));sequence=list(DESIRED);random.Random(99173).shuffle(sequence)
            print(f'oracle scored {scored} exact vector-anchor pairs',file=sys.stderr,flush=True)
            def arm(w,cap):
                timings=[];answers=[];samples=[];disk=[]
                recall.forget();recall._check_version(retriever)
                def ask(index,tag,/,instrumented=False,before_take=None,expected=None,forbidden=(),compare_oracle=False):
                    check();tracker=q.Phases()
                    ctx=q.instrument(tracker,recall,retriever,bridge,erasure,corrections,owner_updates,before_take) if instrumented else contextlib.nullcontext()
                    captured=[];original_search=w.bridge.retrieve_for_context
                    def capture(*args,**kwargs):
                        result=original_search(*args,**kwargs)
                        captured.extend((row['id'],row['_score'],bool(row.get('_via_association'))) for row in result)
                        return result
                    with patch.object(w.bridge,'retrieve_for_context',capture),ctx:
                        start=time.perf_counter_ns();found=w.search('synthetic anchor question',anchors[index],8);elapsed=(time.perf_counter_ns()-start)/1e6
                    if [x[0] for x in captured]!=found:raise AssertionError('captured IDs differ')
                    expected=index+1 if expected is None else expected
                    if expected not in found or set(forbidden)&set(found):raise AssertionError(f'quality/exposure failure in {tag}')
                    if compare_oracle and captured!=oracle[index]:raise AssertionError(f'exact authoritative oracle differs in {tag}')
                    rec=tracker.record()
                    if instrumented and not rec.get('read',{}).get('calls'):raise AssertionError('optimized recall was not exercised')
                    private_sample(samples);disk.append(db_bytes((w.mind,w.own)))
                    return captured,elapsed,rec
                with patch.object(recall,'KEEP_BYTES',cap):
                    private_sample(samples)
                    cold_answer,cold,_=ask(0,'numeric cold after oracle',compare_oracle=True)
                    if ROWS-1 not in [id for id,_,_ in cold_answer]:raise AssertionError('expected association missing')
                    for i,index in enumerate(sequence,1):
                        found,elapsed,_=ask(index,'warm',compare_oracle=True);timings.append(elapsed);answers.append(found)
                        print(f'cap={cap}: usable exact warm controls {i}/5',file=sys.stderr,flush=True)
                    cache=recall._kept
                    cached_rows=len(cache.prints) if cache else 0
                    cache_bytes=cache.matrix.nbytes if cache else 0
                    expected_kept=min(ROWS,cap//(q.DIMS*4))
                    if cached_rows!=expected_kept or cache_bytes!=cached_rows*q.DIMS*4:raise AssertionError('numeric cap mismatch')
                    warm_private=max(samples) if samples else None
                    warm_disk=max(disk) if disk else None
                    # Drop the local cache reference so forget during erase releases it.
                    del cache
                    changed=[]
                    def mutate():
                        if not changed:
                            changed.append(True)
                            w.change('UPDATE memory_embeddings SET embedding=? WHERE memory_id=?',[(json.dumps(anchors[0]),ROWS)])
                            w.change("UPDATE memories SET status='ARCHIVED' WHERE id=?",[(1,)])
                    _,_,mutation=ask(0,'mutation',instrumented=True,before_take=mutate,expected=ROWS,forbidden=(1,))
                    if mutation['take']['calls']<2:raise AssertionError('mutation did not retry')
                    check();result=w.erasure.start('synthetic stress erase',[ROWS]);check()
                    if result.status not in ('done','unclean'):raise AssertionError('erasure did not finish')
                    w.restart()
                    expected=next(id for id,_,_ in oracle[0] if id not in (1,ROWS))
                    ask(0,'after erasure/restart',instrumented=True,expected=expected,forbidden=(1,ROWS))
                    before_correction,_,_=ask(2,'before correction')
                    expected=next(id for id,_,_ in before_correction if id not in (1,3,ROWS))
                    check();w.book.add('synthetic recall fixture 3','synthetic corrected replacement');w.bridge.apply_corrections();check()
                    ask(2,'after correction',instrumented=True,expected=expected,forbidden=(1,3,ROWS))
                    return {'cap_bytes':cap,'rows':ROWS,'warm_queries':len(timings),'warm_ms':timings,'warm_median_ms':statistics.median(timings),'warm_min_ms':min(timings),'warm_sample_max_ms':max(timings),
                            'numeric_cold_after_oracle_ms':cold,'cached_rows_before_gates':cached_rows,'numeric_cache_bytes_before_gates':cache_bytes,
                            'unretained_row_count':ROWS-cached_rows,'private_bytes_sampled_warm_max':warm_private,'private_bytes_sampled_all_max':max(samples) if samples else None,
                            'working_db_bytes_sampled_warm_max':warm_disk,'working_db_bytes_sampled_all_max':max(disk) if disk else None,
                            'oracle_exact_matches':len(answers),'answers':answers,'mutation_take_calls':mutation['take']['calls'],'erase_status':result.status,
                            'erasure_restart':True,'correction':True,'offline_guard_attempts':len(violations)}
            fields={'rows':ROWS,'anchors':DESIRED,'query_sequence':sequence,'oracle_exact_scores':scored,
                    'build_ms':build_ms,'baseline_copy_ms':backup_ms,'oracle_ms':oracle_ms,'baseline_db_bytes':baseline_bytes,
                    'working_db_bytes_before_arms':current_bytes,'initial_temp_free_bytes':initial_free,
                    'source_sha256':{k:hashlib.sha256(Path(p).read_bytes()).hexdigest() for k,p in (('recall',recall.__file__),('retriever',retriever.__file__),('bridge',bridge.__file__),('erasure',erasure.__file__),('stress',__file__))}}
            completed=[]
            try:
                first=arm(original,CAPS[0]);completed.append(first)
                if violations:raise RuntimeError('audit refused operation')
                print(json.dumps({'completed_arm':first,**fields},separators=(',',':')),flush=True)
                # No repeated corpus build. Start second arm only with enough time,
                # free space and current guard, using the pristine synthetic copy.
                check()
                if DEADLINE-time.monotonic()<150:
                    print(json.dumps({'complete_both':False,'reason':'insufficient remaining time for second cap safely','completed_caps':[CAPS[0]],**fields}),flush=True)
                    return 2
                recall.forget()
                clone=bench.World(str(baseline))
                second=arm(clone,CAPS[1]);completed.append(second)
                if first['answers']!=second['answers'] or violations:raise AssertionError('matched exact arrays/audit differ')
                print(json.dumps({'completed_arm':second,**fields},separators=(',',':')),flush=True)
                print(json.dumps({'complete_both':True,'exact_cross_cap_parity':True,'completed_caps':list(CAPS),
                                  'elapsed_seconds':455-(DEADLINE-time.monotonic()),**fields}),flush=True)
                return 0
            except (RuntimeError,TimeoutError,AssertionError,OSError) as exc:
                print(json.dumps({'complete_both':False,'completed_caps':[x['cap_bytes'] for x in completed],
                                  'reason':str(exc),'audit_attempts':len(violations),**fields}),flush=True)
                return 2
            finally:
                recall.forget()

if __name__=='__main__':
    raise SystemExit(main())