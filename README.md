# GlassLinkXP

**Your Stream Deck shows what each G1000 softkey does, live.**

X-Plane 12 doesn't tell other programs what its G1000 softkeys say, so a
Stream Deck button can press softkey 3 but can't show that it's *TOPO* right
now. GlassLinkXP reads the labels off the screen and sends them to your
buttons as they change.

<img src="docs/images/hero.png" width="760" alt="The bottom of the MFD and PFD, with the same softkeys showing on a Stream Deck below them. TRAFFIC and TOPO are white because they are on, and CAUTION is yellow.">

- **Live softkey labels** for all 12 keys on both the PFD and the MFD.
- **Key colours too:** white when a key is selected, yellow for a caution, red
  for a warning.
- **The selected COM and NAV row,** so you know which radio the knobs will tune.
- **Hands-off:** it opens the G1000 pop-outs, waits for X-Plane, and picks up
  again after a restart.
- **Aircraft profiles** that switch by themselves. The default Cessna 172 and
  Cirrus SR22 and the TorqueSim SR22 are included.
- **A ready-made Stream Deck profile** for PilotsDeck.
- **Not only for Stream Deck:** everything is an ordinary X-Plane dataref.

It can't read the copilot's PFD, or labels drawn on two lines.

> **This is experimental.** It works, but expect a few rough edges.

## What you need

- Windows, and X-Plane 12.1.1 or newer.
- An aircraft with a G1000.
- A Stream Deck with [PilotsDeck](https://github.com/Fragtality/PilotsDeck)
  installed. It's free, and its installer sets up everything it needs.

## Install

1. Download the latest zip from the [Releases page](../../releases) and
   extract it anywhere.
2. Double-click **`install.cmd`** in the extracted folder.
3. When it offers to install the X-Plane plugin, say **yes**. The labels can't
   reach X-Plane without it. If you don't have
   [XPPython3](https://xppython3.readthedocs.io/), which runs the plugin, it
   offers to install that too.
4. If X-Plane was open, restart it.

## Fly

1. Start X-Plane and load your aircraft.
2. Open **GlassLinkXP** from its desktop shortcut.

That's it. GlassLinkXP opens the PFD and MFD pop-outs and starts reading them.
You can open the two in either order.

<img src="docs/images/monitor.png" width="760" alt="The Monitor page: running, with the aircraft, the selected radios, and the softkeys of both displays.">

**Monitor** shows what's being read. If something is wrong it says what, with a
link to the page that fixes it. Leave the pop-outs open: they can sit behind
other windows, but not be closed or minimised.

## Set up your Stream Deck

Download the
[GlassLinkXP Stream Deck profile](https://github.com/rstalets/GlassLinkXP/raw/main/docs/PilotsDeck-profile/GlassLinkXP.streamDeckProfile)
and double-click it to add it to the Stream Deck app. It's laid out for a
Stream Deck + XL.

<img src="docs/images/stream-deck.png" width="560" alt="The profile in the Stream Deck app.">

| Keys | What they do |
| --- | --- |
| Top two rows | MFD softkeys 1–6 and 7–12 |
| Bottom two rows | PFD softkeys 1–6 and 7–12 |
| Right column | COM1, COM2, NAV1, NAV2. Press one to swap its two frequencies. The standby turns cyan on the radio your knobs will tune. |

### Make your own buttons

For another Stream Deck or your own layout, the **Stream Deck** page has the
address for every key. Pick a softkey, then click an address to copy it into
PilotsDeck.

<img src="docs/images/stream-deck-page.png" width="760" alt="The Stream Deck page, with the addresses for softkey 1.">

| For PFD softkey 1 | Address | |
| --- | --- | --- |
| Press | `sim/GPS/g1000n1_softkey1` | command |
| Label | `glasslinkxp/softkey/pfd/1:s16` | text |
| Colour | `glasslinkxp/softkey/pfd/1/bg` | 0 black, 1 white, 2 yellow, 3 red |

For the MFD, use `mfd` in place of `pfd` and `g1000n3` in place of `g1000n1`.
The selected radio rows are `glasslinkxp/radio/com` and `glasslinkxp/radio/nav`:
1 or 2, or 0 when it can't tell.

## Set up your aircraft

The default Cessna 172 (G1000) and Cirrus SR22, and the TorqueSim SR22 and
SR22TN, are ready to use. In any other G1000 aircraft the labels work straight
away, and two quick steps add the rest.

With the aircraft loaded, open **Aircraft**. If it has no profile yet, press
**Add**.

### Show which radio is selected

<img src="docs/images/nav-com.png" width="760" alt="A box drawn around the two standby COM frequencies. It says COM row 1 is selected here.">

1. Press **Change** beside *NAV/COM boxes*.
2. Choose the display, then **COM** or **NAV**.
3. Drag a box around the **standby** frequencies, both rows of them. Include all
   of the frame if your aircraft draws one, but not the arrow next to it.
4. Check that it names the row selected in the picture, then **Save**.

### Fix keys that are misread

Most keys read correctly without help. If some on a page don't, save that page
and GlassLinkXP will know what they should say.

<img src="docs/images/softkey-page.png" width="760" alt="A new softkey page with its keys filled in. Two are amber, and three are marked as identifying the page.">

1. Put the softkey page on the display and press **Add page**. Choose PFD or
   MFD; the keys are read in for you.
2. Give it a name, and correct any key that's wrong. Amber ones were hard to
   read.
3. Check the two or three keys marked ◉, which are how the page is recognised.
   Pick ones that always read clearly and aren't in the same place on another
   page. **BACK** alone is no use.
4. Press **Save**. It's in use within a few seconds.

[More about aircraft profiles](docs/AIRCRAFT.md)

## If something looks wrong

| What you see | What to do |
| --- | --- |
| **Looking for a window called …** | The pop-out isn't open. Check that X-Plane's web server is on (X-Plane's Settings › Network), since GlassLinkXP uses it to open the pop-outs, or open it yourself. If it is open, this aircraft calls it something else: [choose its window](docs/AIRCRAFT.md#pop-out-windows) on the Aircraft page. |
| Labels are missing or garbled | Open **Strip position** and move the box until each green box holds one softkey. |
| Monitor looks right, but the buttons are empty | The X-Plane plugin isn't loaded. Run `install.cmd` again and say yes to the plugin, then restart X-Plane. |
| One key is wrong | Save its page, as above. |
| A radio row shows 0 | Draw its box for this aircraft, as above. |

[Full troubleshooting guide](docs/TROUBLESHOOTING.md)

## Good to know

- **Run it in the background.** In **Settings**, turn on *Keep running in the
  tray when closed*. With *Start with Windows* as well, you never need to open
  it.
- **Updating:** download the new zip and run `install.cmd` again. Your
  settings, aircraft profiles and labels are kept.
- **Other settings** are in `config.toml`, which Settings › Advanced opens.
  Each one is explained in the [settings reference](docs/CONFIGURATION.md).

## Help

[Ask a question](../../discussions/new/choose) in Discussions, or
[report a bug](../../issues/new/choose). For a wrong label, a picture of what
it read is the most useful thing to attach:
[here's how to get one](docs/TROUBLESHOOTING.md#reporting-a-wrong-label).

## For developers

[How it works](docs/PIPELINE.md) · [The window](docs/GUI.md) ·
[Building, testing and releasing](docs/DEVELOPER.md) ·
[Conventions](CLAUDE.md)

## License

[MIT](LICENSE)
