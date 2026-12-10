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
    ARGV --> DAEMON["child: main.py run<br/>long lived, runs while<br/>the window is open"]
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

The daemon is long lived and runs for as long as the window is open (see
*The daemon runs whenever the window does*); everything else is a one-shot
that finishes on its own. They get separate
process slots so that pressing **Take a picture** cannot silently kill a
running daemon.

Both are drained by one `after` callback, `app._poll`, twenty times a second,
and it reschedules itself in a `finally`. That is not tidiness. Tkinter
*catches* an exception raised inside an `after` callback -- it reports it and
returns -- so a reschedule written as the last statement is skipped by any
failure above it, and the polling stops for good while the window carries on
looking healthy: no more log lines, no board, no `Finished` event to start a
restart. One bad line of output reaching one tab's handler is
enough, and under `pythonw.exe` the traceback goes to a stderr nobody can
see. So the loop survives a handler that raises, and says so in the status
bar with a count and the traceback kept on the app (`poll_failures`,
`last_poll_error`) -- kept alive is not the same as kept quiet.

The same holds one level down. Each event, each tray action, and each of the
three stages of a drain (the daemon, the one-shot command, the action queue)
fails on its own and is counted the same way. With one `try` around the whole
drain, a raising handler lost the rest of its batch -- the `Finished` among
it -- and one that raised on every poll meant the action queue after it was
never drained, so the tray's Open, Start and Quit silently stopped working.

Quit is the one action that ends the drain it arrives in: it destroys the
root, so `quit_app` sets `app.quitting` first, and nothing after it -- the next
action, the icon's overdue check, the reschedule -- runs. (The Tcl interpreter
outlives `root.destroy()`, so the reschedule would not even fail; it would just
keep polling a window that is gone.)

## Stopping the daemon

A restart, Quit and the tray's Stop all end in `CommandRunner.stop()`, and for the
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
can start the whole thing at login. Two choices, both under Settings ›
General › *In the background*, plus one flag:

| Choice | Stored in | What it does |
| --- | --- | --- |
| Close to the tray | `gui.json` (`close_to_tray`) | The close button hides the window instead of quitting. Quit moves to the icon's menu. |
| Start with Windows, in the tray | the registry, read back every time | A per-user `HKCU\...\Run` value named `GlassLinkXP`. |
| `gui --tray` | the command line | Open hidden in the tray. What the login entry runs. |

There is no "start monitoring when opened": the window always does.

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
    H -->|start| START["the Monitor tab's own start()<br/>same argv as opening the window"]
    H -->|stop| STOP["app.stop_daemon()"]
    H -->|quit| QUIT["stop the daemon, save<br/>gui.json, remove the icon"]
    RUN["Monitor tab feeds every daemon line<br/>to app.daemon_status"] --> STATUS["status.DaemonStatus<br/>state line, aircraft, NAV/COM rows,<br/>last labels"]
    STATUS -->|monitoring_changed| ICON["tray tooltip, menu"]
    STATUS -->|notify_daemon_status| TABS2["header pills, Setup,<br/>Aircraft and NAV/COM tabs"]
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
* **The tray starts the daemon the way the window does.** Start on the menu
  calls `RunTab.start`, the method opening the window and a restart call, so
  the argv is the same to the character (`test_gui_background.py` compares
  them), and the icon's tooltip starts with the Monitor tab's state line (see
  *What the daemon says about itself* below for the rest of it). The icon
  cannot describe the daemon differently from the tab, or start it
  differently from the window. Stop on the menu is the one way to pause
  monitoring without quitting, and the Monitor tab shows a Start button for
  exactly as long as that lasts.
* **Never hide into nothing.** Closing hides only when the preference is on
  *and* the icon has reported itself up; otherwise the close button quits,
  exactly as before. A background launch withdraws the window first and then
  waits for the icon: if it fails, or has not appeared within ten seconds, the
  window comes back with a status line saying why. A process with no window
  and no icon is one the user cannot see, stop or even tell is there. "Fails"
  covers every way it can: a `start()` that raises at once (which posts
  `tray-failed` too, and the drain shows a hidden window whenever the icon
  says it failed, however that was learnt), a setup callback that raises, and
  pystray's loop returning without `stop()` having been called -- its win32
  message loop catches what it raises and returns normally, so the return
  itself is the only signal. A stopped icon is never "overdue".
* **Only on Windows.** `tray.load_backend` returns no icon on any other
  platform, and that is measured rather than cautious: under Xvfb pystray's X11
  backend logs "Failed to dock icon" and then calls the setup callback with
  the icon marked visible anyway, so "the icon is up" cannot be trusted there.
  The import is guarded beyond `ImportError` for the same reason -- with no
  `DISPLAY`, `import pystray` raises `Xlib.error.DisplayNameError`. Elsewhere
  the switch is greyed out and closing always quits.

A background launch that cannot sensibly run hidden says so instead: with a
config file that cannot be read it opens the window on the error rather than
starting a daemon over the defaults standing in for the file, and a start that
fails validation brings the window back before showing its dialog. Each of
those decisions is `tray.launch_plan`, tested without a display.

When the daemon stops on its own while the window is hidden, the icon shows a
notification saying so -- with the window gone it is the only place left to
say it.

"Saved frames, not X-Plane" on the icon is what the running daemon was
started with (`app.daemon_offline`, recorded by `start_daemon`), not what the
*Read saved frames* field says now: the field can be edited while the daemon
runs, and the icon describes the daemon. The menu is rebuilt only when its entries
change, not for every tooltip or colour change: it is set from the Tk thread
while pystray's own thread may be updating it after a click.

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
*stale*: the switch stays on (the user did turn it on), the line says what it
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

Two details keep that honest. A first window running elevated makes a mutex
an ordinary launch is not allowed to open, and `CreateMutexW` then returns no
handle with `ERROR_ACCESS_DENIED` -- which is counted as "somebody is
running", not as a failed call (only other failures fail open). And the
listener compares the token as bytes and wraps each connection in its own
`try`: as text, one stray non-ASCII byte made `hmac.compare_digest` raise
`TypeError` and ended the listener thread, after which every later launch was
told "already running" and nothing came forward.

## What the daemon says about itself

The daemon reports its state in log lines -- waiting for X-Plane, a window
captured or lost, a display starved of frames, the aircraft profile it
selected, the NAV/COM row it read -- each built from a format constant in the
module that logs it, and each read back by a parser in `gui/logparse.py`
whose test runs the real producer. Several places want to show them: the
Monitor tab's state card and its *Aircraft* / *Radios being tuned* card, the
header's two pills, the Setup checks, the Aircraft tab's *In use now*, the
NAV/COM tab's "the running daemon reads", and the tray icon's colour and
tooltip.

So there is one place they are kept: `status.DaemonStatus`, on the app as
`app.daemon_status`. The Monitor tab owns the daemon's output, exactly as it
owns the board rows, so it is the only thing that feeds it -- every line goes
to `DaemonStatus.feed` (a label row goes through `saw_frames` instead, which
notes that frames are arriving and keeps the labels for Setup's strip check,
so it is not parsed twice per frame) -- and when something
changed it repaints itself, updates the icon, and calls
`app.notify_daemon_status()` for every tab listening. None of them parses the
log a second time, so none of them can disagree with another.

| What it says | From | State line | Its colour |
| --- | --- | --- | --- |
| stopped | the Monitor tab, not the daemon | Stopped | grey |
| `waiting for X-Plane` | `monitor.WAITING_FOR_XPLANE` | Waiting for X-Plane | accent |
| a window lost or not found | `monitor.WINDOW_LOST` / `WINDOW_MISSING` | Waiting for the mfd window | amber |
| `no frames from mfd after ...` | `main.cmd_run` | No frames from mfd | amber |
| `X-Plane found`, then `pfd capturing` | `monitor` | X-Plane found, then Running | green |
| `aircraft E55P (Phenom300.acf): profile 'phenom300'` | `aircraft.AIRCRAFT_*` | -- (the *Aircraft* card, the header pill and the tray tooltip) | -- |
| `radio com: 1 (pfd)` | `radios.RADIO_SELECTED` / `RADIO_UNKNOWN` | -- (the *Radios being tuned* card and the tray tooltip) | -- |
| `[pfd] 1:INSET \| ...` | `main._format_row` | -- (the board, and Setup's *Softkey strip*) | -- |

Two rules:

* **Nothing outlives the run that said it.** Starting and stopping both
  forget everything. A stopped daemon has not "selected profile sr22", and a
  label still saying so would describe a process that no longer exists. Lines
  drained after the Monitor tab has seen the daemon stop are shown in the log
  but not believed.
* **Waiting for X-Plane hides the rest from the tooltip.** The last aircraft
  and rows are history while the sim is away, so the short forms the icon
  uses leave them out: `GlassLinkXP: Waiting for X-Plane`, not a stale
  `· SR22 · COM1`.

The tooltip is `GlassLinkXP: <state> · <aircraft> · <rows>` --
`GlassLinkXP: monitoring · E55P (phenom300) · COM1 NAV2` -- and it has to fit
`NOTIFYICONDATAW.szTip`, 128 WCHARs including the terminator, which pystray
passes to ctypes as is (a longer string raises inside pystray's own thread).
`tray.tooltip` keeps it within 127 by dropping the rows, then the aircraft,
before it ever cuts a word; `test_gui_tray.py` holds that.

## The daemon runs whenever the window does

There is no Start button. The window starts the daemon as it opens, and the
daemon does the waiting itself: for X-Plane, for each pop-out, and again after
the sim quits (`monitor.py`). Publishing while X-Plane is running is the whole
point of the program, so a button between the two was only ever a step to
forget -- and a stopped daemon cannot tell Setup anything.

What that takes from the window:

* **A change restarts it.** The daemon reads `config.toml`, `labels.txt` and
  its own flags once, at start. So `app.notify_config_changed` -- which every
  save goes through -- calls `restart_daemon`, as do the vocabulary's Save,
  the *Publish labels to X-Plane* and *Debug output* switches, and a new
  *Read saved frames* source. A restart is a stop and then a start *after*
  the `Finished` event (`app.daemon_finished`), never at once: the old process
  holds the pop-outs' capture sessions and the X-Plane connection until its
  `finally` has run. Aircraft profiles need no restart; the daemon re-reads
  them on its own.
* **Not publishing is a setting, not a state.** *Publish labels to X-Plane*,
  off, runs the daemon with `--publisher console`: it reads and shows the
  labels and sends nothing. It is remembered in `gui.json` (`publish`).
* **A first run makes `config.toml` without asking.** The built-in strip
  position and window titles were measured at the default pop-out size (see
  *Managing the pop-out windows* in PIPELINE.md), so a first run has nothing to set
  before it can read; what it needs is a file for the tabs to save into. It is
  written from `config.example.toml` into the install folder, and the window
  opens on Setup.
* **Tests do not start a real daemon.** `build(..., monitor=False)` opens the
  window without the start; every test fixture passes it unless the test is
  watching for starts through a patched runner.

## The frame: a menu, not a tab strip

Twelve tabs do not fit across the window, and most people need two of them.
So the tabs are grouped into six sections in a menu down the left
(`tabs.SECTIONS`, drawn by `widgets.NavMenu`), which the ☰ button folds to its
icons. A section with more than one tab shows a row of toggle buttons beside
its title to move between them (`widgets.PageBook`). The header carries the
aircraft the daemon reported and what the daemon is doing, as two pills.

The title bar above it is Windows' own, coloured to match rather than
replaced. Each time the window is mapped, `gui/titlebar.py` asks the Desktop
Window Manager for a dark title bar (`DWMWA_USE_IMMERSIVE_DARK_MODE`, 20, or
19 on Windows 10 before 20H1) and then for the header's own colour and text
colour (`DWMWA_CAPTION_COLOR` / `DWMWA_TEXT_COLOR`, 35 and 36, Windows 11
only), on the outer frame Tk reports through `wm frame`, and repaints the
frame. Windows 10 therefore gets Windows' dark grey rather than the header's
`#202020`, and a Windows older than that keeps a light bar and logs why. A
borderless window with a title bar drawn in Tk was the alternative, and was
not taken: it loses snapping, the resize edges, and the taskbar and Alt-Tab
entries, all of which would then have to be rebuilt by hand. Because the title
bar now shows the name, the header does not repeat it.

The icon is two shipped files beside the package, `gui/glasslinkxp.ico` and
`gui/glasslinkxp.png`, named by `gui.ICON_ICO` / `ICON_PNG`. On Windows the
window takes the `.ico` (`wm iconbitmap -default`), which carries its own
drawing at each size from 16 to 256 px for the title bar, the taskbar, Alt-Tab
and the desktop; elsewhere Tk reads no `.ico`, so it takes the 256 px PNG
(`wm iconphoto`). The tray shows the PNG, and the installer points the
desktop shortcut at the `.ico`. The tray icon is the same whatever the daemon
is doing -- the tooltip says that -- so there is one picture, not one per
state, and nothing draws it at runtime.

Each tab class names its section (`Tab.section`), and `TAB_CLASSES` is the
order they are added in. Tabs are still addressed by class name through
`tabs.tab_index` / `tab_widget`, so moving a tab between sections cannot leave
a button pointing at the wrong one.

The look is Sun Valley's dark theme (`sv-ttk`, applied in `theme.apply`) with
the palette and named fonts in `gui/theme.py`. Plain Tk widgets -- the label
board, the menu, the output panes -- take their colours from the same module.
If the theme cannot load, the window opens in the platform theme and logs why.

## Setup is a set of live checks

Setup used to be a bar of seven steps walked through with Next, with a check
behind some of them asking whether the *configuration* looked finished. Once
the defaults were measured rather than guessed, most people had nothing to do
in it but press Next. So the Setup page now asks the running daemon whether
each link in the chain works:

```mermaid
flowchart LR
    LOG["the daemon's log lines"] --> RUN["Monitor tab"]
    RUN --> STATUS["status.DaemonStatus"]
    STATUS --> FACTS["wizard.Facts"]
    VOCAB["labels.txt"] --> FACTS
    FACTS --> CHECKS["wizard.checks()"]
    CHECKS --> X["X-Plane:<br/>connected / waiting"]
    CHECKS --> W["Pop-out windows:<br/>capturing / not found → Change"]
    CHECKS --> S["Softkey strip:<br/>labels read / none / unknown → Adjust"]
    CHECKS --> D["Stream Deck buttons:<br/>the addresses to paste"]
```

The strip check is judged against the label vocabulary, and on purpose not
against a threshold: a strip on the bezel reads every cell blank, and one in
the wrong place reads strings that are not labels. Both are visible without
choosing a number. A blank cell on its own is a correct reading of a blank
softkey, so the problem state is *every* cell blank, or any label
`labels.txt` does not know -- which it names.

The Stream Deck check cannot see the Stream Deck. It lists the addresses with
a Copy button each: the softkeys (`:s16`, because they are Data datarefs read
as strings), their colour, and which COM and NAV radio the knobs tune (Int
datarefs, so no suffix, reading 1, 2 or 0 for "cannot tell").

The rules are in `gui/wizard.py` with no Tk in it (`tests/test_gui_wizard.py`);
the page is `tabs.SetupTab`, which only draws them. The two checks that have a
page to fix them name it by class name in `wizard.FIX_TAB`.

## The tabs

| Section › tab | Runs | For |
| --- | --- | --- |
| Monitor | `run` | What the daemon is doing, the aircraft and radios it reported, a live board of the twelve softkeys per display, and the activity log. A Start button appears only while the daemon is not running. |
| Aircraft › Profiles | `profiles`, `screen-template` | The aircraft profiles: which exist, which the running daemon chose, a new one for the loaded aircraft, each edited as text and checked with the daemon's parser, switched on and off, and a softkey page recorded straight into one. See *Aircraft profiles*. |
| Aircraft › NAV/COM boxes | `calibrate`, `dump-radios` | Draw where the NAV and COM frequency boxes are, on the same picture, see which row `dump-radios` reads as selected, and save them to config.toml or to one aircraft's profile. See *The NAV/COM editor*. |
| Setup › Checks | -- | The live checks above, and the Stream Deck addresses. |
| Setup › Windows | `list-windows`, `manage-windows` | Pick the pop-out windows off a list; applying one writes `window_title` into the config. Only X-Plane's own windows are listed unless *Show every window* is ticked. *Set up pop-outs* opens, sizes and places the PFD and MFD, then lists again. Windows only. |
| Strip position | `calibrate` | Draw the strip on the captured frame with the mouse, judge it in a magnified close-up, and work through three steps. Says whether what is saved is the built-in position or your own, and puts the built-in one back. The MFD copies the PFD unless told otherwise. See below. |
| Diagnostics › Cells | `dump-cells`, `tune` | Every cell as Tesseract receives it, next to the raw crop. Type what a cell should read, queue the page, repeat on other pages, then Run tuning searches sharpening/upscale/threshold settings that fix a queued cell without breaking another. See below. |
| Diagnostics › Colours | `dump-colors` | Each cell's ring BGR/HSV and how it classified, with the rows drawn in the colour they were called. |
| Diagnostics › Tools | `bench`, `synth` | Timings, and synthetic frames. |
| Settings › General | -- | Publishing on or off, the update rate (`app.loop_hz`), close to the tray, start with Windows, the configuration file, and for development a saved-frames source and debug output. See [Running in the background](#running-in-the-background). |
| Settings › All settings | -- | Every setting in the config file, as a form, plus a raw TOML editor. `[radios]` -- the NAV/COM box rectangles -- is not in the form (`schema.NOT_IN_THE_FORM` says why; they are drawn on the NAV/COM tab) but is carried through a save untouched, and the Raw file tab edits it. |
| Settings › Vocabulary | -- | `labels.txt` in an editor. |

`PagesTab` (`screen-template`, records a softkey page into `screens.toml`) is
still defined and tested but deliberately left out of `TAB_CLASSES` in
`tabs.py`. Recording a page is on the Aircraft tab instead, into a profile,
because a page belongs to an aircraft: the case that made profiles necessary
was a page recorded in one aircraft "correcting" another's. A page recorded
into the shared default from a tab of its own would be exactly the page that
does that, so that tab stays hidden.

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
one default to copying it: their Strip position screen shows no editor, just a
panel saying whose numbers they are using and a tickbox to stop. Untick it and
that display gets the full editor and its own entry in the config.

With the box ticked, a save from the Strip position tab writes the same geometry to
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
next save from the Strip position tab will overwrite them.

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

**Debug output** is a switch under Settings › General, and applies to
whatever command any tab runs. It becomes `-v` on the child's command line and
is therefore fixed for the life of that child -- so switching it restarts the
daemon rather than appearing to do nothing.

The settings that are remembered between sessions -- the saved-frames source,
debug output, publishing, the folded menu and close to the tray -- are Tk
variables on the app rather than on the tab that shows them, because
`app.save_prefs` is what writes the preferences file and a tab-local copy is a
copy that can disagree. Anything a
command writes a *folder* of is declared once, as `output_option` on the
`CommandSpec`, so the "Open folder" buttons and the child cannot end up
looking in different places.

*Read saved frames* under Settings › General is the shared `--image`
argument. Set it to a PNG or a folder of PNGs and every tab reads from saved
pictures instead of a live window, which is how the whole GUI can be used --
and is tested -- with no Windows and no X-Plane.

## The NAV/COM editor

Which row of the NAV and COM boxes is selected is read from one rectangle per
box, over the standby column of both rows (`radios.py`; *NAV/COM* in
[PIPELINE.md](PIPELINE.md)). Like the softkey strip, nobody can look at
`x = 0.77` and say whether it is right, so the rectangle is drawn on a
captured frame -- on a tab of its own rather than inside the Strip position tab.

**Why a sibling tab.** The strip editor is one rectangle per display with
cells in it, a three-step walk, and a "the MFD copies the PFD" link. The
radio boxes are up to two plain rectangles per display, and they belong to an
*aircraft* -- the SR22 has COM on the PFD and NAV on the MFD, a C172 both on
each -- so they need something the strip never does: a choice of where to save
them, config.toml's `[radios]` (every aircraft without its own) or one
aircraft's profile. Threading that choice and a `dump-radios` verdict through
the strip's step panel would make both harder to follow. What the two tabs
share is the part that must not differ: the picture (`calibrate`'s
`<display>_raw.png`, from the same folder, so a picture taken on either tab is
the one both show) and the drawing code -- `widgets.RegionCanvas` is a
`GeometryCanvas`, and a box is held as a one-cell, untrimmed `StripGeometry`
(`geometry.region_geometry`), so drawing, moving, the handles and the clamping
are the strip editor's own.

**What is drawn is what is counted.** The box is `strip_pixels` of that
geometry and its halves are `geometry.half_pixels`, and
`tests/test_gui_geometry.py` checks both against `radios.region_rect` and
`radios.half_rects` -- the functions `dump-radios` and `run` crop with --
over several frame sizes, including an odd pixel height, where the middle row
belongs to neither half. The dashed line is drawn where the counting splits,
not where it looks as if it ought to; `tests/test_gui_nav_com.py` reads it
back off the canvas.

**The verdict is `dump-radios`'s, spawned.** Check runs the command and
`logparse.parse_radio_dump` reads what it printed; nothing here measures a
pixel. The half the verdict picked is tinted (stippled, because a Tk canvas
has no transparency and the digits under it are what the verdict is about),
and the crop and the cyan mask the command wrote are shown beside it at their
true size -- `ImageView(allow_shrink=False)`, for the reason the Cells tab
gives: a smoothed-down picture of a mask is a different mask. Move the box
after checking and the tint goes and the sentence says to check again; a
verdict about other pixels is not a verdict about these.

```mermaid
flowchart LR
    DRAW["box drawn on<br/>the picture"] --> Q{"saved?"}
    Q -->|"no: as drawn"| REGION["dump-radios<br/>--region pfd:com:x,y,w,h"]
    Q -->|"yes, to a profile"| PROFILE["dump-radios<br/>--profile sr22"]
    Q -->|"yes, to config.toml"| DEFAULT["dump-radios"]
    REGION --> PARSE["parse_radio_dump"]
    PROFILE --> PARSE
    DEFAULT --> PARSE
    PARSE --> SHOW["tint the half it picked;<br/>crop and mask at 1:1"]
    SAVE["Save"] --> TARGET{"target"}
    TARGET -->|"Default"| CFG["config.toml [radios]<br/>tomli-w, via configio"]
    TARGET -->|"Profile"| PROF["profiles/sr22.toml [radios]<br/>tomlkit, comments kept"]
    CFG --> Q
    PROF --> Q
```

Before a box is saved it is measured with `dump-radios --region`, which takes
rectangles on the command line (`config.region_argument` writes them,
`config.parse_region_arguments` reads them through the same validator as
`[radios]`), so the check is of exactly what is on screen. Once saved, Check
asks with `--profile` when the target is a profile: that measures what
`profiles.radios_for` selects -- the rule `run` applies -- so it would show a
profile whose boxes were not where the editor thinks they are.

**Saving.** To config.toml through `configio.set_radios` and the usual
validate-then-`save` (tomli-w, no comments, `.bak` kept: the form owns that
file). To a profile through `profileio.set_radios`, which edits the file
with tomlkit and leaves every byte outside `[radios]` as it was -- see
*Aircraft profiles*. In a profile, no `[radios]` and an empty `[radios]` mean
different things to the daemon (config.toml's boxes apply / this aircraft has
none), so the editor keeps them apart: clearing the last box leaves an empty
table, and **Use config.toml's boxes** removes the table. config.toml is read
when the daemon starts; a running daemon picks up a saved profile within a few
seconds; the status line says which after a save.

Saving into a profile the Aircraft tab holds unsaved edits to asks first: the
two tabs write the same file, and the editor's text is the whole of it (the
Aircraft tab then asks again on its own Save -- see *Aircraft profiles*). And
if the profile *Save to* names disappears from the folder while boxes drawn
for it are unsaved, *Save to* becomes "(choose where to save)" and Save
refuses until a target is picked. Falling back to config.toml quietly, with
the boxes kept, would have applied one aircraft's boxes to every aircraft on
the next press.

Boxes drawn and not saved survive another tab saving the configuration (the
tab re-reads only what they are compared against). Choosing a different
*Save to* with boxes drawn and not saved asks whether to keep them for the
new target: drawing first and then deciding which aircraft they belong to is
the natural order, and silently swapping the drawing for the target's own
boxes would lose it.

## Aircraft profiles

A profile (`profiles.py`) is one aircraft's softkey pages and NAV/COM boxes,
in a TOML file people write by hand and fill with notes. The Aircraft tab
treats it as that:

* **Edited as text, like the vocabulary**, not turned into a form. A form
  would have to rewrite the file, and the notes are the point of it.
* **Validate is the daemon's own parser.** `profileio.check_text` runs
  `profiles.parse_profile` in this process -- `profiles.py` imports the
  config and screens modules and nothing heavier, so this is reading a TOML
  file, not running the pipeline -- and hands back the warnings it would log
  (an unknown section, a misspelt `[aircraft]` key) rather than leaving them
  in a log nobody reads. The list is `profiles.load_profiles` over the folder
  `config.profiles_directory` resolves, so the tab cannot list a profile the
  daemon would skip, or miss one it would load. A file that will not load is
  listed in red, opens in the editor, and says why; saving one asks first and
  does not refuse -- every other profile still loads.
* **Two changes are made for you, and they keep the comments.** *Switch
  on/off* sets `[aircraft] enabled`, and the NAV/COM tab writes `[radios]`.
  Both go through `profileio` and tomlkit, which edits a parsed document in
  place and writes back everything it was not asked to change.
  `tests/test_gui_profileio.py` holds that to the byte over the shipped,
  heavily commented example: switching it on changes exactly one line, and
  adding boxes then removing them gives back the original file.
* **A new profile** is made from an ICAO code and an `.acf` name -- typed, or
  filled in by **Ask X-Plane**, which spawns `profiles --live` and reads the
  aircraft off its line with `parse_profile_line` (that command prints the
  same sentence `run` logs, from `aircraft.selection_message`). The file is
  commented like the example, matches that aircraft, and starts with no pages
  and `include_default_screens = false`: a new aircraft with no pages has
  page lookup off, which corrects nothing, rather than the default pages,
  which is the bug profiles exist to fix.
* **Record a page** spawns `screen-template` and appends its block to the
  *editor*, not the file. It was read off a display and may be wrong, and
  Save is where somebody decides it is right. The block's `match` is at most
  three keys (`screens.choose_match_cells`) and its `labels` the whole page;
  see *A page is found by a few keys* in `docs/PIPELINE.md`.
* **In use now** is the running daemon's own profile line, through
  `app.daemon_status` (*What the daemon says about itself*); the profile it
  names is marked in the list.

Saving says when it takes effect: a running daemon re-reads the folder within
a few seconds of a file in it changing (one aircraft-identity poll), and reads
it whenever it starts -- no aircraft reload or restart needed.

**The editor holds one file, and remembers which.** It keeps the `Path` it
opened, not just the key, and every write goes there. Looking it up again by
key from the latest listing raised `KeyError` after a rename and Reload --
swallowed under `pythonw.exe`, so Save silently did nothing -- or, after
`profiles_dir` changed, wrote the editor's text over a *different* folder's
file with the same name. Now a refresh that finds the file gone, or no longer
in the folder the configuration names, says so on the path line and in the
status bar and leaves the text where it is; Save then asks before writing it
back where it came from.

**Save checks the disk first.** The text it last read or saved is kept, and if
the file now says something else -- the NAV/COM tab saving boxes into this
profile, or another editor -- Save asks: *Yes* overwrites, *No* reloads and
discards the edits here, *Cancel* does neither. Without it, *Record a page ->
Draw its NAV/COM boxes -> Save there -> back -> Save* wiped the boxes just saved.
**Create** asks before discarding unsaved edits, as choosing another profile
does, and a page recorded with *Read it in* goes to the profile that was open
when it was asked for: if a different one is open when `screen-template`
finishes, the block is not added anywhere and the status bar says so (it is
still in the output pane).

## The couplings, and what holds them

The GUI reads several things it did not write. Both are pinned by a test, so a
change to either fails the suite rather than the user's window:

| The GUI parses | Written by | Held by |
| --- | --- | --- |
| the argv every button builds | `main.build_parser()` | `tests/test_gui_commands.py` parses every possible argv with the real parser, and asserts the GUI covers every subcommand the CLI has |
| the daemon's `[pfd] 1:INSET \| ...` log rows | `main._format_row()` | `tests/test_gui_logparse.py` formats a `DisplayResult` with `_format_row` and parses it back |
| the `list-windows` lines the Find windows tab lists | `capture.WindowInfo.__str__()` | `tests/test_gui_logparse.py` formats a real `WindowInfo` and parses it back, over titles with quotes, backslashes and non-ASCII in them, and over the negative screen coordinates a second monitor is addressed by |
| what `calibrate`, `dump-colors` and `screen-template` print | `main.cmd_calibrate` / `cmd_dump_colors` / `cmd_screen_template` | `tests/test_gui_logparse.py` runs each command over the synthetic frames and parses exactly what it printed |
| the waiting daemon's state lines (`waiting for X-Plane`, `pfd capturing`, ...) | the format constants in `monitor.py` | `tests/test_gui_logparse.py` runs a real `CaptureMonitor` through a whole session over a fake desktop, lays the records out with `main.LOG_FORMAT`, and parses each back; `tests/test_gui_status.py` feeds the same session to `DaemonStatus` and checks the state line and icon level at every step |
| the daemon's aircraft-profile lines (`aircraft E55P (Phenom300.acf): profile 'phenom300'`, ...), and `profiles`' answer, which is the same sentence | the format constants in `aircraft.py` | `tests/test_gui_logparse.py` runs a real `ProfileTracker` through a series of aircraft and parses each line back; `tests/test_gui_aircraft.py` hands the Aircraft tab what the real `profiles --icao --acf` printed |
| the daemon's radio lines (`radio com: 1 (pfd)`, and `-v`'s `pfd radio com: 1  cyan ...`) | the format constants in `radios.py` | `tests/test_gui_logparse.py` runs a real `RadioBoard` and a real `DisplayPipeline` over synthetic frames and parses each back; `test_gui_status.py` and `test_gui_background.py` take a real board's lines to the Monitor tab's card and the tooltip. `parse_radio_detail` is not read by any tab yet |
| what `dump-radios` prints | `radios.DUMP_REGION` / `DUMP_ROW` / `DUMP_VERDICT`, printed by `main.cmd_dump_radios` | `tests/test_gui_logparse.py` runs the real command over a synthetic frame with two displays' boxes and parses what it printed; `tests/test_gui_nav_com.py` hands the NAV/COM tab what the real command printed for the argv the tab built |
| the `--region` rectangles the NAV/COM tab passes to `dump-radios` (a coupling the other way: the GUI writes, the CLI reads) | `config.region_argument`, read by `config.parse_region_arguments` | `tests/test_main.py` builds the argv with `commands.build_argv` from `region_argument`s and runs the real command; `tests/test_gui_nav_com.py` reads the tab's own argv back through `parse_region_arguments` |
| where a radio box and its two rows are | `radios.region_rect` / `radios.half_rects` | `tests/test_gui_geometry.py` compares `geometry.region_geometry` / `half_pixels` with them; `tests/test_gui_nav_com.py` reads the box and its midline back off the canvas |
| a profile, read and checked | `profiles.load_profiles` / `parse_profile` | not reimplemented: `profileio` calls them, and every file `test_gui_profileio.py` writes is read back with `profiles.load_profile` |
| the `[tuning_result]` block `tune` prints | `tuning.result_block` | `tests/test_gui_logparse.py` and `tests/test_tuning.py` both round-trip it through the real TOML parser |
| every config setting | the dataclasses in `config.py` | `tests/test_gui_schema.py` fails if a field is neither in `gui/schema.py` nor in `NOT_IN_THE_FORM` with a reason |
| where the strip and its cells are | `strip.strip_rect` / `strip.cell_rects` | `tests/test_gui_geometry.py` compares the editor's pixels with theirs; `tests/test_gui_canvas.py` reads the drawn boxes back off the canvas |
| whether a crop cuts a label | `strip.clipped_edges` | shared outright: the editor's amber boxes and `run -v`'s `CLIPPED?` are the same function |
| the Windows login entry it writes | `glasslinkxp.gui.__main__.build_parser()` | `tests/test_gui_autostart.py` splits `autostart.build_command`'s line by the C runtime's rules and parses everything after `-m glasslinkxp.gui` with that parser |
| what Start from the tray runs | `RunTab.start` | not parsed at all -- the tray calls the method opening the window calls, and `tests/test_gui_background.py` checks the argv is identical either way |
| which page fixes a Setup check | `wizard.FIX_TAB`, by tab class name | `tests/test_gui_wizard.py` resolves each through `tabs.tab_index` |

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
  glasslinkxp.ico, glasslinkxp.png
                the app's icon: the window's, the tray's and the shortcut's
  app.py        the window: shared state, the two child processes, the header,
                starting and restarting the daemon
  tabs.py       one class per tab, and the menu's sections
  widgets.py    output pane, image view, the softkey board, form helpers, the
                menu (NavMenu), the pages (PageBook) and the header's pills
  theme.py      the dark theme: sv-ttk, the palette and the named fonts
  titlebar.py   Windows' own title bar, asked through DWM to draw in the
                header's colours (no Tk; the DWM calls are injected in tests)
  wizard.py     the Setup page's checks (no Tk)
  commands.py   every subcommand the GUI can run, as data, and argv building
  geometry.py   fractions ↔ frame pixels ↔ canvas pixels, and the clamping; a
                radio box as a one-cell geometry, and its two halves (no Tk)
  checks.py     runs the daemon's crop over the frame and reports clipped cells
  runner.py     child process + reader thread + event queue, and the stop
                sequence: close stdin, signal, terminate, kill (no Tk)
  logparse.py   everything the CLI prints, back into structures: the daemon's
                log rows, state lines, profile lines and radio lines,
                list-windows, calibrate, dump-colors, dump-radios,
                screen-template
  schema.py     every config setting, with the text that explains it
  configio.py   config.toml in and out (tomli-w), including its [radios]
  prefs.py      which config file was open last, the saved-frames source, the
                debug flag, publishing, the folded menu, whether the displays
                share a calibration, and closing to the tray; not stored in
                config.toml
  status.py     what the running daemon has said about itself -- X-Plane and
                the windows, starved displays, the aircraft profile, the
                NAV/COM rows, the last labels -- fed by the Monitor tab, read
                by everything else
  profileio.py  aircraft profiles for the window: the folder, listing and
                checking with the daemon's own parser, a new one, and
                comment-keeping edits (enabled, [radios]) with tomlkit
  tray.py       the notification-area icon: state -> tooltip and menu,
                close-or-hide, what a background launch does, and the thin
                pystray adapter (no Tk; pystray imported only on Windows)
  autostart.py  the HKCU Run entry: the command line, its quoting, reading it
                back and spotting a stale one (winreg behind an interface)
  instance.py   one window per session: the lock, and the loopback channel a
                second launch uses to ask the first to show itself
  appid.py      the process's Windows identity (AppUserModelID GlassLinkXP.GUI
                and its DisplayName under HKCU\Software\Classes), set before
                the first window so a notification is headed "GlassLinkXP"
                rather than "Python", pythonw.exe's description
```

Nothing outside `app.py`, `tabs.py`, `widgets.py` and `theme.py` imports Tk, which is why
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

Aircraft profiles are the opposite case -- files written by hand, which the
window changes in two small places -- and are edited with tomlkit, which
keeps everything it was not asked to change; see *Aircraft profiles* above.
