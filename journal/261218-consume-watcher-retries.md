# The consume watcher retries a stale NFS handle

> Purpose: record why a scan sat unfiled in the consume folder for hours, and
> why the fix is a retry inside the watcher.

A scan dropped into the consume folder on 2026-12-18 was not filed. The folder
had not moved, and the worker could see and read the file. Nothing was
watching the folder.

## 1. What happened

- The NAS rebooted around 23:15 CET on 2026-12-15. The consume folder is an
  NFS export of that NAS, mounted into the worker at `/consume`.
- At 23:22 CET the watcher's poll hit `Stale file handle (os error 116)`.
  watchfiles raised it wrapped in an `ExceptionGroup`. The watcher task ended,
  and the worker logged `consume watcher crashed`.
- By design, the worker carries on when the watcher ends. The container
  stayed Up, uploads and mail were still processed, and the only trace was
  that one log line.
- The mount recovered by itself, and the running worker could list and read
  `/consume` again. A restart on 2026-12-18 at 14:20 CET filed the waiting
  scan within three seconds.

This is the second symptom of the NAS reboot problem. The first, in July, was
`/api/documents` returning 500 on stale thumbnail paths.

## 2. Decisions

- **Retry in the watcher, not a restart of the worker.** The mount came back
  without help, so a new watch from the same process is enough. Making the
  worker exit when the watcher dies would also have worked under Docker's
  restart policy, but it would interrupt running jobs on every NFS blip.
- **Every retry starts with a sweep.** A file that arrived while the watch
  was down produces no event, so only the sweep can find it.
- **Pause 5 s, doubling to 60 s.** The mount can stay stale for as long as
  the NAS dataset stays locked, which can be hours. A one-minute poll is
  cheap, and once the NAS is back a scan waits at most about a minute.
- **One traceback per incident.** The first failure logs at ERROR with its
  traceback. Later failures in a row log one WARNING line each, so a long
  outage does not fill the logs. A watch that ran 60 seconds or more before
  failing counts as a new incident.
- **A missing household still stops the watcher.** That is configuration, and
  retrying cannot fix it.

## 3. Verification

- Three new tests in `tests/test_consume.py`:
  - a scan that lands as the watch dies (with the same `ExceptionGroup` shape
    as production) is filed by the retry's sweep, and a later drop is picked
    up by events;
  - a run of failures logs one traceback, and stopping during a pause ends
    the run at once;
  - a watch that ran a while before failing starts again from the short pause.
- The first two fail when the retry is replaced by a re-raise.
