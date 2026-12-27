# How the daemon works

Two views: what happens once at startup and on every cycle, and what happens to
a single captured frame.

For the window that drives all of this -- what it spawns, and the places it
reads what the daemon printed -- see [GUI.md](GUI.md).

## The daemon

```mermaid
flowchart TD
    START([glasslinkxp run]) --> CFG[Load config.toml]
    CFG --> MODE{"--image or --once?"}
    MODE -->|"yes: everything now"| EAGER["Manage the windows once, unless --image,<br/>then open a source per display<br/>a missing window ends the run"]
    MODE -->|"no: a long-running daemon"| CANCAP{"Can this machine capture at all?<br/>Windows, windows-capture installed"}
    CANCAP -->|no| FAIL([Exit 2, saying why])
    CANCAP -->|yes| NOSRC["Every display starts out waiting<br/>nothing needs to be open yet"]
    CFG --> RDR["Build the OCR reader<br/>persistent Tesseract API, labels.txt"]
    CFG --> PROF["Read the profiles folder<br/>pipelines start on the pages in default.toml"]
    CFG --> PUB[Build the publisher]

    PUB --> RESOLVE{"Resolve dataref names to ids<br/>GET /api/v1/datarefs"}
    RESOLVE -->|50 of 50| READY[Ready]
    RESOLVE -->|some missing| WARN["Warn: is PI_GlassLinkXP.py<br/>installed in PythonPlugins, and up to date?"]
    WARN --> READY
    RESOLVE -->|X-Plane not reachable| RETRY["Retry every retry_interval"]
    RETRY --> RESOLVE

    EAGER --> READY
    NOSRC --> READY
    RDR --> READY
    PROF --> READY

    READY --> LOOP{{"Every 1 / loop_hz seconds"}}
    LOOP --> POLL["Bring each display's state up to date:<br/>drop a capture whose window closed,<br/>look for X-Plane and waiting windows when due<br/>see Waiting for X-Plane below"]
    POLL --> ACFT["Read the aircraft when due: every 5 s while X-Plane is up,<br/>and at once when X-Plane appears or a pop-out is captured;<br/>a different aircraft, or a saved profile, swaps every display's pages<br/>see Per-aircraft profiles below"]
    ACFT --> GRAB[Grab a frame per capturing display]
    GRAB --> GOT{"Did a frame arrive?"}
    GOT -->|yes| PROC["Process the frame<br/>see below"]
    GOT -->|"no, for over 3 s"| STARVED["Warn once: the window has to<br/>exist and be rendering"]
    STARVED --> SLEEP
    PROC --> RADIO["Each radio box's row, first answer<br/>in display order; 0 when none<br/>see NAV/COM tuning box below"]
    RADIO --> DIFF{"Any label, background or radio row<br/>changed since last publish?"}
    DIFF -->|no| SLEEP
    DIFF -->|yes| SEND["Publish what changed"]
    SEND --> SLEEP[Sleep the rest of the cycle]
    SLEEP --> LOOP
    LOOP -.->|"anything in a cycle raises"| GUARD["Skip the cycle and carry on: the first failure<br/>logged in full, then a count at most every 5 min<br/>--once: the run fails instead"]
    GUARD --> SLEEP

    LOOP -->|"stdin closed (--stop-on-eof),<br/>SIGINT, SIGTERM, SIGBREAK"| STOP([Close socket, Tesseract, captures])
```

Publishing prefers one WebSocket message for the whole strip and falls back to
one REST write per changed cell:

```mermaid
flowchart LR
    CHANGED["Datarefs whose value changed<br/>labels as base64, /bg and radio rows as numbers"] --> WS{"WebSocket up?"}
    WS -->|yes| DRAIN["Read the replies already waiting, without blocking;<br/>a refused write is logged at DEBUG"]
    DRAIN --> BATCH["One dataref_set_values message<br/>not waiting for its reply"]
    WS -->|"no, backing off"| REST["One PATCH per cell<br/>slower, but the labels still land"]
    BATCH -->|send fails| DROP["Drop the socket,<br/>reconnect next cycle"]
    DRAIN -->|connection gone| DROP
    DROP --> REST
```

## Waiting for X-Plane, and for its windows

A daemon started once and left running -- at login, say -- sees X-Plane start
and quit around it, aircraft change, and pop-outs close. None of that is a
reason to exit, so each display is either **waiting** (no capture) or
**capturing**, and `monitor.CaptureMonitor` moves it between the two at the
top of every cycle:

```mermaid
flowchart TD
    POLL([Top of every cycle]) --> LOSTQ{"Has a capturing display's<br/>window closed?"}
    LOSTQ -->|yes| DROP["Release its capture: it is waiting again<br/>pfd window lost, waiting<br/>and look now, not at the next probe"]
    LOSTQ -->|no| DUE
    DROP --> DUE{"Any display waiting,<br/>and a look due?<br/>every 2 s"}
    DUE -->|no| OUT([Carry on with the displays that have a capture])
    DUE -->|yes| XP{"X-Plane on the desktop?<br/>an X-System window, or a pop-out title"}
    XP -->|no| NOXP["waiting for X-Plane, once<br/>and if a sim was there, the publisher<br/>forgets that session's dataref ids,<br/>and the pages go back to the default"]
    NOXP --> OUT
    XP -->|yes| FOUND["X-Plane found, once per session<br/>the aircraft is read now"]
    FOUND --> MDUE{"window_management on,<br/>and a pass due?<br/>the aircraft is read first, so the<br/>titles looked for are its own"}
    MDUE -->|yes| LIVE{"Is any display<br/>capturing already?"}
    LIVE -->|no| MANAGE["One management pass,<br/>waiting up to 5 s for each window it opens<br/>see below"]
    LIVE -->|yes| NOWAIT["One management pass that fires the<br/>pop-out commands and does not wait,<br/>so the live display keeps updating;<br/>look every 0.25 s for the next 5 s"]
    MDUE -->|no| EACH
    MANAGE --> EACH
    NOWAIT --> EACH
    EACH{{"For each waiting display"}} --> TRY{"Can a capture be built<br/>on its window?"}
    TRY -->|yes| CAP["pfd capturing<br/>the aircraft is read now"]
    TRY -->|"no window matches"| MISS["mfd window not found, waiting<br/>INFO, once per wait"]
    TRY -->|"it failed some other way"| UNCAP["mfd window cannot be captured,<br/>waiting: the reason<br/>WARNING, once per wait"]
    CAP --> BACK{"Did a pass run in this look?"}
    MISS --> BACK
    UNCAP --> BACK
    BACK -->|"yes, and a display<br/>is still waiting"| LATER["Next pass in 5 s, then 10, 20,<br/>then every 30 s"]
    BACK -->|"yes, and all captured"| OUT
    BACK -->|"no, but a display<br/>was just captured"| SIZE["One routine pass, to size and place<br/>a window that appeared between passes"]
    BACK -->|"no, nothing new"| OUT
    SIZE --> OUT
    LATER --> OUT
```

### Why it is shaped like this

**One state for "not open yet" and "closed".** There used to be two
mechanisms: the capture constructor, which had to find its window at startup or
end the run, and a reopen path for a window that closed later. The first could
not wait at all. Now a display that has never had a window and one whose
window has just closed are the same thing, with the same way back.

**Displays are independent.** The PFD is captured and published while the MFD
is still missing; nothing waits for the slowest window.

**Looking is cheap and paced.** A look is one window enumeration, made every
two seconds and only while some display is waiting. Between looks a cycle costs
a few comparisons, and it still sleeps only the loop period, so a stop request
(a signal, or stdin closing under `--stop-on-eof`) is acted on within one
cycle even when nothing is being captured.

**No sim, no commands.** Window management runs only once the desktop shows
X-Plane, and is asked the same question first anyway -- it fires nothing when
no X-System window is open. "Is X-Plane there" has one answer,
`windowmgr.xplane_running`, used by both.

**Management backs off; looking does not.** X-Plane up with no pop-out is
normal: the main menu, a loading screen, an aircraft with no G1000. So passes
that leave a display waiting come further apart, up to every 30 s, and a
failure repeated word for word is logged at DEBUG rather than as a warning
each time. A new reason to look -- X-Plane appearing, a window closing --
starts again from five seconds. These numbers are judgement, not measurement:
nothing here has watched what a pop-out command does to a sim sitting in its
menu.

**A pass never freezes a live display.** A pass that opens a window waits up
to five seconds for it, and that wait runs on the capture loop. With nothing
captured that costs nothing -- there are no labels to hold up -- and the pass
made as X-Plane appears still waits, so it can size what it opened. But once
one display is captured, a retry for the other used to hold the live one's
labels and radio rows for the whole wait, every retry, for the session: an
MFD whose `window_title` never matches stalled the PFD five seconds in every
thirty. So while anything is captured a pass fires its commands and moves on
(`windowmgr.manage_windows(wait_for_open=False)`, reported as `requested`),
and the monitor looks every 0.25 s for the next five seconds instead -- the
wait's own poll and bound, without the blocking.

**The aircraft is read before its windows are looked for.** A profile can name
its aircraft's windows, so the title to look for depends on what is loaded. A
pass made on the wrong title would find nothing, and fire the pop-out command
for a window that is already open under another name. That command is a toggle:
on a live DA42 it closed the PFD, and the next retry opened it again, every 32
seconds. So the identity is read
(`before_windows`) ahead of every pass, and ahead of the first look at a sim
that has just appeared. If it cannot be read yet the titles in use stay: the
pop-out command goes to the same web server, so a sim that cannot answer one
will rarely take the other.

**New titles are a lost window, for that display only.** When the aircraft, or
its profile, changes what a display's window is called,
`CaptureMonitor.use_displays` releases the capture, logs `pfd window lost,
waiting` and looks again at the next cycle, with a pass due. A display whose
title is the same keeps its capture.

**A window that turns up between passes is still sized.** Passes run on
their own schedule, and once every display is captured nothing runs one. So a
pop-out that appeared by itself -- popped out by hand, or requested by a pass
that did not wait for it -- used to be captured as it lay and never sized or
placed. Now a display that is captured in a look that made no pass gets one
routine pass of its own; a pass is idempotent and its "already" lines go to
DEBUG, so over windows that are right it costs one enumeration.

**Capturing tells the aircraft reader to look.** The identity read backs off
while X-Plane is not answering, and X-Plane's window is on the desktop well
before its web server answers -- measured by the reviewer at 40 s on one
start, with the profile then applied at 75 s. So X-Plane appearing and a
display being captured each drop that backoff (`ProfileTracker.wake`), and
the pages are chosen before the first frame is read.

**A new X-Plane session is a new set of datarefs.** Dataref ids are scoped to
a session, and the plugin's datarefs start empty in each. The daemon stops
publishing when the sim goes -- no windows, no frames -- so no write fails and
nothing notices: a restarted sim showing the same labels as when it quit
compared equal to what had been sent, and was sent nothing until a softkey
changed. When a look finds X-Plane gone, the publisher is told to forget the
session (ids, what it last wrote, the API version, the websocket), and the
next publish resolves afresh.

**What waiting cannot fix still fails.** A machine that will never capture
-- not Windows, or no `windows-capture` package -- is checked once, before the
loop, and ends the run with its own message. While waiting, only a window
that is not there (`capture.WindowNotFound`) reads as "not found"; any other
failure to build a capture keeps the display waiting but is a warning with
its reason, once per wait, so a window the capture library refuses does not
pass for one that was never popped out.

**`--image` and `--once` do not wait.** A PNG has no window to wait for, and a
single pass that waited would not be a single pass; both open everything up
front and fail as they always have if something is missing.

## Per-aircraft profiles

Page lookup (the end of *One frame*, below) corrects a cell OCR was unsure
about to what its page says belongs there. That is only right for the aircraft
the page was written in. The SR22's MFD has ENGINE on softkey 1; the
Phenom 300's has SYSTEM there, on a page whose other keys read the same -- so
a page written for the SR22 identifies the Phenom's page confidently and
"corrects" SYSTEM to ENGINE. A page is a fact about one aircraft, not about
the G1000.

Others are the same everywhere, the transponder keypad above all. So pages
live in two kinds of file in `app.profiles_dir` (`profiles/` beside
config.toml), and are looked for in order:

1. **the loaded aircraft's profile** -- one file per aircraft, with an
   `[aircraft]` table saying which one it is for;
2. **`default.toml`** -- the pages every aircraft shares, and only when no page
   in the aircraft's profile matched the strip.

Both hold the same `[[screen]]` blocks, read by one parser.
`src/profiles/example.toml` is the commented reference; `profiles.py` has the
rules, each with a test.

```mermaid
flowchart TD
    DUE([Every cycle, after the capture states]) --> UP{"X-Plane up, per the monitor,<br/>and a read due?"}
    UP -->|no| SKIP([Carry on, pages unchanged])
    UP -->|yes| READ["GET acf_ICAO and glasslinkxp/aircraft/acf<br/>REST, 0.5 s timeout"]
    READ -->|"no answer, or no acf_ICAO:<br/>main menu / loading"| BACK["Keep the pages in use;<br/>next read in 5 s, then 10, 20, up to 60;<br/>at once when X-Plane appears or a pop-out is captured"]
    BACK --> SKIP
    READ -->|answered| SAME{"The same aircraft<br/>as last time?"}
    SAME -->|yes| FILES{"Profile files, default.toml included,<br/>unchanged on disk?<br/>names, sizes and times only"}
    FILES -->|yes| SKIP
    FILES -->|"no: a profile was saved"| LOAD
    SAME -->|no| LOAD["Re-read the profiles folder,<br/>default.toml included"]
    LOAD --> RANK{"Which enabled profiles match?<br/>acf substring outranks icao exact"}
    RANK -->|"one, at the best rank"| PAGES["Two tiers: its pages,<br/>then default.toml's"]
    RANK -->|"none, or no identity"| DEF["One tier: default.toml's pages"]
    RANK -->|"two at the best rank"| TIE["One tier: default.toml's pages,<br/>and a warning naming both"]
    PAGES --> SWAP["Every pipeline takes the tiers<br/>and drops its change-gating cache,<br/>and takes the profile's radio boxes,<br/>or the default ones if it has none.<br/>The monitor takes its window titles"]
    DEF --> SWAP
    TIE --> SWAP
    SWAP --> LINE(["One line: aircraft E55P (Phenom300.acf): profile 'phenom300'"])
    LOST([X-Plane gone]) --> FORGET["The reader forgets that session's ids;<br/>back to the default pages"]
```

### Why it is shaped like this

**Two tiers, not one pool.** Put together, an aircraft's page and a default
one that both fit the strip would tie, and a tie applies neither; or the
default one would have more match keys and win. In order, the aircraft's page
is the answer whenever it matches at all, and the default fills in for the
pages nobody needed to write for it.

**The order is the whole rule.** Nothing is compared by name, so a page called
`pfd-main` in both files is two pages, and the aircraft's is used because it is
looked at first. If the aircraft's does *not* match and the default's does,
the default's is applied: `ScreenLibrary.identify` moves to the next tier
exactly when nothing in this one matched. A tie is not that. Two of the
aircraft's pages did match, so the search stops and nothing is applied, rather
than a more general page being used to settle it.

**So a default page applies to every aircraft.** Wherever an aircraft's own
pages do not match, which for an aircraft with no profile is everywhere. Only
what reads the same in all of them belongs in `default.toml`. It ships with the
PFD and transponder pages and no MFD page: the MFD's keys are where aircraft
differ, and the stock X-Plane G1000's have not been read off a live display.

**`default.toml` is a profile that matches no aircraft.** Every way of not
having a profile -- an aircraft nobody wrote one for, X-Plane not running, an
identity that cannot be read -- leaves it as the only tier. If the file is
missing there are no default pages, and one line says so. Boxes are not
looked up this way: a `[radios]` in it is ignored with a warning, and
config.toml's stays the default for those.

**The .acf file name outranks the ICAO code.** `acf_ICAO` is set by the
aircraft's author and is shared by every variant of a type -- every SR22 says
SR22 -- while the file name is what tells a G1000 variant from a steam-gauge
one. So a profile matching by file name beats one matching by ICAO code, and a
generic per-type profile can sit beside a specific one. No standard dataref
carries the file name, so the plugin publishes it (`glasslinkxp/aircraft/acf`,
read lazily from `xp.getNthAircraftModel(0)`); with an older plugin it is not
there and matching is by ICAO code alone, said once as a warning.

**Two matches at one rank match nothing.** The same rule as
`ScreenLibrary.identify`, for the same reason: guessing between two aircraft's
pages is how one aircraft's pages get applied to another, which is the bug
this exists to fix. The warning names both files.

**The gate's cache goes with the old pages.** The change gate serves an
unchanged cell from cache, and that cache holds the result from *after* page
lookup -- so a strip read under the SR22's pages would go on publishing the
SR22's correction for as long as its pixels did not move, and a frame where
nothing moved skips page lookup altogether. `DisplayPipeline.use_screens`
therefore resets the gate as it takes the pages, and `tests/test_aircraft.py`
shows both halves on a synthetic frame: SYSTEM with the reset, ENGINE without
it. It costs one full read of each strip per aircraft change.

**Re-read on a change, checked on every read.** The folder is read again
whenever the aircraft changes, and also whenever it has changed on disk: each
identity read also lists it and compares the names, sizes and modification
times of its `*.toml` files, `default.toml` among them, with what was last
read -- a listing and a few `stat` calls, nothing parsed. So a profile saved, created, renamed or deleted takes
effect within one identity read (about five seconds) for the aircraft already
loaded. It used to wait for the next aircraft change, which made "save it"
do nothing at all for the aircraft being flown. There is no file watcher: the
read that was happening anyway is the trigger, so nothing new runs and
nothing happens while X-Plane is not up. A file that does not load is
reported, once, and skipped; the other profiles still load. A `default.toml`
that stops loading keeps the default pages it had. Re-applying the
same aircraft's pages resets the change gate like any switch, which costs one
full read of each strip.

**Cheap, and never in the way.** Two small GETs every five seconds while the
sim is up, each allowed half a second at most whatever `publish.timeout`
says, and nothing at all while the monitor says X-Plane is not there -- a
daemon started before the sim does not knock on a port nobody is listening
on. A read that fails keeps the pages already in use (flipping to the default
and back would cost two cache resets and say nothing about the aircraft) and
backs off to once a minute -- until the monitor reports X-Plane appearing or a
pop-out being captured, which makes the next read immediate (see *Capturing
tells the aircraft reader to look*). Both intervals are judgement, not
measurement. An
`--image` run has no aircraft and keeps the default pages throughout.

**Radio boxes go with the pages.** A profile's `[radios]` -- where the
aircraft draws its NAV and COM frequency boxes -- is swapped in by the same
call that swaps the pages, but with no second place to look: a matching
profile with a `[radios]` replaces config.toml's whole (an empty one means "no boxes in this
aircraft"); a matching profile without one, no match, or a tie, keeps
config.toml's. Unlike the pages, swapping them drops no cache: the boxes are
read on every frame outside the gate, so there is nothing stale to drop. A
line says which boxes are watched whenever that changes, e.g.
`radio boxes from profile 'sr22': com on pfd, nav on mfd`.

**So do the window titles, one display at a time.** Most aircraft's pop-outs
are called `pilot-1000` and `center-1000`; some are not. A profile's
`[windows]` says what its own are called, in the terms of `window_title`: part
of the title, ignoring case. It is laid over config.toml's a display at a time
rather than replacing them whole, because unlike a missing box a missing title
means nothing: a display with no title could never be found. So an aircraft
whose PFD alone is named differently names only that. No match, or a tie, uses
config.toml's.

Everything that looks for a window reads `display.window_title`, so the titles
are put there (`config.with_window_titles`) and capture, window management and
the "is X-Plane there" test need to know nothing about profiles. The commands
that look once and are done -- `calibrate`, `screen-template`, `dump-*`,
`bench`, `list-windows`, `manage-windows`, `run --once` -- ask X-Plane which
aircraft is loaded first, and only if some profile names a window; if it does
not answer they say so and use config.toml's.

**A container, not a page list.** A profile is where anything
aircraft-specific goes; pages are only the first thing in it. Top-level
sections this version does not read are warned about by name rather than
dropped silently, so a section written for a newer version -- or misspelt --
says so. Adding one is a name in `profiles.SECTIONS` and a field on
`profiles.Profile`.

**An update edits only the pages this app wrote.** The installer keeps the
user's whole `profiles` folder, so without more a page we shipped and have
since fixed would win for ever over the fix. Comparing whole files does not
find it: one box drawn in the window and the file equals nothing that ever
shipped. So `migrate-config` goes page by page, by the rule the vocabulary
has. `profiles.shipped` is the profiles as this app last shipped them. A page
equal to the one there, cell for cell, was never edited, and is updated to
this version's, or removed if it has moved to `default.toml`. A page or a file
that is new since then is added; one that is there and not in the user's
folder is one they deleted or renamed, and stays gone. Anything else comes out
as it went in, and the previous version is kept as `.bak`.

Nothing is added that could take the place of something of theirs: a page that
could fit the same strip as one of their pages, or a profile for an aircraft
they have one for. Either would tie, and a tie uses neither.

## Managing the pop-out windows

On unless you turn it off. A pass runs when X-Plane appears on the desktop
(for `--once`, before the sources are opened), another whenever a capture
reports that its window has closed, another when a display is captured in a
look that made no pass (a window that appeared on its own, so it gets sized
too), and -- while X-Plane is up with a pop-out still missing -- again on the
backing-off schedule above. It is idempotent: over a pair of windows that are
already right it enumerates the desktop once and touches nothing. While some
display is already being captured, a pass does not wait for the windows it
opens (see *A pass never freezes a live display*).

```mermaid
flowchart TD
    MSTART([manage_windows]) --> LIST[List the top-level windows]
    LIST --> RUNNING{"Any window of class X-System,<br/>or any configured pop-out title?"}
    RUNNING -->|no| NOTUP(["X-Plane is not running.<br/>Change nothing, fire nothing"])
    RUNNING -->|yes| ANCHOR["Find the main window:<br/>largest X-System window that is<br/>not one of the pop-outs"]

    ANCHOR --> EACH{{"For pfd, then mfd"}}
    EACH --> FOUND{"A window whose title contains<br/>the loaded aircraft's name for it,<br/>or window_title?"}
    FOUND -->|yes| SIZE
    FOUND -->|no| FIRE["POST the pop-out command<br/>sim/GPS/g1000n1_popout, g1000n3_popout"]
    FIRE --> WAITQ{"wait_for_open?<br/>false while another display<br/>is being captured"}
    WAITQ -->|no| REQ(["requested: fired, not waited for;<br/>the monitor attaches it and<br/>a later pass sizes it"])
    WAITQ -->|yes| POLL{"Did the window appear<br/>within 5 s?"}
    POLL -->|no| MISSING(["missing: the command was taken<br/>but the title does not match"])
    POLL -->|yes| RELIST["Re-read the window list, so the<br/>next display sees what just opened"]
    RELIST --> SIZE

    SIZE --> WHERE["Target: window_management.size,<br/>at the top-left of the main window's monitor"]
    WHERE --> ALREADY{"Already that size,<br/>in that corner?"}
    ALREADY -->|yes| NOOP(["already: nothing to do"])
    ALREADY -->|no| PLACE["One SetWindowPos:<br/>move and resize together"]
    PLACE --> CHECK{"Did it settle where<br/>it was put?"}
    CHECK -->|yes| DONE(["placed"])
    CHECK -->|"no -- X-Plane enforces a<br/>minimum pop-out size"| WARN2(["placed, with a warning to<br/>re-check the strip geometry"])
```

### Why it is shaped like this

**It is one switch, not three.** Opening a window, sizing it and placing it are
not independently useful: a pop-out this daemon opened lands wherever X-Plane
felt like putting it, at whatever size it felt like using, so opening one
without also sizing and placing it just moves the manual step somewhere else.

**The size must be 4:3.** The G1000 draws a 4:3 panel, and the strip geometry
is stored as *fractions of the client area* -- so a window of any other shape
moves the softkey strip out from under an existing calibration. That failure
appears as labels that will not read, a long way from the setting that caused
it, so a size that is not 4:3 is refused and the default used instead rather
than being taken literally. 1280x960 is the default because the G1000 renders
to a 1024x768 texture and there is nothing to gain below it.

That size is also what the built-in strip position (`config.StripGeometry`)
and the window titles (`pilot-1000`, `center-1000`) were measured at, on a
live X-Plane 12 display, so with window management on a fresh install reads
without calibrating. The earlier built-in position had never been measured:
at y 0.915 it sat on the bezel buttons below the strip, which is why every
install used to need calibrating first. Off the default size -- display
scaling, or X-Plane's own minimum -- the fractions still hold if the shape is
4:3, but are not measured there.

**The top-left corner, of X-Plane's monitor.** The taskbar sits along one edge
of one monitor, normally the bottom, so the opposite corner is the one least
likely to have anything over it. X-Plane's monitor rather than the primary one
because that is where a second screen full of instruments is set up, and the
monitor's own origin rather than its work area because the work area is
*defined* by where the taskbar is -- starting below it would give back exactly
the space this is trying to claim.

**The main window is found by elimination.** Every X-Plane window carries the
same class, pop-outs included, so there is no flag that says "this is the sim".
Dropping the windows that match a configured pop-out title and taking the
largest of the rest separates them in any arrangement anyone is likely to be
flying, since the main view is normally full-screen and a pop-out is not.

**Only `pfd` and `mfd`.** Those are the displays X-Plane has pop-out commands
for. A display configured under any other name is left entirely alone, and
captured however the user has arranged it.

**And nothing else sizes or moves a window at all.** Opening a capture finds
its window and leaves it exactly as it is, for every display. Do not add a
per-display size beside this one: two settings fixing one window's size needs a
rule about which of them wins, and whichever loses is then a setting that is
quietly ignored rather than one that does what it says.

**A closed window is a signal, not something to poll for.** Windows Graphics
Capture calls `on_closed` when the window it was capturing goes away, so the
daemon notices on the next cycle -- within about 36 ms at 28 Hz -- and fires
the pop-out command then, rather than on a timer. With the other display
still captured it does not wait for the window, so the new one is attached at
the next quick look, a quarter of a second later, and sized by its own pass. Nothing reconnects: a WGC session does not outlive its
window, so the source is replaced rather than repaired. The intervals involved
only pace what happens when the window does *not* come back -- the two-second
look, and the backing-off management pass -- so that a sim which has shut down
does not have pop-out commands fired at it twelve times a second.

That signal is also why the frame slot has to go empty when the window closes.
It did not, and the bug it hid is the one this recovery exists for: the slot
kept serving the last frame of the closed pop-out, so the labels froze at
whatever they were when the window went, the "no frames" warning never fired
because frames were still arriving, and none of the above was ever reached.
A stale frame is worse than no frame, because no frame is a condition the
daemon can act on.

**`_popout`, not `_popup`.** The two commands differ by two characters and do
visibly similar things. The popup opens the panel *inside* the X-Plane window,
where it is not a top-level window at all and can be neither captured nor
placed. A command name that does not resolve is reported with what the sim
*does* list, rather than with a second guess.

## One frame

```mermaid
flowchart TD
    FRAME([Captured frame]) --> CROP["Crop the softkey strip<br/>fractional geometry from config"]
    CROP --> SPLIT["Split into 12 cells<br/>minus cell padding"]
    SPLIT --> RING["Border-ring median BGR per cell<br/>-> HSV -> black / white / yellow / red<br/>every cell, every frame"]
    FRAME --> RADIOS["Each configured radio box: crop its standby column,<br/>count cyan in the top and bottom halves<br/>row N only if >= radio_min_fraction<br/>and >= radio_ratio x the other, else 0<br/>every frame, outside the gate"]
    SPLIT --> GATE{"Cell pixels changed<br/>since last frame?"}

    GATE -->|"no (the common case)"| CACHE["Reuse the previous result<br/>no OCR at all"]
    GATE -->|yes| INK{"ink ratio >= blank_ink_ratio?"}

    INK -->|no| BLANK["Empty cell<br/>never reaches OCR"]
    INK -->|yes| LADDER["Threshold the next sharpen_ladder rung:<br/>unsharp mask, upscale, threshold"]

    LADDER --> POL["Finish it at the guessed polarity:<br/>normalise light/dark, crop to content"]
    POL --> OCR["Tesseract reads each variant"]
    OCR --> SNAP["Normalise, then snap to the<br/>nearest label in labels.txt"]
    SNAP --> RANK{"Exact label hit<br/>and confidence >= accept_confidence?"}
    RANK -->|yes| TAKE["Take it, skip the remaining variants"]
    RANK -->|"no, rungs left"| LADDER
    RANK -->|"no, rungs exhausted"| RETRY{"retry_opposite_polarity<br/>and not yet retried?"}
    RETRY -->|yes| FLIP["Finish every rung the other way up<br/>(bitwise_not + crop, no re-threshold)"]
    FLIP --> OCR
    RETRY -->|no| BEST["Keep the best:<br/>exact hit first, then confidence"]

    TAKE --> CELLS[12 cell results]
    BEST --> CELLS
    CACHE --> CELLS
    BLANK --> CELLS

    CELLS --> NEED{"Any cell below<br/>screen_confidence?"}
    NEED -->|"no -- nothing to help"| OUT
    NEED -->|yes| IDENT{"The aircraft's pages: do one's<br/>match cells all read above<br/>screen_match_confidence?"}

    IDENT -->|"no page matches,<br/>or it has no profile"| IDENT2{"default.toml's pages:<br/>the same question"}
    IDENT -->|"two pages tie"| OUT
    IDENT -->|yes| APPLY
    IDENT2 -->|"no page matches,<br/>or two tie"| OUT
    IDENT2 -->|yes| APPLY["Take only the shaky cells<br/>that page defines"]

    APPLY --> AGREE{"Does the cell already<br/>agree with the page?"}
    AGREE -->|yes| CONF["Mark confirmed<br/>value unchanged"]
    AGREE -->|no| REPL["Replace with the page's value"]

    CONF --> OUT([12 labels + 12 backgrounds + a row per radio box])
    REPL --> OUT
    RING --> OUT
    RADIOS --> OUT
```

### Why it is shaped like this

**Change gating first.** Softkeys change rarely, so almost every cycle finds
nothing new and costs one crop and one array compare. All the expensive work
below only runs on cells whose pixels actually moved.

**Colour is measured outside the gate.** The gate exists to skip OCR, which
is the expensive stage; a median over a cell's border ring is not, so it runs
for all 12 cells on every frame. That is not just tidiness: a softkey becoming
selected changes the cell's background and leaves the label character for
character identical, which is the one event this feature most needs to get
right. Measuring outside the gate means it is caught whether or not the
grayscale comparison happens to notice.

The colour is taken from the outermost few pixels of the cell, because labels
are centred and a border ring is therefore essentially never glyph -- and,
unlike a whole-cell statistic, the ring needs no assumption about the glyphs
being the minority class, so it behaves the same on an inverted cell. It is
summarised with a median so a handful of clipped pixels from the green softkey
outline cannot drag it. Classification then tests V, then S, then hue: hue and
saturation barely move when the display is dimmed, so brightness can only ever
push a cell into black and can never turn a yellow into a red. See the
`dump-colors` subcommand for the measurement the thresholds should come from.

**A ladder rather than one sharpening setting.** The glyphs are around ten
pixels tall. Thresholding at that size can close the counters of 0, 6, 8 and 9,
and a filled counter is not a character -- Tesseract returns an empty string
rather than a wrong digit. Sharpening reopens them, but too much rings and
grows strokes instead, turning a 0 into a B. The amount that works depends on
the font and the capture scale, so each rung is tried and the answer the
vocabulary agrees with wins. The first rung is no sharpening at all.

Picking those rungs from a single cell is exactly what caused the regression
this paragraph is about: a rung strong enough to open up a 0 also, in one real
capture, turned a 6 into a 5 and a 7 into nothing -- because the rung that
fixed one cell was never checked against any other, and the ladder is the same
one every cell on every frame is read with. `tune --truth <file>` (see
`tuning.py`) now searches against every labelled cell on every page it is
given and keeps a candidate only when it fixes something without making
anything else, on any page, read wrong.

**Confidence gates the early exit.** Landing on a known label is not proof:
every digit 0-7 is a valid softkey, so a 0 misread as 2 still matches exactly.
Only a hit that is also confident ends the search.

**And the rungs are built one at a time.** The exit above stops the OCR calls,
but the rungs used to be preprocessed up front, all of them, before the reader
had looked at any -- so the search saved a Tesseract call and paid for an
unsharp mask, a 4x resize and a threshold it never used. They are now produced
as they are asked for. Across the offline corpus that is 63 preprocessing
passes instead of 174 for the same 58 cells, and 9.8 ms per frame down to
4.4 ms. The ladder itself is unchanged -- same rungs, same order, same
answers; only the work nobody was going to look at is skipped.

**Page lookup runs only when something needs it.** The stage exists to serve
cells OCR was unsure about, so the first question is whether any exist. When
every cell read confidently there is nothing to answer and no page is looked
for at all -- which is the common case, and costs one comparison rather than a
scan of the page library.

**Page lookup last.** Recognising a ten-pixel 0 is hard. Noticing that IDENT,
BKSP and BACK occupy cells 9-11 is easy, and that only happens on the
transponder keypad -- whose layout is fixed. So the cells OCR finds hardest are
exactly the ones a page can answer without recognising anything. The page is
identified once per strip, from cells read at a *higher* bar than the one it
fills, so an identification is never built on a guess.

**A page is found by a few keys and fills the rest.** `match` is two or
three keys; `labels` is the page. The asymmetry is the point: lookup only
runs on a frame where some cell read badly, and every `match` key has to
read above `screen_match_confidence` on that same frame, so each key added
to `match` is one more way to miss the page exactly when it is wanted. The
shipped SR22 profile once matched on all eight PFD keys, as
`screen-template` then wrote them; XPDR reads 86% live against a floor of
85, so a dip of two points lost the page and CDI (51%) with it. Raising the
floor to 90 on a live display stood in for that dip: the old pages identified
neither display, the new ones both. `screen-template` now proposes at most
`screens.MATCH_CELLS` keys, a vocabulary hit first, then the most confident,
and never one drawn highlighted (white, yellow or red), because a highlight is
the aircraft's state rather than the page's -- the transponder's active mode
key, an annunciation. Nor does a key another page has in the same cell say
which page this is -- IDENT is on three PFD pages, BACK on nearly every
sub-page -- so `choose_match_cells(others=)` is given the pages already known
on that display and prefers the keys none of them has, unless that leaves
fewer than two. It cannot tell a key whose *label* changes in place
(the MFD's DCLTR, DCLTR-1, ...), which is why it says to swap such a one out.

## NAV/COM tuning box

The G1000's NAV and COM boxes each have two rows -- NAV1 and NAV2, COM1 and
COM2 -- with an active and a standby frequency in each. Pressing the NAV or
COM knob moves the tuning box between the rows, and the row it is on is the
one the knobs tune. X-Plane publishes the frequencies but not which row is
selected, so it is read off the screen, like the labels, and published as
`glasslinkxp/radio/com` and `glasslinkxp/radio/nav`: `1` row 1, `2` row 2,
`0` unknown. `radios.py` has the rules.

### What is measured

The selected row's **standby** frequency is drawn in cyan, the other row's in
white. (X-Plane's own C172 draws a cyan frame round white digits instead, which
counts the same as long as the rectangle holds the whole frame.) Active frequencies are green or white, whichever row is selected. So
each box gets one rectangle, under `[radios.<display>]`, over its standby
column and covering both rows; its top half is row 1, its bottom half row 2.
In each half the pixels inside the cyan window (`color.radio_hue_min..max`,
`radio_saturation_min`, `radio_value_min`) are counted, as a fraction of the
half. One crop, one `cvtColor`, one `inRange` per configured box per frame --
measured in the One frame flowchart beside the colour stage, outside the gate,
and for the same reason: it is cheap, and a gate that saw no softkey cell move
must not be able to hide the tuning box moving.

### Why it is shaped like this

**A relative answer, not a threshold on one half.** Row N wins only if its
cyan fraction is at least `radio_min_fraction` of its half *and* at least
`radio_ratio` times the other half's; anything else is `0`. A selected row has
a whole frequency in cyan and the other row has none, so the comparison has an
enormous margin wherever the absolute numbers land: a dimmer display, a
smaller pop-out or a looser rectangle move both halves together. What can
break it is something that makes both rows cyan or neither -- and then the
answer is `0`, never the wrong row. A display dimmed until the digits fall
under `radio_value_min` reads as unknown, not as row 2. With `radio_ratio`
above 1, which the config insists on, at most one row can win.

**Standby only.** It is the only part of a row whose colour says which row is
selected. A rectangle that strays over the active column, the COM1/NAV1
label or the transfer arrow still works -- green sits at hue ~60 against
cyan's ~90, white has no saturation, and the arrow is cyan only on the
selected row anyway -- but each of those dilutes the fraction, which is why
`radio_min_fraction` is small. The test suite reads a rectangle three times
too wide and reaching into the sky below the box correctly.

**Two aircraft-independent datarefs.** The boxes are in different places in
different aircraft -- X-Plane's SR22 has COM top right of the PFD and NAV top
left of the MFD; a C172 has both on the PFD (and the MFD) -- so the rectangles
live in config.toml as a default and in an aircraft profile as an override.
The *answer* does not depend on the aircraft, so the datarefs do not carry its
name or the display's: a Stream Deck button wired to `glasslinkxp/radio/com`
works in every aircraft without being re-edited. Where a box is on two
displays, the first display in configured order with an answer gives it
(pfd before mfd), so a box covered on one display is read from the other. Each
display has a tuning box of its own -- on the C172, `g1000n1_com12` moves the
PFD's and leaves the MFD's where it was -- so two that disagree, logged at
DEBUG, are either that or a rectangle on the wrong pixels. It is why the
shipped C172 profile has boxes on the PFD only.

**Always published, every cycle that reads a frame.** Both datarefs are
handed to the publisher on every cycle that has a frame -- `0` for a box
nobody configured -- and the publisher's own rule (skip a value equal to the
one last written; forget everything on re-resolving ids or on `reset()`) is
what makes them reach a restarted X-Plane, the same way the labels do. No
"send once" path of its own to get wrong.

**Rectangles ship only where they were measured.** A default rectangle in
`config.toml` would be a guess about every aircraft's pop-out, and a wrong
rectangle publishes a confident answer about the wrong pixels, so `[radios]`
there is empty unless the user fills it; `config.example.toml` and
`profiles/example.toml` show the shape, commented out. The shipped aircraft
profiles are the exception, because their boxes were measured on live captures
at the default 1280x960 pop-out size that window management sets. The SR22's,
the same in X-Plane's own and the TorqueSim's: COM on the PFD at x 0.77965, y 0.078226, w 0.056804, h 0.064645 (73x62 px at 998,75), NAV on
the MFD at x 0.169827, y 0.085938, w 0.04233, h 0.060937 (54x59 px at 217,83),
each over the standby column only. The C172's, around the frame of both rows and
clear of the arrow beside it, both on the PFD: COM at x 0.764045, y 0.087097,
w 0.063046, h 0.056452 (81x54 px at 978,84), NAV at x 0.16417, y 0.087097,
w 0.054931, h 0.056452 (70x54 px at 210,84). A profile is aircraft-specific, so a guess
there costs only that aircraft -- and these are not guesses.

### What is not verified

The colour window and both thresholds were set from **one JPEG screenshot**
(`docs/images/pfd-mfd.jpg`), not from a capture: the selected standby digits
measure H 89-91, S 179+, V 114+ there; the box background V ~32; the green
active frequency H ~60; the PFD's sky H ~115; the MFD's map H ~68; a tight
rectangle's selected half 0.19-0.23 cyan, a sloppy one's 0.05-0.07, the
unselected half 0.000 (0.004 where a sloppy rectangle caught a cyan course
line on the map). JPEG smears colour and a capture does not. Live captures
have since landed comfortably inside both thresholds, rows 1 and 2 alike, with
0.000 on the other row every time: 0.234 to 0.242 on the SR22s' digits, 0.177
(COM) and 0.190 (NAV) on the C172's frame, 0.165 and 0.170 on the Phenom 300 --
but all on one machine. The synthetic frames the tests use draw the boxes in plausible
colours, not X-Plane's. `dump-radios` prints, for each
configured box, each row's cyan fraction and the median HSV of its coloured
pixels of any hue -- the measurement to check the defaults against -- and
writes the crop, its mask and an overlay of every rectangle on the frame.
`--profile <name>` measures the boxes that profile selects; `--region
DISPLAY:BOX:X,Y,W,H` (repeatable) measures exactly the rectangles given,
saved nowhere -- which is how the window checks a box as it is drawn, and how the rectangles can be tried from a prompt without editing a
file. The rectangles are drawn there on a captured frame (see
[GUI.md](GUI.md), *Aircraft*).

## Reading the debug output

Every command, verbose or not, opens with which build it is and what it was
asked to do:

```
20:26:10 INFO    glasslinkxp: GlassLinkXP 1.2.3: run
```

The number comes from `glasslinkxp/VERSION`, which the release build creates,
holding the tag it was built from. `NO_VERSION` means there was no such file
to read -- a checkout, or a zip built without a tag -- and is deliberately not
a number, so a dev build cannot be mistaken in a report for a released one. It is the first line of every log so
that a log pasted into an issue answers "which version?" without anyone having
to ask.

### What `run` says while it waits

A live `run` (not `--image`, not `--once`) reports each display's state as it
changes -- once per change, never once per look -- at INFO, so they show
without `-v`:

```
20:26:11 INFO    glasslinkxp.monitor: waiting for X-Plane
20:27:40 INFO    glasslinkxp.monitor: X-Plane found
20:27:45 INFO    glasslinkxp.monitor: pfd capturing
20:27:45 INFO    glasslinkxp.monitor: mfd window not found, waiting
20:28:02 INFO    glasslinkxp.monitor: mfd capturing
20:41:17 INFO    glasslinkxp.monitor: pfd window lost, waiting
```

| line | what it means |
| --- | --- |
| `waiting for X-Plane` | no X-Plane window on the desktop. Normal for a daemon started first; it looks again every 2 s. Logged again each time the sim goes away. |
| `X-Plane found` | X-Plane has appeared. Window management, if on, runs now. |
| `<display> capturing` | a capture is attached to that display's window; labels follow. |
| `<display> window not found, waiting` | X-Plane is up but no window title matches that display's -- not popped out yet, or this aircraft calls it something else (its profile's `[windows]`, or `window_title`). |
| `<display> window cannot be captured, waiting: <reason>` | a WARNING: a window may well be there, but building a capture on it failed for the reason given. It keeps trying, and says this once per wait. |
| `<display> window lost, waiting` | the window closed under its capture, or the aircraft now loaded calls it something else. With window management on it is reopened straight away. |

The wording is a contract: the format strings are constants in `monitor.py`,
and `gui/logparse.parse_capture_state` reads these lines back for the GUI.

### How `run` ends

```
21:45:02 INFO    glasslinkxp: stdin closed, shutting down
21:45:02 INFO    glasslinkxp: stopped: publisher, OCR and capture closed
```

| line | what it means |
| --- | --- |
| `stdin closed, shutting down` | `run --stop-on-eof` read end of file on stdin: the window stopped the daemon (to restart it, from the tray, or at Quit), or went away itself. See *Stopping the daemon* in [GUI.md](GUI.md). |
| `caught signal N, shutting down` | Ctrl-C, SIGTERM, or the GUI's fallback CTRL_BREAK_EVENT (SIGBREAK). |
| `stopped: publisher, OCR and capture closed` | the run's `finally` finished -- after a stop, after `--once`, or after an error. A log that ends without it was cut off: killed, not stopped. |

A cycle that raises does not end a long-running `run`:

| line | what it means |
| --- | --- |
| `a cycle failed and was skipped; carrying on with the next one ...` | a WARNING with the traceback: something no stage anticipated went wrong in one cycle. The next cycle runs as normal. |
| `N cycle(s) failed and were skipped since the last report; the latest` | the same failure kept happening: at most one of these every 5 minutes, with the latest traceback, and once more when the run ends if any are uncounted. |

Under `--once` there is no next cycle, so the failure ends the run with a
non-zero exit code instead.

### Which aircraft, and which pages

Also at INFO, once at startup and then once per aircraft change, or when a
saved profile changes which pages apply:

```
20:26:11 INFO    glasslinkxp.aircraft: 1 aircraft profile(s) in C:\Users\me\AppData\Roaming\GlassLinkXP\profiles
20:26:11 INFO    glasslinkxp.aircraft: 3 default page(s) from C:\Users\me\AppData\Roaming\GlassLinkXP\profiles\default.toml
20:27:46 INFO    glasslinkxp.aircraft: aircraft SR22 (Cirrus SR22.acf): no profile matches, using the default pages
20:52:03 INFO    glasslinkxp.aircraft: aircraft E55P (Phenom300.acf): profile 'phenom300'
21:30:40 INFO    glasslinkxp.aircraft: aircraft unknown, using the default pages
```

| line | what it means |
| --- | --- |
| `N aircraft profile(s) in <folder>` | what was found at startup; disabled ones are counted separately. |
| `N default page(s) from <file>` | the pages in `default.toml`, looked in after the aircraft's own. |
| `no default pages: <file> does not exist, ...` | a WARNING, once: only an aircraft profile's own pages are used. Run the installer again, or copy `default.toml` from the download. |
| `the default pages do not load: ...` | a WARNING naming the problem. The default pages already in use stay until the file loads. |
| `aircraft <icao> (<acf>): profile '<name>'` | that profile's pages are looked in first now, then `default.toml`'s. `<name>` is the file name without `.toml`. |
| `aircraft <icao> (<acf>): no profile matches, using the default pages` | no enabled profile names this aircraft, so only `default.toml`'s pages are looked in. |
| `aircraft <icao> (<acf>): profiles '<a>', '<b>' match equally well, ...` | a WARNING: two profiles match at the same rank, so neither is used. Make one more specific. |
| `aircraft unknown, using the default pages` | X-Plane has gone, or reported no aircraft yet. |
| `-` in place of the ICAO code or the .acf name | it could not be read. `-` for the .acf name on every line means the installed plugin predates `glasslinkxp/aircraft/acf`; a warning says so once -- only once X-Plane's own `acf_ICAO` is there, since at the main menu and while a flight loads the sim serves no datarefs at all and nothing is concluded. |
| `skipping a profile that does not load: ...` | a WARNING naming the file and the problem; the other profiles still load. |
| `window names from <source>: pfd '...', mfd '...'` | what the pop-outs are looked for by now: said when a change of aircraft or profile changes them. `<source>` is `profile '<name>'` or `the default`, which is config.toml's `window_title`. |
| `could not ask X-Plane which aircraft is loaded, ...` | a WARNING from a one-shot command: some profile names its windows, and whether this is that aircraft is not known, so config.toml's titles were looked for. |
| `aircraft profiles changed on disk; selecting again` | a profile, or `default.toml`, was saved, created or deleted; the profile line that follows says what applies now. |

`glasslinkxp profiles --icao <code> --acf <name>` prints the same line for an
aircraft of your choosing, and `--live` for the one X-Plane has loaded, with
the pages it would be read with in the order they are looked in, and the titles
its windows would be found by. The
format strings are constants in `aircraft.py`, and
`gui/logparse.parse_profile_line` reads them back.

### Which radio row is selected

At INFO, once each time a box's published answer changes:

```
20:27:47 INFO    glasslinkxp.radios: radio com: 1 (pfd)
20:27:47 INFO    glasslinkxp.radios: radio nav: 2 (mfd)
20:31:02 INFO    glasslinkxp.radios: radio com: unknown
```

and with `-v`, once each time one display's verdict for one box changes,
with both halves' cyan fractions and the reason:

```
20:27:47 DEBUG   glasslinkxp.pipeline: pfd radio com: 1  cyan 0.1121 / 0.0000  row 1 is cyan and row 2 is not
20:31:02 DEBUG   glasslinkxp.pipeline: pfd radio com: 0  cyan 0.0000 / 0.0000  neither row reaches 0.020 cyan
```

| line | what it means |
| --- | --- |
| `radio <box>: <row> (<display>)` | `glasslinkxp/radio/<box>` is now `<row>`, read from `<display>` |
| `radio <box>: unknown` | it is now `0`: no display showing the box gave an answer |
| `<display> radio <box>: <row>  cyan <a> / <b>  <reason>` | `-v`: that display's verdict, row 1's and row 2's cyan fractions |
| `... neither row reaches <n> cyan` | no cyan, or too little: the rectangle is off the box, the box is not drawn, or the display is dimmed below `radio_value_min` |
| `... both rows have cyan, neither by <n>x` | the rectangle catches cyan in both halves -- usually something cyan near the box, or a rectangle so tall each half takes in part of both rows |
| `radio <box>: <a> says 1, <b> says 2 -- using <a>` | DEBUG: two displays disagree; one rectangle is wrong |
| `radio boxes from <source>: com on pfd, ...` | which boxes are watched: at startup, and when an aircraft change swaps them |

The format strings are constants in `radios.py`, and
`gui/logparse.parse_radio_line` reads the first two kinds back for the Monitor
page's *Tuning* and the tray tooltip (`gui/status.py`); `parse_radio_dump`
reads what `dump-radios` prints, which is the verdict on a box being drawn.

### One line per cell

`run -v` prints one line per cell, after page lookup, so the line always
matches the value that gets published:

```
pfd screen lookup: matched 'xpdr-code' (default profile) on cells [9, 10, 11]; replaced [1]; confirmed [5, 6, 8]
pfd cell 1  bg=black  ink=0.0498 x=0.53-0.63 raw=''   ocr=''   conf=  0.0 match=0.00 -> '0' FROM PAGE 'xpdr-code'
pfd cell 5  bg=black  ink=0.0405 x=0.51-0.60 raw='4'  ocr='4'  conf= 43.0 match=1.00 -> CONFIRMED BY PAGE 'xpdr-code'
pfd cell 7  bg=white  ink=0.0447 x=0.50-0.60 raw='6'  ocr='6'  conf= 96.0 match=1.00
pfd cell 9  bg=black  ink=0.0611 x=0.00-0.97 raw='HKLIS' ocr='' conf= 31.0 match=0.00 CLIPPED? left
pfd cell 12 BLANK   bg=black  ink=0.0000 < 0.0040 (contrast=40) -- never reached OCR
```

A frame where only a background moved does no OCR at all, so it gets a line
of its own rather than passing in silence:

```
pfd cell 3  CACHED  bg=white  was bg=black -- colour changed, label unchanged, no OCR
```

| what you see | what it means |
| --- | --- |
| `screen lookup: matched '<page>' (<where>)` | which page fitted, and where it was found: `profile '<name>'` or `default profile`. |
| `bg=` | the cell's background class; absent when `color.enabled` is false |
| `CACHED` | the change gate skipped OCR, but the colour moved anyway |
| `raw` then `ocr` | what Tesseract returned, then the label it snapped to |
| `FROM PAGE` | OCR was unsure and the page supplied the value |
| `CONFIRMED BY PAGE` | OCR was unsure, but the page agreed -- value unchanged |
| neither | read confidently enough that the page was not consulted |
| `BLANK` | discarded before OCR; the ink figure says by how much |
| `x=` | horizontal extent of the ink |
| `CLIPPED?` | the ink reaches the outermost pixel of the crop, and the edges it reaches are named. Ink one pixel in is not flagged: at a geometry known to be right, long labels legitimately come that close, so the boundary itself is the only line that separates a cut glyph from a full one. Both kinds of error are possible -- a label drawn hard against its own cell edge reports a clipping that is really the sim's layout, and a crop that has slipped onto a solid background reports nothing at all. The calibration editor warns from this same function. |
| `POLARITY read the wrong way up` | the answer came from an opposite-polarity retry, so the border ring (see below) answered for the wrong rectangle -- usually a crop that has slipped off the cell onto a separator bar or a neighbour. The label is right; the calibration is the thing to look at. Printed on the variant that *won*, not on the retries that were reached: a label missing from `labels.txt` reaches every rung there is while reading perfectly. |

The distinction between the middle two matters when a label looks wrong: a cell
carrying `CONFIRMED` was checked against a known page, while a bare line means
nothing corroborated it.

## Which way up a cell is

A softkey is drawn light-on-dark normally and dark-on-light when it is
selected, so the polarity has to come out of the pixels.

It is read off the cell's **border ring**. Labels are centred, so the
outermost few pixels of a cell are essentially never glyph, whatever the cell
is doing -- the ring is background by construction, and a majority test over
it needs no assumption at all. This is the same measurement, at the same
`ring_fraction`, that the colour stage uses to name the background; `color.py`
sets out the argument for it at length.

It used to be read off the **middle** of the cell instead, on the assumption
that the glyphs are the minority there, and that is a real assumption that
fails. What crosses the line is the ink coverage of the middle band, which
depends on how tight the crop is *and on which letters the word is made of*.
On a live MFD at `h = 0.0267`, `cell_pad_y = 0.08`, TERRAIN and NEXRAD came
out of preprocessing still white-on-black while `DCLTR-1` -- a longer word, in
the same cells, at the same geometry -- read perfectly: D, C, L, T, R, hyphen
and 1 are thin open shapes and E, R, A, N, X and D are not. There was no crop
tight enough to predict from.

The two tests, measured over the 58 non-blank cells of the offline corpus:

| | light-on-dark cells | light-background cells | gap |
| --- | --- | --- | --- |
| middle band (old) | 0.13 – 0.31 | 0.72 – 0.87 | 0.41 |
| border ring (new) | 0.00 – 0.08 | 0.91 – 1.00 | **0.83** |

The threshold is 0.50 either way. What changed is that it now sits in the
middle of a gap rather than near the edge of one.

The dark surround around a small highlight box is cropped away *before* the
ring is read -- until it is gone, the ring is that surround rather than the
label's own background. `_crop_to_content` guards itself (it fires only on
four or more rows and columns that are more than half bright, which is a box
and never a row of glyphs), so running it earlier changes nothing for a cell
that has no frame.

The bar is **0.75, not the midpoint**, and that asymmetry is deliberate:
light-on-dark is the rule and a light background -- a selected key, a caution,
a warning -- is the exception, so the exception is what has to prove itself
and an ambiguous ring means black. `color.py` already works this way on the
same pixels; its `value_max` is tested first "so brightness can only ever push
a cell into black".

### Where the ring stops working

A band is only clean while the glyph stays out of it, and nothing keeps it
out. A tall glyph reaches the top and bottom bands; a full-width word reaches
the left and right ones. The contamination is one-directional -- it lifts a
dark cell's fraction and lowers a light cell's -- so the two populations close
as the crop tightens. Rendered words at one geometry, varying only how much of
the cell height the glyph fills:

| glyph fills | light-on-dark | light background |
| --- | --- | --- |
| 55% of the cell | ≤ 0.09 | ≥ 0.91 |
| 80% | ≤ 0.77 | ≥ 0.84 |
| 90% | ≤ 0.67 | ≥ 0.71 |

At 90% they overlap, and judging each edge separately and taking the worst
makes it worse rather than better (≤ 0.59 against ≥ 0.56 — the light side
loses more). **There is no threshold there, on any band or combination of
them.** A 27 px cell whose label nearly fills it is in that regime, and no
amount of moving `ring_fraction` or the bar will get it out.

Past that limit the ring is not the answer. It only decides which polarity is
tried **first**, and what settles the cell is the vocabulary -- the
opposite-polarity rung, and the rule in `SoftkeyReader._rank` that a retry
wins only by landing on a known label. Nothing downstream can undo a wrong
answer either: sharpening, upscaling and the threshold method all leave
polarity alone, which is why `tune` reports that no candidate helped and hands
back the defaults -- truthfully, because polarity was not in the space it
searched.

So the other polarity is also a rung, the same answer the sharpening ladder
gave to a value that could not be guessed:

```
auto,     rung 1   <- the sharpening ladder, exactly as it was
auto,     rung 2
auto,     rung 3
opposite, rung 1   <- reached only when nothing above scored a confident hit
opposite, rung 2
opposite, rung 3
```

A retry wins only by landing on a known label. Tesseract reads *something*
out of a cell that is the wrong way up and reports a confidence for it that
means nothing, so without that rule a cell which simply does not read hands
its answer to whichever variant produced the most confident garbage -- and
with six variants rather than three, that is often a retry. The published
label is then wrong *and* the debug line blames the polarity for a cell whose
polarity was never the problem. Landing on a known label is the only evidence
there is that flipping was right; without it, the polarity the ring chose
keeps the cell. Same rule as the bar one stage earlier: ambiguous means the
common case.

Polarity is the *outer* loop on purpose. A cell that reads today stops at the
first variant that lands on a known label confidently, so it never sees a
retry, never pays for one, and cannot have its answer outranked by one. Over
the offline corpus that is every cell: 59 variants built across the six menus
and not one retry. And the retries are cheap when they do run -- both
polarities of a rung come from the same thresholded image and differ by a
`bitwise_not` and a crop, so the second pass is a fraction of the first rather
than a second ladder.

`ocr.retry_opposite_polarity = false` restores the old behaviour.
