# Configuration reference

Every setting in `config.toml`, what it does, and why its default is what it
is. The GUI's Settings tab shows the same text beside each field.

`config.toml` itself carries no comments: the GUI rewrites the whole file when
you save from the form, so anything written in there would be lost the first
time somebody pressed a button. This file is where the reasoning lives
instead. `config.example.toml` is a starting point to copy; a missing config
file is not an error, and every setting below has a working default.

> Generated from `src/glasslinkxp/gui/schema.py`, which is also what the
> Settings form is built from -- so the form and this document cannot say
> different things. Regenerate with:
>
> ```
> python -m glasslinkxp.gui.schema > docs/CONFIGURATION.md
> ```


## Loop — `[app]`

How often the softkey strip is read. Softkeys only change when you press one, so this mostly sets the worst case delay between a press and the Stream Deck catching up.

### `loop_hz`

*Rate (Hz)* — a number. Default: `28.0`.

Captures per second. 28 Hz keeps the worst case under about 36 ms. With change gating on, an unchanged cycle costs a fraction of a millisecond, so a high rate is nearly free.

### `change_gating`

*Skip unchanged cells* — true or false. Default: `true`.

Compare each cell against the previous frame and only re-read the ones whose pixels moved. In steady state that means no OCR at all. Leave it on.

### `change_tolerance`

*Change tolerance* — a whole number. Default: `6`.

How much a pixel has to move (0-255) to count as changed. Too low and anti-aliasing noise re-reads every frame; too high and a real change is missed.

### `profiles_dir`

*Aircraft profiles folder* — text (a path or a name). Default: `'profiles'`.

The folder of aircraft profiles: one TOML file per aircraft, holding the softkey pages that are right for that aircraft and no other. While X-Plane is running the loaded aircraft is read every few seconds, and the profile naming it -- by ICAO code, or by part of its .acf file name -- replaces the default pages from the Pages file. With no profile matching, the default pages apply exactly as before. A relative path is relative to config.toml. While monitoring, a saved edit takes effect within a few seconds. The profiles command (glasslinkxp profiles) lists them and says which one an aircraft would get.


## Pop-out windows — `[window_management]`

Whether GlassLinkXP opens, sizes and positions the PFD and MFD pop-outs itself, instead of you doing it by hand before every flight.

### `enabled`

*Manage the pop-out windows* — true or false. Default: `true`.

Pops out the PFD and MFD if they are not already open, sizes them, and puts them in the top-left corner of the monitor X-Plane is on -- as soon as X-Plane appears, if GlassLinkXP was started first. Also reopens a pop-out you close while running. Turn off to place the windows yourself -- the right call if a pop-out feeds avionics hardware whose size and position must not change.

### `size`

*Pop-out size* — a TOML value. Default: `[1280, 960]`.

The client size the pop-outs are set to, as [width, height]. Must be 4:3, since the strip position is stored as fractions of the window. Anything else falls back to 1280x960.


## Window — `[display.<name>]`

Which window this display is captured from.

### `enabled`

*Use this display* — true or false. Default: `true`.

Turn off to ignore this display entirely -- for instance if you only fly with the PFD popped out.

### `window_title`

*Window title contains* — text. Default: `''`.

A distinctive part of the pop-out window's title, matched case insensitively; when several windows contain it, one titled exactly this wins. Use the Find windows tab to see the real titles.

### `dataref_prefix`

*Dataref prefix* — text (a path or a name). Default: `'glasslinkxp/softkey/<name>'`. Leave it out to leave it unset.

Where the labels are published. Leave empty for glasslinkxp/softkey/<name>. Changing it means re-editing every Stream Deck button.


## Softkey strip position — `[display.<name>.geometry]`

Where the strip sits inside the window, as fractions of the window (0-1) so it survives a resize. Set these on the Strip position page rather than by hand: the overlay picture shows you immediately whether each box sits around exactly one label.

### `x`

*Left edge* — a number. Default: `0.1413053`.

Fraction across the window where the strip starts.

### `y`

*Top edge* — a number. Default: `0.8712807`.

Fraction down the window where the strip starts.

### `w`

*Width* — a number. Default: `0.7195503`.

Fraction of the window width the strip covers.

### `h`

*Height* — a number. Default: `0.0243881`.

Fraction of the window height the strip covers.

### `cells`

*Cells* — a whole number. Default: `12`.

How many softkeys the strip is split into. The G1000 has 12.

### `cell_pad_x`

*Side trim* — a number. Default: `0.05`.

Fraction of each cell trimmed off the left and right before reading, to keep the neighbouring cell's label out of the crop.

### `cell_pad_y`

*Top/bottom trim* — a number. Default: `0.04`.

Fraction of the strip height trimmed off the top and bottom.


## Reading the labels — `[ocr]`

How the cropped cells are turned into text.

### `lang`

*Language* — text. Default: `'eng'`.

Tesseract language data to use.

### `tessdata_path`

*Tessdata folder* — text (a path or a name). Default: not set. Leave it out to leave it unset.

The folder holding eng.traineddata. Leave empty to let Tesseract find it, or set TESSDATA_PREFIX instead.

### `psm`

*Page segmentation mode* — a whole number. Default: `7`.

Tesseract's layout mode. 7 means 'a single line of text', which is what a softkey label is. Note this cannot read a label the sim wraps onto two lines.

### `whitelist`

*Allowed characters* — text. Default: `'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 -/'`.

Characters Tesseract may return. Restricting it is most of why the readings are as good as they are.

### `upscale`

*Upscale* — a number. Default: `4.0`.

How much each cell is enlarged before reading. Tesseract wants roughly a 30 pixel cap height: raise this for a small pop-out, lower it for a 4K one.

### `sharpen_ladder`

*Sharpening ladder* — a TOML value. Default: `[[0.0, 0.0], [0.5, 1.0], [1.0, 1.4]]`.

Unsharp mask settings tried in order, as [amount, radius] pairs, until one reads a known label. The first rung is no sharpening, so this can never do worse than not trying. Use the Cells tab's tuner rather than editing this by hand.

### `threshold`

*Threshold method* — one of `otsu`, `adaptive`. Default: `'otsu'`.

How each cell is turned black and white. Applied per cell, never globally.

### `retry_opposite_polarity`

*Retry the other way up* — true or false. Default: `true`.

After the sharpening ladder, try every rung again with light and dark swapped. Which way up a cell is drawn has to be worked out from the pixels, and a cell read the wrong way up goes to Tesseract white-on-black and reads as nothing, which no amount of sharpening fixes. Costs nothing on a cell that reads: the retries come last. Turn it off only to reproduce the old behaviour.

### `accept_confidence`

*Accept confidence* — a number. Default: `80.0`.

A vocabulary hit at least this confident stops the sharpening ladder early. 0 always tries every rung.

### `screen_confidence`

*Page lookup below* — a number. Default: `80.0`.

Below this confidence, a cell may be filled in from a known softkey page instead of guessed at. 0 turns page lookup off.

### `screen_match_confidence`

*Identify a page above* — a number. Default: `85.0`.

A page is only recognised when its identifying cells all read at least this confidently.

### `screens_file`

*Pages file* — text (a path or a name). Default: the `screens.toml` that ships inside the package. Leave it out to use that copy. Setting it writes an absolute path into your config file, which ties the file to one install.

The known softkey pages. Set this only to point at a file of your own.

### `labels_file`

*Vocabulary file* — text (a path or a name). Default: the `labels.txt` that ships inside the package. Leave it out to use that copy. Setting it writes an absolute path into your config file, which ties the file to one install.

The list of labels a reading is snapped to. Edit it in the Vocabulary tab; it is aircraft and version dependent.

### `fuzzy_cutoff`

*Snap cutoff* — a number. Default: `0.62`.

How close a raw reading has to be to a known label before it is corrected to it. Lower corrects more, and snaps to the wrong label more.

### `blank_ink_ratio`

*Blank below* — a number. Default: `0.004`.

What fraction of a cell has to be ink before the cell counts as having a label on it at all.

### `blank_contrast`

*Ink contrast* — a whole number. Default: `40`.

How far a pixel has to sit from the cell's dominant tone to count as ink. Lower it to about 20 if dim (unavailable) labels are being dropped.


## Background colour — `[color]`

Each cell's background is classified black / white / yellow / red and published next to the label, so a button can show that a softkey is selected or that the sim is warning about something. Check these against your own display with the Colours tab and move them to fit what it prints -- the shipped defaults have not been checked against a real G1000 frame. The radio_ settings below are the same kind of question asked of the NAV and COM frequency boxes: which row's standby frequency is drawn in cyan, which is the row the tuning box is on.

### `enabled`

*Classify backgrounds* — true or false. Default: `true`.

Turn off to publish labels only.

### `ring_fraction`

*Sample ring* — a number. Default: `0.15`.

The outermost fraction of each cell, per side, used to sample the background.

### `value_max`

*Black above brightness* — a whole number. Default: `60`.

Brightness (V) at or below this is black, whatever the hue. Raise it if a black cell reads as coloured; lower it if a dim caution reads as black.

### `saturation_max`

*White below saturation* — a whole number. Default: `60`.

Saturation at or below this is colourless, so the cell is white -- brightness has already ruled out black.

### `red_hue_max`

*Red hue, low end* — a whole number. Default: `8`.

Hue is OpenCV's 0-179, not 0-359, and red wraps around 0: a hue at or below this counts as red.

### `red_hue_wrap_min`

*Red hue, wrapped end* — a whole number. Default: `172`.

A hue at or above this also counts as red, which is the other side of the wrap.

### `yellow_hue_min`

*Yellow hue, from* — a whole number. Default: `18`.

Start of the yellow window.

### `yellow_hue_max`

*Yellow hue, to* — a whole number. Default: `40`.

End of the yellow window.

### `radio_hue_min`

*Radio cyan hue, from* — a whole number. Default: `80`.

Start of the hue window (OpenCV 0-179) that counts as the cyan of the selected row's standby frequency in a NAV or COM box. The default comes from one JPEG screenshot, where those digits measured 89-91, the sky beside the PFD's box about 115 and the green active frequency about 60 -- not from a capture. Check it with dump-radios, which prints the median hue of each row's coloured text. These settings apply only to boxes given a rectangle under [radios]; with none, nothing is measured.

### `radio_hue_max`

*Radio cyan hue, to* — a whole number. Default: `100`.

End of that hue window.

### `radio_saturation_min`

*Radio cyan saturation, from* — a whole number. Default: `100`.

A pixel must be at least this saturated to count as cyan. White digits -- the row that is not selected -- are unsaturated; the cyan ones measured 179 and up in the screenshot.

### `radio_value_min`

*Radio cyan brightness, from* — a whole number. Default: `80`.

A pixel must be at least this bright to count as cyan: the hue of a near-black pixel is noise. Between the box background (about 32 in the screenshot) and the anti-aliased edges of the cyan digits (114 and up). A display dimmed below it reads as unknown, never as the wrong row.

### `radio_min_fraction`

*Radio row needs at least* — a number. Default: `0.02`.

The fraction of a row's half of the rectangle that has to be cyan before that row can be the selected one. A rectangle drawn tightly round the standby digits measured about 0.2 in the screenshot, a sloppy one taking in the active frequency as well about 0.05, the unselected row 0.

### `radio_ratio`

*Radio row must beat the other by* — a number. Default: `3.0`.

...and at least this many times the other row's fraction. Anything else publishes 0, unknown. A selected row has a whole frequency in cyan and the other has none, so the real ratio is enormous; this only keeps a few stray pixels from deciding. Must be above 1.


## Publishing — `[publish]`

Where the labels are sent. Watch them with 'console' first; switch to websocket once they look right.

### `target`

*Publish to* — one of `websocket`, `webapi`, `console`. Default: `'webapi'`.

websocket is the normal path: one message per cycle. webapi sends an HTTP request per changed cell; both write the same datarefs. console just prints.

### `base_url`

*X-Plane web address* — text. Default: `'http://localhost:8086'`.

Where X-Plane serves its web API. Enable it in Settings -> Network if it does not answer.

### `api_version`

*API version* — one of `v1`, `v2`, `v3`. Default: `'v1'`.

Only a fallback for a sim too old to say which versions it supports. Leave it at v1.

### `field_width`

*Label field width* — a whole number. Default: `16`.

Bytes per label dataref. Must match FIELD_WIDTH in the X-Plane plugin and the ':sNN' on every Stream Deck button -- changing it means re-editing every button, so leave it at the default. 16 holds every label in labels.txt with room to spare; wider fields made PilotsDeck slower.

### `timeout`

*Timeout (s)* — a number. Default: `1.0`.

How long to wait for X-Plane to answer.

### `retry_interval`

*Retry every (s)* — a number. Default: `5.0`.

How long to wait between reconnection attempts when X-Plane is not answering.
