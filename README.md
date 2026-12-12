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
in use. It keeps what is yours:

* **`config.toml`** — calibration, tuning, window titles. Settings this
  version adds are filled in at their documented value, settings it no longer
  has are dropped, and anything you had set, and your comments, are left as
  they are.
* **`labels.txt`** — the list of softkey labels it knows. Labels this version
  adds are appended, labels it retires are removed, and labels *you* added are
  never touched (`labels.shipped.txt` beside it is how it tells the
  difference — leave it alone).
* **`profiles`** — your aircraft profiles (see below). Softkey pages that came
  with GlassLinkXP and that you never edited are brought up to date; pages you
  wrote or changed, NAV/COM boxes and comments are never touched, and a page or
  profile you deleted stays deleted (`profiles.shipped` is how it knows —
  leave it alone).

The previous version of anything it changes is kept as `.bak`, and the
installer prints exactly what it changed.

One consequence worth knowing: because a value you already have is never
overwritten, a *changed* default does not reach you on update. If a release
retunes something, the notes will say so and you can set it yourself.

## First run

Start X-Plane with your aircraft **on the ground**, then open GlassLinkXP
from the desktop shortcut. There is nothing to set up: it waits for X-Plane,
opens, sizes and places the PFD and MFD pop-outs once an aircraft with a G1000
is loaded, and sends the labels to X-Plane for as long as it is open.

It opens on **Monitor**, which shows the state, the aircraft, which COM and NAV
row is selected, and the softkeys as they are being read. If something is
wrong it says what, with a link to the page that puts it right:

* **Looking for a window called …** -- a pop-out is not open, or has another
  title. *Choose its window* takes you to Settings.
* **No softkey labels can be read**, or **Most labels are not recognised** --
  it is looking in the wrong place. *Move the strip* takes you to Strip
  position. The built-in position is measured for the default 1280×960
  pop-outs, so this is usually a pop-out of another size.

The other pages, in the menu on the left (☰ folds it):

* **Aircraft** -- softkey pages and NAV/COM boxes for each aircraft you fly
  (see *A profile for your aircraft*).
* **Strip position** -- a picture of the display with a box over the softkeys.
  Drag the box or its edges until each green box holds one softkey; the arrow
  keys move whatever you last took hold of by one pixel. **Save** uses it.
* **Stream Deck** -- the addresses for a PilotsDeck button. Choose a softkey,
  and click an address to copy it.
* **Settings** -- sending labels, starting with Windows, the pop-outs' size and
  titles, X-Plane's address. A change applies as you make it.

To watch the labels without sending them to X-Plane, turn off **Send labels to
X-Plane** in Settings.

## Running in the background

GlassLinkXP can stay out of the way. In Settings, under *Running*:

* **Keep running in the tray when closed** — closing the window leaves it
  running as an icon by the clock. Hover over it for the state, the aircraft
  and the selected rows (`GlassLinkXP: monitoring · SR22 · COM1 NAV2`). Click
  it to open the window; right-click to stop or start it, or to quit.
* **Start with Windows** — opens it at login, hidden in the tray and already
  reading. Turn it off the same way, or from Task Manager's Startup tab. If
  you move your install the page says it is *Set up for another copy of
  GlassLinkXP*; click **Use this one**.

The same from a prompt: `glasslinkxp gui --tray`. Only one copy runs at a
time; opening it again brings the running one to the front.

## Wiring a PilotsDeck button

A StreamDeck profile using PilotsDeck composite action buttons is available 
[here](docs/PilotsDeck-profile/GlassLinkXP_Buttons.streamDeckProfile).

For PFD softkey 1 (the **Stream Deck** page has these for every softkey, to copy):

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

Use it to pick the button image or background. The Monitor page draws each
softkey in the colour it was read as; `.\glasslinkxp.cmd dump-colors` prints
the measurement behind each one.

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
pop-outs. With the aircraft loaded and the pop-outs open, go to **Aircraft**,
choose the aircraft, and press **Change** beside *NAV/COM boxes*:

1. Choose the display, and COM or NAV. A picture of it is taken for you;
   **New picture** takes another.
2. Drag a box over the **standby** frequencies of **both** rows. The dashed
   line splits it: the top half is row 1, the bottom half row 2.
3. It is checked as soon as you let go. The line at the bottom says
   *COM row 1 is selected here*, and that half of the box is tinted. It should
   be the row you see selected in the picture.
4. **Save**.

An aircraft set to **Same as Default** uses the boxes drawn under **Default** in
the same list. Once you draw boxes for it, it uses its own instead.

From a prompt, the same rectangles go under `[radios]` in `config.toml` (the
default) or a profile (`config.example.toml` shows the shape), and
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

The **Settings** page has the few settings most people change. Everything else
is in `config.toml`: **Open file** under Settings › Advanced opens it, and a
change you save there is picked up by itself.
[`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) explains every setting, and
`config.example.toml` in your install folder is a commented copy to start from.

`labels.txt` is the list of labels a reading is corrected to, one to a line.
Labels in the softkey pages you save are added for you, to a copy of your own
beside `config.toml` that updates keep. To add one by hand, edit that copy. If
there is none yet, copy `glasslinkxp\labels.txt` there and put
`labels_file = "labels.txt"` under `[ocr]` in `config.toml`.

### A profile for your aircraft

GlassLinkXP fills in a softkey it could not read from the *page* the other
keys identify -- but pages differ between aircraft. The SR22's MFD has ENGINE
on softkey 1 where the Phenom 300's has SYSTEM, so a page written for one
"corrects" the other. An aircraft **profile** holds the pages for one
aircraft. While X-Plane runs GlassLinkXP reads which aircraft is loaded and
looks for a page in two places, in order:

1. that aircraft's profile;
2. if no page there matches, `profiles\default.toml`, the pages that are the
   same in every aircraft: the PFD's top level and the transponder's two.

So a profile needs only the pages that are different in your aircraft, which
is usually the MFD's, and an aircraft with no profile still gets the default
ones. Because the default pages apply to every aircraft, add one there only if
it reads the same in all of them.

On the **Aircraft** page, with the aircraft loaded in X-Plane:

1. If it has no profile the page says so, and **Add** makes one. (For an
   aircraft that is not loaded, use *+ Add aircraft* in the list.)
2. Put a softkey page on the display, press **Add page**, and name it. Its keys
   are read in for you. Check them: they are what a key it is unsure of will be
   corrected to. An amber key was hard to read.
3. Check which keys are marked ◉. Those 2 or 3 identify the page, so they have
   to read clearly every time, never change while the page is up (not a
   transponder mode, not DCLTR), and not be on another page in the same place:
   BACK alone says nothing. Click a mark to change it, then **Save**.

Repeat for each page. A saved page is in use within a few seconds, with no
need to reload the aircraft or restart, and Monitor shows the aircraft by its
profile's name.

A profile for the **TorqueSim Cirrus SR22** ships ready-made
(`profiles\sr22.toml`): its MFD and MFD engine pages, recorded on a live
display, and its NAV/COM boxes, measured at the default pop-out size. If you
size your pop-outs differently, redraw the boxes. An update keeps your boxes
and any page you have edited.

By hand instead: copy `profiles\example.toml` and follow its comments;
`.\glasslinkxp.cmd profiles --live` prints what X-Plane calls the aircraft and
which pages it is read with.

Matching on the `.acf` name needs the X-Plane plugin from this version; with
an older one, profiles match on the ICAO code only and the log says so --
re-run `scripts\install-xplane-plugin.ps1` to update it.

## Troubleshooting

| Symptom | Likely cause |
| --- | --- |
| `waiting for X-Plane` | Normal when GlassLinkXP is started first. It carries on by itself once X-Plane is up -- no need to restart it, and the same when X-Plane is quit and started again. |
| `pfd window not found, waiting` | X-Plane is up but that pop-out is not. With window management on it is popped out once an aircraft with a G1000 is loaded; otherwise pop it out yourself, or choose it under Settings › Pop-out windows. |
| `no visible window title contains ...` | A command that needs the pop-outs now (`run --once`, `dump-cells`) did not find one: it is not popped out, or the title differs. Choose it under Settings › Pop-out windows. |
| Settings lists no window to choose | Only X-Plane's own windows are listed, and only while they are open. `.\glasslinkxp.cmd list-windows --all` shows every window there is; a title can also be typed. |
| A pop-out ends up smaller than expected | X-Plane enforces a minimum size; the log says what it settled at. The built-in strip position is for 1280×960: adjust it under Strip position for any other size. |
| Labels froze and stopped following the sim | The pop-out was closed. It is reopened automatically within about a second unless window management is off. |
| `could not initialise Tesseract` | The OCR language data was not found. Re-run `install.cmd`, or point `ocr.tessdata_path` in `config.toml` at the folder holding `eng.traineddata`. |
| `X-Plane Web API unreachable` | X-Plane is not running, is older than 12.1.1, or its web server is off (Settings -> Network). |
| `N of M datarefs are not registered in X-Plane` | The X-Plane plugin is not installed, failed to load, or is from an older GlassLinkXP than the app (it then lacks the newer datarefs, such as the radio rows). Re-run `scripts\install-xplane-plugin.ps1` from your install folder, then restart X-Plane; if that does not clear it, check `Log.txt` and `XPPython3.log` in the X-Plane folder. |
| `<display> window cannot be captured, waiting: ...` | A window matching the title is there, but capturing it failed for the reason given. It keeps trying; restarting X-Plane or GlassLinkXP usually clears it. |
| `a cycle failed and was skipped` | Something unexpected went wrong reading or publishing one frame. GlassLinkXP carries on, and repeats are only counted (one line every 5 minutes). Please report it with the log. |
| The installer says GlassLinkXP is running | It is, from the installed copy, and Windows will not replace files in use. Quit it from the icon by the clock and press Enter, or type S to let the installer stop it. |
| Labels are garbage or empty | Almost always the strip position. Monitor says so; open Strip position and check that each green box holds one softkey. `.\glasslinkxp.cmd dump-cells` saves a picture of each key as it is read. |
| One cell is always wrong | A missing entry in `labels.txt`, or a label the sim draws on two lines (not supported -- see known limitations). |
| A softkey is "corrected" to a label from another aircraft | That aircraft needs a profile -- see *A profile for your aircraft*. The Aircraft page marks the profile in use *Loaded now* (or run `profiles --live`); `run -v` says which file the page came from. If it is the default one, give the aircraft's profile a page of its own for that screen. |
| `glasslinkxp/radio/com` (or `/nav`) stays `0` | No box drawn for it, or it is on the wrong pixels: open it on the Aircraft page (NAV/COM boxes, **Change**), or run `dump-radios` and look at the overlay PNG. `radio boxes from ...: none configured` in the log means none applies to this aircraft. |
| `profiles ... match equally well, using the default pages` | Two profiles name the same aircraft at the same strength. Make one more specific (an `acf` match beats an `icao` one), or turn off **Use this profile** on one. |
| The window says "this Python has no Tk support" | Re-run the installer; the command line still works without it. |
| Opening GlassLinkXP does nothing, or says it is already running | It is already open, probably as an icon by the clock (check the `^` overflow). Only one copy runs at a time. |

To see what it is doing, tick **Follow output** on Monitor; **Copy** takes all of
it. For the raw reading of every key, turn on **Detailed output** under
Settings › Advanced, or run any command with `-v`.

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

Attach the `dump-cells` images and the log (with `-v`, or *Detailed output* on). Every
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
