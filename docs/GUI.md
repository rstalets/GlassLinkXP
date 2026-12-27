# The window

`glasslinkxp gui` opens a window over the same commands the CLI has. It exists
because the people this project is for are pilots rather than programmers. For
what the daemon does once it is running, see [PIPELINE.md](PIPELINE.md).

## What it is, and what it is not

The window runs no part of the pipeline itself. It spawns
`python -m glasslinkxp.main <subcommand>` and shows what it said.

```mermaid
flowchart LR
    subgraph GUI["glasslinkxp gui  (Tk, one process)"]
        PAGES["Pages"]
        FILES["config.toml, profiles/,<br/>labels.txt<br/>edited in place"]
        LOG["one log, the softkey board,<br/>pictures"]
    end
    PAGES --> ARGV["commands.build_argv()"]
    ARGV --> DAEMON["child: main.py run<br/>as long as the window is open"]
    ARGV --> ONESHOT["child: calibrate,<br/>screen-template, dump-radios"]
    DAEMON -->|"stdout + stderr,<br/>line by line"| LOG
    GUI -.->|"stdin: a pipe held open,<br/>closed = stop"| DAEMON
    ONESHOT -->|"output, PNGs"| LOG
    FILES --> DAEMON
```

* **It cannot drift from the documentation.** There is no second
  implementation to drift with, and the exact command heads every run in the
  log, to be pasted into a shell or an issue.
* **A crash in capture or OCR takes down a child, not the window.**
* **Stop is something the operating system delivers.** See *Stopping the
  daemon*.

`cmd_run` also calls `signal.signal`, which only works on the main thread,
which Tk owns.

Three things are read in this process rather than by a child, because none of
them touches a pixel: the profile files (`profiles.py`'s own parser), the
configuration (`config.py`'s own validation), and the titles of X-Plane's open
windows (`capture.list_windows`, for the window names on the Aircraft page;
`list-windows` would arrange the pop-outs as well).

## What is in it

A control is there only if a pilot would go looking for it. What the window
already knows it shows; it does not offer a button to fetch it. A change
applies when it is made -- the switch flipped, the field left or Enter pressed
-- unless it is a draft being composed, which has Save. Nothing is explained in
a paragraph. The OCR, sharpening, colour and threshold settings are not in the
window at all: the shipped values read every display seen so far, and changing
them is a job for the command line's diagnostics and an editor.

| Page | What it shows | What it lets you do | Runs |
| --- | --- | --- | --- |
| Monitor | What the daemon is doing, the aircraft, the radio rows, the softkeys of each display. If something is wrong, what, and a link to the page that fixes it. | Start (only while stopped); Follow output. | `run` |
| Aircraft | The profiles, Default first, and the chosen one as a form. | Everything in a profile: see below. | `screen-template`, `calibrate`, `dump-radios` |
| Strip position | A picture of the display with the strip drawn on it, and its two ends magnified. | Drag or nudge the box; Save, Undo. | `calibrate` |
| Stream Deck | The addresses for a PilotsDeck button, for the softkey chosen. | Click one to copy it. | -- |
| Settings | Sending labels, starting with Windows, closing to the tray, the pop-outs' size, which displays are read, X-Plane's address. Under Advanced: the rate, saved frames, detailed output, the settings file. | | -- |

`commands.NOT_OFFERED` lists every other subcommand with the reason the window
does not run it; a new one fails `tests/test_gui_commands.py` until it is
decided about.

### Monitor

`wizard.py` works out what is wrong, from what the daemon has logged: whether
X-Plane is there, whether each window is being captured, and whether what is
read off the strip is labels. The strip is judged by the vocabulary and not by
a threshold: in the wrong place it reads nothing at all, or mostly strings that
are not labels. One unknown label among known ones is an aircraft's own key,
not a misplaced strip. The first problem found is the one shown, because a
window that is not open also explains a strip that reads nothing.

**The log is the only output in the window.** The daemon and every one-shot
write to it (`widgets.Log`, 4000 lines). It is kept whether or not it is on
screen, and drawn only while it is: *Follow output* starts unticked every time,
and ticking it shows what has already happened. A one-shot that fails puts its
own last error line in the status bar (`logparse.failure_reason`).

### Aircraft

Default is `default.toml`, the pages every aircraft falls back to; the rest are
one file an aircraft. The loaded aircraft is marked from the daemon's own log
line and shown first, and when it has no profile one button adds it.

* **Every edit changes one thing in the file.** `profileio` takes the whole
  text and gives back the whole text: a table is edited with tomlkit, and a
  page by whole lines, so that comments and everything else stay to the byte.
  A page edit is compared with what was asked for before it is returned; a
  file laid out in a way that cannot be edited safely says so instead. The file
  is read afresh each time, so there is no stale copy to write over somebody's
  work, and what the daemon would refuse is not written.
* **A softkey page** is its name, its display, twelve keys, and which of them
  identify it. A new one starts from what is on the display, read by
  `screen-template`, which proposes the identifying keys; a key it read below
  the floor is amber until somebody types in it. One to three keys identify a
  page (`screens.MATCH_CELLS`), and a set another page also shows is pointed
  out. A key left empty is one the page says nothing about, so it is never
  corrected. Labels the vocabulary lacks are added to `labels.txt` on saving --
  to a copy of the user's own beside `config.toml`, made then if there was
  none, because the one in the package is replaced by an update.
* **The pop-out windows** are named here because the name depends on the
  aircraft. Default's names are `window_title` in `config.toml`, so changing one
  restarts the daemon; an aircraft's are `[windows]` in its profile, which the
  daemon re-reads. *Same as Default* is a display its profile does not name.
  The list holds X-Plane's open windows, and a title can be typed. Only
  displays in use are shown; Settings says which those are. Monitor's *Looking
  for a window called ...* names the loaded aircraft's, and links here.
* **The NAV/COM boxes** are drawn on a picture, and measured on that same
  picture by `dump-radios --region` whenever the box stops moving. *Same as
  Default* is a profile with no `[radios]`; an aircraft whose boxes have all
  been removed has an empty one, which is a different thing (see *NAV/COM
  tuning box* in PIPELINE.md). Default's are `[radios]` in `config.toml`.
  Saving writes only the boxes changed here over what the file says by then, so
  one moved in an editor meanwhile stays moved.
* **Deleting** renames the file `<name>.toml.deleted`, which is not loaded and
  which no later save writes over, as it would a `.bak`.
* **What is typed belongs to the profile it was typed for.** Choosing another
  one, or the loaded aircraft changing, saves it there first.

### Strip position

The page takes a picture when it is opened, if every display is being captured.
With *Same position on MFD* on, either display's picture shows the one shared
box, so it can be seen to fit both. Whether they share is in the window's
preferences; `config.toml` holds explicit numbers for each, and if nobody has
said, they share only if those numbers already match. Not shared, each display
keeps its own unsaved position while the other is looked at.

The arrow keys move whatever was last taken hold of, the box or an edge or
corner of it, by one pixel of the frame, or five with Shift.

**The green boxes are the reader's own.** The canvas does not work out where the
keys are; it draws what `strip.cell_rects` returns, the function `split_cells`
slices with. Likewise the warning that a key may be cut off is
`strip.clipped_edges` over the daemon's own crop, the same question `run -v`
asks. It has both kinds of error -- a long label really can fill its key -- so
it is said and never refuses a save.

A picture is enlarged with nearest-neighbour only: the judgement is where one
edge sits against another a few pixels away, and a smooth enlargement invents
an edge that is not in the capture.

### Settings

`gui/schema.py` describes every setting there is, which is where
[CONFIGURATION.md](CONFIGURATION.md) comes from, and says which page of the
window shows it (`Setting.shown`). Most are on none.

**A save changes the setting it is given and nothing else** (`configio.change`):
tomlkit edits the file in place, and the result is read back and compared. So a
tuned `[ocr]`, a table this version does not know and every comment survive
somebody flipping a switch. `app.save_settings` reads the file again first, and
keeps the previous version as `config.toml.bak`. A file with no `[display]` means
the two built-in displays, and one with a single display in it means that one
alone, so the first change to either writes both.

**Files changed outside the window are taken up by themselves.** Every two
seconds `app.watch_files` looks at the settings file, the vocabulary and the
profiles. A file the daemon would refuse -- half-edited, or with a word where a
number belongs -- changes nothing but the status bar. If it is like that when
the window opens, the defaults stand in for it, the daemon is not started, and
Monitor says why. The daemon starts by itself once a change clears what stopped
it. A page that fails is reported and the window carries on: it reopens on the
page it was left on, and would otherwise never open again.

**Closing asks once if something is unsaved**: a softkey page, NAV/COM boxes, a
strip position. Closing to the tray does not, because drafts last there. A box
being typed in when the window moves on is taken as finished.

## Two children, never one

The daemon is long lived; everything else is a one-shot that finishes on its
own. They have a process slot each, so that taking a picture cannot stop the
daemon. One-shots queue: a second request waits for the first, and a newer
request for the same command replaces one still waiting.

Both are drained by one `after` callback, `app._poll`, twenty times a second,
which reschedules itself in a `finally`. Tkinter *catches* an exception raised
inside an `after` callback, so a reschedule written as the last statement is
skipped by any failure above it, and the polling stops for good while the
window carries on looking healthy. For the same reason each event, each tray
action and each stage of a drain fails on its own, counted in
`app.poll_failures` and said in the status bar. Quit ends the drain it arrives
in: nothing after it may touch a destroyed window.

## The daemon runs whenever the window does

The window starts the daemon as it opens, and the daemon does the waiting
itself: for X-Plane, for each pop-out, and again after the sim quits
(`monitor.py`).

* **A change restarts it.** It reads `config.toml`, `labels.txt` and its own
  flags once. A restart is a stop and then a start *after* the `Finished` event
  (`app.daemon_finished`), never at once: the old process holds the capture
  sessions and the X-Plane connection until its `finally` has run. The stop is
  waited for on another thread, so the window does not freeze. Profiles need no
  restart; the daemon re-reads them.
* **Not sending is a setting, not a state.** *Send labels to X-Plane*, off, runs
  the daemon with `--publisher console`.
* **A first run makes `config.toml`** from `config.example.toml`, because the
  built-in strip position and window titles are measured and there is nothing
  to ask.

## Stopping the daemon

`CommandRunner.stop()` is a sequence, each step given four seconds:

1. **Close the daemon's stdin.** It is started as `run --stop-on-eof` with stdin
   a pipe the runner holds; at end of file the daemon leaves its loop through
   its `finally`, logging `stdin closed, shutting down` and `stopped: ...`.
2. **CTRL_BREAK_EVENT** on Windows, SIGINT elsewhere.
3. `terminate()`, then 4. `kill()`.

The first step exists because the second does not arrive: the event reaches
only processes sharing the sender's console, and the child is started with
`CREATE_NO_WINDOW` into one of its own. Measured on Windows 11: a child that
handles the event never sees it, and a real daemon stops on the closed pipe in
well under a second. It also covers the window dying, because the operating
system closes a dead process's handles.

Watching stdin is opt-in, because `run < /dev/null` would otherwise exit at
once; and only the daemon's runner holds a pipe, because every other child's
stdin is `DEVNULL`.

## Running in the background

| Choice | Stored in | What it does |
| --- | --- | --- |
| Keep running in the tray when closed | `gui.json` (`close_to_tray`) | The close button hides the window. Quit is in the icon's menu. |
| Start with Windows | the registry, read back every time | A per-user `HKCU\...\Run` value named `GlassLinkXP`. |
| `gui --tray` | the command line | Open hidden in the tray. What the login entry runs. |

None of it is in `config.toml`, which is the daemon's, and which people copy
between machines. The login entry is not in `gui.json` either: the registry is
the record, and somebody may delete it from Task Manager.

```mermaid
flowchart TB
    MENU["tray menu click<br/>(pystray's thread)"] -->|"put('start')"| Q[("app.actions<br/>queue.Queue")]
    SECOND["a second launch<br/>(listener thread)"] -->|"put('show')"| Q
    POLL["app._poll, 20 Hz,<br/>on the Tk thread"] -->|drain| Q
    POLL --> H{"action"}
    H -->|show| SHOW["bring the window back"]
    H -->|start| START["the Monitor page's own start()"]
    H -->|stop| STOP["app.stop_daemon()"]
    H -->|quit| QUIT["stop the daemon, save<br/>gui.json, remove the icon"]
```

* **Nothing on another thread touches Tk**, `root.after` included. A callback
  puts an action's name on `app.actions` and does nothing else.
* **The tray starts the daemon the way the window does**, through
  `MonitorPage.start`, so the command line is the same.
* **Never hide into nothing.** Closing hides only when the icon has reported
  itself up. A background launch whose icon fails, or has not appeared within
  ten seconds, brings the window back and says why; so does one whose settings
  file will not load.
* **Only on Windows.** Elsewhere pystray reports an icon as shown when it is
  not (measured under Xvfb), so `tray.load_backend` returns none.

The login entry is
`"<install>\.venv\Scripts\pythonw.exe" -m glasslinkxp.gui -c "<config.toml>" --tray`:
`pythonw.exe` so that no console opens, and `glasslinkxp.gui` rather than
`glasslinkxp.main gui`, which would exit over a file that does not validate
with nowhere to say so. One that names another install or file is *stale*, and
the Settings page offers to replace it.

**One window per session.** The first takes a named mutex (`flock` elsewhere); a
later launch asks it to come forward over a loopback socket, whose port and a
random token are in `gui-instance.json`, or, launched at login, leaves quietly.
A mutex that cannot be opened counts as somebody running: an elevated first
window makes one an ordinary launch may not touch.

## What the daemon says about itself

The daemon reports its state in log lines, each built from a format constant in
the module that logs it and read back by a parser in `gui/logparse.py`. They are
kept in one place, `status.DaemonStatus`, fed by the Monitor page and read by
every page, the header and the tray, so that none can disagree with another.

* **Nothing outlives the run that said it.** Starting and stopping both forget
  everything, and lines drained after the daemon was seen to stop are logged
  but not believed.
* **Waiting for X-Plane hides the rest.** The last aircraft and radio rows are
  history while the sim is away.

The tray's tooltip has to fit 127 characters (`NOTIFYICONDATAW.szTip`);
`tray.tooltip` drops the rows, then the aircraft, before it cuts a word.

## Drawing it

The look is Sun Valley's dark theme (`sv-ttk`) for buttons, switches and
drop-downs, and plain Tk in the colours of `gui/theme.py` for everything else.
Windows draws the title bar, asked through DWM for the header's colour
(`titlebar.py`); a borderless window would lose snapping, the resize edges and
its place in Alt-Tab.

**Three rules keep a resize smooth**, each from a measurement (one step of a
window being resized, on Windows 11):

* **Windows is told not to repaint everything.** Tk's window classes carry
  `CS_HREDRAW | CS_VREDRAW`, which makes every widget in the window repaint on
  each step whether or not it moved. `painting.py` clears them: 57 ms a step to
  18 on the Stream Deck page.
* **No ttk control stretches.** Sun Valley draws its controls by tiling images,
  so a stretched one costs in proportion to its area: 35 ms for a button across
  the window, 15 for an entry box, 5 to 17 for a panel, against about 1 for a
  plain frame. Text uses plain labels because Sun Valley's palette also
  overrules a ttk label's colours. `tests/test_gui_app.py` fails if a ttk
  control changes size with the window.
* **What is not on screen does nothing.** A page refreshes when it is shown, the
  board repaints only the keys that changed, and the board, the menu and the
  page list are each one canvas rather than dozens of widgets.

The window draws at the display's own scaling, so sizes in the code go through
`theme.px`. The smallest it can be, 880x540 at 100%, fits a 1920x1080 screen at
175%. Below 1000 wide the menu folds to its icons.

Pack order matters in two places. The status bar is packed before the page, and
the version before the message, because pack hands out space in packing order
and what follows something that expands gets what is left.

## The couplings, and what holds them

| The window relies on | Written by | Held by |
| --- | --- | --- |
| the argv it builds | `main.build_parser()` | `test_gui_commands.py` parses every possible argv with the real parser |
| the daemon's `[pfd] 1:INSET \| ...` rows | `main._format_row()` | `test_gui_logparse.py` formats a `DisplayResult` and parses it back |
| what `screen-template` prints | `main.cmd_screen_template` | `test_gui_logparse.py` runs the command over synthetic frames; `test_gui_aircraft.py` hands the page editor what it printed for the argv the editor built |
| what `dump-radios` prints, and the `--region` it is given | `radios.DUMP_*`, `config.parse_region_arguments` | `test_gui_logparse.py`, `test_gui_nav_com.py` and `test_main.py`, through the real command |
| the files `calibrate` writes | `main.cmd_calibrate` | `test_gui_canvas.py` runs the page's own argv and looks for them |
| a failed command's reason | `main.LOG_FORMAT` | `test_gui_logparse.py` lays out a real failure's records with it |
| the waiting daemon's state lines | `monitor.py`'s constants | `test_gui_logparse.py` and `test_gui_status.py`, from a real `CaptureMonitor` |
| the aircraft lines | `aircraft.py`'s constants | the same, from a real `ProfileTracker` |
| the radio lines | `radios.py`'s constants | the same, from a real `RadioBoard` |
| a profile's format | `profiles.parse_profile`, `parse_default` | not reimplemented; everything `test_gui_profileio.py` writes is read back with them |
| the longest label | `publish.encode_field` | `test_gui_profileio.py` compares the limit with the encoder |
| the Stream Deck addresses | `DisplayConfig.dataref_names()`, `radios.DATAREF_NAMES` | `test_gui_app.py` |
| every config setting | the dataclasses in `config.py` | `test_gui_schema.py`: described, or in `NOT_DESCRIBED` with a reason; `test_gui_app.py`: on the page it is said to be on |
| where an update looks for the user's vocabulary | `main._migrate_vocabulary` | `test_gui_configio.py` runs `migrate-config` over what the window made |
| where the strip and its keys are | `strip.strip_rect`, `cell_rects` | `test_gui_geometry.py`; `test_gui_canvas.py` reads the drawn boxes back off the canvas |
| where a NAV/COM box and its rows are | `radios.region_rect`, `half_rects` | `test_gui_geometry.py`; `test_gui_nav_com.py` reads them off the canvas |
| which page fixes a problem | `wizard.FIX` | `test_gui_wizard.py` |
| the login entry | `gui.__main__.build_parser()` | `test_gui_autostart.py` splits the line as Windows would and parses it |

Every parser lives in `gui/logparse.py`, and every one is tested by *producing*
its input, never from a sample pasted into the test.

## Files

```
glasslinkxp/gui/
  __init__.py      launch(); the message when Tk is missing
  __main__.py      python -m glasslinkxp.gui
  app.py           the window: shared state, the two children, saving, watching
                   the files, the header
  page.py          what every page has in common
  tabs.py          Monitor, Strip position, Stream Deck, Settings; the menu
  aircraftpage.py  Aircraft, and its softkey page and NAV/COM editors
  widgets.py       the softkey strip, the page list, the log, the drawing
                   canvases, fields, links, the menu
  theme.py         colours, fonts, scaling
  painting.py      how Windows repaints and scales the window (no Tk)
  titlebar.py      the title bar's colours (no Tk)
  wizard.py        what is wrong, and which page fixes it (no Tk)
  status.py        what the running daemon has said (no Tk)
  commands.py      the subcommands the window runs, and those it does not
  runner.py        child process, reader thread, event queue, stop (no Tk)
  logparse.py      everything the CLI prints, back into structures
  schema.py        every setting, with the text that explains it
  configio.py      config.toml and labels.txt, changed in place (no Tk)
  profileio.py     profiles: listed, judged, changed in place (no Tk)
  pictures.py      the pictures calibrate takes (no Tk)
  geometry.py      fractions, frame pixels, canvas pixels (no Tk)
  checks.py        which keys' labels reach the edge of their crop (no Tk)
  prefs.py         gui.json: what the window remembers (no Tk)
  tray.py          the notification-area icon (no Tk)
  autostart.py     the HKCU Run entry (no Tk)
  instance.py      one window per session (no Tk)
  appid.py         the process's Windows identity, which names its notifications
```

Only `app.py`, `page.py`, `tabs.py`, `aircraftpage.py`, `widgets.py` and
`theme.py` import Tk, which is why most of it is tested without a display.

A test that makes a window leaves a dead Tcl interpreter for the garbage
collector, and Tcl aborts the process (0x80000003 on Windows) if that happens on
another thread. `tests/conftest.py` collects after each such test.
