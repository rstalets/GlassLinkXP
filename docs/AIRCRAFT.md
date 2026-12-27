# Aircraft profiles

The [README](../README.md#set-up-your-aircraft) has the short version: how to
draw the NAV/COM boxes and save a softkey page. This is the rest.

## What a profile is for

GlassLinkXP fills in a softkey it couldn't read from the *page* the other keys
identify. Pages differ between aircraft: the SR22's MFD has ENGINE on softkey 1
where the Phenom 300's has SYSTEM, so a page written for one would "correct" the
other. The NAV and COM boxes are in different places too, and some aircraft name
their pop-out windows differently. A **profile** holds the pages, boxes and
window names for one aircraft.

While X-Plane runs, GlassLinkXP reads which aircraft is loaded and looks for a
page in two places, in order:

1. that aircraft's profile;
2. if no page there matches, **Default**: the pages that are the same in every
   aircraft, which are the PFD's top level, its PFD options and the
   transponder's two.

So a profile needs only the pages that are different in your aircraft, usually
the MFD's. An aircraft with no profile still gets the default ones.

Because the default pages apply to *every* aircraft, add one there only if it
reads the same in all of them.

## What's included

| Profile | Aircraft | Softkey pages | NAV/COM boxes |
| --- | --- | --- | --- |
| Cessna 172 SP G1000 | The one that comes with X-Plane | MFD engine pages | Both on the PFD |
| Cirrus SR22 | The one that comes with X-Plane, and the TorqueSim SR22 and SR22TN | MFD main and engine pages | COM on the PFD, NAV on the MFD |

They were recorded on live displays at the default 1280×960 pop-out size. If
you size your pop-outs differently, check the boxes and redraw them if needed.

## Adding your aircraft

With the aircraft loaded, open **Aircraft**. If it has no profile, the page says
so and **Add** makes one. For an aircraft that isn't loaded, use **+ Add
aircraft** in the list.

<img src="images/aircraft.png" width="760" alt="The Aircraft page, showing the Cessna 172's profile.">

An aircraft is recognised by its `.acf` file name, or by its type code. The file
name wins, because variants of a type often share a code. If two profiles match
equally well neither is used, and the Aircraft page says so: make one more
specific, or turn off **Use this profile** on it.

## Pop-out windows

GlassLinkXP finds a pop-out by its window's title. In most aircraft those are
`pilot-1000` for the PFD and `center-1000` for the MFD, which is what
**Default** has. If yours are different, Monitor says it is *Looking for a
window called pilot-1000* while the pop-out is already open:

1. With the aircraft loaded and its pop-outs open, open **Aircraft**. If it has
   no profile yet, press **Add**.
2. Under *Pop-out windows*, choose the PFD's or MFD's window from the list. You
   can also type part of its title.

It's used whenever that aircraft is loaded. **Same as Default** goes back to the
usual name.

## Softkey pages

A page is its twelve keys, plus the two or three that identify it (◉). When all
of those read clearly, GlassLinkXP knows which page is up and corrects any key
it was unsure of. A key that is blank on the display is never filled in, and a
key you leave empty is never corrected.

Good identifying keys:

* read clearly every time;
* don't change while the page is up, so not a transponder mode, and not DCLTR;
* aren't in the same place on another page. BACK and IDENT are on many pages,
  so they say nothing on their own.

The editor proposes a set, and warns you if another page has the same ones.

## NAV/COM boxes

`glasslinkxp/radio/com` and `glasslinkxp/radio/nav` say which row the knobs will
tune: 1, 2, or 0 when GlassLinkXP can't tell. They are the same in every
aircraft, so a button keeps working whatever you fly.

It looks for the cyan that marks the selected **standby** frequency. The dashed
line splits your box in half: the top half is row 1, the bottom half row 2.

* Some aircraft turn the digits cyan, as the SR22 does. Others draw a cyan frame
  around them, as the Cessna 172 does: include the whole frame, for both rows.
* Where a radio is on both displays, as on the Cessna 172, each display's knobs
  move their own box. Draw it on the display whose knobs you use.
* **Same as Default** uses the boxes drawn under **Default** in the list. Once
  you draw a box for an aircraft, it uses only its own.

If a box still shows 0, `.\glasslinkxp.cmd dump-radios` in your install folder
prints what it measured and saves pictures of where it looked. Add
`--profile <name>` to check one aircraft's boxes.

## Labels it doesn't know

A reading is corrected to the nearest label in a list, `labels.txt`. A label
that isn't in it is usually shown as it was read, but one that is close to a
known label can be changed into it.

Labels in the softkey pages you save are added for you, to a copy of your own
beside `config.toml` that updates keep. To add one by hand, edit that copy, one
label to a line. If there is none yet, copy `glasslinkxp\labels.txt` there and
put `labels_file = "labels.txt"` under `[ocr]` in `config.toml`.

Labels can be up to 15 characters.

## By hand

Profiles are text files in the `profiles` folder of your install
(`%appdata%\GlassLinkXP`). Copy `example.toml` and follow its comments; a saved
change is picked up within a few seconds.

`.\glasslinkxp.cmd profiles --live` prints what X-Plane calls the loaded
aircraft, and which profile and pages it gets.

Updates keep your profiles. See [what an update
changes](TROUBLESHOOTING.md#what-an-update-changes).
