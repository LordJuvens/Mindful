"""Synthetic exact-cache scale tests. No MIND modules, live storage or model."""
import json
import math
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np
from mindful.memory import recall


class FakeRetriever:
    QUERY_TYPES = {'GENERAL'}

    @staticmethod
    def _apply_weight(raw, about, query_type):
        return raw

    @staticmethod
    def cosine_similarity(question, vector):
        return min(1.0, max(0.0, sum(a*b for a,b in zip(question, vector))))


def vector(i, size=384):
    # Distinct text, bounded numbers, close ties resolvable in float64.
    v = [0.0] * size
    v[0] = (i+1) / 10000.0
    v[(i % (size-1))+1] = 0.3
    return v


class ScaleCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / 'synthetic.db')
        with closing(sqlite3.connect(self.path)) as c, c:
            c.executescript('''CREATE TABLE memories(id INTEGER PRIMARY KEY,type TEXT,source TEXT,created_at TEXT,status TEXT,content TEXT);CREATE TABLE memory_embeddings(memory_id INTEGER PRIMARY KEY,embedding TEXT);''')
            c.executemany("INSERT INTO memories VALUES(?, 'EPISODIC', 'USER_STATED', 'same', 'ACTIVE', ?)", [(i, f'synthetic {i}') for i in range(1,81)])
            c.executemany('INSERT INTO memory_embeddings VALUES(?,?)', [(i,json.dumps(vector(i))) for i in range(1,81)])
        recall.forget()
        self.addCleanup(recall.forget)
        self.question = [1.0] + [0.0]*383

    def read(self, path=None):
        with closing(sqlite3.connect(path or self.path)) as c, c:
            c.execute('BEGIN')
            rows, low, high = recall._read(np, c, np.array(self.question))
            best = recall._best(np, c, FakeRetriever(), rows, low, high, self.question, 'GENERAL', 5) if rows else []
            return rows, [(score, number) for score, number, _ in best]

    def change(self, sql, args=()):
        with closing(sqlite3.connect(self.path)) as c, c:
            c.execute(sql,args)

    def test_numeric_cap_and_actual_allocation(self):
        self.assertEqual(recall.KEEP_BYTES, 48*1024*1024)
        self.assertGreaterEqual(recall.KEEP_BYTES//(384*4), 25000)
        self.read()
        self.assertEqual(recall._kept.matrix.nbytes, 80*384*4)
        self.assertIsNone(recall._kept.matrix.base)
        before=recall._kept
        with patch.object(recall,'_decode',side_effect=AssertionError('unexpected decode')):
            self.read()
        self.assertIs(recall._kept,before)

    def test_cross_capacity_keeps_exact_order_and_scores(self):
        with patch.object(recall, 'KEEP_BYTES', 20*384*4), patch.object(recall,'BLOCK',7):
            _, old = self.read()
            self.assertEqual(recall._kept.matrix.nbytes,20*384*4)
            with patch.object(recall,'_decode',wraps=recall._decode) as low:
                self.assertEqual(self.read()[1],old)
                self.assertEqual(low.call_count,60)
        with patch.object(recall,'KEEP_BYTES', 100*384*4):
            self.assertEqual(self.read()[1],old)
            self.assertEqual(recall._kept.matrix.nbytes,80*384*4)
            with patch.object(recall,'_decode',side_effect=AssertionError('unexpected decode')):
                self.assertEqual(self.read()[1],old)
        # Cap can decrease as well; the backing allocation is released.
        with patch.object(recall,'KEEP_BYTES',20*384*4), patch.object(recall,'BLOCK',7):
            self.assertEqual(self.read()[1],old)
            self.assertEqual(recall._kept.matrix.nbytes,20*384*4)
            self.assertIsNone(recall._kept.matrix.base)

    def test_external_same_id_and_timestamp_mutation_and_rollback(self):
        self.read()
        self.change('UPDATE memory_embeddings SET embedding=? WHERE memory_id=1',(json.dumps(self.question),))
        self.assertEqual(self.read()[1][0],(1.0,1))
        with closing(sqlite3.connect(self.path)) as c:
            c.execute('UPDATE memory_embeddings SET embedding=? WHERE memory_id=2',(json.dumps(self.question),))
            c.rollback()
        self.assertEqual(self.read()[1][0],(1.0,1))
        self.assertNotIn((1.0,2),self.read()[1])

    def test_archive_delete_and_restored_same_id_rechecked(self):
        self.read()
        self.change("UPDATE memories SET status='ARCHIVED' WHERE id=80")
        self.assertNotIn(80,[i for i,_ in self.read()[0]])
        self.change('DELETE FROM memory_embeddings WHERE memory_id=79')
        self.assertNotIn(79,[i for i,_ in self.read()[0]])
        recall.forget()
        self.assertIsNone(recall._kept)
        self.change('INSERT INTO memory_embeddings VALUES(79,?)',(json.dumps(self.question),))
        self.assertEqual(self.read()[1][0],(1.0,79))
        self.assertNotIn(80,[i for i,_ in self.read()[0]])

    def test_replaced_db_same_id_and_time_does_not_reuse_stale_vector(self):
        self.read()
        other=str(Path(self.tmp.name)/'replacement.db')
        with closing(sqlite3.connect(self.path)) as src, closing(sqlite3.connect(other)) as dst:
            src.backup(dst)
            dst.execute('UPDATE memory_embeddings SET embedding=? WHERE memory_id=1',(json.dumps(self.question),))
            dst.commit()
        Path(other).replace(self.path)
        self.assertEqual(self.read()[1][0],(1.0,1))

    def test_parallel_old_snapshot_cannot_repopulate_after_forget(self):
        started,resume=threading.Event(),threading.Event()
        errors=[]
        decode=recall._decode
        def pause(*args):
            started.set()
            if not resume.wait(5):
                raise TimeoutError('test did not release')
            return decode(*args)
        def execute():
            try:
                self.read()
            except BaseException as e:
                errors.append(e)
        with patch.object(recall,'_decode',pause):
            worker=threading.Thread(target=execute)
            worker.start()
            try:
                self.assertTrue(started.wait(5))
                recall.forget()
            finally:
                resume.set()
                worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors,[])
        self.assertIsNone(recall._kept)

    def test_no_full_json_shortcut_and_malformed_rows_remain_excluded(self):
        self.read()
        self.change("UPDATE memory_embeddings SET embedding='malformed' WHERE memory_id=80")
        with patch.object(recall,'_print',wraps=recall._print) as hashed:
            rows,best=self.read()
            self.assertGreaterEqual(hashed.call_count,80)
        self.assertNotIn(80,[i for i,_ in rows])
        self.assertEqual(recall._kept.matrix.nbytes,79*384*4)

if __name__ == '__main__':
    unittest.main()