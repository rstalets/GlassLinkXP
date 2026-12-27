# Working on GlassLinkXP

## What this is and why it exists

X-Plane 12 computes the Garmin G1000's softkey labels inside the engine and
rasterises them straight to the GPU. No dataref exposes them. So a Stream Deck
can *send* `sim/GPS/g1000n1_softkey1..12` but can only show a static
"BTN 1..12" face, which makes the G1000 slow to operate.

This project reads the labels back out of the pixels and republishes them as
X-Plane datarefs, so a Stream Deck button can show what the key actually does.

Everything follows from that one constraint: **the screen is the only source of
truth, and it is a low-resolution, anti-aliased, GPU-composited image.**

## Read these first

| file | what it tells you |
| --- | --- |
| `docs/PIPELINE.md` | Flowcharts of the daemon loop and the per-frame path, why the stages are ordered as they are, and a key for reading `-v` output. **Start here.** |
| `docs/GUI.md` | How the window is put together, why it spawns the CLI rather than calling it, and the couplings that let it -- each pinned by a test. |
| `docs/CONFIGURATION.md` | Every setting, generated from `gui/schema.py`, with the page of the window that shows it, if one does. |
| `docs/DEVELOPER.md` | Layout, offline dev workflow, latency numbers, known limitations, and -- importantly -- *Verified offline* and *Not verified here*. |
| `README.md` | The end-user doc, and the repository's front page -- users land here and download the zip from Releases. It is one path from the download to labels on a deck, for a pilot: keep it short and plain, and put detail in `docs/AIRCRAFT.md` (profiles, softkey pages, NAV/COM boxes, `labels.txt`), `docs/TROUBLESHOOTING.md` (every message, what an update changes, reporting a wrong label) or `docs/DEVELOPER.md`. Its pictures are in `docs/images/`, taken on a live C172. `src/README.md` is a different thing: a few lines inside the zip pointing back here, deliberately with no content to drift. |
| `PLAN.md` | The original design rationale, including approaches that were considered and rejected. |
| `src/config.example.toml` | A starting point to copy, commented because people read it. The generated reference above is the authority. |

**`src/` is the distribution zip.** Zip that directory and it is what a user
downloads and extracts, with `install.cmd` at its top level -- so the manifest
(`pyproject.toml`, `uv.lock`, `.python-version`) lives inside it too, because
`uv sync` reads them on the user's machine at install time. Everything else
here (`tests/`, `docs/`, `tools/`, `.github/`, `CLAUDE.md`, `PLAN.md`) is
dev-only and never ships. `tests/test_packaging.py` enforces both halves of
that, and `tools/make_zip.py` builds the zip -- stamping the version in from
the release tag, which `.github/workflows/release.yml` passes it.

## Shape of the system

Two processes, deliberately:

- **A standalone Python daemon** (`src/glasslinkxp/`) captures, recognises and
  publishes. All the expensive work lives here.
- **A small XPPython3 plugin** (`src/xppython3/PI_GlassLinkXP.py`) does
  nothing but *create* the datarefs, because X-Plane's Web API can write a
  dataref but cannot create one.

They are split this way because XPPython3 callbacks run inline with X-Plane's
flight loop, so anything slow there costs frame rate.

Plus a third, optional one: **the GUI** (`src/glasslinkxp/gui/`), which is a Tk
window over the same CLI. It implements no part of the pipeline -- it spawns
`python -m glasslinkxp.main <subcommand>` and shows what it said, so
it cannot drift into doing something the documentation does not describe, and
so a crash in capture or OCR takes down a child rather than the window. It
could not be otherwise: `cmd_run` calls `signal.signal`, which only works on
the main thread, and Tk owns that. The GUI stops that child by closing its
stdin (`run --stop-on-eof`), with a signal only as the fallback -- see *Stop
is closing a pipe* below.

```
src/            <- the zip: install.cmd, install.ps1, pyproject.toml, uv.lock,
                   .python-version, README.md, LICENSE, config.example.toml,
                   profiles/default.toml, example.toml, c172.toml and
                   sr22.toml (the only profiles that ship)
src/glasslinkxp/
  main.py       CLI: run [--stop-on-eof], gui [--tray], list-windows,
                     manage-windows, calibrate, dump-cells, dump-colors,
                     dump-radios [--profile] [--region], bench,
                     screen-template, profiles, tune, synth, migrate-config
  capture.py    Windows Graphics Capture, plus a PNG backend for offline work
  windowmgr.py  opens/sizes/places the PFD and MFD pop-outs; the Windows calls
                are injectable, so the policy is tested without Windows
  monitor.py    per-display waiting/capturing state machine: lets `run` start
                before X-Plane, attach as pop-outs appear, and outlive the sim
  command.py    fires X-Plane commands over the web API (the pop-out commands)
  strip.py      strip crop, 12-cell split, per-cell preprocessing
  ocr.py        Tesseract, label vocabulary, CellResult
  color.py      border-ring sampling, HSV background classification
  radios.py     which row of the NAV/COM frequency boxes is selected: cyan
                counted per half of a [radios] rectangle, decided relatively
                (0 rather than a guess); the glasslinkxp/radio/* datarefs
  pipeline.py   DisplayPipeline.process(): one frame -> 12 CellResults, plus
                a RadioReading per configured box, outside the gate
  publish.py    WebSocket / REST / console publishers
  screens.py    softkey pages: the one parser of the [[screen]] format, and
                ScreenLibrary, which looks them up tier by tier
  profiles.py   the profile files: default.toml and one per aircraft, which
                one an aircraft selects (acf beats icao, a tie selects
                nothing, no match = default alone), and the two tiers
  aircraft.py   reads the loaded aircraft over the web API (acf_ICAO, and the
                plugin's glasslinkxp/aircraft/acf) and swaps every pipeline
                onto its profile's pages with the default ones behind them,
                resetting the change gate, and its
                radio boxes ([radios]), which need no reset; hands the
                monitor its window titles ([windows])
  config.py     frozen dataclasses + TOML loader (reading only; the window
                and migrate-config both change config.toml in place, through
                gui/configio.py's change(), which keeps its comments)
  version.py    reads the VERSION file the release build stamps; logged on the
                first line of every command
  configmigrate.py  on update, reconciles a kept config.toml with the settings
                this version has, labels.txt with its vocabulary, and the
                pages we shipped in the kept profiles (see migrate-config)
  gui/          the window (see docs/GUI.md). Five pages: Monitor, Strip
                position, Stream Deck and Settings (tabs.py), and Aircraft
                with its softkey page and NAV/COM editors (aircraftpage.py).
                app.py is the frame: the daemon started on opening and
                restarted on a change, saving, and watching the files for
                changes made elsewhere. wizard.py: what is wrong, and which
                page fixes it. status.py: the one place what the daemon has
                said is kept. configio.py and profileio.py change config.toml,
                labels.txt and the profiles in place, keeping comments.
                painting.py: how Windows repaints and scales the window.
                tray.py, autostart.py, instance.py, appid.py: the tray icon,
                start at Windows login, one window per session, and the
                process's Windows identity. Only app.py, page.py, tabs.py,
                aircraftpage.py, widgets.py and theme.py import Tk; the rest
                is tested without a display
```

`src/` and an installed copy are the same shape: `uv sync` runs *in* `src/`
here and in `%appdata%\GlassLinkXP` there, and the venv, the launchers and
config.toml sit beside the package in both. That is why `prefs.project_root()`
is simply the package's parent.

## The lesson this codebase was built on

Most of the time spent on this project went into **guessing at pixels that
could not be seen**, and most of those guesses were wrong.

A fixed unsharp-mask setting tuned against synthetic DejaVu glyphs made the
live display *worse* -- it turned a `0` into a `B`. Four separate theories for
one unreadable digit (page-segmentation mode, blank-contrast threshold, a
slashed zero, edge clipping) were each plausible, each tested, and each wrong;
the actual cause was closed counters filling in during thresholding, and it was
only found once the user sent a picture of the preprocessed cell.

So:

- **Measure before you tune.** If you are choosing a threshold, a colour, or a
  filter strength, add a diagnostic that prints the real values from a real
  capture first. `tune`, `dump-cells`, `dump-colors`, `calibrate` and
  `screen-template` all exist because of this.
  A test suite proves a classifier's *logic*; only a live capture proves its
  *threshold values*. `tests/test_color.py` and the live run between them have
  closed the `[color]` case -- keep both halves in mind when adding any other
  classifier, because passing tests are not evidence that a threshold is right.
- **This applies to any number a human will look at a pixel through**, not just
  numbers the pipeline reads. *A preview of a diagnostic image is part of the
  diagnostic.* The closed-counter bug was only found once someone saw a
  picture of the preprocessed cell, which is what `dump-cells` writes -- and a
  viewer that resamples that picture hides the very thing it was opened to
  show. That is why the window enlarges a capture with nearest-neighbour
  only. Framing
  constants that only decide layout need no measurement, but they do need to be
  one named constant: two numbers describing one affordance (a handle drawn at
  one size and grabbed at another) is the `FIELD_WIDTH` problem in miniature.
- **Synthetic frames are for regression, not calibration.** `synth.py` renders
  softkey strips for the test suite. They do not use X-Plane's font and must
  never be the basis for a tuning decision.
- **Prefer a mechanism that cannot be wrong over a value that must be right.**
  The sharpening *ladder* (try several, keep what the vocabulary agrees with)
  replaced a single tuned value for this reason. Page lookup replaced trying
  ever harder to recognise a ten-pixel digit.
- **Say what was verified and what was not.** Most of this was written on Linux
  with no Windows and no X-Plane, and a session on Windows still may not have
  the sim running. Claiming something was executed when it was not wastes the
  user's time discovering it.

## Things that will catch you out

**Publishing dispatches on the Python type of the value, not a registry.**
`publish(values: Mapping[str, Value])` sends a `str` as base64 into a Data
dataref and a number bare into an Int one. X-Plane types the dataref, so the
daemon and the plugin have to agree without either checking: send a number to a
name the plugin registered as `Type_Data` and the write fails at the sim, not
here. Adding a dataref means touching both sides.

**The version is written by the build, into the zip, never into the tree.**
`src/pyproject.toml` says `0.0.0` and so does the `glasslinkxp` block in
`src/uv.lock`; a release stamps the tag into both, because `uv sync --locked`
-- what `install.ps1` runs on the user's machine -- refuses to run when the
lock and the manifest disagree about the project's own version. That is
measured: bumping `pyproject.toml` alone makes `uv lock --check` report the
lockfile out of date.

A third file, `glasslinkxp/VERSION`, is the only one the *running* app reads
(`version.py` at import; `main()` logs it on the first line of every command
and the window shows it bottom-right) and **it does not exist in a checkout**:
the build creates it for a release only, so a clone finds nothing and reports
`NO_VERSION`. It shipped checked-in at `0.0.0` once, and a clone then claimed
`0.0.0` -- a number, in logs and bug reports, for a build nobody released. Do
not add it back to the tree; `.gitignore` carries it, and `make_zip.py` skips
any it finds. So there is nothing to bump by hand for a release, and
`tools/make_zip.py` is the only thing that writes a version. If you find
yourself editing a version number, stop and read *Releasing* in
`docs/DEVELOPER.md`.

**The plugin may only import the standard library.** It runs inside XPPython3's
own bundled Python 3.12, not this project's venv. No numpy, no requests.

**Field width is set in three places that must agree**: `FIELD_WIDTH` in the
plugin (changing it needs an X-Plane restart -- the buffer is allocated at
accessor registration), `publish.field_width` in config, and every PilotsDeck
button address the user has written (`:s16`). Out of step means truncated or
garbage labels, and each move costs the user a re-edit of every button. The
number is not really "16 bytes"; it is "as much as the vocabulary needs", so
what keeps it honest is a test that walks every label in `labels.txt` through
`encode_field` at the plugin's own `FIELD_WIDTH` (`test_plugin.py`), not the
constant. Add a label longer than 15 bytes and that test fails, which is the
moment to decide -- with the re-edit cost in view -- between shortening the
label and moving all three places again.

**Change gating caches post-processing results.** A cell whose pixels have not
moved is served from cache, and that cache holds the result from *after* page
lookup. Re-running a later stage over cached results makes it re-derive its own
earlier output -- which shipped once as a bug where corrections were re-reported
as confirmations. Note what the gate is *for*: skipping OCR, which is
expensive. Background colour is classified outside it, on every cell of every
frame, because a softkey becoming selected changes the background while leaving
the label identical -- so anything cheap that must not miss that case belongs
outside the gate too.

**Which way up a cell is drawn is measured on the border ring, and the ring
is the only place that has no glyphs in it.** A softkey is light-on-dark
normally and dark-on-light when selected, so polarity has to come out of the
pixels. `strip._background_is_white` used to count bright pixels in the
*middle* of the cell and assume the glyphs were the minority there, and that
cost a bug report: on a live MFD, TERRAIN and NEXRAD came out of preprocessing
still white-on-black while DCLTR-1 -- a longer word, same cells, same
geometry -- read perfectly. What crosses the line is the ink coverage of the
middle band, which depends on the crop *and on which letters the word is made
of*; there was no crop tight enough to predict from, and the fix was not a
better threshold on that quantity but a different quantity.

`color.py` had already worked this out for the colour stage and says so in its
own docstring, naming the failure ("the assumption `preprocess_cell()`
makes"). The ring measurement was simply never wired through. It is now, and
both stages share one `ring_fraction`. Over the corpus the ring separates the
two cases by 0.83 where the middle band separated them by 0.41.

**Polarity comes from `color.classify_cell`, the same call that publishes
`/bg`.** One measurement answers both, so they cannot disagree about a cell.
That matters because the obvious alternative -- a bright-pixel fraction over
the binarised ring -- has a floor, and a live display is under it: A band is clean
only while the glyph stays out of it, and nothing keeps it out: a tall glyph
reaches the top and bottom bands, a full-width word the left and right ones,
and the contamination lifts a dark cell's fraction while lowering a light
cell's. Measured on rendered words, varying only how much of the cell height
the glyph fills: at 55% the populations are 0.09 / 0.91 apart, at 80% they are
0.77 / 0.84, at 90% they overlap -- and taking the worst single edge instead
of the whole ring is worse still (0.59 / 0.56). A 27 px cell whose label
nearly fills it is in that regime. Do not answer a report from there by moving
`ring_fraction` or `LIGHT_BACKGROUND_RING`; there is nothing to move it to.

The fix was not a threshold but a different statistic, and it was already in
the tree: `color.border_ring_bgr` takes a per-channel **median** of the *raw*
ring, which does not move at all until contamination passes half the ring,
where a mean moves with every pixel. Same ring, same question. Across every
crop above, the median reads V 8 for a dark cell and V 235 for a light one,
with `value_max` at 60 between them -- it does not degrade at all. It had been
driving `/bg` correctly the whole time while polarity used the fragile
statistic beside it.

**`_crop_to_content` runs after the polarity is settled, and that ordering is
load-bearing.** It was moved ahead of it so the fallback ring reading would
see the label's own background rather than the surround around a highlight
box. Its guard -- four or more rows and columns more than half bright -- was
described in the comment as "a box and never a row of glyphs", and that is
false: a full-width word at a tight vertical crop satisfies it. A hit was then
read as "light background", overriding `classify_cell`, so a cell measured
correctly as black came out white-on-black anyway -- with `dump-cells`
printing `background black` on the line above the picture that disagreed with
it. The shape of a crop is not evidence about polarity when a real
measurement is in hand.

The opposite-polarity rung stays as the backstop, and the vocabulary decides
there: `retry_opposite_polarity` is that decision, and
`SoftkeyReader._rank` is what keeps it honest: a retry wins only by landing on
a known label. Tesseract reads *something* out of a cell that is the wrong way
up, with a confidence that means nothing, so without that rule a cell that
does not read hands its answer to the most confident garbage -- publishing a
wrong label and blaming the polarity in the debug line for a cell whose
polarity was fine. Both stages default the same way: ambiguous means the
common case, which is black. Do not put the centre test back.

**Softkey pages belong to an aircraft, and swapping them resets the gate.**
A page is looked for in the loaded aircraft's profile first, and in
`profiles/default.toml` only when none there matches (`ScreenLibrary`'s tiers,
built by `profiles.library_for`). The order is literal: nothing is compared by
name, and a tie in the first tier applies nothing rather than moving on. Page
lookup "corrects" a shaky cell to its page's label, so the wrong aircraft's
page turns a right reading wrong -- the SR22's ENGINE over the Phenom's
SYSTEM is the report that made this.

**A default page applies to every aircraft.** Including ones that have a
profile, wherever their own pages do not match. So put in `default.toml` only
what is the same everywhere, `labels` as well as `match`: one label that
differs (the SR22's ADF/DME in cell 7) is written over a right one that read
badly. An MFD page is the likeliest mistake, and none ships.

Any code that changes which pages a pipeline uses must go through
`DisplayPipeline.use_screens`, which drops the change-gating cache: the cache
holds post-lookup results, so the old aircraft's corrections would otherwise
survive until a softkey was pressed.

**An update may not put back what the user took out.** The installer keeps the
user's `profiles` folder, so a page we shipped and have since fixed wins over
the fix until `migrate-config` updates it, and a page or file of ours that is
not in their folder is either new or one they deleted. `profiles.shipped`, the
profiles as last shipped, is what tells them apart, as `labels.shipped.txt`
does for the vocabulary: kept through the update by `install.ps1`, compared
with `profiles.new` (this version's), then replaced by it. Guessing there is
expensive: a deleted page put back ties with the one that replaced it, and
then neither is used. So a page that could fit the same strip as one of
theirs is never added either. `configmigrate.SHIPPED_BEFORE` stands in for the
record on the first update from a release that kept none; it is closed, and a
page that changes from now on needs no entry. Comparing whole files does not
work -- a real install's old pages sat in a file with its owner's `[radios]`
added.

**A window's title belongs to an aircraft too, and is read before it is looked
for.** `[windows]` in a profile is laid over config.toml's `window_title` one
display at a time, by `config.with_window_titles`; so anything that looks for a
window must be given a config that has been through it -- `titled` in `cmd_run`,
`_for_loaded_aircraft` in a one-shot -- never the one that was loaded. A command
that forgets works in every aircraft but the ones this is for. And a management
pass must not run ahead of the identity read (`before_windows` in `monitor.py`):
on the wrong title an open pop-out looks missing and gets its command fired, and
that command is a toggle, so it closes.

**The radio boxes answer 0 rather than guess, and ship only measured rectangles.**
`radios.decide` lets a row win only by beating a floor *and* the other row
by a ratio, so anything that makes both rows cyan or neither -- dimming, a
stray rectangle, an aircraft that draws the box differently -- publishes 0,
never the wrong row. Do not "fix" a report of 0 by lowering
`radio_min_fraction` or `radio_ratio` toward 1: ask for `dump-radios` output
first, which prints both halves' fractions and the median hue of the text.
The thresholds came from one JPEG (live readings in five aircraft have since
landed well inside them), and config.toml ships no `[radios]` rectangle because
any would be a guess about every aircraft's pop-out. The SR22 and C172 profiles
carry boxes because they were measured on live captures at the default 1280x960
size window management sets; a profile for another aircraft gets boxes on the
same terms or none. The C172 frames the selected frequency in cyan rather than
colouring its digits, so a rectangle there must hold the whole frame. Like colour, the boxes are measured outside the change gate.

**The built-in strip position and window titles are measurements, at one
size.** `StripGeometry`'s defaults and `default_displays()`' titles
(`pilot-1000`, `center-1000`) were read off a live X-Plane 12 at 1280x960,
which is why a fresh install reads without calibrating. The previous defaults
had never been measured and sat on the bezel. The synthetic frames are drawn
at `DEFAULT_WINDOW_SIZE` with this geometry so the test suite exercises the
numbers that ship. Do not change them from a screenshot.

**A page's `match` is two or three keys, never the page.** `labels` is the
whole page; `match` is the few keys that say which page it is. Every match key
must read above `screen_match_confidence` on the same frame, and lookup only
runs on frames where some cell read badly -- so a page matched on all its
confident keys is lost the moment its weakest one dips, which is exactly when
it was needed. The SR22 profile shipped that way, copied from what
`screen-template` then printed (every confident cell). The command now
proposes at most `screens.MATCH_CELLS`, and `test_packaging.py` holds every
shipped page to it. Choose match keys from a live `-v` reading: clean, well
above the floor, and constant while the page is up -- not a mode key whose
highlight follows the aircraft, not DCLTR, which changes label in place.

A key other pages have in the same cell identifies nothing. BACK is on nearly
every sub-page and IDENT on three PFD pages, so a page matched on those two
matches its neighbours, and when their own pages are not found it is applied
to them. `screens.choose_match_cells(others=)` is therefore given the pages
already known on the display, by `screen-template`, and prefers keys none of
them has, unless that leaves fewer than two; the window's page editor says when
the marked keys are all on another page.

**A label missing from `labels.txt` costs more than a wrong reading.** It is
reported raw, which is usually right, so it looks harmless -- but it can never
score an exact match, so it never stops the ladder early and walks every
variant on every change. CAUTION and WARNING were missing; adding them took
one synthetic page from 19 preprocessing passes to 9. If a page seems
expensive, check the vocabulary before the ladder.

**The pop-out size in the config is not the size capture receives, and the
best size is a peak rather than an end.** `windowmgr` asks Windows for a
client size and does nothing about display scaling, so at 125% the captured
frame is 25% larger than the figure in `config.toml`. And the panel is drawn
from a fixed texture and scaled, so a larger window interpolates while a
smaller one discards -- both read worse than the middle. Measured on one live
display: 1024x768 worse, the 1280x960 default best, 10% above the default
worse. Two versions of the docs got this wrong in opposite directions before
anyone measured it. It is a per-machine tunable; `bench` reports mean
confidence and how many cells landed on a known label, which is the
instrument, and `list-windows` reports the client size capture really gets.

**Which Windows paths the suite covers depends on where it is run.** On
Windows it stops a real daemon by closing its stdin, shows that the daemon
does not stop on it without the flag (`test_gui_runner.py`; both run on Linux
too), and reads back from a real window that its repaint flags are cleared
(`test_gui_painting.py`). The test that kills the daemon's *parent* runs on
Linux only.

Nowhere does it cover: capture, window enumeration, resizing and placement,
the installer scripts, anything touching a live X-Plane, `os.startfile`, the
pystray icon itself, the `winreg` Run entry, the named mutex, the
AppUserModelID `appid.py` sets, and whether the DWM calls in `titlebar.py`
colour anything. The decisions around those are tested against fakes; the calls
that reach Windows are not.

**Stop is closing a pipe, not sending a signal.** The GUI runs under
`pythonw.exe`, which has no console, and `CTRL_BREAK_EVENT` goes through
`GenerateConsoleCtrlEvent`, which only reaches processes sharing the sender's
console -- so a signal-only Stop would fall through to `terminate()` and skip
the daemon's `finally` (measured: a child started with no console never sees
the event). Instead the daemon
runs with `--stop-on-eof` and the GUI holds its stdin open
(`CommandRunner(stop_by_closing_stdin=True)`); closing it is Stop, and the OS
closes it when the GUI dies, so the daemon is never orphaned. The signal stays
as the second step. The flag is opt-in on purpose -- `run < /dev/null` would
otherwise exit at once -- and for the same reason only the daemon's runner
gets a pipe: a one-shot child's stdin is `DEVNULL`, which a `--stop-on-eof`
child would read as "stop now".

**Nothing on the tray's thread may touch Tk -- `root.after` included.**
pystray calls its menu callbacks on its own thread, and the single-instance
listener has another. Both only ever `put` an action name on `app.actions`,
which `app._poll` drains on the Tk thread with the children's output. If you
find yourself calling into the window from a callback, put it on the queue.

**Never let a ttk control stretch, and keep `painting.py`'s repaint flags.**
Either one brings back a window that drags behind the mouse as it is resized.
The theme draws a ttk control by tiling images, so one that grows with the
window costs in proportion to its area on every step: 35 ms for a button,
against about 1 for a plain `tk.Frame`. So a row that fills the window is plain
Tk and the ttk control in it keeps its size; `test_gui_app.py`
(`test_no_themed_control_stretches_with_the_window`) fails otherwise. And Tk's
window classes ask Windows to repaint every widget on every step whether or
not it moved; `painting.repaint_only_what_changed` clears that, which took a
page from 57 ms a step to 18. The measurements are in *Drawing it* in
`docs/GUI.md`.

**Only `[window_management]` sizes or moves a window, and nothing else does at
all.** Opening a capture finds its window and changes nothing about it. There
was briefly a per-display `manage_window_size` / `window_size` beside it, and
two settings fixing one window's size needs a rule about which wins -- making
the loser a setting that is quietly ignored, which is how the window once came
to draw a tickbox that did nothing. If you are about to add a second way
to size a window, don't.

**A frame from a closed window is not a frame.** `_LatestFrame` goes empty for
good once the capture reports `on_closed`, and `run` treats that as "reopen the
pop-out and build a new source" -- a WGC session does not outlive its window,
so there is nothing to reconnect. It shipped without that rule and the bug hid
itself completely: the slot kept serving the last frame of a closed pop-out, so
the labels froze where they were, the starved-display warning never fired
because frames were still arriving, and the recovery never ran. If you are
tempted to serve a cached frame when a source has nothing, this is why not.

**A window's size and its position are measured from different rectangles.**
`WindowInfo.width/height` is the *client* area, because that is what capture
sees; `WindowInfo.x/y` is the *window* origin, because that is the corner
Windows positions by. The difference is the frame, which `_set_window`
measures rather than assumes. Do not "fix" them into agreement.

**Any code that parses another module's output is a coupling, and every one
needs a test that builds its input by calling the real producer.** Never a
pasted sample: a sample records what the formatter did for one easy case, and
the cases that break are the ones nobody thinks to paste. That is not
hypothetical. The window used to parse what `list-windows` printed, which is
formatted with `repr`; `repr` switches to double quotes when a title contains
an apostrophe, and a hand-typed fixture hid it until a window called
`Cirrus SR22's PFD` vanished from the list with "No windows matched" on
screen. Parsers therefore live in `gui/logparse.py`,
never beside their caller, so this is enforceable by looking in one place.
Adding a parser means adding a row here and a format-then-parse test.

None of these couplings is visible to the type checker:

| if you change | the test that fails |
| --- | --- |
| a subcommand or a flag in `main.py` | `test_gui_commands.py` -- every argv the GUI can build is parsed by `build_parser()`, and every subcommand is either one the window runs or in `commands.NOT_OFFERED` with a reason |
| what `_format_row` prints | `test_gui_logparse.py` -- it formats a `DisplayResult` and parses it back |
| which displays `manage_windows` reports as managed | `test_capture.py` -- `sources_for` must not resize a window window management already sized |
| what `screen-template` prints | `test_gui_logparse.py` -- `parse_page` is fed the real command's output over synthetic frames; `test_gui_aircraft.py` hands the page editor what it printed for the argv the editor built |
| the files `calibrate` writes | `test_gui_canvas.py` -- the window's own argv is run through the real command, and its picture is looked for |
| `main.LOG_FORMAT` | `test_gui_logparse.py` -- `failure_reason`, what the status bar says when a command fails, is fed a real failure's records laid out with it |
| the order of the preprocessing variants | `test_tuning.py` -- `pipeline.variant_ladder` and `tuning._variants` are run over one config and compared. `pick_best` stops early, so the order decides the answer, and the tuner's whole claim is that what it measures is what the daemon will do |
| a field on any config dataclass | `test_gui_schema.py` -- a field must be in `gui/schema.py` or in `NOT_DESCRIBED` with a reason; `test_gui_app.py` checks that the Settings page shows exactly the ones said to be on it |
| `strip_rect` or `cell_rects` | `test_gui_geometry.py` and `test_gui_canvas.py` -- the Strip position page draws what `cell_rects` returns, and both check it against the real thing |
| `clipped_edges` or `CLIP_MARGIN` | `test_gui_checks.py` -- the margin is 0 because the ink extents were measured across the corpus, and a test keeps that measurement true; the Strip position page and `run -v` share the function |
| a page's `key`, or which page fixes a problem | `test_gui_wizard.py` -- every page `wizard.FIX` names is in `tabs.PAGES`, and everything that can be a problem has a fix |
| a flag `tools/make_zip.py` takes, or how the version is stamped | `test_release.py` -- the workflow's own `python tools/make_zip.py ...` line is parsed by `build_parser()`, and the manifest and the lock are checked to agree about the version |
| the state lines in `monitor.py` (`WAITING_FOR_XPLANE`, `CAPTURING`, ...) | `test_gui_logparse.py` -- `parse_capture_state` is fed the records a real `CaptureMonitor` logs, laid out with `main.LOG_FORMAT` |
| the profile lines in `aircraft.py` (`AIRCRAFT_PROFILE`, `AIRCRAFT_DEFAULT`, ...) | `test_gui_logparse.py` -- `parse_profile_line` is fed the records a real `ProfileTracker` logs, over `.acf` names with spaces and parentheses and a profile name with an apostrophe |
| the radio lines in `radios.py` (`RADIO_SELECTED`, `RADIO_UNKNOWN`) | `test_gui_logparse.py` -- `parse_radio_line` is fed the records a real `RadioBoard` logs |
| what `dump-radios` prints (`radios.DUMP_REGION` / `DUMP_ROW` / `DUMP_VERDICT`) | `test_gui_logparse.py` -- `parse_radio_dump` is fed the real command's output over a synthetic frame with boxes on two displays; `test_gui_nav_com.py` hands the NAV/COM editor the real command's output for the argv the editor built |
| `dump-radios --region` (`config.region_argument` / `parse_region_arguments`) | `test_main.py` -- the GUI's argv, built from `region_argument`s, is run through the real command; `test_gui_nav_com.py` runs the editor's own `--region` through it too |
| `radios.region_rect` or `half_rects` | `test_gui_geometry.py` -- `geometry.region_geometry` / `half_pixels` (what the NAV/COM editor draws) are compared with them over several frame sizes; `test_gui_nav_com.py` reads the box and its midline back off the canvas |
| any state, profile or radio line the Monitor page shows | `test_gui_status.py` -- `DaemonStatus` is fed the real producers' lines; `test_gui_background.py` takes them through the Monitor page to the tray tooltip |
| where the installer puts this version's profiles (`profiles.new`) and keeps the last version's (`profiles.shipped`), or the order it does it in | `test_packaging.py` reads `install.ps1` and compares the names with `configmigrate.NEW_PROFILES_DIR` / `SHIPPED_PROFILES_DIR` |
| `configio.change` | `test_config_migrate.py` as well as the window's own tests -- an update edits `config.toml` through it, and must keep every value and comment |
| `profiles.parse_profile` / `parse_default` / `load_profiles`, or the profile format | `test_gui_profileio.py` -- what the window writes (a new profile, one switched on, pages and `[radios]` added, changed or removed) is read back with the daemon's own parser, and the shipped files must survive an edit byte for byte outside the part changed |
| the radio dataref names (`radios.DATAREF_NAMES`) or their type | `test_radios.py` reads `RADIO_DATAREFS` out of the plugin's source and compares; `test_plugin.py` checks they are writable Int; `test_radios.py` checks the board hands the publisher Python ints |
| the `[windows]` format of a profile, or how titles reach what looks for a window | `test_gui_profileio.py` and `test_gui_aircraft.py` -- what the window writes is read back with the daemon's parser; `test_main.py` runs every command that opens a window over a profile that names one |
| the `[radios]` format (`config.parse_radios`) | `test_gui_configio.py` -- a `[radios]` table survives a change to another setting, and one the window writes is read back with it; `test_config_migrate.py` -- an update keeps it as written |
| which files in `src/profiles/` ship | `test_release.py` -- only `SHIPPED_PROFILES` in `tools/make_zip.py` (`default.toml`, `example.toml`, and `c172.toml` and `sr22.toml`, recorded on live displays); a developer's own aircraft profiles must not reach the zip, and `.gitignore` must un-ignore each shipped one. `test_packaging.py` checks each aircraft they were recorded on gets its own profile with no tie, and that their `[radios]` are the boxes measured live at the default window size |
| the Windows login entry `autostart.build_command` writes | `test_gui_autostart.py` -- the line is split by the C runtime's rules and what follows `-m glasslinkxp.gui` is parsed by that module's own `build_parser()` |
| `--stop-on-eof`, or which runner holds its child's stdin | `test_gui_app.py` -- the argv `start_daemon` builds carries the flag *and* the daemon's runner holds a pipe; `test_gui_runner.py` stops a real `run --stop-on-eof` that way, and kills its parent to show it is not orphaned |
| a switch `install.ps1` passes to `scripts/install-xplane-plugin.ps1` | `test_packaging.py` -- they are separate processes, so a switch the other does not declare fails only at the end of a real install |

Fix the GUI in the same commit; do not weaken the test. A GUI that has drifted
from the daemon still looks like it is working, which is what makes it worth a
test rather than a comment.

## Working on it

```
uv sync --project src --locked   # the venv lands in src/.venv
python -m pytest -q              # all offline, keep them green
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
xvfb-run -a python -m pytest -q
```

The window itself can be driven headlessly the same way, which is how it was
checked: `xvfb-run -a python -m glasslinkxp.gui`, with `PIL.ImageGrab` for
screenshots. Point it at `frames/` (Settings › Advanced › Read saved frames) and
every page works with no X-Plane and no Windows.

Every command takes `--image <png|dir>` in place of live capture, so the whole
pipeline runs without Windows or X-Plane. `-v` prints a line per cell showing
the raw OCR string, what it snapped to, confidence, and any substitution.

`-c config.toml` selects a config; `-v` and `-c` work before or after the
subcommand.

## Updating the documentation

Docs here are load-bearing -- they are how the next session avoids repeating a
week of dead ends. When you change behaviour, update the docs in the same
commit, not afterwards.

| if you change | also update |
| --- | --- |
| a pipeline stage, or the order of stages | the flowcharts in `docs/PIPELINE.md` |
| how the pop-out windows are opened, sized or placed | the *Managing the pop-out windows* flowchart and rationale in `docs/PIPELINE.md`, and the `[window_management]` block in `src/config.example.toml` |
| anything printed by `-v` | the "Reading the debug output" table in `docs/PIPELINE.md` |
| a config setting, or its default | `gui/schema.py` (the help text is the documentation), then regenerate `docs/CONFIGURATION.md` -- a test fails until you do -- and `src/config.example.toml` |
| a CLI subcommand or flag | the command list in `CLAUDE.md`, `docs/TROUBLESHOOTING.md` and `docs/AIRCRAFT.md` where they name it, and `gui/commands.py` -- `test_gui_commands.py` fails until it is one the window runs or is in `NOT_OFFERED` |
| a page of the window, or how it runs a command | `docs/GUI.md`, including its flowchart and the page table, the places `README.md`, `docs/AIRCRAFT.md` and `docs/TROUBLESHOOTING.md` name what is on the page, and its picture in `docs/images/` |
| what Monitor says is wrong (`wizard.py`), or when the daemon starts or restarts | the *Monitor* and *The daemon runs whenever the window does* sections of `docs/GUI.md`, *If something looks wrong* in `README.md`, and `docs/TROUBLESHOOTING.md` |
| anything a CLI subcommand prints that the GUI reads | `gui/logparse.py` -- and its format-then-parse test; see *Things that will catch you out* |
| a config dataclass field | `gui/schema.py` -- see *Things that will catch you out* |
| dataref names, types or field width | *Make your own buttons* in `README.md`, the Stream Deck profile in `docs/PilotsDeck-profile/`, the plugin docstring, `src/config.example.toml` |
| what has been tested on real hardware | the *Verified offline* / *Not verified here* sections of `docs/DEVELOPER.md` |
| how a release is built, versioned or published | the *Releasing* section of `docs/DEVELOPER.md` |
| what every command prints before it starts | the *Reading the debug output* section of `docs/PIPELINE.md` |
| the aircraft profile format or its matching rules | the `profiles.py` docstring, `src/profiles/example.toml` (users copy it) and `default.toml`, the *Per-aircraft profiles* section of `docs/PIPELINE.md`, *Set up your aircraft* in `README.md`, and `docs/AIRCRAFT.md` |
| which aircraft profiles ship, or the aircraft they cover | the feature list and *Set up your aircraft* in `README.md`, and *What's included* in `docs/AIRCRAFT.md` |
| the radio box detector, `[radios]`, or its datarefs | the *NAV/COM tuning box* section of `docs/PIPELINE.md` (and its debug-output table), *Show which radio is selected* in `README.md`, *NAV/COM boxes* in `docs/AIRCRAFT.md`, the `[radios]` block in `src/config.example.toml` and `src/profiles/example.toml`, the plugin docstring |
| what either installer asks the user, or installs for them | *Install* in `README.md`, *What an update changes* in `docs/TROUBLESHOOTING.md`, and the script's own comment-based help (`.DESCRIPTION`) |

**The Mermaid diagrams in `docs/` must be re-rendered to confirm they still
parse.**
A malformed diagram renders as an error graphic on GitHub, not a build failure,
so nothing else will catch it:

```
npx -y @mermaid-js/mermaid-cli@11 -i docs/PIPELINE.md -o /tmp/render.md \
  -p /tmp/pc.json      # pc.json: {"args":["--no-sandbox"],"executablePath":"<chromium>"}
npx -y @mermaid-js/mermaid-cli@11 -i docs/GUI.md -o /tmp/render-gui.md -p /tmp/pc.json
```

Check the output SVGs contain real nodes and no "syntax error" text.

**Write commit messages that explain why**, and distinguish what was measured
from what was assumed. The git history is the main record of which approaches
were tried and rejected, and that record is what stops the next session
re-trying them.

## Conventions

- Branch from the current `main`; open a PR against `main`. There is no PR
  template -- write the body plainly, with an explicit note of what was
  verified and what could not be.
- End every commit message with:

  ```
  Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>
  ```

- Do not put a model name in commits, PR bodies, code comments, or any other
  file in the repository.
- The `labels.txt` vocabulary and the pages in `src/profiles/` are meant to
  be edited by users. Keep them commented and readable rather than terse.
