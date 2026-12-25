# Passive app sampler

`tools/passive_app_sample.py` watches the memory and processor use of one running Mindful for 24 to 60 seconds, while the PC is used as normal. It only looks: it starts, stops and changes nothing, and nothing in Mindful uses it.

**Status:** written, not yet run on a real PC. The tests use made-up processes and a made-up clock.

## Use

1. Start Mindful as usual. In Task Manager, open *Details*, show the column *Command line*, and find `.venv\Scripts\python.exe app.py`. Note its PID. There is a second `python.exe` below it (the app itself); the sampler needs the first one, the launcher.
2. Get its exact start time (replace 1234):

   ```
   .venv\Scripts\python.exe -B -c "import psutil; print(repr(psutil.Process(1234).create_time()))"
   ```
3. Watch it. Every option is needed, and there are no defaults:

   ```
   .venv\Scripts\python.exe -B tools/passive_app_sample.py --live --pid 1234 --created 1700000000.1234567 --source-root "D:\path\to\Mindful" --seconds 48
   ```

`--seconds` is an even number from 24 to 60, with a look every 2 seconds. The report is printed once, at the end. Nothing is saved.

| Exit code | Meaning |
|---|---|
| 0 | Complete. This says the figures can be used, **not** that they are low enough. |
| 1 | Incomplete, or stopped with Ctrl+C. Do not use the figures as a result. |
| 2 | Refused, or an option was wrong. No use was measured. |

## Is it the right process?

All of this must be certain, or it refuses:

- the start time is exactly the given one, so a process number that was used again does not pass;
- the program is `python.exe` or `pythonw.exe` in the `.venv\Scripts` of the given folder;
- its command line runs that folder's `app.py`, with no other arguments;
- exactly one Python child also runs that same `app.py`, seen from its own working folder. On Windows the `.venv` Python is only a launcher, and its child is the app.

That child must be in every look. If it ends or is replaced, the run stops as incomplete. The start time of a process is checked just before and just after anything else about it is read. If it differs, the value is dropped.

It checks this folder and this command, not what is inside `app.py`.

## What it reads

- From Windows, a table of all process numbers with their parents' numbers. Windows offers no list of only one process's children. It holds no names, and no process outside the app's tree is opened, except the one you chose by number, to check it.
- From the app's own processes: start time, program name, private memory and processor time. Command lines and working folders only of the launcher and its Python children, at the start.
- Of Ollama processes in the tree: only start time and name, to leave them and everything below them out.

No window titles, files, screen, network, graphics card, model or Mindful data. The report holds no process numbers, names, paths or commands.

## The figures

- **Private memory:** the sum over the app's processes, in MB (1,000,000 bytes) and MiB. If it is missing, the look is dropped. The working set never stands in for it.
- **Processor:** percent of the whole PC, over all logical processors, only between two looks at exactly the same processes.
- **Kinds:** `python`, `webview` (WebView2) and `other` (any other helper below the app).
- The maxima are the highest *seen* at a look. A short peak between looks is missed.

A run is **incomplete** if a process started or ended, something could not be read, a look was late or slow, the readings contradict each other, the tree was unclear, or a look found no WebView2 process below the app itself (one beside it, below the launcher, does not count; the app's window would be missing from the figures). WebView2 can start and end processes by itself, so some honest runs will be incomplete. Run it again.

## Limits

- It cannot tell whether the pet was idle, talking or thinking. Note that yourself, and compare only runs of the same kind.
- Unseen: a process that starts and ends between two looks, and one whose parent ended before the run.
- Work that Mindful causes elsewhere is not counted, such as Ollama, the graphics card and Windows itself.
- A program that Mindful opened and that still runs below it counts as `other`.
- The sampler's own use is not in the figures, but it does use a little of the same PC.
- A single reading that hangs in Windows cannot be cut short. Stop it with Ctrl+C.
- One internal psutil function (`_ppid_map`) is used, so that the table is read twice per look and not once per process. If a new psutil lacks it, the sampler refuses.

## Tests

```
.venv\Scripts\python.exe -B -m pytest tests/test_passive_app_sample.py -p no:cacheprovider
```
