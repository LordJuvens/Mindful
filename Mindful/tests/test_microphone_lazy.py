"""Synthetic-only microphone capability tests: no actual audio, model or listener."""
import builtins
import importlib
import queue
import types
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from mindful.audio.microphone import Microphone


@contextmanager
def fake_optional_imports(**modules):
    """Never load an optional/audio/ML module. Explicit fakes only."""
    real= builtins.__import__
    seen=[]
    watched={'numpy','sounddevice','faster_whisper','pynput','torch','transformers','ctranslate2','sentence_transformers'}
    def intercept(name,*args,**kwargs):
        top=name.split('.')[0]
        if top in watched:
            seen.append(top)
            if top not in modules:
                raise AssertionError(f'unexpected optional import {top}')
            value=modules[top]
            if isinstance(value,BaseException):
                raise value
            return value
        return real(name,*args,**kwargs)
    with patch('builtins.__import__',side_effect=intercept):
        yield seen


def mic():
    return Microphone(event_queue=queue.Queue(), model_size='synthetic-not-a-model',device='cpu',hotkey='<ctrl_r>')


class LazyMicTests(unittest.TestCase):
    def test_module_bootstrap_itself_never_imports_optional_runtime(self):
        # Execute a fresh copy of the exact source under the import guard,
        # not just the already-imported class. No application or .env is loaded.
        spec=importlib.util.spec_from_file_location('synthetic_mic_bootstrap',Path(__file__).resolve().parents[1]/'mindful'/'audio'/'microphone.py')
        module=importlib.util.module_from_spec(spec)
        with fake_optional_imports() as seen,patch.object(importlib.util,'find_spec',return_value=object()),patch('threading.Thread') as thread:
            spec.loader.exec_module(module)
            helper=module.Microphone(event_queue=queue.Queue(),model_size='synthetic-not-a-model')
            caps=helper.capabilities()
        self.assertEqual(seen,[]);thread.assert_not_called()
        self.assertTrue(caps['whisper']);self.assertFalse(caps['recording'])
        self.assertIsNone(helper._model);self.assertIsNone(helper._stream)

    def test_startup_capabilities_no_native_import_capture_or_thread(self):
        with fake_optional_imports() as seen,patch.object(importlib.util,'find_spec',return_value=object()) as spec,patch('mindful.audio.microphone.threading.Thread') as thread:
            helper=mic()
            caps=helper.capabilities()
            again=helper.capabilities()
        self.assertEqual(seen,[])
        self.assertEqual(caps,again)
        self.assertTrue(all(caps[name] for name in ('sounddevice','whisper','pynput')))
        self.assertEqual(caps['dependency_status'],dict.fromkeys(('sounddevice','whisper','pynput'),'present_unverified'))
        self.assertEqual([x.args[0] for x in spec.call_args_list],['sounddevice','faster_whisper','pynput']*2)
        self.assertFalse(caps['recording']);self.assertFalse(caps['hotkey_installed'])
        self.assertIsNone(helper._model);self.assertIsNone(helper._stream);thread.assert_not_called()
        self.assertTrue(helper._event_queue.empty())

    def test_missing_and_failed_probe_report_false_without_import(self):
        def spec(name):
            if name=='sounddevice':return None
            if name=='faster_whisper':raise ImportError('synthetic bad spec')
            return object()
        with fake_optional_imports() as seen,patch.object(importlib.util,'find_spec',side_effect=spec):
            caps=mic().capabilities()
        self.assertFalse(caps['sounddevice']);self.assertFalse(caps['whisper']);self.assertTrue(caps['pynput'])
        self.assertEqual(caps['dependency_status'],{'sounddevice':'missing','whisper':'missing','pynput':'present_unverified'})
        self.assertEqual(seen,[])

    def test_startup_hotkey_imports_only_pynput_and_does_not_capture(self):
        listener=Mock();keyboard=types.SimpleNamespace(GlobalHotKeys=Mock(return_value=listener))
        with fake_optional_imports(pynput=types.SimpleNamespace(keyboard=keyboard)) as seen,patch.object(importlib.util,'find_spec',return_value=object()),patch('mindful.audio.microphone.threading.Thread') as thread:
            helper=mic();caps=helper.capabilities()
            if caps['pynput']:
                self.assertTrue(helper.install_hotkey())
            after=helper.capabilities()
        self.assertEqual(seen,['pynput']);thread.assert_not_called()
        listener.start.assert_called_once_with();self.assertEqual(listener.daemon,True)
        self.assertEqual(after['dependency_status']['pynput'],'import_verified')
        self.assertTrue(after['hotkey_installed']);self.assertFalse(after['recording'])
        self.assertIsNone(helper._stream);self.assertIsNone(helper._model)
        self.assertTrue(helper._event_queue.empty())
        helper.shutdown();listener.stop.assert_called_once_with()

    def test_hotkey_import_failure_updates_capability(self):
        helper=mic()
        with fake_optional_imports(pynput=ImportError('synthetic keyboard failure')) as seen,patch.object(importlib.util,'find_spec',return_value=object()):
            self.assertTrue(helper.capabilities()['pynput'])
            self.assertFalse(helper.install_hotkey())
            after=helper.capabilities()
        self.assertEqual(seen,['pynput']);self.assertFalse(after['pynput'])
        self.assertEqual(after['dependency_status']['pynput'],'import_failed')
        self.assertFalse(after['hotkey_installed']);self.assertFalse(after['recording'])

    def test_deliberate_record_failure_and_retry_updates_status(self):
        helper=mic();numpy=types.SimpleNamespace();stream=Mock()
        with fake_optional_imports(numpy=numpy,sounddevice=OSError('synthetic broken DLL')) as seen,patch.object(importlib.util,'find_spec',return_value=object()):
            self.assertTrue(helper.capabilities()['sounddevice'])
            self.assertFalse(helper.start_recording())
            after=helper.capabilities()
        self.assertEqual(seen,['numpy','sounddevice']);self.assertFalse(after['sounddevice'])
        self.assertEqual(after['dependency_status']['sounddevice'],'import_failed')
        self.assertIn('synthetic broken DLL',after['last_error']);self.assertFalse(after['recording'])
        with fake_optional_imports(numpy=numpy,sounddevice=types.SimpleNamespace(InputStream=Mock(return_value=stream))) as seen,patch.object(importlib.util,'find_spec',return_value=object()),patch('mindful.audio.microphone.threading.Thread') as thread:
            self.assertTrue(helper.start_recording())
            after=helper.capabilities()
            helper.stop_recording() # no frames, no actual transcription
        self.assertEqual(seen,['numpy','sounddevice']);self.assertTrue(after['sounddevice'])
        self.assertEqual(after['dependency_status']['sounddevice'],'import_verified')
        self.assertIsNone(after['last_error']);stream.start.assert_called_once_with()
        stream.stop.assert_called_once_with();stream.close.assert_called_once_with();thread.assert_not_called()
        self.assertEqual([helper._event_queue.get_nowait()['type'] for _ in range(2)],['RECORDING_START','RECORDING_STOP'])

    def test_native_device_failure_distinct_from_library_import(self):
        helper=mic();sd=types.SimpleNamespace(InputStream=Mock(side_effect=RuntimeError('Error opening InputStream')))
        with fake_optional_imports(numpy=types.SimpleNamespace(),sounddevice=sd),patch.object(importlib.util,'find_spec',return_value=object()):
            self.assertFalse(helper.start_recording());caps=helper.capabilities()
        self.assertTrue(caps['sounddevice']);self.assertEqual(caps['dependency_status']['sounddevice'],'import_verified')
        self.assertIn('Could not open microphone',caps['last_error']);self.assertFalse(caps['recording'])
        self.assertTrue(helper._event_queue.empty())

    def test_whisper_import_failure_and_retry_only_on_deliberate_load(self):
        helper=mic()
        with fake_optional_imports(faster_whisper=OSError('synthetic missing runtime')) as seen,patch.object(importlib.util,'find_spec',return_value=object()):
            self.assertTrue(helper.capabilities()['whisper'])
            self.assertIsNone(helper._load_model());caps=helper.capabilities()
        self.assertEqual(seen,['faster_whisper']);self.assertEqual(caps['dependency_status']['whisper'],'import_failed')
        self.assertFalse(caps['whisper']);self.assertIn('synthetic missing runtime',caps['last_error'])
        fake_model=Mock();whisper=types.SimpleNamespace(WhisperModel=Mock(return_value=fake_model))
        with fake_optional_imports(faster_whisper=whisper) as seen,patch.object(importlib.util,'find_spec',return_value=object()):
            self.assertIs(helper._load_model(),fake_model);self.assertIs(helper._load_model(),fake_model)
            caps=helper.capabilities()
        self.assertEqual(seen,['faster_whisper']);self.assertTrue(caps['whisper'])
        self.assertEqual(caps['dependency_status']['whisper'],'import_verified');whisper.WhisperModel.assert_called_once()

    def test_whisper_model_failure_sets_diagnostic_without_claiming_import_failure(self):
        helper=mic();whisper=types.SimpleNamespace(WhisperModel=Mock(side_effect=RuntimeError('synthetic no model')))
        with fake_optional_imports(faster_whisper=whisper),patch.object(importlib.util,'find_spec',return_value=object()):
            self.assertIsNone(helper._load_model());caps=helper.capabilities()
        self.assertEqual(caps['dependency_status']['whisper'],'import_verified');self.assertTrue(caps['whisper'])
        self.assertIn('synthetic no model',caps['last_error']);self.assertIsNone(helper._model)

    def test_transcription_failure_is_reported_without_real_audio_or_model(self):
        helper=mic();fake_audio=Mock();numpy=types.SimpleNamespace(concatenate=Mock(return_value=fake_audio))
        fake_model=Mock();fake_model.transcribe.side_effect=RuntimeError('synthetic decode failure')
        with fake_optional_imports(numpy=numpy) as seen,patch.object(helper,'_load_model',return_value=fake_model),patch.object(importlib.util,'find_spec',return_value=object()):
            helper._transcribe_frames([object()]);caps=helper.capabilities()
        self.assertEqual(seen,['numpy']);self.assertIn('synthetic decode failure',caps['last_error'])
        self.assertTrue(helper._event_queue.empty())

if __name__=='__main__':
    unittest.main()