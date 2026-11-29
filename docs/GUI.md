# The window

`glasslinkxp gui` opens a window over the same commands the CLI has. It exists
because the people this project is for are pilots rather than programmers, and
the setup it needs -- find a window title, discover where a strip of pixels
sits inside it, and write both into a TOML file -- is a lot to ask of somebody
at a command prompt.

For what the daemon does once it is running, see [PIPELINE.md](PIPELINE.md).

## What it is, and what it is not

The GUI runs no part of the pipeline itself. Every button spawns
`python -m glasslinkxp.main <subcommand>` and shows what it said.

```mermaid
flowchart LR
    subgraph GUI["glasslinkxp gui  (Tk, one process)"]
        TABS["Tabs<br/>collect arguments"]
        DOC["config.toml<br/>read and written here"]
        OUT["Output panes,<br/>pictures, softkey board"]
    end

    TABS --> ARGV["commands.build_argv()<br/>-c config.toml -v run --publisher console"]
    ARGV --> DAEMON["child: main.py run<br/>long lived, Start / Stop"]
    ARGV --> ONESHOT["child: calibrate, dump-cells,<br/>dump-colors, bench, tune, ..."]
    DAEMON -->|"stdout + stderr,<br/>line by line"| OUT
    GUI -.->|"stdin: a pipe held open,<br/>closed = stop"| DAEMON
    ONESHOT -->|"stdout + stderr"| OUT
    ONESHOT -->|"PNGs, JSON"| OUT
    DOC --> ARGV
```

Three consequences, and all three are the reason for the shape:

* **The GUI cannot drift from the documentation.** It has no second
  implementation of anything to drift *with*. A bug reproduced in the window
  reproduces on the command line, and the exact command is printed above every
  run's output so it can be pasted into a shell or an issue.
* **A crash in capture or OCR takes down a child, not the window.**
* **Stop is something the operating system delivers, not a flag the GUI
  sets.** The daemon's stdin is a pipe the GUI holds; closing it ends the run
  through the same `finally` Ctrl-C reaches, which closes the WebSocket, the
  Tesseract API and the capture sources. See *Stopping the daemon* below.

`cmd_run` also calls `signal.signal`, which only works on the main thread --
which Tk owns. Running the daemon in-process was never an option.

## Two children, never one

The daemon is long lived and the user starts and stops it deliberately;
everything else is a one-shot that finishes on its own. They get separate
process slots so that pressing **Take a picture** cannot silently kill a
running daemon.

Both are drained by one `after` callback, `app._poll`, twenty times a second,
and it reschedules itself in a `finally`. That is not tidiness. Tkinter
*catches* an exception raised inside an `after` callback -- it reports it and
returns -- so a reschedule written as the last statement is skipped by any
failure above it, and the polling stops for good while the window carries on
looking healthy: no more log lines, no board, no `Finished` event to put the
Start button back. One bad line of output reaching one tab's handler is
enough, and under `pythonw.exe` the traceback goes to a stderr nobody can
see. So the loop survives a handler that raises, and says so in the status
bar with a count and the traceback kept on the app (`poll_failures`,
`last_poll_error`) -- kept alive is not the same as kept quiet.

## Stopping the daemon

Stop, Quit and the tray's Stop all end in `CommandRunner.stop()`, and for the
daemon that is a sequence, each step given four seconds to work before the
next:

1. **Close the daemon's stdin.** The GUI starts it as `run --stop-on-eof`
   with stdin a pipe that the daemon's runner holds open
   (`CommandRunner("daemon", stop_by_closing_stdin=True)`). A thread in the
   daemon blocks reading that pipe; at end of file it sets the same
   `threading.Event` the signal handlers set, and within one loop period the
   loop leaves through its `finally`, logging `stdin closed, shutting down`
   and then `stopped: ...`.
2. **CTRL_BREAK_EVENT** on Windows, SIGINT to the child's process group
   elsewhere. The daemon still handles both.
3. `terminate()`, then 4. `kill()`.

The first step exists because the second may never arrive. On Windows the
GUI runs under `pythonw.exe`, which has no console, and `CTRL_BREAK_EVENT`
travels through `GenerateConsoleCtrlEvent`, which only reaches processes
attached to the caller's console; the daemon is started with
`CREATE_NO_WINDOW` into one of its own. Read from the Win32 documentation
rather than measured -- there is no Windows here -- but if it holds, a
signal-only Stop fell through to `terminate()` after four seconds every time,
and the daemon's `finally` never ran. A pipe needs no console and no signal.

It also covers a case Stop cannot: **the GUI dying.** A window killed from
Task Manager, or one that crashes, calls nothing -- but the operating system
closes every handle a dead process held, the pipe's write end included, so
the daemon reads end of file and shuts down cleanly instead of running on
unattended with nothing left to stop it. On Linux that is a test
(`test_gui_runner.py` kills a parent holding the pipe with SIGKILL and waits
for the daemon's `stopped:` line); on Windows it is what the pipe semantics
say should happen, not something anyone has run.

Two rules keep it from going wrong the other way:

* **Watching stdin is opt-in.** Without `--stop-on-eof` the daemon ignores
  its stdin, because `run < /dev/null`, or a scheduler that starts it with no
  stdin, would otherwise read end of file at once and exit. Nothing written
  to the pipe is interpreted; only its end means anything.
* **Only the daemon's runner holds a pipe.** Every one-shot child gets
  `DEVNULL`, and a `--stop-on-eof` child given `DEVNULL` would stop the moment
  it started. The flag is a fixed argument of `commands.RUN` and the pipe is a
  property of `app.daemon`; `test_gui_app.py` checks the two together, through
  the argv `start_daemon` actually builds.

## Running in the background

The window can step out of the way and leave the daemon running: an icon in
the notification area (the "tray", by the clock) stands in for it, and Windows
can start the whole thing at login. Three choices, all on the Run tab under
*In the background*, plus one flag:

| Choice | Stored in | What it does |
| --- | --- | --- |
| Close to the tray | `gui.json` (`close_to_tray`) | The close button hides the window instead of quitting. Quit moves to the icon's menu. |
| Start monitoring when opened | `gui.json` (`start_monitoring_on_open`) | Presses Start for you once the window is up. |
| Start with Windows, in the tray, monitoring | the registry, read back every time | A per-user `HKCU\...\Run` value named `GlassLinkXP`. |
| `gui --tray` | the command line | Open hidden in the tray and start monitoring. What the login entry runs. |

All of it is the window's business, not the daemon's, so none of it is in
`config.toml` -- the same reasoning as the rest of `gui.json`: that file is
the daemon's, people copy it between machines and paste it into bug reports,
and whether a window closes to the tray has no business in either. The login
entry is not in `gui.json` either: the registry *is* the record, and a copy
would be a second answer that goes stale the moment somebody removes the entry
from Task Manager's Startup tab.

```mermaid
flowchart TB
    subgraph THREADS["other threads -- never touch Tk"]
        MENU["tray menu click<br/>(pystray's thread)"]
        SECOND["a second launch<br/>(listener thread)"]
        BACKEND["icon came up / failed<br/>(pystray's thread)"]
    end
    MENU -->|"put('start')"| Q[("app.actions<br/>queue.Queue")]
    SECOND -->|"put('show')"| Q
    BACKEND -->|"put('tray-ready')"| Q
    POLL["app._poll, 20 Hz,<br/>on the Tk thread"] -->|drain| Q
    POLL --> H{"action"}
    H -->|show| SHOW["deiconify, lift"]
    H -->|start| START["the Run tab's own start()<br/>same argv as the button"]
    H -->|stop| STOP["app.stop_daemon()<br/>same as the Stop button"]
    H -->|quit| QUIT["stop the daemon, save<br/>gui.json, remove the icon"]
    RUN["Run tab state line<br/>Running / No frames from mfd / Stopped"] -->|monitoring_changed| ICON["icon colour,<br/>tooltip, menu"]
```

Four things hold it together, and each is the answer to a way it could go
wrong:

* **Nothing on another thread touches Tk.** pystray runs its own message loop
  and calls the menu's callbacks there, and the single-instance listener has a
  thread of its own. Tk is not thread-safe, and that includes `root.after`,
  which is a Tcl call like any other. So a callback does exactly one thing --
  puts an action's name on `app.actions` -- and the poll loop that already
  drains the children's output drains that too. The rule is structural rather
  than remembered: the callbacks are given `queue.Queue.put` and nothing else.
* **The tray presses the Run tab's buttons; it has none of its own.** Start
  on the menu calls `RunTab.start`, the method the button calls, so the argv
  is the same to the character (`test_gui_background.py` compares them), and
  the icon's tooltip is the Run tab's state line. The icon cannot describe the
  daemon differently from the tab, or start it differently from the button.
  That is also why the Run tab's rate and *Stage timings* are now remembered
  (with the publisher, which already was): a daemon started at login must use
  what the tab shows. *Single pass* deliberately is not -- remembered, it would
  make every background start read one frame and stop.
* **Never hide into nothing.** Closing hides only when the preference is on
  *and* the icon has reported itself up; otherwise the close button quits,
  exactly as before. A background launch withdraws the window first and then
  waits for the icon: if it fails, or has not appeared within ten seconds, the
  window comes back with a status line saying why. A process with no window
  and no icon is one the user cannot see, stop or even tell is there.
* **Only on Windows.** `tray.load_backend` returns no icon on any other
  platform, and that is measured rather than cautious: under Xvfb pystray's X11
  backend logs "Failed to dock icon" and then calls the setup callback with
  the icon marked visible anyway, so "the icon is up" cannot be trusted there.
  The import is guarded beyond `ImportError` for the same reason -- with no
  `DISPLAY`, `import pystray` raises `Xlib.error.DisplayNameError`. Elsewhere
  the checkbox is greyed out and closing always quits.

A background launch that cannot sensibly run hidden says so instead: with
nothing configured yet it opens the window on the setup wizard; with a config
file that cannot be read it opens the window on the error rather than starting
a daemon over the defaults standing in for the file; and a Start that fails
validation brings the window back before showing its dialog. Each of those
decisions is `tray.launch_plan`, tested without a display.

When the daemon stops on its own while the window is hidden, the icon shows a
notification saying so -- with the window gone it is the only place left to
say it.

### Starting at login

The entry is

```
"<install>\.venv\Scripts\pythonw.exe" -m glasslinkxp.gui -c "<config.toml>" --tray
```

`pythonw.exe` so no console opens at every login (`autostart.windowless_interpreter`
picks it even when the window itself was started from a console).
`-m glasslinkxp.gui` rather than `-m glasslinkxp.main ... gui`, although both
take `--tray`: `main` loads the config before anything opens and, correctly
for a command line, exits 2 over a file that does not validate. Under
`pythonw.exe` at login that is a process that logs to a stderr that does not
exist and leaves -- no window, no icon (measured: `main -c broken.toml gui`
exits without opening anything). `glasslinkxp.gui` is what the desktop
shortcut runs; it opens the window and says what is wrong with the file.
Logging in behaves like double-clicking the shortcut, with `--tray` added.

Every argument is quoted by the Microsoft C runtime's rules
(`autostart.quote`), and the test suite splits the result with an
implementation of the same rules and feeds what follows the module through
`glasslinkxp.gui.__main__.build_parser()` -- the coupling table below has the
row. Read back, an entry for another install folder or another config file is
*stale*: the box stays ticked (the user did turn it on), the line says what it
runs, and **Point it at this install** rewrites it. Comparisons ignore case
and slash direction, as Windows paths do.

A Run entry has no working directory -- the desktop shortcut sets one, the
registry cannot -- and the "Open folder" buttons resolve the folders the
children write relative to it. So `--tray` resolves `-c` to an absolute path
and then changes to the install folder before building the window.

### One window per session

Closing to the tray and starting at login make a second copy easy to start by
accident: double-click the shortcut while the first sits in the tray, or open
the window before the login entry has fired. Two copies would run two daemons
over the same pop-outs, each overwriting the other's datarefs.

So the first window takes a lock -- a named mutex (`Local\GlassLinkXP.gui`,
per login session) on Windows, `flock` on a file elsewhere; the operating
system releases both when the process ends, however it ends, so a crash cannot
leave a stale lock behind. A later launch that cannot take it never opens a
window. Launched by hand, it asks the first to come forward over a loopback
socket whose port and a random token sit in `gui-instance.json` beside the
preferences; launched by the login entry, it leaves quietly, because a window
popping up at login because somebody opened one a moment earlier would be a
surprise. The token means a stale file pointing at a port some other program
now owns cannot be mistaken for an answer. If nobody answers, the second
launch still does not open: the lock says somebody is running, and a message
box says where to look.

## The setup wizard is a bar, not a tab

Setup is six steps done in five different tabs, and the first version of it
was a list of them on the **Start here** tab with a "go there" button each.
That is not a walkthrough. It can send somebody off to do a step and then has
nothing further to say: they finish, and finding out what came next meant
navigating back to a tab they had left and remembering which of six things
they had already done.

So the walkthrough is a band across the top of the window instead, above the
notebook, and it stays there while the user works in whichever tab the step
needs. Pressing **Next** opens the next step's tab for them.

```mermaid
flowchart LR
    LAUNCH["gui opens"] --> Q{"config.toml<br/>found?"}
    Q -->|no| W["wizard bar up,<br/>step 1"]
    Q -->|"yes, but setup was<br/>closed part way"| R["wizard bar up,<br/>at the stored step"]
    Q -->|yes| T["the remembered tab"]
    W --> STEP
    R --> STEP
    STEP["show step:<br/>select its tab"] -->|Next| CHECK{"does it<br/>look done?"}
    CHECK -->|yes| STEP
    CHECK -->|no| ASK["ask, do not refuse"]
    ASK -->|"go on anyway"| STEP
    ASK -->|cancel| STEP
    STEP -->|"Finish / Close setup"| HIDE["bar down,<br/>step remembered"]
```

Three things make it a wizard rather than a nag:

* **It creates `config.toml`.** Pressing Next on step one writes one, seeded
  from `config.example.toml`. Every tab that saves a setting degrades to
  "this is only set for now" with no file open, so a walkthrough that did not
  make one would spend five steps quietly discarding the user's work.
* **It survives being closed.** The step is kept in the preferences, so
  closing the window half way through setup is not the same as abandoning it;
  the bar comes back where it was, and the Start here tab's button says which
  step it would resume at.
* **The checks ask, they never block.** Two of the six steps are somebody
  looking at a picture and deciding it is right, which nothing here can see,
  and the two checks that do exist (a window chosen per display; a strip
  position moved off the built-in default) can be fooled by a hand-edited
  config. A check that cannot tell a finished step from an unusual one, but
  refuses anyway, only teaches people to click past it -- the same reasoning
  as the calibration editor's clipping warning.

The steps live in `gui/wizard.py` with no Tk in it, so the list, its order and
the checks are testable without a display (`tests/test_gui_wizard.py`); the
band itself is `widgets.WizardBar`, which is told what to draw and knows
nothing else; `app.py` owns the one instance and drives it. Each step names
its tab by class name through `tabs.tab_index`, so reordering the tab strip
cannot leave a step pointing somewhere else.

## The tabs

| Tab | Runs | For |
| --- | --- | --- |
| Start here | `synth` | What this is, a button that starts or resumes setup, and a way to try the whole thing with no X-Plane. |
| Run | `run` | Start/stop, the publisher, the rate, debug output, and a live board of the twelve softkeys per display. Under *In the background*: close to the tray, start monitoring when opened, and start with Windows -- see [Running in the background](#running-in-the-background). |
| Find windows | `list-windows`, `manage-windows` | Pick the pop-out windows off a list; applying one writes `window_title` into the config. Only X-Plane's own windows are listed unless *Show every window* is ticked. *Set up pop-outs* opens, sizes and places the PFD and MFD, then lists again -- what you are here to do is pick a window, and the ones worth picking are the ones that now exist. Windows only. |
| Calibrate | `calibrate` | Draw the strip on the captured frame with the mouse, judge it in a magnified close-up, and work through three steps. The MFD copies the PFD unless told otherwise. See below. |
| Cells | `dump-cells`, `tune` | Every cell as Tesseract receives it, next to the raw crop. Type what a cell should read, queue the page, repeat on other pages, then Run tuning searches sharpening/upscale/threshold settings that fix a queued cell without breaking another. See below. |
| Colours | `dump-colors` | Each cell's ring BGR/HSV and how it classified, with the rows drawn in the colour they were called. |
| Vocabulary | -- | `labels.txt` in an editor. |
| Settings | -- | Every setting in the config file, as a form, plus a raw TOML editor. `[radios]` -- the NAV/COM box rectangles -- is not in the form (`schema.NOT_IN_THE_FORM` says why; they want drawing on a frame) but is carried through a save untouched, and the Raw file tab edits it. |
| Tools | `bench`, `synth` | Timings, and synthetic frames. |

`PagesTab` (`screen-template`, records a softkey page into `screens.toml`) is
still defined and tested but deliberately left out of `TAB_CLASSES` in
`tabs.py` -- the page-lookup feature it authors for stays on, it just is not
exposed to users yet.

## The Cells tab: true resolution over density

The prep picture is shown at its true pixel size (or an integer multiple),
never shrunk to fit its box: `ImageView(allow_shrink=False)` skips the
LANCZOS-shrink branch in `_load_scaled` entirely. That is not a stylistic
choice -- `CLAUDE.md` records that this project's hardest bug (a closed
counter filling in during thresholding) was found only once someone saw a
picture of the preprocessed cell, and a smoothed-down preview of a strictly
binary image can hide exactly that. The tab used to shrink this preview to
34% of native size to fit six columns in the window; that made it decorative
rather than diagnostic.

The box itself has no configured size, and is not `pack_propagate(False)`: it
sizes to whatever picture it is given, rather than the picture being made to
fit a size guessed from one geometry. A first version fixed the box at
~320x152 -- this project's own default `StripGeometry` -- and combined with
`allow_shrink=False` that clipped the bottom of a real, differently
calibrated strip's taller cells instead of blurring them, which is the same
failure in a new shape. There is no size that is right for every geometry;
letting the box follow the picture is.

True resolution does not fit twelve cells in one screen, so the grid, the
tuner controls and the output pane all live inside one `ScrollableFrame`
rather than being packed directly into the tab. That is deliberate beyond
just "it doesn't fit": with three things below the top controls each wanting
their own minimum height and no way to tell `pack` which one may give space
back, an oversubscribed tab does not shrink its content gracefully -- it
picks something to squeeze, arbitrarily, and previously that was the output
pane and (once its overflow reached the window's own packing) the status bar,
both crushed to a 1px sliver. Scrolling the lot together removes the fight
instead of trying to referee it, and the same failure mode is why the status
bar is now packed *before* the notebook in `GuiApp._build` -- pack gives
space to slaves in the order they were packed, and a widget asked for after
one with `expand=True` gets whatever that one left, which for an overflowing
tab is nothing.

The same rule applies *inside* the status bar. It carries two things: the
message on the left and the version in the bottom-right corner, and the
version is packed first for exactly the reason above -- the message expands,
so anything packed after it would be squeezed out by a long one. The version
is there because a screenshot is how most of what this window does gets
reported, and a screenshot carries no log; it is `display_version()` over the
same `glasslinkxp/VERSION` file the CLI logs on its first line, so the window
and the log cannot disagree about which build somebody is running. A checkout has no version file -- the
release build creates it -- so a dev build reads `NO_VERSION` there rather
than a number nobody stamped.

## Queueing a page for the sharpening tuner

**Add this page** copies the cells you typed an expected label for into their
own folder under `tuning/queue/` rather than recording the live `dump-cells`
output folder directly. Reading a different page overwrites that same
`{display}_{cell:02d}_raw.png` files in place -- it is the same folder every
time, on purpose, so **Open folder** always shows the latest capture -- and a
queued case that pointed at it directly would silently start being checked
against a *different* page's pixels the moment a second page was captured,
while still carrying the first page's expected labels. That shipped once:
three pages queued, and the search reported no improvement possible no matter
what, because most of the labelled cells were being compared against the
wrong picture. **Clear queue** removes the snapshot folder along with the
in-memory queue.

## The calibration editor

This is the one tab that does something the CLI cannot, and it is the tab the
whole setup lives or dies on: nearly every bad reading later turns out to be a
box in the wrong place, and nobody can look at `x = 0.0273` and say whether it
is right.

So the strip is drawn on the captured frame with the mouse -- press **Draw a
new box** and drag from any corner to the opposite one -- and then made exact
in three steps, in this order:

1. **Place the top-left corner.** Every other number is measured from it: set
   the width before the left edge and you have to set it again afterwards.
2. **Bring in the other two edges** by setting the width and height.
3. **Trim the cells**, so each green box holds one whole label and no
   separator bar.

Each step brings its own nudge buttons, its own arrow-key bindings and its own
view: the close-up magnifies the top-left corner for step 1, the bottom-right
for step 2, and shows the whole strip for step 3. All three come from one table
(`CALIBRATION_STEPS` in `tabs.py`), so the panel, the buttons and the keys
cannot describe different things.

Nudges are in **frame pixels**, not fractions. "Just inside the edge of the
strip" is a statement about pixels, and asking someone to convert it into a
change in the fourth decimal place of a fraction is asking them to do
arithmetic to press a button.

```mermaid
flowchart LR
    PNG["calibration/&lt;display&gt;_raw.png<br/>written by the calibrate command"] --> CANVAS
    subgraph CANVAS["GeometryCanvas"]
        VIEW["geometry.View<br/>frame pixels ↔ canvas pixels"]
        DRAW["draw / move / drag a handle"]
    end
    DRAW --> GEOM["StripGeometry<br/>the one working copy"]
    GEOM --> NUM["the six numbers"]
    NUM --> GEOM
    GEOM --> RECTS["strip.cell_rects()"]
    RECTS -->|"the green boxes"| CANVAS
    GEOM --> SAVE["config.toml"]
```

The important arrow is `strip.cell_rects()`. The canvas does **not** work out
where the cells are; it draws what the function `split_cells` slices with. A
second implementation would be a calibration editor capable of disagreeing
with the thing it calibrates, and the user would line the boxes up carefully
against a picture that was lying to them. `tests/test_gui_canvas.py` reads the
green rectangles back off the canvas and compares them with `cell_rects` for
several geometries.

### One calibration for both displays

The PFD and MFD pop-outs are normally the same size and shape, so the strip
position that works for one works for the other -- and calibrating a display
well is enough work without doing it twice. So the displays after the first
one default to copying it: their Calibrate screen shows no editor, just a
panel saying whose numbers they are using and a tickbox to stop. Untick it and
that display gets the full editor and its own entry in the config.

With the box ticked, a save from the Calibrate tab writes the same geometry to
every display, whichever one is selected -- which is what makes the panel's
copy button and the editor's Save the same action reached from two places.

The choice lives in the GUI's preferences, not in `config.toml`. The daemon
needs explicit numbers for every display and gains nothing from knowing where
they came from, and a config file that says what it means is worth more than
one that has to be resolved. That does mean the choice can be missing -- a
config written before this existed, or a fresh install -- and an unset choice
is answered from the numbers themselves: linked only if the geometries already
match. Somebody who calibrated their MFD separately does not get it silently
overwritten the first time they open the window. It is also self-healing: if
the preference is ever lost, the same comparison recovers the right answer,
because saving is what makes the geometries match or differ in the first place.

One thing it does not police: the Settings tab still shows a geometry group
per display and will happily let you edit a follower's numbers directly. The
next save from the Calibrate tab will overwrite them.

### The clipping warning

The editor can show where the boxes are, but not what is inside them. So it
runs the daemon's own crop over the captured frame and asks the question
`run -v` asks of every cell: does the ink reach the outermost pixel? Cells
that do are drawn **amber** instead of green, named in a line under the
close-up, and listed in a confirmation when **Save** is pressed.

It is asked, not refused. The check has both kinds of error -- a label drawn
hard against the edge of its own cell reports a clipping that is really the
sim's layout, and a crop that has slipped wholesale onto a separator bar or a
solid background reports nothing at all. A warning that blocked the save would
eventually be worked around by whoever hit the false positive, at which point
it has taught them to ignore it.

The margin is zero pixels, and that is a definition rather than a tuned value.
It began as 2% of the cell width; measuring the ink extents across the offline
corpus at a geometry known to be right showed that long labels legitimately
come within *one* pixel of the crop edge, while nothing correctly cropped ever
reaches the outermost pixel. There is no gap between "close" and "cut" to put
a percentage in. `tests/test_gui_checks.py` keeps that measurement as a
regression across every synthetic frame.

The check costs about five milliseconds, which is slower than a drag produces
changes, so it is debounced: free while the mouse is moving, immediate once it
stops. Blank cells are skipped on the same test the pipeline uses to decide a
cell never reaches OCR -- the G1000 leaves plenty of softkeys empty, and every
one of them would otherwise report ink touching nothing at all.

Two things in there are worth knowing about:

* **The view is computed on demand, not cached.** Redrawing is debounced, so a
  cached mapping goes stale for a tenth of a second after any resize -- and
  every press in that window would be mapped through the old scale and land
  somewhere the user never clicked. This was a real bug, found by the first
  test that drove a real mouse drag.
* **"Draw a new box" has to be a button.** Once a box is on screen there is
  nowhere left to start a fresh drag: near an edge is a resize, inside is a
  move. That is correct behaviour for an editor, and it is why drawing is
  something you ask for rather than a gap you have to find.

**Debug output** appears twice on purpose: once in the header, where it applies
to whatever command any tab runs, and once on the Run tab beside Start, because
that is where somebody chasing a bad label looks for it. Both are views of one
Tk variable, so they cannot disagree. It becomes `-v` on the child's command
line and is therefore fixed for the life of that child -- toggling it while the
daemon is running says so in the status bar rather than appearing to do
nothing.

The settings that are remembered between sessions -- the frame source, debug
output, the publisher, the Run tab's rate and stage timings, and the two
background choices -- are Tk variables on the app rather than on the tab that
shows them, because `app.save_prefs` is what writes the preferences file and a
tab-local copy is a copy that can disagree. Anything a
command writes a *folder* of is declared once, as `output_option` on the
`CommandSpec`, so the "Open folder" buttons and the child cannot end up
looking in different places.

The frame source at the top of the window is the shared `--image` argument. Set
it to a PNG or a folder of PNGs and every tab reads from saved pictures instead
of a live window, which is how the whole GUI can be used -- and is tested --
with no Windows and no X-Plane.

## The couplings, and what holds them

The GUI reads several things it did not write. Both are pinned by a test, so a
change to either fails the suite rather than the user's window:

| The GUI parses | Written by | Held by |
| --- | --- | --- |
| the argv every button builds | `main.build_parser()` | `tests/test_gui_commands.py` parses every possible argv with the real parser, and asserts the GUI covers every subcommand the CLI has |
| the daemon's `[pfd] 1:INSET \| ...` log rows | `main._format_row()` | `tests/test_gui_logparse.py` formats a `DisplayResult` with `_format_row` and parses it back |
| the `list-windows` lines the Find windows tab lists | `capture.WindowInfo.__str__()` | `tests/test_gui_logparse.py` formats a real `WindowInfo` and parses it back, over titles with quotes, backslashes and non-ASCII in them, and over the negative screen coordinates a second monitor is addressed by |
| what `calibrate`, `dump-colors` and `screen-template` print | `main.cmd_calibrate` / `cmd_dump_colors` / `cmd_screen_template` | `tests/test_gui_logparse.py` runs each command over the synthetic frames and parses exactly what it printed |
| the waiting daemon's state lines (`waiting for X-Plane`, `pfd capturing`, ...) | the format constants in `monitor.py` | `tests/test_gui_logparse.py` runs a real `CaptureMonitor` through a whole session over a fake desktop, lays the records out with `main.LOG_FORMAT`, and parses each back. `parse_capture_state` is not read by any tab yet; it is there for the tray |
| the daemon's aircraft-profile lines (`aircraft E55P (Phenom300.acf): profile 'phenom300'`, ...) | the format constants in `aircraft.py` | `tests/test_gui_logparse.py` runs a real `ProfileTracker` through a series of aircraft, lays the records out with `main.LOG_FORMAT`, and parses each back. `parse_profile_line` is not read by any tab yet; `profiles` is in `commands.py`, so the argv is covered, but has no tab of its own |
| the daemon's radio lines (`radio com: 1 (pfd)`, and `-v`'s `pfd radio com: 1  cyan ...`) | the format constants in `radios.py` | `tests/test_gui_logparse.py` runs a real `RadioBoard` and a real `DisplayPipeline` over synthetic frames, lays the records out with `main.LOG_FORMAT`, and parses each back. `parse_radio_line` and `parse_radio_detail` are not read by any tab yet |
| what `dump-radios` prints | `radios.DUMP_REGION` / `DUMP_ROW` / `DUMP_VERDICT`, printed by `main.cmd_dump_radios` | `tests/test_gui_logparse.py` runs the real command over a synthetic frame with two displays' boxes and parses what it printed. `dump-radios` is in `commands.py` (so the argv is covered) but has no tab yet |
| the `[tuning_result]` block `tune` prints | `tuning.result_block` | `tests/test_gui_logparse.py` and `tests/test_tuning.py` both round-trip it through the real TOML parser |
| every config setting | the dataclasses in `config.py` | `tests/test_gui_schema.py` fails if a field is neither in `gui/schema.py` nor in `NOT_IN_THE_FORM` with a reason |
| where the strip and its cells are | `strip.strip_rect` / `strip.cell_rects` | `tests/test_gui_geometry.py` compares the editor's pixels with theirs; `tests/test_gui_canvas.py` reads the drawn boxes back off the canvas |
| whether a crop cuts a label | `strip.clipped_edges` | shared outright: the editor's amber boxes and `run -v`'s `CLIPPED?` are the same function |
| the Windows login entry it writes | `glasslinkxp.gui.__main__.build_parser()` | `tests/test_gui_autostart.py` splits `autostart.build_command`'s line by the C runtime's rules and parses everything after `-m glasslinkxp.gui` with that parser |
| what Start from the tray runs | `RunTab.start` | not parsed at all -- the tray calls the button's own method, and `tests/test_gui_background.py` checks the argv is identical either way |

Every one of those parsers lives in `gui/logparse.py`, not in the tab that
uses it, and every one is tested by *producing* its input -- formatting a real
object, or running the real subcommand over the synthetic frames -- rather
than from a sample pasted into the test. That is not a style preference. The
window-list parser was written from a sample typed into a comment beside it,
the sample had no apostrophe in it, and so the parser and its test agreed with
each other while disagreeing with the producer for every aircraft whose name
has one.

One coupling runs the other way: the Cells tab *writes* a `tune --truth` file
for `tuning.load_truth` to read, rather than parsing anything the CLI printed.
That writer (`configio.dumps_truth`) deliberately does not live in `tuning.py`
-- that module imports the pipeline (cv2, Tesseract) to do the searching, and
the GUI must never pull that into its own process just to serialise a form's
queued pages, the same reason `cmd_run` is a child rather than a function
call. `tests/test_tuning.py` holds the coupling the same way as the ones
above: it feeds `dumps_truth`'s actual output through the real
`tuning.load_truth` rather than asserting on a hand-typed TOML fixture.

The alternative to parsing the log rows was a second, machine-readable output
mode on `run`. That would be a second thing to keep correct, and a board fed
from a path the CLI does not use is a board that can agree with itself while
disagreeing with the daemon. What the board shows is what the daemon said.

## Files

```
glasslinkxp/gui/
  __init__.py   launch(); the message when Tk is missing
  __main__.py   python -m glasslinkxp.gui
  app.py        the window: shared state, the two child processes, the tab strip
  tabs.py       one class per tab
  widgets.py    output pane, image view, the softkey board, form helpers
  commands.py   every subcommand the GUI can run, as data, and argv building
  geometry.py   fractions ↔ frame pixels ↔ canvas pixels, and the clamping (no Tk)
  checks.py     runs the daemon's crop over the frame and reports clipped cells
  runner.py     child process + reader thread + event queue, and the stop
                sequence: close stdin, signal, terminate, kill (no Tk)
  logparse.py   everything the CLI prints, back into structures: the daemon's
                log rows, state lines, profile lines and radio lines,
                list-windows, calibrate, dump-colors, dump-radios,
                screen-template
  schema.py     every config setting, with the text that explains it
  configio.py   config.toml in and out, including the small TOML writer
  prefs.py      which config file was open last, the frame source, the debug
                flag, the publisher, the rate and timings, whether the
                displays share a calibration, and the background choices;
                not stored in config.toml
  tray.py       the notification-area icon: state -> tooltip, colour and menu,
                close-or-hide, what a background launch does, and the thin
                pystray adapter (no Tk; pystray imported only on Windows)
  autostart.py  the HKCU Run entry: the command line, its quoting, reading it
                back and spotting a stale one (winreg behind an interface)
  instance.py   one window per session: the lock, and the loopback channel a
                second launch uses to ask the first to show itself
```

Nothing outside `app.py`, `tabs.py` and `widgets.py` imports Tk, which is why
most of the GUI is tested without a display.

## Writing config.toml

Reading TOML is `tomllib`'s job and writing it is `tomli-w`'s. Neither is
this project's.

It was, briefly. The standard library reads TOML and does not write it, and no
library writes the comments that explained each setting, so `configio.py`
carried a small hand-written serialiser that emitted the values with the
schema's help text as comments beside them.

Both halves of that reasoning were wrong, and in an instructive way.

The comments were the weaker half: they lived in a file the form rewrites
every time somebody presses Save, which is a poor place for the only copy of
anything. They are now [`CONFIGURATION.md`](CONFIGURATION.md), generated from
`gui/schema.py` -- the same table the Settings form is built from, so the
document and the form cannot say different things, and a test fails if the
checked-in file falls behind:

```
python -m glasslinkxp.gui.schema > docs/CONFIGURATION.md
```

The writer was the worse half. It quietly assumed everything it met would be
a scalar or a short array in a one-deep table, and probing it found four ways
to be wrong on perfectly legal TOML: a display named `"G1000 PFD"` produced
`[display.G1000 PFD]`, which does not parse, so the file the GUI had just
saved could not be reopened -- and a nested table, an array of tables and a
top-level scalar were each **silently dropped**. `tomli-w` handles all four,
weighs nothing, and is somebody else's to maintain. The tests for those cases
are kept in `test_gui_configio.py` as a record of why, and to catch a future
attempt to hand-roll it again.

What remains here is the shape of a config document and the moving of values
in and out of a form -- plus three small things worth naming:

* **`strip_unset`.** `None` is how the form says a setting is not set, and
  TOML has no null; an absent key *is* the unset state, and is what the daemon
  reads back as `None`. Done on a copy, because the form still needs somewhere
  to put an empty box.
* **The files that come with the package.** `ocr.screens_file` and
  `ocr.labels_file` default to absolute paths *inside this checkout*, so a
  document built from the defaults would carry them, the form would show them
  as values, and the first Save would write them into `config.toml` -- pinning
  the configuration to one install, and stopping the daemon starting the day
  it moves. `config.example.toml` deliberately leaves them out for the same
  reason. So they are marked `package_default` in `gui/schema.py` (which
  implies `optional`): a document never carries them at their default, an
  empty box means "whatever the package ships with", and the current file is
  shown as a **hint drawn over the empty box** rather than as its contents.
  Hint, not placeholder text: a placeholder written into the widget is
  written into the variable the form serialises, which is the bug again.
* **The header comment.** Prepended as a string, not serialised -- it points
  at `CONFIGURATION.md` and warns that saving from the form does not keep
  comments.

Comments in an existing file are still lost when the form saves, so `save`
keeps the previous version as `<name>.bak`, and the **Raw file** tab writes
text through untouched for anyone who keeps notes in there.
