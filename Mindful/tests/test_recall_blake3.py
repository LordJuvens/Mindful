"""Optional backend selector tests; actual recall parity is checked separately."""
import hashlib
import os
import types
import unittest
from unittest.mock import Mock, patch

from mindful.memory import recall

EMPTY=bytes.fromhex('af1349b9f5f9a1a6a0404dea36dcc9499bcb25c9adc112b7cc9a93cae41f3262')
ZERO=bytes.fromhex('2d3adedff11b61f14c886e35afa036736dcd87a74d27b5c1510225d0f592e213')


class BackendTests(unittest.TestCase):
    def test_default_does_not_import_optional_native_package(self):
        with patch.dict(os.environ, {'MINDFUL_RECALL_BLAKE3':'0'}), patch.object(recall.importlib,'import_module',side_effect=AssertionError('unexpected import')) as imported:
            name,fn=recall._choose_hash()
        self.assertEqual(name,'blake2b-128')
        self.assertEqual(fn(b'synthetic'),hashlib.blake2b(b'synthetic',digest_size=16).digest())
        imported.assert_not_called()

    def test_missing_and_broken_import_fallback(self):
        for exc in (ModuleNotFoundError('missing'),OSError('incompatible binary'),ImportError('missing DLL')):
            with self.subTest(exc=type(exc)),patch.dict(os.environ,{'MINDFUL_RECALL_BLAKE3':'1'}),patch.object(recall.importlib,'import_module',side_effect=exc):
                self.assertEqual(recall._choose_hash()[0],'blake2b-128')

    def test_unpinned_version_fallback_before_call(self):
        fake=types.SimpleNamespace(__version__='1.0.13',blake3=Mock(side_effect=AssertionError('must not hash')))
        with patch.dict(os.environ,{'MINDFUL_RECALL_BLAKE3':'1'}), patch.object(recall.importlib,'import_module',return_value=fake):
            self.assertEqual(recall._choose_hash()[0],'blake2b-128')
        fake.blake3.assert_not_called()

    def test_bad_known_vector_and_selftest_exception_fallback(self):
        for output in (b'\x00'*32,RuntimeError('native self-test failure')):
            def digest(**kwargs):
                if isinstance(output,Exception):
                    raise output
                return output
            fake=types.SimpleNamespace(__version__='1.0.12',blake3=lambda *a,**kw:types.SimpleNamespace(digest=digest))
            with self.subTest(output=output),patch.dict(os.environ,{'MINDFUL_RECALL_BLAKE3':'1'}),patch.object(recall.importlib,'import_module',return_value=fake):
                self.assertEqual(recall._choose_hash()[0],'blake2b-128')

    def test_both_known_vectors_checked_and_single_thread_full_digest(self):
        calls=[]
        def construct(text,*,max_threads):
            self.assertEqual(max_threads,1)
            def digest(*,length):
                self.assertEqual(length,32)
                calls.append(text)
                return {b'':EMPTY,b'\x00':ZERO}.get(text,b'R'*32)
            return types.SimpleNamespace(digest=digest)
        fake=types.SimpleNamespace(__version__='1.0.12',blake3=construct)
        with patch.dict(os.environ,{'MINDFUL_RECALL_BLAKE3':'1'}),patch.object(recall.importlib,'import_module',return_value=fake):
            name,fn=recall._choose_hash()
            self.assertEqual(name,'blake3-256')
            self.assertEqual(fn(b'synthetic'),b'R'*32)
        self.assertEqual(calls,[b'',b'\x00',b'synthetic'])
        # Even if the first vector matches, the second failure prevents selection.
        fake.blake3=lambda text,**kw:types.SimpleNamespace(digest=lambda **kw:EMPTY)
        with patch.dict(os.environ,{'MINDFUL_RECALL_BLAKE3':'1'}),patch.object(recall.importlib,'import_module',return_value=fake):
            self.assertEqual(recall._choose_hash()[0],'blake2b-128')

    def test_actual_process_mode_and_mutation(self):
        expected=os.environ.get('MINDFUL_EXPECT_HASH_BACKEND','blake2b-128')
        self.assertEqual(recall._HASH_BACKEND,expected)
        if expected=='blake3-256':
            self.assertEqual(recall._print(b''),EMPTY)
            self.assertEqual(recall._print(b'\x00'),ZERO)
            self.assertEqual(len(recall._print(b'synthetic')),32)
        else:
            self.assertEqual(recall._print(b'synthetic'),hashlib.blake2b(b'synthetic',digest_size=16).digest())
        self.assertEqual(recall._print(b'[1.0,0.0]'),recall._print(b'[1.0,0.0]'))
        self.assertNotEqual(recall._print(b'[1.0,0.0]'),recall._print(b'[1.0,0.0] '))

    def test_mode_is_fixed_even_if_environment_changes(self):
        before=recall._print(b'fixed synthetic')
        with patch.dict(os.environ,{'MINDFUL_RECALL_BLAKE3':'0' if recall._HASH_BACKEND=='blake3-256' else '1'}),patch.object(recall.importlib,'import_module',side_effect=AssertionError('no runtime import')):
            self.assertEqual(recall._print(b'fixed synthetic'),before)

    def test_runtime_hash_failure_propagates_no_per_row_fallback(self):
        chosen=recall._HASH_BACKEND
        with patch.object(recall,'_hash_bytes',side_effect=RuntimeError('synthetic failure')),patch.object(recall,'_blake2b_bytes',side_effect=AssertionError('must not switch')) as fallback:
            with self.assertRaises(RuntimeError):
                recall._print(b'failed bytes')
        fallback.assert_not_called()
        self.assertEqual(recall._HASH_BACKEND,chosen)

if __name__=='__main__':
    unittest.main()