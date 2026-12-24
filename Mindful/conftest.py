"""Loaded by pytest before any test: whatever a test opens by default is a
throwaway database, never the companion's own data/mindful.db."""
import atexit
import os
import shutil
import tempfile

_folder = tempfile.mkdtemp(prefix="mindful-tests-")
atexit.register(shutil.rmtree, _folder, ignore_errors=True)
os.environ["MINDFUL_DB_PATH"] = os.path.join(_folder, "mindful.db")
