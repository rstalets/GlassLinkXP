# GlassLinkXP

Puts the **live** G1000 softkey labels on a Stream Deck.

X-Plane 12 draws the G1000's softkey labels straight to the screen and offers
no dataref for them, so a Stream Deck can send `sim/GPS/g1000n1_softkey1..12`
but can only show a static "BTN 1..12" face. GlassLinkXP reads the labels back
out of the picture and republishes them as X-Plane datarefs, so a Stream Deck
button (via PilotsDeck) can show what the key actually does.

🚨 **This is experimental.** 🚨 \
It has been run against a live X-Plane and publishes real datarefs, but large 
parts of the Windows/sim integration are lightly exercised so far. Expect 
rough edges.

## Screenshots

This project was designed with PilotsDeck/StreamDeck integration in mind, but 
the datarefs are there and can be used any way you'd like. \

![PFD and MFD with Stream Deck Buttons](docs/images/pfd-mfd.jpg) \
\
![PFD INSET screen](docs/images/pfd1.jpg) \
\
![PFD XPDR code screen](docs/images/pfd2.jpg)

## Install

Requires Windows and X-Plane 12.1.1+ (for its web API).

1. Download the latest `glasslinkxp-<version>.zip` from the
   [Releases page](../../releases), and extract it anywhere.
2. Double-click **`install.cmd`** in the extracted folder.

   It copies GlassLinkXP into `%appdata%\GlassLinkXP`, downloads its Python
   environment and OCR language data, adds a **GlassLinkXP** shortcut to your
   desktop, and offers to install the small X-Plane plugin GlassLinkXP
   publishes into (say yes -- without it there is nowhere for the labels to
   go).

   That last step checks X-Plane for [XPPython3](https://xppython3.readthedocs.io/),
   the add-on that runs Python plugins at all, and downloads it first if it is
   not already there. It brings its own Python and installs only into
   `X-Plane/Resources/plugins`. If you would rather do that part yourself,
   answer no and install it by hand -- GlassLinkXP's plugin is copied in
   either way, and starts working once XPPython3 is beside it.

### Updating

Run `install.cmd` again. It asks before replacing the installed app -- and,
if GlassLinkXP is running (as it normally is with start at login), asks you to
close it or offers to stop it, because Windows will not replace files that are
in use. It keeps the two files that are yours:

* **`config.toml`** — calibration, tuning, window titles. Settings this
  version adds are filled in at their documented value, settings it no longer
  has are dropped, and anything you had set is left as you set it.
* **`labels.txt`** — the vocabulary, which you can edit in the Vocabulary tab.
  Labels this version adds are appended, labels it retires are removed, and
  labels *you* added are never touched (`labels.shipped.txt` beside it is how
  it tells the difference — leave it alone).

The previous version of each is kept as `.bak`, and the installer prints
exactly what it changed. Your **`profiles`** folder (see below) is kept too,
exactly as it was.

One consequence worth knowing: because a value you already have is never
overwritten, a *changed* default does not reach you on update. If a release
retunes something, the notes will say so and you can set it yourself.

## First run

Start X-Plane with your aircraft **on the ground**, then open GlassLinkXP
from the desktop shortcut. It starts reading as soon as it opens, and
publishes the labels to X-Plane whenever X-Plane is running -- there is no
Start button. It waits for X-Plane by itself, and opens, sizes and places the
PFD and MFD pop-outs once an aircraft with a G1000 is loaded.

The first time, it opens on **Setup**, which checks each link live:

1. **X-Plane** -- connected, and which aircraft.
2. **Pop-out windows** -- both being captured. **Change** picks other windows.
3. **Softkey strip** -- labels being read off both displays. The built-in
   strip position is measured for the default 1280×960 pop-outs, so this
   normally needs nothing. If it says no labels or names some it does not
   recognise, **Adjust** opens the strip editor.
4. **Stream Deck buttons** -- the addresses to paste into PilotsDeck, each
   with a **Copy** button (see *Wiring a PilotsDeck button*).

The menu on the left (☰ folds it) has the rest: **Monitor** shows what is
being read, **Aircraft** the per-aircraft profiles and NAV/COM boxes,
**Diagnostics** what each cell looks like to the reader, and **Settings**
everything else. Saving a change restarts the reading with it.

To watch the labels without sending them to X-Plane, turn off **Publish
labels to X-Plane** under Settings › General.

## Running in the background

Once the labels read correctly, GlassLinkXP can stay out of the way. Under
Settings › General, *In the background*:

* **Close to the tray** — closing the window leaves GlassLinkXP running as an
  icon by the clock: green while monitoring, blue while it waits for X-Plane
  to start, amber if a pop-out is not delivering frames, grey when stopped.
  Hover over it for the state, the aircraft and the selected rows
  (`GlassLinkXP: monitoring · SR22 · COM1 NAV2`). Click it to open the window;
  right-click for Start/Stop monitoring and **Quit**.
* **Start with Windows, in the tray** — opens GlassLinkXP hidden in the tray
  at login, monitoring. Turn it off the same way, or from Task Manager's
  Startup tab. If you move your install or switch config file, the page says
  the entry is out of date and offers to fix it.

The same from a prompt: `glasslinkxp gui --tray`. Only one copy runs at a
time; opening it again brings the running one to the front.

## Wiring a PilotsDeck button

A StreamDeck profile using PilotsDeck composite action buttons is available 
[here](docs/PilotsDeck-profile/GlassLinkXP_Buttons.streamDeckProfile).

For PFD softkey 1:

| Field | Value |
| --- | --- |
| Command (press) | `sim/GPS/g1000n1_softkey1` |
| Display value | `glasslinkxp/softkey/pfd/1:s16` |

`:s16` is PilotsDeck's string-dataref address syntax: read 16 bytes as a
NUL-terminated string.

Alongside each label, GlassLinkXP also publishes the colour of the cell the
label sits on, as an int dataref:

| dataref | value |
| --- | --- |
| `glasslinkxp/softkey/pfd/1/bg` | `0` black, `1` white (selected/inverted), `2` yellow, `3` red |

Use it to pick the button image or background. Check the classification
against your own display with the Colours tab (or `glasslinkxp dump-colors`)
before relying on it.

### Which COM and NAV row the knobs tune

GlassLinkXP can also say which row of the COM box and of the NAV box the
tuning box is on -- the row the knobs tune, which X-Plane does not publish:

| dataref | value |
| --- | --- |
| `glasslinkxp/radio/com` | `1` COM1, `2` COM2, `0` unknown |
| `glasslinkxp/radio/nav` | `1` NAV1, `2` NAV2, `0` unknown |

Int datarefs, the same in every aircraft, so a button wired to one keeps
working whatever you fly -- e.g. a PilotsDeck display value of
`glasslinkxp/radio/com` with images for 1 and 2. `0` means GlassLinkXP cannot
say: the box is not set up (below), its pop-out is not being captured, or
neither row is clearly the selected one.

The SR22 profile that ships with GlassLinkXP has both boxes, measured on a
live display at the default 1280×960 pop-out size. Any other aircraft needs
them drawn, because where they are depends on the aircraft (the SR22 has COM
on the PFD and NAV on the MFD; a C172 has both on the PFD) and on your
pop-outs. Under **Aircraft › NAV/COM boxes**, with the aircraft loaded and the
pop-outs open:

1. **Take a picture**, pick the display and the box (COM or NAV).
2. Drag a box over the **standby** frequencies of **both** rows. The dashed
   line splits it: the top half is row 1, the bottom half row 2.
3. **Check** measures it and tints the half it reads as selected, with the
   crop and the pixels that counted as cyan at their real size. The selected
   row should be the tinted one.
4. Choose where to **Save** it: *Default (config.toml)* for every aircraft
   without boxes of its own, or one aircraft's profile (see *A profile for
   your aircraft*), which then replaces the default for that aircraft.
   A profile is picked up within a few seconds of being saved; saving to
   config.toml restarts the reading with it.

From a prompt, the same rectangles go under `[radios]` in `config.toml` or a
profile (`config.example.toml` shows the shape), and
`.\glasslinkxp.cmd dump-radios [--profile <name>]` checks them.

The colour thresholds (`radio_*` under `[color]`) were set from a screenshot,
not a live capture: if `dump-radios` disagrees with what you see, it prints
the numbers to move them to.

The plugin also creates one read-only dataref, `glasslinkxp/aircraft/acf`
(the loaded aircraft's `.acf` file name), which GlassLinkXP reads to pick an
aircraft profile. No button needs it.

Softkey N maps to `sim/GPS/g1000n1_softkeyN` (pilot PFD) and
`sim/GPS/g1000n3_softkeyN` (MFD); `g1000n2` is the copilot PFD and is not
supported.

## Configuration

`docs/CONFIGURATION.md` documents every setting; the Settings tab in the
window shows the same text beside each field. `config.example.toml` in your install folder is a
commented starting point if you would rather edit `config.toml` by hand.

`labels.txt` (Vocabulary tab) is the list of labels a reading is corrected
to. It is aircraft and G1000 version dependent -- add anything your setup
shows that is missing; your additions survive updates.

### A profile for your aircraft

GlassLinkXP fills in a softkey it could not read from the *page* the other
keys identify -- but pages differ between aircraft. The SR22's MFD has ENGINE
on softkey 1 where the Phenom 300's has SYSTEM, so a page written for one
"corrects" the other. An aircraft **profile** holds the pages for one
aircraft, and while X-Plane runs GlassLinkXP reads which aircraft is loaded
and uses its profile; with no profile matching, the default pages apply as
before.

On the **Aircraft** tab, with the aircraft loaded in X-Plane:

1. **Ask X-Plane** fills in its ICAO code and `.acf` file name (or type them),
   and **Create** makes a profile for it in the `profiles` folder.
2. Put each softkey page this aircraft shows on screen, name it, and press
   **Read it in**: the page is added to the profile in the editor. Check its
   labels -- it is what a shaky key will be corrected to -- then **Save**.
   Its `match` line is the two or three keys that identify the page, picked
   from the ones that read most confidently; swap one out if it changes while
   the page is up (a mode key, a declutter level). Keep it short: every
   `match` key must read confidently on the same frame for the page to be
   found at all.
   **Validate** checks the file exactly as GlassLinkXP will read it.
3. While monitoring, a saved profile is picked up within a few seconds -- no
   need to reload the aircraft or restart. *In use now* at the top of the tab,
   and the Monitor page, then say `E55P (Phenom300.acf): profile 'phenom300'`.

**Draw its NAV/COM boxes** opens the NAV/COM boxes tab saving into that profile.

A profile for the **TorqueSim Cirrus SR22** ships ready-made
(`profiles\sr22.toml`): its PFD, transponder, transponder-keypad, MFD and
MFD engine pages, recorded on a live display, and its NAV/COM boxes, measured at
the default pop-out size. If you size your pop-outs differently, redraw the
boxes into it. An update keeps your own copy of it if you have edited it.

By hand instead: copy `profiles\example.toml` and follow its comments;
`.\glasslinkxp.cmd profiles --live` prints what X-Plane calls the aircraft.

Matching on the `.acf` name needs the X-Plane plugin from this version; with
an older one, profiles match on the ICAO code only and the log says so --
re-run `scripts\install-xplane-plugin.ps1` to update it.

## Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| `waiting for X-Plane` | Normal when GlassLinkXP is started first. It carries on by itself once X-Plane is up -- no need to restart it, and the same when X-Plane is quit and started again. |
| `pfd window not found, waiting` | X-Plane is up but that pop-out is not. With window management on it is popped out once an aircraft with a G1000 is loaded; otherwise pop it out yourself, or check the title under Setup › Windows. |
| `no visible window title contains ...` | A one-off command (Strip position, Cells, `run --once`) found no pop-out: it is not popped out, or the title differs. Use Setup › Windows. |
| Setup › Windows lists nothing | Only X-Plane's own windows are listed by default. Tick *Show every window*. |
| A pop-out ends up smaller than expected | X-Plane enforces a minimum size; the log says what it settled at. The built-in strip position is for 1280×960: adjust it under Strip position for any other size. |
| Labels froze and stopped following the sim | The pop-out was closed. It is reopened automatically within about a second unless window management is off. |
| `could not initialise Tesseract` | The OCR language data was not found. Re-run `install.cmd`, or point `ocr.tessdata_path` at the folder holding `eng.traineddata`. |
| `X-Plane Web API unreachable` | X-Plane is not running, is older than 12.1.1, or its web server is off (Settings -> Network). |
| `N of M datarefs are not registered in X-Plane` | The X-Plane plugin is not installed, failed to load, or is from an older GlassLinkXP than the app (it then lacks the newer datarefs, such as the radio rows). Re-run `scripts\install-xplane-plugin.ps1` from your install folder, then restart X-Plane; if that does not clear it, check `Log.txt` and `XPPython3.log` in the X-Plane folder. |
| `<display> window cannot be captured, waiting: ...` | A window matching the title is there, but capturing it failed for the reason given. It keeps trying; restarting X-Plane or GlassLinkXP usually clears it. |
| `a cycle failed and was skipped` | Something unexpected went wrong reading or publishing one frame. GlassLinkXP carries on, and repeats are only counted (one line every 5 minutes). Please report it with the log. |
| The installer says GlassLinkXP is running | It is, from the installed copy, and Windows will not replace files in use. Quit it from the icon by the clock and press Enter, or type S to let the installer stop it. |
| Labels are garbage or empty | Almost always geometry. Setup says so under *Softkey strip*; open Strip position and check the boxes, or Diagnostics › Cells to see exactly what is being read. |
| One cell is always wrong | A missing entry in `labels.txt`, or a label the sim draws on two lines (not supported -- see known limitations). |
| A softkey is "corrected" to a label from another aircraft | That aircraft needs a profile -- see *A profile for your aircraft*. The Aircraft tab (or `profiles --live`) says which profile, if any, is in use. |
| `glasslinkxp/radio/com` (or `/nav`) stays `0` | No box drawn for it, or it is on the wrong pixels: **Check** it on the NAV/COM boxes tab (or run `dump-radios` and look at the overlay PNG). `radio boxes from ...: none configured` in the log means none applies to this aircraft. |
| `profiles ... match equally well, using the default pages` | Two profiles name the same aircraft at the same strength. Make one more specific (an `acf` match beats an `icao` one) or disable one. |
| The window says "this Python has no Tk support" | Re-run the installer; the command line still works without it. |
| Opening GlassLinkXP does nothing, or says it is already running | It is already open, probably as an icon by the clock (check the `^` overflow). Only one copy runs at a time. |

Run any command with `-v` for debug logging (per-cell raw OCR strings,
confidences and match scores).

## Asking a question

[Start a discussion](../../discussions/new/choose). Anything that is not a
specific bug or a concrete request -- "is it meant to do this", "has anyone got
it working with X", an idea you want to sound out -- goes there rather than in
an issue, and answers stay findable in
[Discussions](../../discussions) instead of disappearing into a closed issue. A
discussion that turns out to be a real bug can become an issue afterwards.

## Reporting a problem

[Open an issue](../../issues/new/choose) -- there is a form for a bug and one
for an idea. The bug form asks for a couple of things worth gathering first,
because they are what actually settles a wrong label:

```
.\glasslinkxp.cmd run --once -v      # what was read, per cell
.\glasslinkxp.cmd dump-cells             # what Tesseract was shown
```

Every log starts with the version it came from
(`GlassLinkXP 1.2.3: run`), so pasting the log answers that question too.

Attach the `dump-cells` images and debug logs (`-v`/`Debug Output` enabled). Every 
hard reading bug in this project so far has been diagnosed from a picture of the preprocessed 
cell and none from a description of one -- the screen is the only source of truth 
here, and it is a small, anti-aliased picture.

## More

[`docs/PIPELINE.md`](docs/PIPELINE.md) has flowcharts of the daemon loop and of
what happens to a single frame. [`docs/GUI.md`](docs/GUI.md) covers the window.
[`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) is the full settings reference.

## Working on it

[`docs/DEVELOPER.md`](docs/DEVELOPER.md) has the project layout, how to run
the whole pipeline with no Windows and no X-Plane, latency numbers, known
limitations, and exactly what has and has not been verified.
[`CLAUDE.md`](CLAUDE.md) has the conventions this codebase is written to.

`src/` is the release: zipped as-is, it is what the Releases page serves and
what `install.cmd` installs from, so anything needed at install time lives in
there. Everything else in the repository is development-only.

```
uv sync --project src --locked             # the venv lands in src/.venv
xvfb-run -a src/.venv/bin/python -m pytest -q
src/.venv/bin/python tools/make_zip.py     # -> dist/glasslinkxp-0.0.0.zip
```

Releases are cut by publishing a GitHub release tagged `vX.Y.Z`: a workflow
zips `src/`, stamps that version into it and attaches it. Nothing in the tree
carries a version, so a copy run from a checkout reports `NO_VERSION` rather
than a number. See [*Releasing*](docs/DEVELOPER.md#releasing).
