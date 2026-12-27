# Developer notes

This is the material a contributor needs that a user installing GlassLinkXP
does not: how the repository is laid out, how to work on it without Windows
or X-Plane, what has actually been run and what has not, and where the
performance numbers came from. The root `README.md` is the user-facing doc --
install, first run, the Stream Deck profile, setting up an aircraft -- and it
is what a visitor to the repository reads, with `AIRCRAFT.md` and
`TROUBLESHOOTING.md` beside this file for the detail; `CLAUDE.md` has the fuller set of conventions
this codebase follows.

## Layout

```
src/            EVERYTHING THAT SHIPS. Zip this directory and it is what a
                user downloads; the installer copies it to %appdata%\GlassLinkXP
  install.cmd   what they double-click
  install.ps1   copies this folder into %appdata%, runs uv sync, fetches the
                OCR language data, adds the desktop shortcut, and reconciles
                a config and vocabulary kept from an older install
  pyproject.toml, uv.lock, .python-version
                the manifest -- read by `uv sync` on the user's machine at
                install time, which is why it is inside the zip
  README.md, LICENSE   a short note in the zip: run install.cmd, and where
                the real documentation is. The user-facing doc is the
                repository's root README, which is what they land on
  glasslinkxp/
    main.py       CLI: run | gui [--tray] | list-windows | manage-windows | calibrate
                       | dump-cells | dump-colors | dump-radios | bench
                       | screen-template | profiles | tune | synth | migrate-config
    gui/          the window: five pages over the same CLI (tabs.py,
                  aircraftpage.py), what is wrong and which page fixes it
                  (wizard.py), what the running daemon has said (status.py),
                  config.toml and the profiles changed in place keeping their
                  comments (configio.py, profileio.py), and the tray icon,
                  start at login and one window per session (tray.py,
                  autostart.py, instance.py) -- see docs/GUI.md
    capture.py    WGC backend (Windows) + PNG backend (offline dev/test)
    windowmgr.py  opens, sizes and places the PFD/MFD pop-outs
    monitor.py    per-display waiting/capturing state for a long-running
                  `run`: waits for X-Plane and each window, and logs the
                  state lines the GUI reads (see docs/PIPELINE.md)
    command.py    fires X-Plane commands over the web API (the pop-out commands)
    profiles.py   the profile files: default.toml and one per aircraft;
                  which profile an aircraft selects, and the order pages are
                  looked up in (no I/O beyond reading the folder)
    aircraft.py   reads the loaded aircraft over the web API and swaps every
                  pipeline onto its profile's pages, with the default ones
                  behind them, and its radio boxes, and hands the monitor
                  the titles of its windows; logs the
                  profile lines the GUI reads (see docs/PIPELINE.md)
    strip.py      strip crop, 12-cell split, per-cell preprocessing, auto-detect
    ocr.py        persistent Tesseract API, char whitelist, vocabulary snapping
    color.py      cell background -> black / white / yellow / red, + text colour
    radios.py     which row of the NAV/COM frequency boxes is selected: cyan
                  per half of a configured rectangle, decided relatively;
                  the radio datarefs and the log lines the GUI reads
    pipeline.py   frame -> cells -> change gating -> labels + colours, and
                  the radio boxes, outside the gate
    configmigrate.py  brings the files kept across an update in line with
                  this version: config.toml's settings, labels.txt, and the
                  pages this app shipped in the profiles (the migrate-config
                  subcommand, which install.ps1 runs)
    publish.py    X-Plane WebSocket and REST clients, console output
    synth.py      synthetic G1000 softkey frames for offline work
    labels.txt    the softkey vocabulary (edit this)
  xppython3/PI_GlassLinkXP.py   creates the 50 writable datarefs (24 labels +
                                24 colours + glasslinkxp/radio/com and /nav)
                                plus read-only glasslinkxp/aircraft/acf
  profiles/default.toml   the pages every aircraft falls back to
  profiles/example.toml   a commented, disabled aircraft profile to copy
  profiles/c172.toml      X-Plane's own Cessna 172 G1000: MFD page, NAV/COM boxes
  profiles/sr22.toml      the Cirrus SR22, X-Plane's own and the TorqueSim's:
                MFD pages, NAV/COM boxes. Both recorded on live displays. These
                four are the only files in profiles/ that ship
                (SHIPPED_PROFILES in tools/make_zip.py)
  scripts/install-xplane-plugin.ps1   installs XPPython3 + the dataref plugin
  glasslinkxp.cmd, glasslinkxp-gui.cmd   run any command / open the window
                                          without activating a venv
  config.example.toml   what a new config.toml is seeded from
tests/          offline tests over the whole pipeline (not shipped)
tools/make_zip.py   builds dist/glasslinkxp-<version>.zip from src/, stamping
                the version in (see Releasing)
.github/
  workflows/release.yml   publishes a release -> the zip appears on it
  ISSUE_TEMPLATE/         bug report and enhancement forms, plus
                          config.yml -- blank issues are off and it
                          points questions at Discussions instead
docs/
  PIPELINE.md       flowcharts of the daemon loop and the per-frame path
  GUI.md            how the window is put together, and what it is coupled to
  CONFIGURATION.md  every setting and why its default is what it is
                    (generated from src/glasslinkxp/gui/schema.py)
  DEVELOPER.md      this file
```

`src/` is the unit of distribution: zip it and that is what a user
downloads, with `install.cmd` at the top level. The manifest lives in it for
that reason -- `pyproject.toml`, `uv.lock` and `.python-version` are read by
`uv sync` *at install time*, on the user's machine, so they cannot sit outside
the zip. `tools/make_zip.py` builds it, and `tests/test_packaging.py` keeps
the invariant honest in both directions: everything install time needs is
inside `src/`, and nothing development-only is.

That also means the installed layout and a dev checkout are the same shape:
`src/` here is `%appdata%\GlassLinkXP` there, venv and all.

## Working on it

```
uv sync --project src --locked   # once; the venv lands in src/.venv
src/.venv/bin/python -m pytest -q          # all offline, keep them green
python -m glasslinkxp.main synth --out frames
python -m glasslinkxp.main run --once --image frames/xpdr.png --publisher console -v
python -m glasslinkxp.main gui                       # the window
```

The GUI's own tests need tkinter to import and a display to run, and those are
two different failures. With tkinter present and no display the widget tests
skip themselves and the rest still run; **without tkinter the suite does not
collect at all**, because `gui/tabs.py` imports it at module scope. If
`python -m pytest` dies during collection, check `python -c "import tkinter"`
before anything else. To run all of them here:

```
xvfb-run -a src/.venv/bin/python -m pytest -q
```

The window itself can be driven headlessly the same way: `xvfb-run -a python
-m glasslinkxp.gui`, with `PIL.ImageGrab` for screenshots. Point the frame
source at `frames/` (Settings › Advanced › Read saved frames) and every page
works with no X-Plane and no Windows.

Every command takes `--image <png|dir>` in place of live capture, so the whole
pipeline runs without Windows or X-Plane. `-v` prints a line per cell showing
the raw OCR string, what it snapped to, confidence, and any substitution.

## Releasing

Publish a GitHub release tagged `vX.Y.Z` and `.github/workflows/release.yml`
attaches `glasslinkxp-X.Y.Z.zip` to it a minute later. There is nothing to
build first and nothing to bump by hand.

**The tree is unreleased.** `src/pyproject.toml` says `0.0.0` and so does the
`glasslinkxp` entry in `src/uv.lock`; the version is stamped in at build time
from the tag. A checkout is not a release of anything, and a zip a developer
builds locally says so on its face.

**`glasslinkxp/VERSION` is the one the running app reads, and it is not in
the tree.** The build *creates* it, for a release only. Every command logs it
on its first line (`GlassLinkXP 1.2.3: run`) and the window shows it in its
bottom-right corner, so a log or a screenshot says which download produced it.
A checkout finds no file and says `NO_VERSION`, which is deliberately not a
number -- a dev build cannot then be mistaken in an issue for a version
something was released at.

That asymmetry is load-bearing and was got wrong first: the file was checked
in holding `0.0.0`, so every clone reported `0.0.0`, which reads like a build
rather than like the absence of one. It is also why the version is a file and
not something derived from `pyproject.toml` at runtime -- the manifest is in
every checkout, so a dev build would get the same answer a release does.
`.gitignore` carries it, so a copy that acquires one locally (from an install
copied back, say) cannot be committed, and the build never zips one it finds.

**The manifest and the lock are stamped together, and that is not tidiness.** `uv.lock`
records the version it locked the project at, and `uv sync --locked` -- which
is what `install.ps1` runs on the *user's* machine -- refuses to run when the
lock and the manifest disagree. That was measured rather than assumed: bumping
`pyproject.toml` alone makes `uv lock --check` report the lockfile out of
date, and stamping both makes it pass again. So stamping one would produce a
zip that downloads, extracts, and then fails at `uv sync`, on a machine none
of us can see. `tools/make_zip.py` does all three in one operation and refuses to
build if either substitution finds nothing; `tests/test_release.py` pins that,
including that all three agree in the tree as checked in. Stamping writes into
the zip, never into the tree, so a build leaves the checkout as it found it.

The tag is the only input. `make_zip.py` normalises and validates it
(`v1.2.3` -> `1.2.3`, and a tag that is not a version stops the build), which
is why the workflow is four lines of shell: the version never reaches the
shell interpolated, only as an environment variable it quotes, because a tag
is text a human typed.

```
python tools/make_zip.py                    # dist/glasslinkxp-0.0.0.zip, no VERSION in it
python tools/make_zip.py --version v1.2.3   # dist/glasslinkxp-1.2.3.zip, stamped
```

A zip built without a tag carries no version file at all, so a copy installed
from one reports `NO_VERSION` exactly as a checkout does. Only a release has a
version.

To rehearse the packaging without cutting a version, run the workflow by hand
(**Actions -> Release -> Run workflow**) with a version: it builds exactly the
same zip and leaves it as a workflow artifact, attached to no release.

## Offline development (no X-Plane, no Windows)

Everything downstream of capture is platform independent, and there is a
synthetic frame generator, so the whole pipeline runs anywhere:

```
python -m glasslinkxp.main synth --out frames
python -m glasslinkxp.main run --image frames/pfd_top.png --publisher console --once
python -m glasslinkxp.main dump-colors --image frames/alerts.png
python -m glasslinkxp.main -c radios.toml dump-radios --image frames/radios.png
python -m glasslinkxp.main dump-radios --image frames/radios.png --region pfd:com:0.77,0.012,0.11,0.088
python -m glasslinkxp.main bench --image frames/pfd_menu.png -n 50
```

`radios.toml` there is any config with a `[radios]` table; the rectangles
`frames/radios.png` is drawn for are `synth.RADIO_REGIONS`
(`synth.radio_region_tables("pfd")` gives them as the table). `--region`
measures a rectangle given on the command line instead, which needs no
config at all -- it is what the window runs to check a box as it is drawn.

`--image` accepts a PNG or a directory of PNGs (a directory is cycled, one
frame per loop iteration; a file named `<display>.png` in it is used for that
display).

## Where the Windows tesserocr wheel comes from

**tesserocr has never published a Windows wheel** -- every release on PyPI is
macOS/manylinux/musllinux only. pip therefore falls back to the sdist and
compiles, which needs Tesseract's *development* files that the runtime
installers do not ship.
[simonflueckiger/tesserocr-windows_build](https://github.com/simonflueckiger/tesserocr-windows_build)
publishes prebuilt Windows wheels that bundle their own Tesseract and
Leptonica, which removes both the compiler and a separate Tesseract install.
`pyproject.toml` names the wheel by exact URL under `[tool.uv.sources]`,
gated on `sys_platform == 'win32'`. `uv lock` records its digest and `uv sync
--locked` verifies every download against it and fails closed on a mismatch;
nothing is vendored into this repository.

Recording a digest on first lock is trust-on-first-use: it defends against
later substitution, not against a bad artefact on day one. The day-one check
was done once by hand; repeat it before bumping the pin, do not bump it blind.
conda-forge is not a usable second source: its `win-64` tesserocr builds stop
at 2.5.2, with no Python 3.12 build.

If the wheel is ever withdrawn, the previous vcpkg + MSVC source-build
installer is preserved in git history: `git show e916727:scripts/install-windows.ps1`
(from before the rename -- run `git log --all --oneline -- '*install-windows*'`
if that hash has been pruned).

## Tuning

* `app.loop_hz` (default 28) -- how often to capture. Softkeys only change
  when you press one, so this mostly sets worst-case latency.
* `app.change_gating` (default true) -- compare each cell against the
  previous frame and skip OCR for unchanged cells.
* `ocr.upscale`, `ocr.fuzzy_cutoff`, `ocr.blank_ink_ratio`, `color.*` -- see
  `docs/CONFIGURATION.md` for the full reference. None of these is in the
  window: edit `config.toml`, and a running window takes the change up.
  `dump-cells`, `dump-colors` and `tune` are the measurements to go by.

### Pop-out size has a peak, and it is not at either end

The G1000 is drawn from a fixed texture and scaled into the window. A larger
window interpolates it -- more pixels, no more detail, softer edges, and blur
is what closes the counters of 0, 6, 8 and 9. A smaller window throws away
pixels Tesseract needed. Both ends read worse than somewhere in the middle.

Measured on one live display, all else equal:

| `window_management.size` | result |
| --- | --- |
| 1024x768 | confidence **down** on many cells |
| 1280x960 (default) | best of the three |
| ~10% above the default | confidence **down** |

Two earlier versions of this section were wrong in opposite directions --
first that a larger pop-out helps, then that the native texture size is the
reference. Neither is right, and the reason is worth keeping: **the number in
the config is not the number of pixels capture receives.** `windowmgr` asks
Windows for a client size and does nothing about display scaling, so on a
display at 125% the captured frame is larger than the figure in `config.toml`
by that factor. "Set it to the native texture size" therefore does not do what
it says on such a machine, which is exactly the display the table above came
from. `list-windows` reports the client size capture is actually given; that
is the number to reason about, not the configured one.

So this is a per-machine tunable and the only honest advice is to measure it.
`bench` reports mean confidence and how many cells landed on a known label
alongside the timings, so:

```
glasslinkxp -c config.toml bench -n 20
```

at one size, then another, is the comparison. Change one thing at a time.

Not verified here: none of this can be run without Windows and X-Plane, and
the DPI behaviour above is inferred from `windowmgr` having no DPI handling in
it plus a reported capture larger than the configured size. Nobody has
confirmed which Windows DPI-awareness mode X-Plane or the daemon runs in.

### What `tune` prefers, and why it may not hand you a ladder

Candidates are ranked on, in order: how many previously-wrong cells they fix;
how many of `psm`, `threshold` and `upscale` they leave **unchanged**; then how
short the ladder is; then confidence. A candidate that breaks a cell which
already read correctly is refused outright, whatever it fixes.

The middle two used to be the other way round, on the reasoning that a longer
ladder costs an extra OCR call on every cell of every frame. It does not:
`read_best` stops at the first variant that lands on a known label
confidently, so a rung is only ever paid for by a cell that already failed --
across the offline corpus, the two extra rungs cost no OCR calls at all.
Changing `psm` is not like that. It changes what Tesseract is asked for every
cell of every frame, including every cell that is not in the truth file and
whose reading therefore moved without being measured.

So if `tune` reports `psm = 10` and a bare `sharpen_ladder = [[0.0, 0.0]]`, it
now also says whether a ladder alone would have done the job, and by how much.
"No ladder was suggested" and "no ladder helped" are different answers and the
report distinguishes them.

### If a label reads as garbage after a good-looking calibration

Check `run -v` for `POLARITY read the wrong way up`, and check that the
label is in `labels.txt`. Those are the two failures that look like bad OCR
and are not.

The first means the border ring answered for the wrong rectangle -- see
*Which way up a cell is* in `docs/PIPELINE.md`. In practice that is a crop
that has slipped off its cell onto a separator bar or a neighbour, since the
ring is background by construction on a crop that is on its cell. The
polarity rung reads it anyway, so the label comes out right; the line is
there because the calibration is worth another look.

The second is quieter. A label the vocabulary does not know is reported raw,
which is usually right, but it can never score an exact match -- so it never
stops the ladder early and walks every variant there is on every change. On
the offline corpus, adding the two missing labels took `alerts` from 19
preprocessing passes to 9.

## Latency

Where the delay between a softkey press and the Stream Deck face actually
comes from, worst case:

| stage | cost | notes |
| --- | --- | --- |
| polling interval | up to `1/loop_hz` | ~36 ms at the default 28 Hz |
| capture | a few ms | WGC hands over the latest composed frame |
| OCR | ~45 ms per display | only for cells whose pixels changed; unchanged cycles are ~0.3 ms |
| publish | **1 message** | one `dataref_set_values` WebSocket message, not one HTTP PATCH per changed cell |

`target = "websocket"` sends the entire strip in a single message and does
not wait for a reply; `target = "webapi"` keeps the old per-dataref REST
behaviour. Run with `--timing` to see the breakdown on your own machine:

```
cycle 118 ms (work) + 0 ms (sleep budget)  publish=0.8  ocr_ms=86.9  preprocess_ms=7.8  split_ms=0.4
```

If `publish` is large, X-Plane is the bottleneck; if `ocr_ms` is large, look
at the crop (`dump-cells`) -- an over-wide strip means more non-blank cells
than there really are.

## Known limitations

* PSM 7 reads a **single line**. Softkey labels that X-Plane draws on two
  lines will not read correctly; they would need a per-cell line split first.
* The coarse auto-detect finds the vertical band reliably but only
  approximates the horizontal extent; in the offline corpus, auto-detected
  geometry read 59/60 cells correctly against 60/60 for calibrated geometry.
* The selected/highlighted state is detected only implicitly (the per-cell
  threshold handles it); it is not published as a separate dataref.
* One `tesserocr` API instance is shared by both displays and used serially.
  That is fine at typical loop rates; it is not thread safe.
* `default.toml` has no MFD page, so an aircraft without a profile gets no page
  lookup there. A default page applies to every aircraft, and the MFD's differ
  (see *Verified on Windows*). Its PFD pages were read off X-Plane's own Cessna
  172 and SR22 and the TorqueSim SR22s, and off no other aircraft.
* **X-Plane's own C172 draws WARNING in dark letters on red, and it reads as a
  blank key.** The text is at 34 and the red at 76 in grey, so almost no pixel
  of it clears `blank_contrast` (40) and the cell never reaches OCR; `/bg` is
  still 3. The TorqueSim SR22 draws the same key light on red, which reads at
  96%, so a fix has to handle both.
* A confident reading is still snapped to a label it merely resembles: at 96%
  FULL was published as FUEL, AUTO as CAUTION, ENTER as METERS and DONE as ON,
  until each was added to `labels.txt`. Any label the list lacks can do it.
* An update refreshes the pages it shipped in the profiles and nothing else in
  that folder: a kept `example.toml` stays the old one.
* Profiles are not watched: a saved profile is noticed on the next identity
  read, about every five seconds, and only while X-Plane is up. A file
  caught half written loads as broken for one read (a warning), and the next
  read, seeing it change again, loads the finished file.
* A window-management pass runs on the capture loop. The one made as X-Plane
  appears, with nothing captured yet, still waits up to 5 s per window it
  opens; nothing is live to freeze then. Once a display is captured, passes
  fire their commands without waiting, so the live display no longer stalls;
  the cost is that a reopened pop-out is attached at the next quick look
  (every 0.25 s for 5 s after the command) rather than inside the pass.

## Verified offline

On Linux/CPython 3.11, Tesseract 5.3.4 (system) with `tesserocr` 2.11:

* The polarity failure and the measurement that replaced the guess.
  `eng.traineddata` here is byte-identical to the file `install.ps1`
  downloads (sha256 `7d4322bd...70b2`, tessdata_fast 4.1.0), so this is the
  model a user's install runs.

  Polarity was decided on the middle of the cell, on the assumption that the
  glyphs are the minority there. Over the 58 non-blank cells of the offline
  corpus, that band puts the two cases 0.41 apart (0.13-0.31 light-on-dark,
  0.72-0.87 light background) with the threshold at 0.50. The border ring
  puts them 0.83 apart (0.00-0.08 against 0.91-1.00). Both get today's frames
  right; the difference is how close each comes to getting them wrong, and a
  live MFD closed the first gap while leaving the second untouched.

  Rendered words at one cell size and one font, only the word changing, ring
  fraction against the middle band:

  | word | middle band | border ring |
  | --- | --- | --- |
  | TERRAIN | 0.44 | 0.05 |
  | NEXRAD | 0.42 | 0.06 |
  | ENGINE | 0.43 | 0.00 |
  | DCLTR-1 | 0.36 | 0.02 |
  | MAP | 0.27 | 0.00 |

  which is the shape of the reported failure: `DCLTR-1` is the longest string
  in the list and among the lowest on both, because what fills the middle of a
  cell is which letters a word is made of, not how many. The rendering is
  DejaVu, not X-Plane's font, so these locate the *mechanism* -- the live
  capture is the measurement that matters, and on that one TERRAIN and NEXRAD
  were over the line and DCLTR-1 was not.
* The fallback is free on everything that already read: 59 preprocessing
  variants built across the six synthetic menus, none of them a retry, every
  label identical with `retry_opposite_polarity` on and off.

* **A release build installs.** `tools/make_zip.py --version v1.4.2` was
  built, extracted, and `uv lock --check` run against the extracted folder:
  it resolves, which is the check `uv sync --locked` makes on the user's
  machine before installing anything. Stamping `pyproject.toml` alone fails
  that same check -- that is the measurement the two-file stamping exists
  for, and both directions were run rather than reasoned about.
* **The PowerShell parses, and the X-Plane side actually ran.** PowerShell
  7.4.6 for Linux was fetched into a scratch directory (it is not in the
  container by default and is not a dependency of anything):

  ```
  pwsh -NoProfile -Command '$e=$null; $t=$null;
    [System.Management.Automation.Language.Parser]::ParseFile(
      (Resolve-Path src/install.ps1).Path, [ref]$t, [ref]$e); $e'
  ```

  Both scripts parse with no errors. `install-xplane-plugin.ps1` was then run
  against a fake X-Plane root (`X-Plane.exe` plus `Resources/plugins`; PowerShell
  normalises the scripts' backslash paths on Linux, so the tree is ordinary
  directories) over every branch of the XPPython3 check: none installed and
  answered *no* (warns, still copies the plugin, and the summary says the
  X-Plane side will not load yet); an `XPPython3` folder holding no `.xpl`
  (reported as not installed, rather than counted as one); a real `.xpl`
  present (left alone); `-SkipXPPython3`; and `-Yes`, which downloaded
  `xp3-win32.zip` from the location the XPPython3 documentation names and
  extracted `XPPython3/win_x64/XPPython3.xpl` -- the layout that documentation
  describes. What that does *not* cover is Windows: file locking, paths with
  drive letters, `Expand-Archive` under PowerShell 5.1, and a real X-Plane
  loading what was extracted.
* The tests pass (`python -m pytest -q`), including the full frame -> labels
  pipeline over 5 synthetic softkey menus (60 cells: 49 labels + 11 blanks),
  all read exactly, blanks included, with the highlighted cell read correctly.
* `bench --image frames/pfd_menu.png -n 50` on this container (1280x800
  frames, 10 non-blank cells):

  | stage | gating off | gating on (steady state) |
  | --- | --- | --- |
  | split | 0.20 ms | 0.21 ms |
  | change gate | 0.00 ms | 0.14 ms |
  | preprocess | 4.58 ms | 0.00 ms |
  | OCR | 46.2 ms (10 calls, ~4.6 ms/cell) | 0.00 ms |
  | **pipeline total** | **51.0 ms** | **0.39 ms** |

  So a full re-read of one display costs ~51 ms of CPU, and an unchanged
  frame costs ~0.4 ms. (`capture_ms` in the bench output is PNG decode for
  the offline source, not Windows Graphics Capture.)
* Window management's decisions, driven through injected Windows operations
  (`tests/test_windowmgr.py`, 30 cases): a switched-off feature does not so
  much as enumerate the desktop; a desktop with no X-Plane on it is left alone
  rather than having commands fired into it; windows already the right size in
  the right corner are not touched, and a second pass over the first pass's
  work changes nothing; each display gets its own command; a window opened for
  one display is seen by the next rather than popped out again; the target
  corner comes from X-Plane's monitor and not the pop-out's own; the main
  window is picked out from among same-class windows by elimination and size;
  and a command that fails, or that opens nothing, is reported rather than
  raised. The command client refuses to activate anything whose name it did
  not match exactly, which is what stops an X-Plane too old for `filter[name]`
  -- it answers with the *whole* command list -- from having an arbitrary
  command fired in somebody's cockpit.
* The frame slot the capture thread writes into (`tests/test_capture.py`): the
  newest frame wins, what comes out is a copy, and a slot whose window has
  closed has no frame to give even though one was captured -- permanently,
  because a WGC session does not outlive its window. Shutting down is kept
  distinct from losing the window: both stop frames, only one invalidates the
  last one.
* The waiting daemon's state machine (`tests/test_monitor.py`, over a fake
  desktop and clock): with no X-Plane it says so once, looks every 2 s rather
  than every cycle, looks for no window and fires no command; when X-Plane
  appears it manages first and then captures; displays wait independently,
  and a display that stays missing says so once; a closed window is dropped
  and rebuilt in the same cycle; X-Plane quitting sends everything back to
  waiting and tells the publisher once, and a restart is picked up; management
  passes over a missing pop-out back off 5 -> 10 -> 20 -> 30 s and stop once
  everything is captured; `--image`/`--once` sources are served without
  looking. And through `main` (`tests/test_main.py`): a whole session --
  no X-Plane, found, real labels read off synthetic frames and published,
  X-Plane gone, publisher reset -- ended by a real SIGINT through `finally`;
  and a live `run` on a machine that cannot capture still exits 2 rather than
  waiting.
* An X-Plane restart under a running daemon (`tests/test_publish.py`, stub
  session): without `reset()` a new session showing the same labels is sent
  nothing -- the failure the method exists for, kept as a test -- and with it
  the new ids are resolved at once and every value re-sent, over REST and
  over a fresh websocket.
* Vocabulary snapping fixed 1 of 49 labels in the offline corpus
  (`TMRIREF` -> `TMR/REF`), and is unit-tested against the usual confusions
  (`lNSET`, `DCLTP`, `0BS`, `STDBARO`).
* The sharpening tuner's no-regression guarantee -- a rung strong enough to
  fix one cell must not read a different, already-correct cell wrongly -- is
  tested against a scripted OCR engine reproducing the exact failure this
  tool exists for (a rung that opens up a `0` and also flips a `6` into a
  `5`), and the search finds the rung that fixes the first without the
  second. `tune --truth <file>` was also run for real, over the synthetic
  corpus with real Tesseract: the search of ~7,200 candidate ladders across
  32 psm/threshold/upscale combinations took a few seconds.

* Aircraft profiles, offline: loading, the matching rules (an `acf` match
  outranking an `icao` one, two at one rank selecting neither, a disabled
  profile never matching, unknown aircraft and no X-Plane falling back to the
  default pages), the search order (the aircraft's page when both fit, the
  default's when none of the aircraft's does, nothing on a tie), `default.toml`
  missing or broken, malformed files being skipped with the rest still
  loading, and unknown sections being warned about
  (`tests/test_profiles.py`, `tests/test_screens.py`). The identity reader against a stub of the Web
  API endpoints as documented, including a 404 for a dataref the plugin does
  not have, stale ids and a dead server (`tests/test_aircraft.py`). Switching
  at runtime with real `DisplayPipeline`s and real Tesseract over a synthetic
  frame: under the default pages SYSTEM is corrected to ENGINE; after a switch
  with the cache reset it reads SYSTEM; swapping the pages *without* the reset
  leaves ENGINE, which is the bug the reset prevents. The `run` lifecycle test
  shows the profile line logged after `X-Plane found` and the
  `aircraft unknown` line after the sim quits.

* The waiting daemon's fixes from review, offline only, each with a test that
  fails without it (`tests/test_monitor.py`, `test_aircraft.py`,
  `test_windowmgr.py`, `test_capture.py`, `test_main.py`, `test_publish.py`,
  `test_packaging.py`): a pop-out that appears between management passes is
  sized by a pass of its own as it is captured (the reviewer's timeline:
  passes at 0 and 5 s, windows at 9 s, nothing ever sized them); with a
  display live a retry pass does not sleep at all, and the window it
  requested is attached within 0.25 s by the quick looks; a capture failure
  other than an absent window is a WARNING with its reason, once per wait,
  and `find_window` raises `WindowNotFound` for the absent one; a profile
  saved, created or deleted -- `default.toml` included -- applies
  to the loaded aircraft at the next identity read; the identity read's
  backoff is dropped when X-Plane appears and when a display is captured
  (the reviewer's timeline: web server up at 40 s, profile applied at 75 s
  before, at the capture after); a cycle that raises is logged and skipped,
  at most one report every 5 minutes, with `--once` still failing the run
  and Ctrl-C still ending it; the websocket publisher reads X-Plane's
  replies without blocking and logs a refused write at DEBUG, against a stub
  socket that raises `BlockingIOError` as a non-blocking one does. That
  websocket-client keeps a half-read frame across `BlockingIOError` was read
  in its source (1.9.2, `frame_buffer.recv_strict`), not exercised against a
  real server.

* An update bringing the shipped pages in a kept profile up to date
  (`tests/test_config_migrate.py`): over the pages as each release shipped
  them, with and without `[radios]` drawn in the window; edited, added,
  renamed and deleted pages, deleted and replaced profiles, with and without a
  record of what was last shipped; comments, a byte-order mark and line
  endings. `config.toml` edited in place over the shipped example, a file an
  older update wrote without comments, and one written by hand. `migrate-config` is run
  in the folder layout the installer leaves, built by the test: the installer
  that makes it is under *Not verified here*.

* An aircraft whose pop-outs have names of their own, against fakes for
  X-Plane and the desktop (`test_profiles.py`, `test_aircraft.py`,
  `test_monitor.py`, `test_main.py`): the names used from the first look, the
  aircraft read before any pass, only the display whose name changed captured
  again, the default names back when the aircraft or the sim goes, and every
  one-shot command looking for the same window `run` would. The page that sets
  them was driven on Windows with Tk (`test_gui_aircraft.py`). Not seen with an
  aircraft that does this: see *Not verified here*.

* The NAV/COM tuning box, offline only (`tests/test_radios.py`, and its
  rows in `test_profiles.py`, `test_aircraft.py`, `test_main.py`,
  `test_gui_logparse.py`, `test_gui_configio.py`, `test_plugin.py`). On
  synthetic frames that draw the boxes in plausible colours, not X-Plane's:
  either row selected in either box; neither row cyan and both rows cyan
  reading as `0`; a rectangle three times too wide, over the label, the
  green active frequency, the transfer arrow and the sky below, still
  reading correctly; the display dimmed to 60% still reading, and dimmed
  further reading as `0` and never as the other row; a frame with no box on
  it reading `0`. `[radios]` parsing and every validation; a profile's
  `[radios]` replacing the default and a profile without one, no match and a
  tie keeping it; a runtime aircraft switch handing every pipeline the new
  boxes and back; the box moving on a frame the change gate serves from
  cache; `run --once` publishing Python ints, and a `WebApiPublisher` over a
  stubbed session writing them as bare JSON numbers and writing them again
  after `reset()`; the plugin registering both as writable Int datarefs
  under the names the daemon uses; a `[radios]` table surviving a change made
  in the window and an update's `migrate-config`; the log lines and
  `dump-radios` output read back by `gui/logparse` from the real producers.

  The numbers the defaults came from were measured, but from one JPEG
  screenshot (`docs/images/pfd-mfd.jpg`), not from a capture -- see *NAV/COM
  tuning box* in `docs/PIPELINE.md` for them.

### The GUI, offline

A record of the window as it was before its pages were redesigned: the tabs and
buttons named here are the ones it had then. What holds of the window now is
what its tests check (see [GUI.md](GUI.md), *The couplings*).

On the same container, with Tk 8.6 under Xvfb and the synthetic frames as the
frame source, the window was driven end to end and every step did what it
says:

* Every tab builds, and the whole window was clicked through.
* **Start here** wrote the synthetic frames and pointed the frame source at
  them; **Run** started the daemon with the console publisher and the softkey
  board filled in, with the selected cell drawn white; **Stop** ended it
  cleanly (exit code 0, through the daemon's own SIGINT handler, not a kill).
  That was before Stop became closing the daemon's stdin; the stdin path has
  been checked through `CommandRunner` -- the class the window uses -- rather
  than by clicking the window again (see the next item).
* **Stop as closing stdin, and the orphan case** (`tests/test_gui_runner.py`,
  real child processes on Linux). A real `run --image ... --stop-on-eof`
  child, held by `CommandRunner("daemon", stop_by_closing_stdin=True)` and
  stopped by its `stop()`, logs `stdin closed, shutting down` and then the
  `finally`'s `stopped:` line, exits 0, and never reaches the signal step
  (no `caught signal` line, and well inside the first four-second grace). A
  parent holding the daemon's stdin pipe, killed with SIGKILL so it calls
  nothing, leaves the daemon to read end of file and log the same two lines.
  Without the flag, closing stdin leaves the daemon running; a SIGINT then
  still stops it through `finally`. Bytes written to the pipe before it closes
  are ignored (checked by hand: `(sleep 3; echo hello) | ... run --stop-on-eof`
  ran three seconds and exited 0).
* **Calibrate** produced the picture; a simulated mouse drag from frame pixel
  (60, 725) to (1219, 781) produced exactly that rectangle in the config, the
  six numbers followed the drag, nudging the left edge moved it by one frame
  pixel while holding the right edge still, and the twelve green boxes drawn
  on the canvas matched `strip.cell_rects` -- the function `split_cells`
  actually slices with -- for every geometry tried. Saving wrote the numbers
  into `config.toml` and they loaded back. Over-trimming the cells turned the
  offending boxes amber and made Save ask before writing; at a correct
  geometry it asked nothing, on every frame in the offline corpus.
* **Cells** showed all 24 cell pictures, at their true pixel size rather than
  shrunk to fit; typing an expected label into two of them, queuing the page
  and pressing **Run tuning** shelled out to a real `tune --truth ...` (real
  Tesseract, the full psm/threshold/upscale/ladder search over the synthetic
  corpus, in a few seconds), reported "everything already reads correctly at
  baseline", and Save suggested settings wrote the settings it found into
  `config.toml` and read back the same values.
* **Find windows** failed as it must on Linux, and the tab showed the command
  that failed and the daemon's own explanation of why.
* **Running in the background**, as far as Linux can take it.
  `python -m glasslinkxp.gui -c config.toml --tray` with the synthetic frames
  as the frame source, launched from `/tmp`: the process changed to the
  install folder (read from `/proc/<pid>/cwd`), there is no tray off Windows so
  the window opened on the Run tab, and exactly one daemon started. A second
  `--tray` launch exited 0 without a window and without a second daemon; a
  by-hand `main gui` launch asked the first to come forward over the loopback
  channel and exited 0 ("already open"). The Run tab's *In the background*
  row was screenshotted at 1200x900 and at the 940x640 minimum, with a fake
  registry holding a stale entry; the first layout tried left the log one
  line tall at the minimum and was cut down to one row because of it. The
  tray icon was drawn at 64 px and downscaled to 16 px and looked at; the "G"
  was too thin at 16 px until it was stroked. Everything that reaches
  Windows -- pystray's win32 backend, `winreg`, the named mutex -- is behind
  an interface and was driven through a fake; see *Not verified here*.
* **pystray, measured rather than read.** Under Xvfb with no tray manager,
  pystray 0.19.5's X11 backend logs "Failed to dock icon" and then runs the
  setup callback with the icon marked visible anyway, which is why the tray is
  Windows-only. With no `DISPLAY` at all, `import pystray` raises
  `Xlib.error.DisplayNameError`, not `ImportError`. Its real `MenuItem`
  refuses a callback with a third (defaulted) parameter, which a test pins.
  `main -c broken.toml gui` exits 1 or 2 with no window, which is why the
  login entry runs `-m glasslinkxp.gui` instead.
* **Aircraft profiles and the NAV/COM boxes, in the window.** With
  `/tmp/frames/radios.png` (synthetic) as the frame source, at the 940x640
  minimum: on the Aircraft tab a profile was created from a typed ICAO and
  `.acf` name, a page recorded with **Read it in** (a real `screen-template`
  over the synthetic PFD strip) landed in the editor with its "CHECK THESE"
  notes, validated, and saved; on the NAV/COM tab a picture was taken (real
  `calibrate`), COM and NAV boxes were put on `synth.RADIO_REGIONS`, **Check**
  ran a real `dump-radios --region ...` and tinted row 1 of COM, with the crop
  and the cyan mask at 1:1, and **Save** to that profile wrote `[radios]`
  under the untouched commented text and re-checked with `--profile`. The
  Run tab, fed the lines a real `CaptureMonitor`, `ProfileTracker` and
  `RadioBoard` log, showed the aircraft and rows and the tooltip read
  `GlassLinkXP: monitoring · E55P (phenom300) · COM1 NAV2`. Each tab was
  screenshotted and looked at; the first NAV/COM layout squeezed its output
  pane to nothing and cut the verdict off at the minimum size, and the first
  Run tab row overflowed and left the log one line tall, and each was changed
  because of it. The arrow drawn beside the profile in use came out blank in
  Xvfb's font and became `> `. tomlkit 0.13.3 round-trips the shipped example
  byte for byte, and switching it on changes one line (both are tests).
* The tests cover this without a display too: over 690 of them, most of which
  need Tk and skip themselves when there is no display. Several are there to
  stop the GUI drifting from the daemon -- every argv the GUI can build is
  parsed by `main.build_parser()`, every parser in `gui/logparse.py` is fed
  the output of the command it reads, the settings form is checked against
  the config dataclasses field by field, and the calibration editor's boxes
  are compared with the rectangles `strip.py` crops.
* **The dark window** (menu, pages, Setup checks, auto-start) was built and
  screenshotted under Xvfb with the distro's Python 3.12 and Tk 8.6, running
  a real daemon on the synthetic frames: the window opened on Setup on a first
  run, wrote `config.toml`, started the daemon without a button, and Setup's
  four checks went green from the daemon's own lines (*17 labels read*).
  uv's own Python here ships a Tk 9 built without Xft, which under Xvfb sees
  only the X core fonts and renders everything in a fixed face -- a property
  of this container, not of the window, so screenshots were taken with the
  distro's Tk. sv-ttk 2.6.1 loads under both.

## Verified on Windows against a live X-Plane

Run once, on 2026-12-09, on Windows 11 with X-Plane 12.4.4 (Steam), XPPython3
4.7.1, the TorqueSim Cirrus SR22 (Cirrus Perspective G1000, `SR22.acf`) and
the Aerobask Phenom 300 (`phenom300.acf`), pop-outs at 1280x960. What was
*measured*, superseding the matching items under *Not verified here* (the
window's tabs and buttons are named as they were that day, before the
redesign):

* **The plugin**: 51 datarefs registered; `radio/com` and `/nav` writable
  Int, `aircraft/acf` read-only data. The Web API **reads** the plugin's byte
  array: `SR22.acf`, `phenom300.acf`. `acf_ICAO` read `SR22` / `E55P`.
* **Starting before X-Plane**: `run` logged `waiting for X-Plane`, fired the
  pop-out commands with backoff while the sim sat at its main menu (where
  they do nothing visible), then opened, sized and captured both pop-outs once
  a flight loaded. X-Plane serves **no commands and no datarefs at its main
  menu** -- `/api/v3/commands` is a 404 there and `datarefs/count` is 0 --
  and commands exist only from API **v2** on (v1 is a 404 even in flight).
* **An X-Plane quit, and a killed X-Plane**, each with the daemon left
  running: windows lost -> `waiting for X-Plane` -> on relaunch, 50/50 ids
  re-resolved, both displays re-attached, the profile re-selected and every
  label rewritten into the fresh sim (whose label datarefs read empty first).
* **Aircraft profiles**: Ask X-Plane, Create, Record a page, Save -- each
  picked up by the running daemon within about 5 s with no aircraft reload;
  switching SR22 -> Phenom 300 swapped pages and radio boxes, and the SR22's
  boxes did not follow it. An edit made to a profile file outside the window
  survived a later Save from the window.
* **NAV/COM on real pixels** (`dump-radios`, then the running daemon): SR22
  COM on the PFD 0.236 / 0.000, NAV on the MFD 0.234 / 0.000; Phenom COM and
  NAV both on the PFD, 0.165 / 0.000 and 0.170 / 0.000. The selected row is
  cyan standby text inside the tuning box on both aircraft, inside H 80-100.
  `radio/com` and `/nav` followed `g1000n1_com12` / `_nav12` (the SR22's NAV
  knob is the MFD's, `g1000n3_nav12`) both ways within about 150 ms. A box
  whose midline cut row 1's digits answered 0, as designed.
* **Pages on a real display**: on the SR22's XPDR > CODE keypad cell 1 ("0")
  OCRs as nothing at all and `5` / `7` at 15% / 46%; the `xpdr-code` page
  fills and confirms them. On the Phenom PFD, `CDI` OCRs as `LAD` at 31% with
  no page to correct it (it is not in the vocabulary, so it is published raw).
  ALERTS (Phenom) and WARNING (SR22) in cell 12 come and go with the alerts,
  so a shipped page must leave cell 12 out of both `match` and `labels`.
* **The SR22's pages, matched on a few keys** (live, 1280x960): with
  `screen_confidence` at 99 so lookup ran on every frame, all five pages --
  `pfd-main` on INSET/PFD/IDENT (96/95/94%), `xpdr` on CODE/IDENT/BACK,
  `xpdr-code` on IDENT/BKSP/BACK, `mfd-main` on ENGINE/MAP, `mfd-engine` on
  ENGINE/ASSIST/FUEL -- were identified on the right display with no tie.
  With `screen_match_confidence` raised to 90, the profile as first shipped
  (every confident key in `match`) identified neither display and the new
  one both. ADF/DME, ANTI-ICE and ASSIST were missing from `labels.txt`;
  ADF/DME had been published as DME.
* **The default pages, on two aircraft** (live, 1280x960, X-Plane 12.4.4; the
  stock Cessna 172 G1000 and the TorqueSim SR22): every PFD page was read with
  page lookup off, four frames each, with the transponder in each of its
  modes, and the match keys chosen from that -- the ones that read at 91% or
  better throughout *and* are on no other page. `pfd-main` is INSET/PFD,
  `xpdr` VFR/CODE, `xpdr-code` BKSP/BACK, and the SR22's `mfd-engine`
  ASSIST/FUEL. IDENT and ENGINE were dropped for being on several pages.
  Cell 7 of the top level reads DME on the stock panel and ADF/DME on the
  SR22, so it is in neither `match` nor `labels`. Replaying the 18 captured
  frames through the shipped profiles identified the right page each time one
  exists and got 144 of 146 cells right; the other two are BRG1 on the PFD
  key's own menu, which no shipped page describes.
* **The redesigned window** (live, 2026-12-12, the stock Cessna 172 G1000, by
  mouse, sending switched off): the boards matched the panel; *Add* made the
  profile from what the daemon reported and it was in use within 5 s; *Add
  page* read each display, skipped CAUTION, flagged CDI, XPDR and TMR/REF, and
  the saved page was written to the file; the strip page's picture came by
  itself with the default position on the strip; a COM box drawn in one drag
  answered row 1, which was right; *Follow output* and a resize by the corner
  behaved. On the SR22 a run-down battery put the PFD in reversionary mode,
  which adds ENGINE in cell 1, and `pfd-main` still matched.
* **Four aircraft's softkey pages** (live, 2026-12-12, X-Plane 12.4.4,
  1280x960): X-Plane's own Cessna 172 G1000 and Cirrus SR22, and the TorqueSim
  SR22 and SR22TN. Every page that could be reached was captured and read, and
  compared with the picture by eye. `sr22.toml`'s boxes were right on all three
  SR22s; its ENGINE page was not X-Plane's own, whose keys are DEC FUEL,
  INC FUEL and RST FUEL, all three published as FUEL. Seven labels in all were
  read right and published wrong for not being in `labels.txt`. BRG1 reads as
  BRGL at 78% in every one of them and was published as BRG2; `pfd-options`
  fixes it. The shipped profiles were then run by the window's own daemon in
  each aircraft: the right profile was chosen, every key on the pages tried was
  right, and in X-Plane's own two `radio/com` and `/nav` followed both knobs to
  row 2 (on the SR22TN that was checked with `dump-radios`). On the C172 the knobs of one display
  leave the other display's tuning box alone.
* **Sharpening matters less than the pages.** On the same frames with lookup
  off, the shipped `upscale` 4.0 and ladder got 8 cells wrong, and 3.0 with
  `[[0, 0], [1.6, 1.0]]` got 4. With the shipped pages both got the same 2.
* **The GUI on Windows**: `pythonw.exe` exists in uv's venv; Stop closed the
  pipe and the log ended `stopped: publisher, OCR and capture closed`, exit
  0; killing the GUI ended the daemon within a second; `gui --tray` started
  hidden and monitoring; a second launch said `already open` and raised the
  first window, a second `--tray` launch exited quietly; close-to-tray hid
  the window, kept monitoring and showed the balloon.
* **`install.ps1` over a running copy**, under Windows PowerShell 5.1: it
  found the GUI's two `pythonw.exe` processes; N left everything as it was;
  S stopped them, kept `profiles/`, reinstalled and migrated config.toml.
* **A first install, start to finish** (2026-12-12, the built zip, no earlier
  copy in place, `install.cmd` with its questions answered from a pipe, Windows
  PowerShell 5.1): exit code 0. With the desktop shortcut and no config.toml
  the window opened reading the SR22's two displays with every label right,
  and *sent* them: X-Plane's datarefs followed three page changes, the keypad
  included, with the window closed to the tray. A second click on the shortcut
  brought that window back. uv, its package cache and XPPython3 were already
  on the machine, so downloading those was not part of it.
* **One X-Plane, found once**, broke `install-xplane-plugin.ps1`: PowerShell
  returns a one-item list as the item, and `[0]` of a path is its first letter,
  so XPPython3 and the plugin went into a folder called `D` and it reported
  success. Hidden here because the same install was counted twice, with and
  without a trailing slash. Both are fixed, and the script was run again.

Still not seen: the tray icon's colours, tooltip and right-click menu (a
full-screen X-Plane covers the taskbar), and the Start-with-Windows entry
running at a real login.

Found by that run and fixed after it, each with a test that fails on the code
before: the main-menu read that blamed a current plugin (now: no `acf_ICAO`
means no conclusion); a pair of windows matching one title, logged at each
pop-out opening (now: an exact title wins, then X-Plane's class, then the
larger window, and only a true tie is reported, once, naming every
candidate -- what the second window was is still unknown); the Run tab's
NAV/COM text and label board still showing the last values with X-Plane
gone; a profile saved with a UTF-8 byte-order mark not loading at all (every
hand-edited file is now read as `utf-8-sig`); and the close-to-tray balloon
headed "Python" (now an explicit AppUserModelID, `gui/appid.py`). The
`DisplayName` registry value was seen written to the real HKCU; the toast it
should rename was not seen, because Windows' Do Not Disturb, which turns on
for a full-screen game, suppressed every banner during the re-test.

Run from inside the Claude desktop app, `install.ps1` deleted the *real*
`%APPDATA%\GlassLinkXP` but wrote the new copy into that app's private
package copy of `%APPDATA%` (MSIX virtualisation): an installer started from
any packaged app behaves this way. Install from a normal PowerShell window.
It also leaves something behind: uv caches the project's editable build, and
the one built inside the package mapped `glasslinkxp` to the package's
private path. Later installs from a normal window reused it, so the real
install imported its code from the packaged app's folder -- the old code,
and gone when that app is. `import glasslinkxp; print(glasslinkxp.__file__)`
in the install's venv shows it; `uv sync --locked --no-dev
--reinstall-package glasslinkxp --refresh-package glasslinkxp` in the install
folder rebuilds it.

## Not verified here

This project is developed in a Linux container with no Windows and no
X-Plane. The following code paths are written from the documented APIs but
had **never been executed** when written; see *Verified on Windows against a
live X-Plane* above for the ones since run:

* **The NAV/COM tuning box on aircraft other than the five captured** (see the
  *NAV/COM* and *Four aircraft* entries above; what follows was written before
  any of them). The cyan
  window (`radio_hue_*`, `radio_saturation_min`, `radio_value_min`) and the
  decision thresholds (`radio_min_fraction`, `radio_ratio`) come from one
  JPEG screenshot; JPEG smears colour and a capture does not. Unverified:
  that a live capture's selected standby digits fall inside H 80-100; that
  the unselected row has no cyan in it on every aircraft; that the tuning box
  in X-Plane's G1000 is drawn as cyan standby text at all in every aircraft
  (the SR22, the C172 and the Phenom 300 were named, none was captured); how
  the display's own brightness setting moves V; and whether anything else
  cyan is drawn inside a box -- a cyan outline round the selected standby
  frequency, say, would only help, but a cyan element on the *other* row
  would read as unknown. No rectangle has been measured on a real pop-out,
  which is why none ships. `dump-radios` against a live capture is the check.
* **Parts of the window against a live sim.** The pages were driven live (see
  *The redesigned window* above), and an installed copy sent labels, but not the
  tray icon's own menu, the login entry at a real login, *Open file*, or
  monitors at different scalings.
* **The dark title bar and the window icon.** `gui/titlebar.py`'s
  `DwmSetWindowAttribute` and `SetWindowPos` calls are made by every window the
  suite opens on Windows, but nothing reads the result back: the tests check
  which attributes are asked for, with which values, on which handle, and that
  a refusal is logged, all against a fake. The attribute numbers come
  from Microsoft's `DWMWINDOWATTRIBUTE` reference and community reports, not
  from a Windows anyone here has used -- in particular the fallback to 19 on
  Windows 10 before 20H1, and whether the frame repaints without a resize. The
  window icon was checked under Xvfb only, which takes the PNG; the Windows
  path (`wm iconbitmap -default` with the `.ico`) has run only against a fake,
  and which size Windows picks for the title bar, the taskbar and Alt-Tab under
  `pythonw.exe` with the AppUserModelID `appid.py` sets has not been seen. The
  desktop shortcut points at the shipped `glasslinkxp.ico`; how Explorer
  shows it, and how pystray renders the PNG in the notification area, have
  not been seen.
* **Windows Graphics Capture** (`WgcCapture`). The `windows-capture` callback
  wiring, the BGRA frame layout, `draw_border=False` behaviour on Windows 10
  vs 11, and capture of an occluded X-Plane pop-out are all unexercised.
* **`list_windows()` / `find_window()`** (ctypes `user32` enumeration). The
  non-Windows error path is tested; the Windows path is not.
* **Window management, everywhere it touches Windows or the sim** -- the
  decisions are covered offline (`tests/test_windowmgr.py`), but:
  * **That the pop-out commands are named what this thinks.**
    `sim/GPS/g1000n1_popout` and `sim/GPS/g1000n3_popout` come from published
    command references, not from a sim anyone here has queried.
  * **That the pop-out commands are toggles in every aircraft.** On a live
    DA42 `sim/GPS/g1000n1_popout` is one: a daemon looking for the wrong title
    sent it about every 32 s, and the window (`G1000_PFD_bezel`) opened and
    closed in turn, 32 s apart. The other aircraft, and the MFD's command,
    have not been watched.
  * **That every X-Plane window carries the class `X-System`.**
  * **`SetWindowPos`, `MonitorFromWindow` and `GetMonitorInfoW`**, including
    per-monitor DPI scaling.
  * **The reopen path end to end** -- `on_closed` firing on a real run is
    confirmed; the pop-out command going out, the window coming back, and a
    new capture attaching to it are not.
  * **What a pop-out command does to a sim that cannot show one** -- at the
    main menu, while loading, or with an aircraft that has no G1000. A
    waiting daemon fires them there (backing off to every 30 s); whether that
    does nothing, opens an empty window, or something else, is unknown.
* **Starting before X-Plane, on Windows.** The waiting state machine is tested
  only over fakes. Unexercised: `run` started with no X-Plane, the
  `windows-capture` constructor failing mid-start because a window closed
  between being found and being captured (wrapped into `CaptureError` on the
  assumption that it raises at all), and the order in which X-Plane's main
  window, its web server and the plugin's datarefs appear on a real start.
* **The details of the X-Plane API clients.** Both the WebSocket and the REST
  publisher have been seen updating the plugin's datarefs against a running
  X-Plane. Id resolution, re-resolving on a 404, the X-Plane-not-running
  paths, and recovering across an X-Plane restart are only tested against a
  stub session. In particular, that a restarted X-Plane really numbers its
  datarefs differently is the documented session scoping, not an
  observation.
* **Reading the aircraft identity from a real X-Plane.** The `filter[name]`
  lookup, the 404 for an unknown name, and byte-array values coming back as
  base64 are taken from X-Plane's Web API documentation and tested against a
  stub of it. Unexercised: that `sim/aircraft/view/acf_ICAO` reads back as
  documented (NUL-padded, 40 bytes), what it holds while an aircraft is
  loading, how promptly it changes on an aircraft switch, and what the extra
  two GETs every five seconds cost the capture loop on a real machine.
* **`glasslinkxp/aircraft/acf` in X-Plane.** The plugin's read callback
  calls `xp.getNthAircraftModel(0)` and expects `(file name, full path)`,
  per the XPPython3 documentation; it is tested against a stubbed SDK only.
  Unverified: that call's behaviour inside a dataref read callback, that
  `registerDataAccessor` accepts a read-only (`writable=0`) `Type_Data`
  dataref with no write callback, and that the Web API reads a
  plugin-created byte array at all (writing one is confirmed; reading one is
  not).
* **The installer over a running copy.** `install.ps1` now looks for
  processes running from `%APPDATA%\GlassLinkXP` (`Win32_Process`
  `ExecutablePath` and `CommandLine`, and their descendants, never itself or
  its ancestors), asks the user to close them or offers `Stop-Process`, and
  wraps the removal in `try`/`catch` with three attempts, copying the kept
  files back and naming the set-aside folder if it still fails. Only its text
  is tested (`tests/test_packaging.py`); there is no PowerShell here to run it
  or even parse it. Unverified in particular: that the venv's `python.exe`
  launcher starts the base interpreter as a child process (so taking
  descendants catches the one holding the `.pyd` files), that
  `Get-CimInstance` reports `CommandLine` for the user's own processes
  without elevation, and that `Copy-Item -Recurse` merges the kept
  `profiles` folder into a half-deleted one as it does into a fresh one.
* **Managing the windows of an aircraft that names them differently, live.**
  A DA42 calls its PFD `G1000_PFD_bezel`. Against it, with a profile naming
  that window, `run` with window management off read the aircraft first,
  captured both displays, read the PFD at 1129x733 with the built-in strip
  position, and picked the window up again after it closed and came back.
  Not seen: window management opening, sizing and placing that window, and the
  switch from one aircraft's titles to another's in a running daemon. A sim
  that takes commands while it still serves no datarefs could also be sent one
  too early, which closes a pop-out that was open.
* **Whether X-Plane's unread websocket replies would ever have filled the
  receive buffer.** The publisher used to send without reading anything back;
  over an all-day session the replies could only accumulate. Whether they
  would have reached the buffer's limit, or what X-Plane does then, was not
  measured -- the replies are now read because reading them is cheap and
  says when a write was refused, not because a failure was seen.
* **The installer's handling of the profiles, in the installer.** It puts this
  version's in `profiles.new`, keeps `profiles.shipped`, and puts the user's
  folder back unmixed. Those statements were run on their own under Windows
  PowerShell 5.1, twice over a scratch folder made from a real install's
  profiles, and `migrate-config` after each; `install.ps1` as a whole parses
  there and has not been run since.
* **The installer keeping the profiles folder.** `install.ps1` now copies
  `profiles` aside and back with `-Recurse`; no PowerShell was available in
  this container to even parse it, and the merge of a kept folder over the
  shipped one (expected: the shipped example, then the user's files over it)
  is how `Copy-Item -Recurse` is documented to behave, not something run.
* **The XPPython3 plugin inside X-Plane.** Its buffer handling is tested
  against a stubbed `XPPython3` module; `registerDataAccessor` argument names
  and the `Type_Data` read/write callback contract have not been validated
  against a real XPPython3 runtime.
* **Real G1000 fonts and colours.** All accuracy numbers above come from
  synthetic frames rendered with Liberation Sans, not from X-Plane
  screenshots. The *geometry* is the exception: the built-in strip position
  (x 0.1413053, y 0.8712807, w 0.7195503, h 0.0243881, pads 0.05/0.04), the
  window titles `pilot-1000` / `center-1000` and the SR22 profile's NAV/COM
  boxes were read off a live display at 1280x960 by the user and are what
  ships; this container only checked that the synthetic frames, now drawn at
  1280x960 with that geometry, still read.
* **The installers on a machine with nothing on it**: the `uv` bootstrap and
  `winget`, downloading the packages, and putting XPPython3 into a real
  X-Plane. A whole update over an older install has not been run either.
* **The `Type_Int` datarefs.** The plugin registers them with `readInt` /
  `writeInt` per the XPPython3 documentation and the round trip is tested
  against the stubbed SDK, but no X-Plane has created one.
* **End-to-end latency to a Stream Deck face** and the effect on sim frame
  rate. This includes **what the label field width costs on the deck**. The
  field went 16 -> 64 -> 16; both the reasoning for widening it (a wider field
  costs nothing but plugin memory) and the report that reversed it (at `:s64`
  the buttons updated visibly more slowly and an empty field rendered as `0`)
  are about PilotsDeck's own read path, which nothing here can run. What *is*
  checked offline is that 16 is wide enough: `tests/test_plugin.py` walks every
  label in `labels.txt` through `encode_field` at the plugin's `FIELD_WIDTH`.
* **The window on other Windows machines.** It has been opened, resized and
  measured on one Windows 11 machine (see *Drawing it* in [GUI.md](GUI.md)).
  Windows 10, and the fonts `theme.apply` falls back to when Segoe UI, Cascadia
  Mono and Segoe UI Symbol are missing, have not been seen.
* **Stop on Windows, when the window dies.** Closing the daemon's stdin is
  tested on Windows with a real daemon (`tests/test_gui_runner.py`), and that
  the fallback, `CTRL_BREAK_EVENT`, does not reach a child started with no
  console was measured there. The orphan case -- the parent killed, the
  operating system closing the pipe -- is a test on Linux only; on Windows it
  was seen once, by hand, in the run above.
* **Running in the background on Windows**, beyond what the run above saw
  (hidden at `--tray`, the balloon, the second launch):
  * **pystray's win32 icon**: that it appears, that a left click opens the
    window and a right click shows the menu, that the menu rebuilt from the
    Tk thread (`Icon.menu = ...`, which creates an HMENU on that thread while
    pystray's thread shows it) behaves, that the tooltip follows the
    Monitor page, and that the balloon notifications show. pystray's own source
    says its icon is re-added when Explorer restarts (`WM_TASKBARCREATED`) and
    that `Shell_NotifyIcon` failures are silent -- read, not run. So is
    the reason `PystrayBackend` treats `Icon.run` returning without `stop()`
    as a failure: pystray 0.19.5's win32 `_mainloop` catches what its message
    loop raises and returns normally, which is read from its source; the
    handling is tested over a fake icon whose `run` returns. If the
    shell is not up yet at login, the icon may be added late or not at all;
    the window comes back after ten seconds without a ready signal, but a
    ready signal with no visible icon cannot be detected.
  * **The `winreg` Run entry**: writing, reading back and deleting it, and
    that Windows runs it at login with the quoting `autostart.quote`
    produces. The quoting is checked against Microsoft's documented examples
    by a splitter written to the same rules, not by Windows itself.
  * **That uv's venv has `Scripts\pythonw.exe`**, which the entry points at
    (`glasslinkxp-gui.cmd` already assumes the same and falls back to
    `python.exe`; the entry falls back the same way, which would show a
    console at login).
  * **The named mutex** (`CreateMutexW`, `Local\GlassLinkXP.gui`), and the
    loopback listener under Windows Firewall -- loopback is not expected to
    prompt, but that is not checked. What `instance.WindowsMutex` decides
    over each result (created, `ERROR_ALREADY_EXISTS`, and no handle with
    `ERROR_ACCESS_DENIED` from a first window running elevated) is tested
    over a fake; that Windows returns exactly that for an elevated first
    window is from Microsoft's documentation, not run.
  * **Focus.** Bringing the window forward from the tray or from a second
    launch uses `deiconify`/`lift`/`focus_force`; Windows' foreground-lock
    rules may leave it behind other windows, flashing on the taskbar.
