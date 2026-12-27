# Troubleshooting

Start with **Monitor**: if something is wrong it says what, with a link to the
page that fixes it. For more detail, tick **Follow output** there, and **Copy**
takes all of it. Messages below in `this type` are from that output.

Commands start with `.\glasslinkxp.cmd`, and are run from your install folder,
`%appdata%\GlassLinkXP`.

## X-Plane and the pop-outs

| What you see | What it means |
| --- | --- |
| `waiting for X-Plane` | Normal if you opened GlassLinkXP first. It carries on by itself once X-Plane is up, and again if X-Plane is quit and restarted. |
| `pfd window not found, waiting` | X-Plane is up but that pop-out isn't. It's opened for you once an aircraft with a G1000 is loaded. Otherwise open it yourself. If it's already open, this aircraft calls it something else: [choose its window](AIRCRAFT.md#pop-out-windows) on the Aircraft page. |
| `X-Plane Web API unreachable` | X-Plane isn't running, is older than 12.1.1, or its web server is off (X-Plane's Settings › Network). |
| `<display> window cannot be captured, waiting: ...` | The window is there, but capturing it failed for the reason given. It keeps trying. Restarting X-Plane or GlassLinkXP usually clears it. |
| `no visible window title contains ...` | A command that needs the pop-outs didn't find one: it isn't open, or [its title is different](AIRCRAFT.md#pop-out-windows). |
| `could not ask X-Plane which aircraft is loaded, ...` | One of your profiles names its own windows, but X-Plane didn't say which aircraft this is, so the usual names were looked for. |
| The Aircraft page lists no window to choose | Only X-Plane's own windows are listed, and only while they're open. You can also type a title. `list-windows --all` shows every window there is. |
| A pop-out is smaller than expected | X-Plane has a minimum size, and the output says what it settled at. The built-in strip position is for 1280×960: adjust it under Strip position for any other size. |
| Labels stopped changing | The pop-out was closed or minimised. A closed one is reopened within about a second, unless you turned off *Open and size them automatically*. |

## Labels

| What you see | What to do |
| --- | --- |
| Labels are garbled or missing | Almost always the strip position. Open **Strip position** and move the box until each green box holds one softkey. |
| One key is always wrong | [Save its page](../README.md#fix-keys-that-are-misread), or [add its label](AIRCRAFT.md#labels-it-doesnt-know). Labels drawn on two lines aren't supported. |
| A key shows a label from another aircraft | Your aircraft needs a profile with a page of its own for that screen. The Aircraft page marks the profile in use *Loaded now*. |
| WARNING is red but has no text | A known problem in X-Plane's own Cessna 172, which draws it in dark letters on red. The colour is still right. |

<img src="images/strip-position.png" width="760" alt="The Strip position page with the box over the softkeys and each green box holding one key.">

On Strip position, the arrow keys move whatever you last took hold of by one
pixel. **Reset** puts back the built-in position.

## Buttons and radio rows

| What you see | What to do |
| --- | --- |
| Monitor looks right but the buttons are empty | See the next row. If that isn't it, check that **Send labels to X-Plane** is on in Settings, and that the button's address matches the Stream Deck page. |
| `N of M datarefs are not registered in X-Plane` | The X-Plane plugin isn't installed, didn't load, or is from an older GlassLinkXP. Run `install.cmd` again and say yes to the plugin, then restart X-Plane. If that doesn't clear it, look in `Log.txt` and `XPPython3.log` in the X-Plane folder. |
| A radio row stays 0 | It has no box for this aircraft, or the box is in the wrong place. Open it on the Aircraft page (*NAV/COM boxes*, **Change**). |
| `profiles ... match equally well, using the default pages` | Two profiles are for the same aircraft. Make one more specific, or turn off **Use this profile** on one. |

## The app and the installer

| What you see | What to do |
| --- | --- |
| Opening GlassLinkXP does nothing, or says it's already running | It's already open, probably as an icon by the clock (check under the `^`). Only one copy runs at a time. |
| The installer says GlassLinkXP is running | Quit it from the icon by the clock and press Enter, or type S to let the installer stop it. |
| `could not initialise Tesseract` | The text recognition data wasn't found. Run `install.cmd` again. |
| Settings says *Set up for another copy of GlassLinkXP* | *Start with Windows* opens a different copy, usually because the folder was moved. Click **Use this one**. |
| The window says "this Python has no Tk support" | Run `install.cmd` again. The commands work without it. |
| `a cycle failed and was skipped` | Something unexpected went wrong with one reading. GlassLinkXP carries on. Please report it, with the output. |

## What an update changes

`install.cmd` replaces the app and keeps what's yours. It prints what it changed,
and keeps the previous version of any file it edits as `.bak`.

* **Settings** (`config.toml`): new settings are added and dropped ones are
  removed. Anything you set stays. So does any value that was already there,
  which means a *changed* default doesn't reach you; the release notes say when
  one matters.
* **Labels** (`labels.txt`): new labels are added and retired ones removed. Yours
  are never touched.
* **Aircraft profiles**: pages that came with GlassLinkXP and that you never
  edited are brought up to date. Your own pages, boxes and window names are left alone, and
  anything you deleted stays deleted.

Leave `labels.shipped.txt` and the `profiles.shipped` folder where they are:
they're how it tells your changes from its own.

## Reporting a wrong label

[Report a bug](../../../issues/new/choose) and attach both of these. With the
page that reads wrongly on the display, run:

```
.\glasslinkxp.cmd run --once -v
```

```
.\glasslinkxp.cmd dump-cells
```

The first prints what was read for each key. The second saves a picture of each
key as the text recognition saw it, and says where. Every hard-to-find reading
bug so far was solved from one of those pictures.

The first line of the output has your version number, so copy that too.
