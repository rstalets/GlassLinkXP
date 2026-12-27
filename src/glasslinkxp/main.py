"""CLI entry point: run | gui | list-windows | manage-windows | calibrate | dump-cells
| dump-colors | dump-radios | bench | screen-template | profiles | tune | synth
| migrate-config."""

from __future__ import annotations

import argparse
import logging
import os
import shutil
import signal
import statistics
import sys
import threading
import time
import tomllib
from dataclasses import replace
from pathlib import Path
from typing import Callable

import numpy as np

from . import capture as capture_module
from . import radios as radios_module
from . import synth, windowmgr
from .aircraft import IdentityReader, ProfileTracker
from .monitor import CaptureMonitor
from .version import __version__
from .capture import (
    XPLANE_WINDOW_CLASS,
    CaptureError,
    FrameSource,
    ImageCapture,
    list_windows,
    sources_for,
)
from .color import (
    BLACK,
    background_is_light,
    background_name,
    classify_cell,
    measure_cell,
)
from .config import (
    AppConfig,
    ConfigError,
    ConfigNotFound,
    DisplayConfig,
    default_config,
    load_config,
    profiles_directory,
    window_titles,
    with_window_titles,
)
from .ocr import OcrUnavailable, SoftkeyReader
from .pipeline import DisplayPipeline, DisplayResult
from .publish import Value, create_publisher
from .screens import ScreenLibrary
from .strip import (
    auto_detect_strip,
    crop_strip,
    finish_cell,
    is_blank,
    overlay_geometry,
    ring_bright_fraction,
    split_cells,
    threshold_cell,
)

LOG = logging.getLogger("glasslinkxp")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


#: How every log line is laid out. Named, because the GUI parses these lines
#: (gui/logparse.py) and its tests format records with this exact layout rather
#: than with a prefix typed in by hand.
LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
LOG_DATEFMT = "%H:%M:%S"


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format=LOG_FORMAT,
        datefmt=LOG_DATEFMT,
    )


def _for_loaded_aircraft(config: AppConfig, image: str | None = None) -> AppConfig:
    """``config`` with the window titles of the aircraft X-Plane has loaded.

    For the commands that look for a window once and are done; ``run`` follows
    the aircraft instead (see ``aircraft.ProfileTracker``). Without this they
    would look for the default titles while the daemon captures the profile's.

    X-Plane is asked only when some profile names a window, so for everyone
    else this costs a few small files read. When it does not answer the
    default titles are used and that is said, because the "no such window"
    that may follow would otherwise blame the wrong thing.
    """
    from .profiles import load_profiles, select, windows_for

    if image is not None:
        return config
    found = load_profiles(profiles_directory(config), [d.key for d in config.displays])
    if not any(p.windows and p.enabled for p in found.profiles):
        return config
    reader = IdentityReader(config.publish)
    try:
        identity = reader.read()
    finally:
        reader.close()
    if identity is None or not identity.known:
        LOG.warning("could not ask X-Plane which aircraft is loaded, so its profile's window "
                    "names are not used; looking for the ones in the config")
    selection = select(found.profiles, identity)
    return with_window_titles(config, windows_for(selection, window_titles(config)))


def _open_sources(config: AppConfig, image: str | None) -> dict[str, FrameSource]:
    return sources_for(config.active_displays, image)


def _log_report(
    report: windowmgr.Report, routine: bool, repeated: frozenset[str] = frozenset()
) -> frozenset[str]:
    """Say what a management pass did, at a volume that suits how often it runs.

    The pass made on the way up is worth a line per display: it is the record
    of what the daemon did to somebody's screen before it started. A pass made
    later, to put a closed window back, is ``routine`` -- there the displays it
    found already correct are the ones it did not come for, and saying so at
    INFO buries the label lines the log is actually for. Anything that
    *changed*, or failed, is worth a line whenever it happens.

    Except a failure that is word for word the one the previous pass reported
    (``repeated``). A waiting daemon retries management for as long as X-Plane
    is up without a pop-out -- a sim in its main menu, or an aircraft with no
    G1000 -- and the same warning once a retry would bury everything else.
    Returns this pass's failures, for the next call to compare against.
    """
    if report.skipped or not report.xplane_running:
        for line in report.lines():
            (LOG.debug if routine else LOG.info)("window management: %s", line)
        return frozenset()
    failed: set[str] = set()
    for outcome in report.outcomes:
        if outcome.action == "requested":
            # A command fired without waiting for its window. windowmgr has
            # already said it fired one; whether the window came is said by
            # the monitor when it is captured, or keeps waiting.
            LOG.debug("window management: %s", outcome)
        elif not outcome.ok:
            failed.add(str(outcome))
            (LOG.debug if str(outcome) in repeated else LOG.warning)(
                "window management: %s", outcome
            )
        elif routine and outcome.action == "already":
            LOG.debug("window management: %s", outcome)
        else:
            LOG.info("window management: %s", outcome)
    return frozenset(failed)


def _manage_windows(
    config: AppConfig, image: str | None, routine: bool = False
) -> windowmgr.Report:
    """Open, size and place the pop-outs before anything tries to capture them.

    A no-op when reading PNGs: there is no window behind an ``--image`` run, so
    there is nothing to manage and firing pop-out commands at whatever sim
    happens to be running would be a surprise.
    """
    if image is not None:
        return windowmgr.Report(skipped="reading from --image, so no window is managed.")
    report = windowmgr.manage_windows(config)
    _log_report(report, routine)
    return report


class _WindowManager:
    """Window management as the waiting daemon invokes it: ``manage(routine, wait)``.

    Two things the one-shot :func:`_manage_windows` does not need. A failure
    repeated from the previous pass is logged quietly (see :func:`_log_report`).
    And the wait for a freshly fired pop-out to appear -- up to
    ``windowmgr.OPEN_TIMEOUT`` per display, in short sleeps -- stops sleeping
    once the daemon has been asked to stop (a signal, or stdin closing under
    ``--stop-on-eof``), so Stop is never held up by a window that is not
    coming. ``wait`` False skips that wait altogether -- the monitor asks for
    that while a display is being captured, so the live one is not frozen.
    """

    def __init__(self, config: Callable[[], AppConfig], stopping: Callable[[], bool]) -> None:
        #: Asked for on every pass: the window titles in it follow the aircraft.
        self._config = config
        self._stopping = stopping
        self._failed: frozenset[str] = frozenset()

    def _sleep(self, seconds: float) -> None:
        if not self._stopping():
            time.sleep(seconds)

    def __call__(self, routine: bool, wait: bool = True) -> None:
        report = windowmgr.manage_windows(self._config(), sleep=self._sleep,
                                          wait_for_open=wait)
        self._failed = _log_report(report, routine, self._failed)


def _xplane_running(config: AppConfig) -> bool:
    """Whether X-Plane is on this desktop -- windowmgr's own test, so the two agree."""
    return windowmgr.xplane_running(
        list_windows(), [d.window_title for d in config.active_displays]
    )


def _open_one(display: DisplayConfig) -> FrameSource:
    """A live capture of one display's window; CaptureError if it is not there."""
    return sources_for([display], None)[display.key]


def _grab(source: FrameSource, retries: int = 25, delay: float = 0.2) -> np.ndarray:
    """First frame, with a short grace period for WGC to deliver one."""
    for _ in range(retries):
        frame = source.grab()
        if frame is not None:
            return frame
        time.sleep(delay)
    raise CaptureError(f"no frame arrived from {source.name}")


def _values(display: DisplayConfig, result: DisplayResult) -> dict[str, Value]:
    """The dataref writes for one display: a label and a colour per cell.

    The label goes out as the sim draws it, with nothing prepended. What
    colour to draw it in is the Stream Deck's decision to make from the /bg
    dataref, not something to smuggle into the string.
    """
    values: dict[str, Value] = {}
    for name, cell in zip(display.dataref_names(), result.cells):
        values[name] = cell.text
        values[f"{name}/bg"] = cell.background
    return values


def _format_row(result: DisplayResult) -> str:
    cells = " | ".join(f"{i + 1}:{c.text or '-':<9}" for i, c in enumerate(result.cells))
    row = f"[{result.display}] {cells}"
    # Only mentioned when there is something to mention. A normal strip is all
    # black backgrounds, and printing twelve "black"s every time would bury
    # the one cell that is actually highlighted.
    coloured = [
        f"{i + 1}={background_name(c.background)}"
        for i, c in enumerate(result.cells)
        if c.background != BLACK
    ]
    if coloured:
        row += "  bg: " + " ".join(coloured)
    return row


# ---------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------


def cmd_list_windows(args: argparse.Namespace, config: AppConfig) -> int:
    # Before listing, not after: the pop-outs this is being run to find are
    # often the ones window management is about to open, and a list taken
    # first would be a list of the windows that existed before the answer.
    _manage_windows(_for_loaded_aircraft(config), None)

    everything = list_windows()
    show_all = getattr(args, "all", False)
    candidates = (
        everything if show_all
        else [w for w in everything if w.class_name == XPLANE_WINDOW_CLASS]
    )
    needle = (args.filter or "").casefold()
    shown = [w for w in candidates if needle in w.title.casefold()]

    print(f"{len(shown)} of {len(everything)} visible top-level windows")
    for window in sorted(shown, key=lambda w: w.title.lower()):
        print(f"  {window}")
    if not show_all:
        # Said even when the filter found plenty: somebody looking for a
        # window that is not here needs to know something was hidden, and the
        # moment they need to know it is while they are looking at the list.
        print(f"\nOnly windows of class {XPLANE_WINDOW_CLASS!r} are shown, which is the "
              "class X-Plane's own windows carry. Add --all to see every window on the "
              "desktop.")
    print("\nPut a distinctive substring of the pop-out title into "
          "[display.pfd].window_title in your config, or, if only this aircraft names its "
          "window that way, into [windows] in the aircraft's profile.")
    return 0


def cmd_manage_windows(args: argparse.Namespace, config: AppConfig) -> int:
    """Open, size and place the G1000 pop-outs, and say what was done.

    The same pass ``run`` makes on the way up, on its own, so the setting can
    be tried and its result read without starting the daemon.
    """
    report = windowmgr.manage_windows(_for_loaded_aircraft(config))
    for line in report.lines():
        print(line)
    if report.skipped or not report.xplane_running:
        return 0
    failed = [o for o in report.outcomes if not o.ok]
    return 1 if failed else 0


def cmd_calibrate(args: argparse.Namespace, config: AppConfig) -> int:
    import cv2

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    sources = _open_sources(_for_loaded_aircraft(config, args.image), args.image)
    try:
        for display in config.active_displays:
            frame = _grab(sources[display.key])
            geom = display.geometry
            cv2.imwrite(str(out / f"{display.key}_raw.png"), frame)
            cv2.imwrite(str(out / f"{display.key}_strip.png"), crop_strip(frame, geom))
            cv2.imwrite(str(out / f"{display.key}_overlay.png"), overlay_geometry(frame, geom))

            detected = auto_detect_strip(frame, cells=geom.cells)
            print(f"\n[{display.key}] frame {frame.shape[1]}x{frame.shape[0]} "
                  f"source={sources[display.key].name}")
            print(f"  configured : x={geom.x:.4f} y={geom.y:.4f} w={geom.w:.4f} h={geom.h:.4f}")
            if detected is None:
                print("  auto-detect: no dark softkey band found; set the geometry by hand "
                      "using the overlay PNG")
            else:
                print(f"  auto-detect: x={detected.x:.4f} y={detected.y:.4f} "
                      f"w={detected.w:.4f} h={detected.h:.4f}")
                print("  suggested TOML:")
                print(f"    [display.{display.key}.geometry]")
                for key in ("x", "y", "w", "h"):
                    print(f"    {key} = {getattr(detected, key):.4f}")
                cv2.imwrite(
                    str(out / f"{display.key}_overlay_auto.png"),
                    overlay_geometry(frame, detected),
                )
        print(f"\nwrote calibration PNGs to {out.resolve()}")
    finally:
        for source in sources.values():
            source.close()
    return 0


def cmd_dump_cells(args: argparse.Namespace, config: AppConfig) -> int:
    """Write each cell's raw crop and the picture Tesseract is actually given.

    ``_prep.png`` is the *first rung of the configured ladder* -- the same
    image ``run`` hands to Tesseract first -- and not
    ``preprocess_cell``'s own defaults. It was the defaults once, which meant
    the picture being looked at was sharpened at 1.2/1.4 while the shipped
    ladder starts at no sharpening at all: a diagnostic image of a variant the
    daemon never produces. Finding the closed-counter bug took a picture of a
    preprocessed cell; a picture of the wrong preprocessed cell is worse than
    none, because it is believed.

    The printed line carries the polarity decision for the same reason. It is
    a threshold on a measured quantity (see ``strip._background_is_white``),
    and until now the only way to see it was to notice that a dumped cell had
    come out white-on-black.
    """
    import cv2

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    first_amount, first_radius = (config.ocr.sharpen_ladder or ((0.0, 0.0),))[0]
    sources = _open_sources(_for_loaded_aircraft(config, args.image), args.image)
    try:
        for display in config.active_displays:
            frame = _grab(sources[display.key])
            cells = split_cells(frame, display.geometry)
            for index, cell in enumerate(cells, start=1):
                blank = is_blank(cell, config.ocr.blank_ink_ratio)
                binary = threshold_cell(
                    cell, config.ocr.upscale, config.ocr.threshold, first_amount, first_radius,
                )
                # The same polarity the daemon uses, from the same call: this
                # picture is believed, so it has to be the picture `run`
                # produces. It was not, briefly, and that cost a round of
                # debugging a prep image no daemon had ever made.
                light = background_is_light(cell, config.color) if config.color.enabled else None
                cv2.imwrite(str(out / f"{display.key}_{index:02d}_raw.png"), cell)
                cv2.imwrite(
                    str(out / f"{display.key}_{index:02d}_prep.png"),
                    finish_cell(binary, "auto", light_background=light),
                )
                LOG.info(
                    "%s cell %2d: %s, background %s -> %s%s",
                    display.key, index, "blank" if blank else "has ink",
                    background_name(classify_cell(cell, config.color)),
                    "dark text on a light box" if light else "light text on a dark box",
                    "" if config.color.enabled else
                    f" (colour off; from the binarised ring, {ring_bright_fraction(binary):.2f})",
                )
        print(f"wrote {len(config.active_displays) * 12 * 2} cell PNGs to {out.resolve()}")
    finally:
        for source in sources.values():
            source.close()
    return 0


def cmd_dump_colors(args: argparse.Namespace, config: AppConfig) -> int:
    """Print each cell's border-ring BGR/HSV and how it classifies.

    This exists because the classification thresholds in ``[color]`` were set
    from *plausible* G1000 swatches, not from a capture -- nobody on this side
    of the project has ever seen an X-Plane frame. Guessing at pixel values
    that could not be observed is what has cost this project the most time so
    far: two rounds of preprocessing were tuned against synthetic glyphs and
    made the live display worse. So before trusting the defaults, run this
    against a real capture with one softkey selected and, if you can find one,
    a caution or a warning showing, and move the thresholds to fit what it
    prints. ``--json`` dumps the same numbers for a bug report.
    """
    import json

    sources = _open_sources(_for_loaded_aircraft(config, args.image), args.image)
    records: list[dict] = []
    try:
        for display in config.active_displays:
            frame = _grab(sources[display.key])
            cells = split_cells(frame, display.geometry)
            print(f"\n[{display.key}]  ring = outer {config.color.ring_fraction:.0%} of each cell")
            print(f"{'cell':>4}  {'B':>4}{'G':>4}{'R':>4}   {'H':>4}{'S':>4}{'V':>4}   "
                  f"{'class':<7} {'bg':>3}")
            for index, cell in enumerate(cells, start=1):
                bgr, hsv, background = measure_cell(cell, config.color)
                print(
                    f"{index:>4}  {bgr[0]:>4}{bgr[1]:>4}{bgr[2]:>4}   "
                    f"{hsv[0]:>4}{hsv[1]:>4}{hsv[2]:>4}   "
                    f"{background_name(background):<7} {background:>3}"
                )
                records.append({
                    "display": display.key, "cell": index,
                    "bgr": list(bgr), "hsv": list(hsv),
                    "background": background, "name": background_name(background),
                })
    finally:
        for source in sources.values():
            source.close()

    print(
        "\nThresholds in [color], applied in this order:\n"
        f"  V <= {config.color.value_max:<3} -> black\n"
        f"  S <= {config.color.saturation_max:<3} -> white\n"
        f"  H <= {config.color.red_hue_max} or H >= {config.color.red_hue_wrap_min} -> red\n"
        f"  H in {config.color.yellow_hue_min}..{config.color.yellow_hue_max} -> yellow\n"
        "V is tested first on purpose: hue and saturation barely move when the display is\n"
        "dimmed, so brightness can only push a cell into black and can never turn a yellow\n"
        "into a red. If a cell above is named wrong, move the threshold that misfired --\n"
        "these numbers are the measurement, the defaults are only a guess."
    )
    if getattr(args, "json", None):
        Path(args.json).write_text(json.dumps(records, indent=1), encoding="utf-8")
        print(f"wrote {args.json}")
    return 0


def _radio_regions_for_dump(args: argparse.Namespace, config: AppConfig):
    """The regions ``dump-radios`` measures, and where they came from.

    config.toml's ``[radios]``, or with ``--profile`` the regions that
    profile would select -- the same rule ``run`` applies, through the same
    function, so what is measured here is what the daemon would watch.

    ``--region`` measures exactly the rectangles it is given instead, saved
    nowhere: it is how the GUI's editor asks about a box it has drawn and not
    yet saved. They go through the same validator as ``[radios]``.
    """
    from .config import parse_region_arguments
    from .profiles import Selection, load_profiles, radios_for

    if getattr(args, "region", None):
        if args.profile:
            print(f"--region given, so profile {args.profile!r} is not read")
        regions = parse_region_arguments(args.region, [d.key for d in config.displays])
        return regions, "--region (as drawn, not saved anywhere)"
    if not args.profile:
        return config.radios, "config.toml [radios]"
    found = load_profiles(profiles_directory(config), [d.key for d in config.displays])
    for path, reason in found.errors:
        if path.stem == args.profile:
            raise ConfigError(reason)
    for profile in found.profiles:
        if profile.key == args.profile:
            regions = radios_for(Selection(None, profile=profile), config.radios)
            source = (f"profile '{profile.key}' [radios]" if profile.radios is not None
                      else f"config.toml [radios] (profile '{profile.key}' has none)")
            return regions, source
    raise ConfigError(
        f"no profile {args.profile!r} in {profiles_directory(config)} "
        f"(found: {', '.join(p.key for p in found.profiles) or 'none'})"
    )


def cmd_dump_radios(args: argparse.Namespace, config: AppConfig) -> int:
    """Measure each configured NAV/COM box and say which row it reads as selected.

    The thresholds in ``[color]``'s ``radio_*`` settings come from one JPEG
    screenshot, not a capture -- see ``radios.py`` -- and this is the
    measurement they should be checked against: for every box on every
    display, each row's cyan fraction, the median HSV of its coloured pixels
    whatever their hue (so a hue window in the wrong place shows where the
    text really is), and the verdict ``run`` would publish. The crop, its
    cyan mask, and the whole frame with every rectangle drawn on it are
    written as PNGs, so the rectangles can be checked by eye.
    """
    import cv2

    regions, source = _radio_regions_for_dump(args, config)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    color = config.color
    print(f"radio boxes from {source}: {radios_module.describe_regions(regions)}")
    active = {display.key for display in config.active_displays}
    skipped = sorted({r.display for r in regions} - active)
    for key in skipped:
        print(f"[{key}] is not an enabled display, so its boxes are not measured")
    # Only the displays that have a box: a window with nothing to measure on
    # it is not a reason to fail for want of it.
    measured = [d for d in config.active_displays if any(r.display == d.key for r in regions)]
    titled = _for_loaded_aircraft(config, args.image) if measured else config
    sources = sources_for([titled.display(d.key) for d in measured], args.image)
    written = 0
    try:
        for display in measured:
            mine = [r for r in regions if r.display == display.key]
            frame = _grab(sources[display.key])
            overlay = frame.copy()
            for region in mine:
                rows, crop, mask = radios_module.measure_rows(frame, region, color)
                reading = radios_module.measure(frame, region, color)
                rect = radios_module.region_rect(frame.shape, region)
                print()
                print(radios_module.DUMP_REGION.format(
                    display=display.key, box=region.box, x=region.x, y=region.y,
                    w=region.w, h=region.h, cw=rect.w, ch=rect.h,
                ))
                for number, (measure, half) in enumerate(
                    zip(rows, radios_module.half_rects(frame.shape, region)), start=1
                ):
                    ys, xs = half.slice
                    hsv = radios_module.median_hsv(frame[ys, xs], color)
                    print(radios_module.DUMP_ROW.format(
                        row=number, fraction=measure.fraction, cyan=measure.cyan,
                        pixels=measure.pixels,
                        hsv="-" if hsv is None else f"{hsv[0]} {hsv[1]} {hsv[2]}",
                    ))
                print(radios_module.DUMP_VERDICT.format(row=reading.row, reason=reading.reason))
                stem = f"{display.key}_{region.box}"
                cv2.imwrite(str(out / f"{stem}_crop.png"), crop)
                cv2.imwrite(str(out / f"{stem}_mask.png"), mask)
                written += 2
                cv2.rectangle(overlay, (rect.x, rect.y),
                              (rect.x + rect.w - 1, rect.y + rect.h - 1), (0, 0, 255), 1)
                middle = rect.y + rect.h // 2
                cv2.line(overlay, (rect.x, middle), (rect.x + rect.w - 1, middle),
                         (0, 0, 255), 1)
            cv2.imwrite(str(out / f"{display.key}_radios_overlay.png"), overlay)
            written += 1
    finally:
        for source_ in sources.values():
            source_.close()

    if not regions:
        print("\nNo radio boxes configured, so nothing was measured. Add a [radios] table to "
              "config.toml (or to an aircraft profile) -- config.example.toml shows the shape.")
    print(
        "\nThresholds in [color], from one JPEG screenshot rather than a capture:\n"
        f"  cyan is H {color.radio_hue_min}..{color.radio_hue_max}, "
        f"S >= {color.radio_saturation_min}, V >= {color.radio_value_min}\n"
        f"  a row wins at >= {color.radio_min_fraction:g} cyan and >= "
        f"{color.radio_ratio:g}x the other row; otherwise 0 (unknown)\n"
        "The selected row's median hue is where the cyan window should be centred, and\n"
        "the unselected row should show no cyan at all. If it does, the rectangle has\n"
        "strayed onto something else that is cyan -- check the overlay PNG."
    )
    print(f"wrote {written} PNGs to {out.resolve()}")
    return 0


def cmd_bench(args: argparse.Namespace, config: AppConfig) -> int:
    sources = _open_sources(_for_loaded_aircraft(config, args.image), args.image)
    reader = SoftkeyReader(config.ocr)
    try:
        for display in config.active_displays:
            source = sources[display.key]
            frame = _grab(source)
            pipeline = DisplayPipeline(display, reader, config)

            for gating in (False, True):
                object.__setattr__(config, "change_gating", gating)
                pipeline.reset()
                pipeline.process(frame)  # warm up / prime the gate cache
                samples: list[dict[str, float]] = []
                totals: list[float] = []
                calls: list[int] = []
                #: How well the strip read, not just how fast. Collected on the
                #: gating-off pass, where every cell is actually OCR'd.
                confidences: list[float] = []
                read: list[int] = []
                legible: list[int] = []
                for _ in range(args.iterations):
                    start = time.perf_counter()
                    grabbed = source.grab()
                    capture_ms = (time.perf_counter() - start) * 1000.0
                    result = pipeline.process(grabbed if grabbed is not None else frame)
                    total = (time.perf_counter() - start) * 1000.0
                    stage = dict(result.timings)
                    stage["capture_ms"] = capture_ms
                    stage["pipeline_ms"] = total - capture_ms
                    samples.append(stage)
                    totals.append(total)
                    calls.append(result.ocr_calls)
                    scored = [c for c in result.cells if not c.blank]
                    if scored:
                        confidences.append(statistics.mean(c.confidence for c in scored))
                        read.append(sum(1 for c in scored if c.text))
                        legible.append(sum(
                            1 for c in scored
                            if c.match_score >= 1.0 and c.confidence >= config.ocr.accept_confidence
                        ))

                label = "change gating ON " if gating else "change gating OFF"
                print(f"\n[{display.key}] {label} n={args.iterations} source={source.name}")
                for stage_name in (
                    "capture_ms", "split_ms", "gate_ms", "preprocess_ms", "ocr_ms", "pipeline_ms"
                ):
                    values = [s.get(stage_name, 0.0) for s in samples]
                    print(f"  {stage_name:<14} mean={statistics.mean(values):7.2f} "
                          f"median={statistics.median(values):7.2f} max={max(values):7.2f}")
                print(f"  {'total_ms':<14} mean={statistics.mean(totals):7.2f} "
                      f"median={statistics.median(totals):7.2f} max={max(totals):7.2f}")
                if isinstance(source, ImageCapture):
                    print("  note: capture_ms here is PNG decode, not Windows Graphics Capture")
                # Printed on the pass that actually reads every cell. This
                # is the number to compare two window sizes by, and until now
                # there was no instrument for that: bench measured only how
                # fast the strip was read, never how well. Bigger is not
                # reliably sharper -- the panel is drawn from a fixed texture
                # and scaled into the window -- so the best size is a peak
                # somewhere rather than an end of the range, and where the peak
                # falls depends on the machine, its display scaling included.
                if confidences and not gating:
                    non_blank = statistics.mean(read) and len(scored)
                    print(f"  {'confidence':<14} mean={statistics.mean(confidences):7.2f} "
                          f"min={min(confidences):7.2f}")
                    print(f"  {'cells read':<14} {statistics.mean(read):.1f} of {non_blank} "
                          f"non-blank, {statistics.mean(legible):.1f} of them on a known "
                          f"label at or above accept_confidence")
                print(f"  ocr calls/frame mean={statistics.mean(calls):.2f}  "
                      f"throughput={1000.0 / statistics.mean(totals):.1f} fps  "
                      f"duty cycle at {config.loop_hz:g} Hz="
                      f"{statistics.mean(totals) * config.loop_hz / 10.0:.1f}% of one core")
    finally:
        reader.close()
        for source in sources.values():
            source.close()
    return 0


def cmd_synth(args: argparse.Namespace, config: AppConfig) -> int:
    paths = synth.write_menus(args.out)
    for path in paths:
        print(path)
    print(f"\nUse one as a frame source, e.g.:\n  python -m glasslinkxp.main run "
          f"--image {paths[0]} --publisher console")
    return 0


class _CycleGuard:
    """Keep one failed cycle from ending a daemon nobody is watching.

    ``run`` is started at login and left alone, so an exception nobody
    anticipated -- in OCR, a publisher, a profile that parses but breaks
    something downstream -- would otherwise end it in the middle of a flight,
    silently, with the deck frozen on its last labels. One cycle's work is
    cheap to lose: the next frame is 36 ms away. So the loop catches
    ``Exception`` around a cycle (never ``BaseException``: Ctrl-C and
    ``SystemExit`` still end the run) and carries on.

    What it must not do is flood the log, because a failure that happens once
    usually happens every cycle. So the first failure is logged at WARNING with
    its traceback straight away, and after that at most one report every
    :data:`REPORT_EVERY` seconds, counting the failures since the last one and
    showing the latest's traceback. A count still outstanding is reported when
    the run ends. Five minutes is judgement: long enough that a failure at the
    loop rate costs a line rather than a screen, short enough that a log read
    after a flight still shows it was happening.
    """

    REPORT_EVERY = 300.0

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._pending = 0
        self._latest: BaseException | None = None
        self._next_report = 0.0
        self._reported_any = False

    def failed(self, exc: BaseException) -> None:
        self._pending += 1
        self._latest = exc
        self._report_if_due()

    def succeeded(self) -> None:
        if self._pending:
            self._report_if_due()

    def close(self) -> None:
        if self._pending:
            self._report()

    def _report_if_due(self) -> None:
        if self._clock() >= self._next_report:
            self._report()

    def _report(self) -> None:
        exc = self._latest
        if not self._reported_any:
            LOG.warning(
                "a cycle failed and was skipped; carrying on with the next one. Further "
                "failures are counted and reported at most every %.0f min",
                self.REPORT_EVERY / 60, exc_info=exc,
            )
        else:
            LOG.warning(
                "%d cycle(s) failed and were skipped since the last report; the latest",
                self._pending, exc_info=exc,
            )
        self._reported_any = True
        self._pending = 0
        self._next_report = self._clock() + self.REPORT_EVERY

def _stop_when_stdin_closes(stopping: threading.Event) -> None:
    """``run --stop-on-eof``: end the run when stdin reaches end of file.

    This is how the GUI stops the daemon, and it is a pipe rather than a
    signal for two reasons. The GUI runs under ``pythonw.exe``, which has no
    console, and ``CTRL_BREAK_EVENT`` travels through GenerateConsoleCtrlEvent,
    which only reaches processes sharing the sender's console -- so a signal
    may never arrive. And if the GUI itself dies, the operating system closes
    its end of the pipe, so the daemon still hears "stop" and shuts down
    through ``cmd_run``'s ``finally`` instead of running on, orphaned.

    Nothing read is interpreted: the GUI writes nothing, and only the end of
    the stream means anything. ``os.read`` on the raw descriptor rather than
    ``sys.stdin``, so this thread holds no lock on a buffered stream that
    interpreter shutdown would then wait for. Opt-in because a run started
    with stdin at ``/dev/null`` -- from a scheduler, or ``< /dev/null`` --
    would otherwise read end of file at once and exit.
    """
    try:
        fd = sys.stdin.fileno()
    except (AttributeError, OSError, ValueError):
        LOG.warning("--stop-on-eof: this process has no stdin to watch, so only a "
                    "signal will stop it")
        return

    def _watch() -> None:
        try:
            while os.read(fd, 4096):
                pass
        except OSError:  # a broken pipe is the end of the stream too
            pass
        LOG.info("stdin closed, shutting down")
        stopping.set()

    threading.Thread(target=_watch, name="stdin-watch", daemon=True).start()


def cmd_run(args: argparse.Namespace, config: AppConfig) -> int:
    if args.publisher:
        object.__setattr__(config.publish, "target", args.publisher)
    if getattr(args, "hz", None):
        if args.hz <= 0:
            LOG.error("--hz must be > 0")
            return 2
        object.__setattr__(config, "loop_hz", args.hz)

    # A long-running daemon waits for X-Plane and its windows; a run that reads
    # PNGs, or makes one pass and exits, needs everything now and fails if it
    # is not there, exactly as it always has. Nothing waits behind --image:
    # there is no window to wait for.
    waits = args.image is None and not args.once
    if waits:
        # What waiting cannot fix -- not Windows, no capture package -- still
        # ends the run here, with its own message, rather than waiting for ever.
        capture_module.require_live_capture()
        sources: dict[str, FrameSource] = {}
        titled = config
    else:
        # Before the sources are opened: WgcCapture resolves its window in its
        # constructor and fails if it is not there, so a pop-out that has to be
        # opened has to be opened before that, not after.
        titled = _for_loaded_aircraft(config, args.image)
        _manage_windows(titled, args.image)
        sources = _open_sources(titled, args.image)
    reader = SoftkeyReader(config.ocr)
    names: list[str] = []
    for display in config.active_displays:
        names.extend(display.all_dataref_names())
    # Always, whether or not any box is configured: 0 is the documented answer
    # for a box nobody set up, and a button wired to it should read that
    # rather than whatever X-Plane initialised the dataref to.
    names.extend(radios_module.DATAREF_NAMES)
    publisher = create_publisher(config.publish, names)
    # No pages yet: the tracker's start(), below, reads the profile folder once
    # and gives every pipeline the default ones.
    pipelines = {
        d.key: DisplayPipeline(d, reader, config, screens=ScreenLibrary())
        for d in config.active_displays
    }
    radio_board = radios_module.RadioBoard()

    live = args.image is None
    # Which aircraft is loaded decides which softkey pages apply (see
    # aircraft.py). Read from the sim, so only when there is one: a PNG has no
    # aircraft, and an --image run keeps the default pages throughout.
    identity = IdentityReader(config.publish) if live else None

    # Everything that looks for a window reads the titles out of ``titled``:
    # the config, with the loaded aircraft's own where its profile has any.
    def _use_windows(titles: dict[str, str]) -> None:
        nonlocal titled
        titled = with_window_titles(config, titles)
        monitor.use_displays(titled.active_displays)

    tracker = ProfileTracker(
        pipelines.values(), profiles_directory(config), reader=identity,
        default_radios=config.radios,
        displays=[d.key for d in config.displays],
        default_windows=window_titles(config), on_windows=_use_windows,
    )
    tracker.start()
    LOG.info("radio boxes from the default: %s",
             radios_module.describe_regions(config.radios))

    def _xplane_lost() -> None:
        # A new X-Plane session numbers its datarefs afresh, and a label it
        # has never been sent is not "unchanged" just because the last sim
        # had it. Told when the sim goes, so the next one starts clean -- and
        # the next one may be flying something else.
        publisher.reset()
        tracker.forget()

    # An Event rather than a bool: besides the signal handlers (which run on
    # the main thread), the --stop-on-eof watcher sets it from a thread of its
    # own. The loop polls it and never calls `stopping.wait()`: a signal
    # handler calling `set()` while the main thread sits inside `wait()` can
    # find the Event's own (non-reentrant) lock held by that same thread.
    stopping = threading.Event()

    def _stop(signum, _frame):  # pragma: no cover - signal path
        LOG.info("caught signal %s, shutting down", signum)
        stopping.set()

    signal.signal(signal.SIGINT, _stop)
    # SIGBREAK is the Windows one: a child started in its own process group
    # ignores Ctrl-C by default, so CTRL_BREAK_EVENT is the only console
    # signal that can be aimed at this process alone. The GUI sends it only as
    # a fallback, after closing stdin (--stop-on-eof, below) has not worked:
    # under pythonw.exe it has no console to send a console event from. Either
    # way the run ends through the `finally` below, closing the publisher, the
    # Tesseract API and the capture sources, rather than by a kill.
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _stop)
    if getattr(args, "stop_on_eof", False):
        _stop_when_stdin_closes(stopping)

    def _read_aircraft() -> None:
        tracker.wake()
        tracker.poll()

    monitor = CaptureMonitor(
        titled.active_displays,
        # No window behind a PNG, so nothing to rebuild one on.
        open_source=_open_one if live else None,
        xplane_running=lambda: _xplane_running(titled),
        manage=(_WindowManager(lambda: titled, stopping.is_set)
                if live and config.window_management.enabled else None),
        on_xplane_lost=_xplane_lost,
        # X-Plane appearing, or a pop-out being captured, is when the aircraft
        # matters: whatever backoff the identity read is in -- X-Plane's
        # window is up long before its web server answers -- it reads now.
        on_attached=tracker.wake,
        # Its windows may have names of their own, so the aircraft is read
        # before they are looked for, not after.
        before_windows=_read_aircraft if live else None,
        sources=sources,
    )

    period = 1.0 / config.loop_hz
    previous: dict[str, tuple[list[str], list[int]]] = {}
    starved: dict[str, float] = {}
    warned_starved: set[str] = set()
    guard = _CycleGuard()
    LOG.info(
        "running at %.1f Hz, gating=%s, publisher=%s",
        config.loop_hz, config.change_gating, publisher.name,
    )
    try:
        while not stopping.is_set():
            cycle_start = time.perf_counter()
            poll_s = 0.0
            try:
                values: dict[str, Value] = {}
                last_results = {}
                changed_this_cycle = False
                # Every display's state, brought up to date: a closed window is
                # dropped the cycle the capture reports it, and a waiting display
                # is looked for when its probe falls due. Nearly always just a
                # few comparisons.
                poll_start = time.perf_counter()
                live_sources = monitor.poll()
                # Before any frame is read, so a cycle that finds a new aircraft
                # reads its first frame on that aircraft's pages. Cheap: nothing
                # at all until a read falls due, every few seconds.
                tracker.poll(monitor.xplane_up)
                poll_s = time.perf_counter() - poll_start
                for display in config.active_displays:
                    source = live_sources.get(display.key)
                    if source is None:
                        # Waiting has its own log lines (see monitor.py). A display
                        # with no source is not starved; its clock starts again
                        # when it has one.
                        starved.pop(display.key, None)
                        continue
                    frame = source.grab()
                    if frame is None:
                        # A display that never delivers is a setup problem, not a
                        # transient. Say so once, loudly, instead of a debug line
                        # per cycle that scrolls the real output away.
                        first = starved.setdefault(display.key, time.monotonic())
                        waited = time.monotonic() - first
                        if waited > 3.0 and display.key not in warned_starved:
                            warned_starved.add(display.key)
                            LOG.warning(
                                "no frames from %s after %.0fs. The window must exist and be "
                                "rendering: check it is still popped out, not minimised, and "
                                "that window_title %r still matches. 'list-windows' shows what "
                                "is open.",
                                display.key, waited,
                                titled.display(display.key).window_title,
                            )
                        continue
                    starved.pop(display.key, None)
                    if display.key in warned_starved:
                        warned_starved.discard(display.key)
                        LOG.info("%s is delivering frames again", display.key)
                    result = pipelines[display.key].process(frame)
                    last_results[display.key] = result
                    values.update(_values(display, result))
                    # Compared against labels *and* backgrounds: a softkey
                    # becoming selected changes only the colour, and a log line
                    # that ignores that reports nothing happened while the
                    # published datarefs change underneath it.
                    snapshot = (result.labels, result.backgrounds)
                    if previous.get(display.key) != snapshot:
                        previous[display.key] = snapshot
                        changed_this_cycle = True
                        LOG.info("%s", _format_row(result))
                if values:
                    # Only on a cycle that read something, like the labels: with
                    # no display delivering there is nothing to say, and a sim
                    # that is not there is not worth knocking on. Every box's value
                    # goes in every such cycle, not only on a change -- see
                    # RadioBoard for why that is what gets them to a restarted
                    # X-Plane. Taken in configured display order, which is the
                    # order a box on two displays is answered from.
                    values.update(radio_board.update(
                        reading
                        for display in config.active_displays
                        if display.key in last_results
                        for reading in last_results[display.key].radios
                    ))
                publish_ms = 0.0
                if values:
                    t0 = time.perf_counter()
                    publisher.publish(values)
                    publish_ms = (time.perf_counter() - t0) * 1000.0
                work_ms = (time.perf_counter() - cycle_start) * 1000.0
                if changed_this_cycle:
                    # Only report cycles that actually did something; steady-state
                    # cycles are gated down to a fraction of a millisecond.
                    stages = {}
                    for key, res in last_results.items():
                        for stage, ms in res.timings.items():
                            stages[stage] = stages.get(stage, 0.0) + ms
                    if getattr(args, "timing", False):
                        detail = "  ".join(f"{k}={v:.1f}" for k, v in sorted(stages.items()))
                        LOG.info(
                            "cycle %.0f ms (work) + %.0f ms (sleep budget)  publish=%.1f  %s",
                            work_ms, max(0.0, period * 1000 - work_ms), publish_ms, detail,
                        )
                    elif work_ms > period * 1000:
                        LOG.debug("cycle %.0f ms, publish %.0f ms", work_ms, publish_ms)
            except Exception as exc:  # noqa: BLE001 - see _CycleGuard
                if args.once:
                    # One pass is all there is, so its failure is the run's:
                    # main() reports it and exits non-zero, as it always has.
                    raise
                guard.failed(exc)
            else:
                guard.succeeded()
            if args.once:
                break
            # One loop period at most, so a signal is acted on within a cycle
            # even while every display is waiting.
            elapsed = time.perf_counter() - cycle_start
            if elapsed < period:
                time.sleep(period - elapsed)
            elif elapsed - poll_s > period * 2:
                # Not counting poll(): a window-management pass inside it can
                # take seconds, waiting for a pop-out to appear, and that is
                # not the pipeline falling behind.
                LOG.warning("loop overran: %.0f ms > %.0f ms budget",
                            (elapsed - poll_s) * 1000, period * 1000)
    finally:
        guard.close()
        publisher.close()
        reader.close()
        monitor.close()
        if identity is not None:
            identity.close()
        LOG.info("stopped: publisher, OCR and capture closed")
    return 0


# ---------------------------------------------------------------------------
# argument parsing
# ---------------------------------------------------------------------------


def cmd_tune(args: argparse.Namespace, config: AppConfig) -> int:
    """Search sharpening-ladder settings across every labelled cell given.

    A setting that reads one cell correctly is not an improvement: the ladder
    it goes into runs against all twelve cells of every frame, and a rung
    strong enough to open up a 0 has, in practice, turned a 6 into a 5. So
    this is fed one or more captured pages -- each a ``dump-cells`` output
    folder plus what some of its cells should read -- and only keeps a
    candidate that fixes something without making a cell that already read
    correctly read wrong.

        glasslinkxp dump-cells --out cells_page1
        # edit cells_page1's captures into a truth file, then:
        glasslinkxp tune --truth truth.toml

    See ``TuningCase`` in ``tuning.py`` for the truth file's shape.
    """
    from .tuning import TuningError, format_report, load_truth, run_tuning

    try:
        cases = load_truth(args.truth)
    except TuningError as exc:
        LOG.error("%s", exc)
        return 2

    LOG.info("tuning against %d case(s): %s", len(cases), ", ".join(c.label for c in cases))
    try:
        result = run_tuning(cases, config.ocr, color=config.color, progress=LOG.info)
    except TuningError as exc:
        LOG.error("%s", exc)
        return 2

    print(format_report(result))
    wrong_at_baseline = sum(1 for o in result.baseline.outcomes if not o.ok)
    if wrong_at_baseline and not result.best.fixed:
        return 1
    return 0


def cmd_screen_template(args: argparse.Namespace, config: AppConfig) -> int:
    """Print a [[screen]] block for whatever is on screen right now.

    Authoring a page by hand means typing twelve labels correctly; this reads
    them off the display instead. Every cell that read becomes a label; the
    few most confident that no other default page has become the match set
    (``screens.choose_match_cells``),
    and anything read below the floor is listed for you to correct. Only a
    few, because every match cell must read confidently on the same frame
    for the page to be found -- a match set of the whole page makes the page
    hardest to find exactly when a cell is reading badly, which is the only
    time lookup is asked.
    """
    from .screens import MATCH_CELLS, choose_match_cells, page_labels

    display = config.display(args.display)
    if display is None:
        LOG.error("no display %r in the config", args.display)
        return 2

    reader = SoftkeyReader(config.ocr)
    sources = _open_sources(_for_loaded_aircraft(config, args.image), args.image)
    try:
        frame = _grab(sources[display.key])
        pipeline = DisplayPipeline(display, reader, config)
        result = pipeline.process(frame)
    finally:
        reader.close()
        for source in sources.values():
            source.close()

    floor = config.ocr.screen_match_confidence
    # Not the page being recorded again, whose keys are its own.
    same = {args.name} | {c.by_screen or c.confirmed_by for c in result.cells}
    others = [s for s in pipeline.screens.screens
              if s.display == display.key and s.name not in same]
    match = choose_match_cells(result.cells, floor, others=others)
    shaky = {c.index + 1: (c.text, c.confidence) for c in result.cells
             if not c.blank and c.confidence < floor}

    print(f"\n[[screen]]")
    print(f'name = "{args.name}"')
    print(f'display = "{display.key}"')
    if match:
        print(f"# match: the {MATCH_CELLS} most confident keys at most, never a highlighted one.")
        print("# Swap in another if one of these changes on this page (a mode key, DCLTR).")
        print("match = { " + ", ".join(f'{k} = "{v}"' for k, v in sorted(match.items())) + " }")
    else:
        print("# nothing read confidently enough to identify this page")
    labels = page_labels(result.cells)
    print("labels = { " + ", ".join(f'{k} = "{v}"' for k, v in sorted(labels.items())) + " }")

    if shaky:
        print("\n# CHECK THESE -- read below "
              f"{floor:.0f}% and may be wrong:")
        for cell, (text, confidence) in sorted(shaky.items()):
            print(f"#   cell {cell}: {text!r} at {confidence:.0f}%")
        print("# Correct them in `labels` above; none of them is in `match`.")
    print()
    return 0


def cmd_profiles(args: argparse.Namespace, config: AppConfig) -> int:
    """List the profiles, and say which pages an aircraft would be read with.

    With ``--icao`` and/or ``--acf`` it answers for that aircraft; with
    ``--live`` it asks the running X-Plane which aircraft is loaded, through
    the same reader ``run`` uses. The answer is printed in the very words
    ``run`` logs when the aircraft changes (``aircraft.selection_message``),
    so what this says is what the daemon would do.

    Exits 1 when a profile file did not load -- default.toml included, missing
    not being broken -- so a broken file is not mistaken for a clean listing.
    """
    from .aircraft import describe_windows, selection_message
    from .profiles import (
        AircraftIdentity,
        default_problem,
        library_for,
        load_profiles,
        radios_for,
        select,
        windows_for,
    )

    directory = profiles_directory(config)
    found = load_profiles(directory, [d.key for d in config.displays])
    print(f"profiles in {directory}:")
    problem = default_problem(found.default)
    print(f"  {found.default.path.name} (the default profile, every aircraft): "
          + (problem or f"{len(found.default.screens)} page(s)"))
    if not found.profiles:
        print("  (no aircraft profiles)")
    for profile in found.profiles:
        state = "" if profile.enabled else "  [disabled]"
        print(f"  {profile.key}: {profile.name}{state}")
        print(f"      icao {', '.join(profile.icao) or '-'}   "
              f"acf {', '.join(profile.acf) or '-'}   "
              f"{len(profile.screens)} page(s)")
        if profile.radios is not None:
            print(f"      radio boxes: {radios_module.describe_regions(profile.radios)}")
        if profile.windows:
            print(f"      windows: {describe_windows(profile.windows)}")
    if found.errors:
        print("not loaded:")
        for _path, reason in found.errors:
            print(f"  {reason}")
    print(f"pages are searched in order: the loaded aircraft's profile, then "
          f"{found.default.path.name} when no page there matches")
    print(f"default radio boxes: {radios_module.describe_regions(config.radios)}")
    print(f"default windows: {describe_windows(window_titles(config))}")

    identity = None
    if args.live:
        if args.icao or args.acf:
            print("--live asks X-Plane, so --icao and --acf are ignored")
        reader = IdentityReader(config.publish)
        try:
            identity = reader.read()
        finally:
            reader.close()
        if identity is None:
            print(f"X-Plane did not answer at {config.publish.base_url}")
            return 1
    elif args.icao or args.acf:
        identity = AircraftIdentity(icao=args.icao or "", acf=args.acf or "")

    if identity is not None or args.live:
        selection = select(found.profiles, identity)
        _level, message = selection_message(selection)
        print(message)
        print("  pages, in search order:")
        for tier in library_for(selection, found.default).tiers:
            print(f"    {tier.name}: {', '.join(s.name for s in tier.screens) or 'none'}")
        print("  radio boxes: "
              + radios_module.describe_regions(radios_for(selection, config.radios)))
        print(f"  windows: {describe_windows(windows_for(selection, window_titles(config)))}")
    return 1 if found.errors or found.default.error else 0


def cmd_gui(args: argparse.Namespace, config: AppConfig) -> int:
    """Open the graphical interface.

    The GUI does not use the AppConfig loaded here: it edits the config *file*
    and spawns this same CLI for everything it does, so what it needs is the
    path. It is the one command that can usefully run without a config file at
    all -- making one is among the things it is for.
    """
    from .gui import launch

    return launch(getattr(args, "config", None), tray=bool(getattr(args, "tray", False)))


def cmd_migrate_config(args: argparse.Namespace, config: AppConfig) -> int:
    """Bring the files kept across an update up to date with this version.

    Run by the installer after it has put a newer GlassLinkXP over an older
    one. Like ``gui`` it works on the config *file* rather than on the
    AppConfig loaded from it -- there may not be one, which is not an error
    here: a first install has nothing to migrate and says so. The profiles are
    looked at either way, because someone who never saved a setting can still
    have edited one.
    """
    path = Path(getattr(args, "config", None) or "config.toml")
    if not path.is_file():
        config = replace(config, config_dir=path.parent)
    folder = profiles_directory(config)
    code = _migrate_settings(args, path, folder)
    try:
        _migrate_profiles(folder)
    except OSError as exc:
        # They still work as they are, so this is not worth failing an update.
        print(f"  profiles: not brought up to date -- {exc}")
    return code


def _migrate_settings(args: argparse.Namespace, path: Path, profiles_folder: Path) -> int:
    """config.toml, and the vocabulary it points at.

    The file is edited in place, so comments and notes stay, and written once:
    whatever changes, the ``.bak`` is the file as the user left it.
    """
    from . import configmigrate
    from .config import PACKAGE_DIR
    from .gui import configio  # no Tk in it

    example_path = Path(args.example) if args.example else PACKAGE_DIR.parent / "config.example.toml"
    if not path.is_file():
        print(f"no configuration at {path} -- nothing to migrate")
        return 0
    if not example_path.is_file():
        LOG.error("cannot find the settings this version has: %s", example_path)
        return 2

    try:
        text = configio.read_text(path)
        user = configio.loads(text, str(path))
        example = configio.read_document(example_path)
        merged, changes = configmigrate.reconcile(user, example)
        code, labels_file = _migrate_vocabulary(path.parent, merged)
        if labels_file:
            merged.setdefault("ocr", {})["labels_file"] = labels_file

        edits = configmigrate.differences(user, merged)
        backup = None
        if edits:
            backup = configio.write_text(path, configmigrate.edit_settings(text, edits))
    except configio.ConfigIoError as exc:
        LOG.error("%s", exc)
        return 2

    for added in changes.added:
        print(f"  added   {added}")
    for removed in changes.removed:
        print(f"  removed {removed}")
    if "ocr.screens_file" in changes.removed:
        _say_where_default_pages_went(path, user["ocr"]["screens_file"], profiles_folder)
    if changes.any:
        for kept in changes.kept_untouched:
            print(f"  kept    [{kept}] (not a setting this version reads -- left alone)")
    if backup is not None:
        print(f"updated {path}; the previous version is {backup.name}")
    else:
        print(f"{path} is already up to date ({example_path.name})")
    return code


def _say_where_default_pages_went(config_path: Path, setting: object, folder: Path) -> None:
    """``ocr.screens_file`` is gone; if it named pages of the user's own, say so.

    Only for a file that is there: the old setting usually held the path of the
    one inside the package, which no longer exists and held nothing of theirs.
    """
    from .profiles import DEFAULT_PROFILE

    pages = config_path.parent / str(setting)
    if str(setting) and pages.is_file():
        print(f"  your own pages file {pages} is no longer read. The pages every aircraft "
              f"falls back to are now {folder / DEFAULT_PROFILE}: copy its [[screen]] blocks "
              "there, or into one aircraft's profile. The file itself is untouched.")


def _migrate_profiles(folder: Path) -> None:
    """Bring the kept profiles up to this version's (``configmigrate``).

    The installer puts this version's own beside the folder, as
    ``configmigrate.NEW_PROFILES_DIR``.
    """
    from . import configmigrate
    from .config import PACKAGE_DIR

    new = PACKAGE_DIR.parent / configmigrate.NEW_PROFILES_DIR
    if not new.is_dir() or not folder.is_dir():
        print("profiles: no new ones to compare yours with -- left alone")
        return
    said = configmigrate.migrate_profiles(
        folder, new, PACKAGE_DIR.parent / configmigrate.SHIPPED_PROFILES_DIR)
    for line in said or [f"profiles: {folder} is already up to date"]:
        print(line)


def _migrate_vocabulary(root: Path, document: dict) -> tuple[int, str]:
    """Give the user their own labels.txt, and merge this version's into it.

    The shipped vocabulary lives inside the package, which an update replaces
    wholesale -- so a vocabulary edited at its default location was being
    destroyed by the next update. The user's copy belongs beside their
    config.toml, where the installer keeps it, and the config points at it by a
    *relative* path so the file stays portable: an absolute one would pin it to
    one install.

    Returns the exit code, and what ``ocr.labels_file`` is to say; "" to leave
    it as it is.
    """
    from . import configmigrate
    from .config import PACKAGE_DIR

    shipped = PACKAGE_DIR / "labels.txt"
    if not shipped.is_file():  # pragma: no cover - it ships with the package
        LOG.error("the vocabulary this version ships is missing: %s", shipped)
        return 2, ""

    configured = str((document.get("ocr") or {}).get("labels_file") or "")
    if configured and Path(configured).name != "labels.txt":
        print(f"vocabulary: using your own file ({configured}) -- left alone")
        return 0, ""

    user_labels = root / "labels.txt"
    snapshot = root / "labels.shipped.txt"

    if not user_labels.is_file():
        shutil.copy2(shipped, user_labels)
        shutil.copy2(shipped, snapshot)
        print(f"vocabulary: your own copy is now {user_labels} (one label to a line; edit it as you like)")
        return 0, "labels.txt"

    merged, changes = configmigrate.reconcile_labels(
        user_labels.read_text(encoding="utf-8-sig"),
        shipped.read_text(encoding="utf-8-sig"),
        snapshot.read_text(encoding="utf-8-sig") if snapshot.is_file() else None,
    )
    if changes.any:
        shutil.copy2(user_labels, user_labels.with_suffix(".txt.bak"))
        user_labels.write_text(merged, encoding="utf-8")
        for label in changes.added:
            print(f"  vocabulary added   {label}")
        for label in changes.removed:
            print(f"  vocabulary removed {label}")
        print(f"updated {user_labels}; the previous version is {user_labels.name}.bak")
    else:
        print(f"vocabulary: {user_labels} is already up to date")
    shutil.copy2(shipped, snapshot)
    return 0, "labels.txt"


def build_parser() -> argparse.ArgumentParser:
    # -c and -v live on a shared parent so they are accepted both before and
    # after the subcommand: `main -v run` and `main run -v` are equally natural
    # to type, and argparse subparsers do not inherit the top-level flags.
    # SUPPRESS keeps an absent flag from overwriting one given on the other side.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "-c", "--config", default=argparse.SUPPRESS,
        help="path to config.toml (defaults are used without it)",
    )
    common.add_argument(
        "-v", "--verbose", action="store_true", default=argparse.SUPPRESS,
        help="debug logging: per-cell raw OCR text, confidence and match score",
    )

    parser = argparse.ArgumentParser(
        prog="glasslinkxp",
        description="OCR the X-Plane G1000 softkey strip into X-Plane datarefs.",
        parents=[common],
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_image(p: argparse.ArgumentParser) -> None:
        p.add_argument(
            "--image",
            help="read frames from a PNG file or a directory of PNGs instead of capturing "
                 "a window (offline dev/test; a directory may hold <display>.png per display)",
        )

    run = sub.add_parser("run", help="capture, OCR and publish continuously", parents=[common])
    add_image(run)
    run.add_argument("--once", action="store_true", help="single pass, then exit")
    run.add_argument("--hz", type=float, default=None,
                     help="override app.loop_hz for this run (handy for A/B timing)")
    run.add_argument("--timing", action="store_true",
                     help="log a per-stage latency breakdown whenever labels change")
    run.add_argument("--publisher", choices=["websocket", "webapi", "console"],
                     help="override publish.target from the config")
    run.add_argument("--stop-on-eof", action="store_true",
                     help="stop cleanly when stdin is closed (how the GUI stops the "
                          "daemon; it also stops it if the GUI dies)")
    run.set_defaults(func=cmd_run)

    gui = sub.add_parser(
        "gui", help="open the graphical interface (start here if you are not sure)",
        parents=[common],
    )
    # Alone among the subcommands, this one still runs when -c names a file
    # that is not there: creating that file is one of the things it does. It
    # gets no more licence than that -- a file that exists and is broken is an
    # error for `gui` exactly as for the rest.
    gui.add_argument(
        "--tray", action="store_true",
        help="start hidden in the notification area, reading the displays as the window "
             "was last set to (Windows; elsewhere the window opens and monitors)",
    )
    gui.set_defaults(func=cmd_gui, tolerate_missing_config=True)

    windows = sub.add_parser("list-windows", help="list top-level windows (Windows only)", parents=[common])
    windows.add_argument("--filter", help="only show titles containing this substring")
    windows.add_argument(
        "--all", action="store_true",
        help=f"show every window, not just the ones of class {XPLANE_WINDOW_CLASS!r} "
             "that X-Plane's own windows carry",
    )
    windows.set_defaults(func=cmd_list_windows)

    manage = sub.add_parser(
        "manage-windows",
        help="open, size and place the G1000 pop-outs (Windows only)",
        parents=[common],
    )
    manage.set_defaults(func=cmd_manage_windows)

    calibrate = sub.add_parser("calibrate", help="dump raw/crop/overlay PNGs and suggest geometry", parents=[common])
    add_image(calibrate)
    calibrate.add_argument("--out", default="calibration", help="output directory")
    calibrate.set_defaults(func=cmd_calibrate)

    dump = sub.add_parser("dump-cells", help="write raw + preprocessed images for every cell", parents=[common])
    add_image(dump)
    dump.add_argument("--out", default="cells", help="output directory")
    dump.set_defaults(func=cmd_dump_cells)

    colors = sub.add_parser(
        "dump-colors",
        help="print each cell's border-ring BGR/HSV and its colour classification",
        parents=[common],
    )
    add_image(colors)
    colors.add_argument("--json", help="also write the measurements to this JSON file")
    colors.set_defaults(func=cmd_dump_colors)

    radios = sub.add_parser(
        "dump-radios",
        help="measure each configured NAV/COM box: cyan per row, median HSV, verdict, PNGs",
        parents=[common],
    )
    add_image(radios)
    radios.add_argument("--out", default="radios", help="output directory")
    radios.add_argument(
        "--profile",
        help="measure the boxes this aircraft profile selects (its file name without .toml) "
             "instead of config.toml's [radios]",
    )
    radios.add_argument(
        "--region", action="append", metavar="DISPLAY:BOX:X,Y,W,H",
        help="measure this rectangle instead of any saved one, e.g. pfd:com:0.8,0.02,0.1,0.07 "
             "(fractions of the window; repeat for more boxes). How the GUI checks a box "
             "it has drawn before saving it",
    )
    radios.set_defaults(func=cmd_dump_radios)

    bench = sub.add_parser("bench", help="measure per-stage timings", parents=[common])
    add_image(bench)
    bench.add_argument("-n", "--iterations", type=int, default=50)
    bench.set_defaults(func=cmd_bench)

    template = sub.add_parser(
        "screen-template",
        help="print a [[screen]] block from the current display, for an aircraft profile "
             "(or default.toml, if every aircraft has the page)",
        parents=[common],
    )
    add_image(template)
    template.add_argument("--display", default="pfd")
    template.add_argument("--name", default="unnamed-page", help="a name for this page")
    template.set_defaults(func=cmd_screen_template)

    profiles = sub.add_parser(
        "profiles",
        help="list the profiles, and which pages an aircraft would be read with",
        parents=[common],
    )
    profiles.add_argument("--icao", help="an ICAO type code, as acf_ICAO reports it (e.g. E55P)")
    profiles.add_argument("--acf", help="an .acf file name (e.g. Phenom300.acf)")
    profiles.add_argument(
        "--live", action="store_true",
        help="ask the running X-Plane which aircraft is loaded (overrides --icao/--acf)",
    )
    profiles.set_defaults(func=cmd_profiles)

    tune = sub.add_parser(
        "tune", help="search sharpening-ladder settings across one or more captured pages",
        parents=[common],
    )
    tune.add_argument(
        "--truth", required=True,
        help="a TOML file listing one or more [[case]] pages (a dump-cells folder, a display, "
             "and what some of its cells should read) -- see tuning.load_truth",
    )
    tune.set_defaults(func=cmd_tune)

    synth_cmd = sub.add_parser("synth", help="write synthetic softkey frames for offline testing", parents=[common])
    synth_cmd.add_argument("--out", default="frames", help="output directory")
    synth_cmd.set_defaults(func=cmd_synth)

    migrate = sub.add_parser(
        "migrate-config",
        help="bring an existing config.toml, labels.txt and the shipped profiles up to date "
             "with this version",
        parents=[common],
    )
    migrate.add_argument(
        "--example", default=None,
        help="the settings this version has (default: the config.example.toml beside the package)",
    )
    # Like `gui`, this works on the config file rather than on a loaded
    # AppConfig, and a missing one is not an error: a first install has
    # nothing to migrate.
    migrate.set_defaults(func=cmd_migrate_config, tolerate_missing_config=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(getattr(args, "verbose", False))
    # First line of every run, whatever the subcommand: which build this is.
    # A bug report arrives as a log, and the first question asked of one is
    # always which version produced it -- so the log answers it without anybody
    # having to remember to ask. `unknown` means the VERSION file did not ship,
    # which is itself worth seeing.
    LOG.info("GlassLinkXP %s: %s", __version__, args.command)
    try:
        try:
            config = load_config(getattr(args, "config", None))
        except ConfigNotFound:
            # Only a file that is *not there* is tolerated, and only for `gui`.
            # A file that exists but does not parse or does not validate is
            # still an error here: opening the window on the built-in defaults
            # would hide the mistake and then overwrite the file with the
            # defaults on the first Save.
            if not getattr(args, "tolerate_missing_config", False):
                raise
            config = default_config()
        return args.func(args, config)
    except (ConfigError, CaptureError, OcrUnavailable, ValueError) as exc:
        LOG.error("%s", exc)
        return 2
    except FileNotFoundError as exc:
        LOG.error("%s", exc)
        return 2
    except KeyboardInterrupt:  # pragma: no cover
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
