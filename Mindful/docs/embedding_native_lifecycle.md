# Native synthetic embedding lifecycle qualification

This standalone Windows test checks the actual owned subprocess, private pipe transport, warm reuse, watcher, natural idle shutdown, timeout, invalidation, and quarantine. It uses a deterministic 384-dimensional unit vector fixture with a touched 16 MiB allocation. It does not import an embedding model, access a cache or parity marker, open a database, make a network request, or start Mindful. It is not proof of actual model memory release, full-app resource consumption, historical vector compatibility, or retrieval quality. It does not enable the optional worker or change fallback policy.

Run only from an isolated public-source checkout, when not gaming and the system has spare CPU and at least 4 GiB free RAM. Prefer a guarded low-priority terminal runner that aborts on sustained CPU load, insufficient RAM, or a watched game. The worker launcher itself uses below-normal priority and no visible window. The full model-free suite is explicitly opt-in and should run in a fresh Python interpreter, not as part of routine pytest discovery. On Windows PowerShell, from the Mindful subdirectory:

```powershell
$env:MINDFUL_TEST_NATIVE_LIFECYCLE = '1'
$env:MINDFUL_TEST_REAL_TTL = '1'  # optional, adds the actual 60-second idle policy check
python -I -B tests/test_embedding_lifecycle.py
Remove-Item Env:MINDFUL_TEST_REAL_TTL
Remove-Item Env:MINDFUL_TEST_NATIVE_LIFECYCLE
```

Without the first opt-in, all six standalone tests skip. With only the first, the 60-second check skips. No actual model call is made even when both are set. The optional long test records only synthetic aggregate elapsed time, private process memory, and native cleanup/model-import indicators. Treat successful native termination as evidence of owned process cleanup, not a claim about a real model's memory or the application's running footprint.
