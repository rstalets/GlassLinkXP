"""The Aircraft page: the profiles, as a form, and the two editors it opens --
one for a softkey page, one for the NAV/COM boxes.

Every change is made to the profile's file through ``profileio``, which reads
the file afresh, changes one thing and leaves the rest as its author wrote it.
Default's window names and NAV/COM boxes are the exception: those are in
``config.toml``, and saved as any other setting is.
"""

from __future__ import annotations

import re
import tkinter as tk
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path
from tkinter import messagebox, ttk

from .. import capture
from ..config import ConfigError, RadioRegion, region_argument
from ..profiles import DEFAULT_PROFILE, Profile, ProfileError
from ..screens import Screen
from . import commands, configio, geometry, profileio, theme
from .logparse import PROFILE_AMBIGUOUS, PageReading, parse_page, parse_radio_dump
from .page import Page, open_file
from .theme import px
from .widgets import (
    RADIO_COLORS,
    Choice,
    Field,
    Link,
    PageList,
    PageRow,
    RegionCanvas,
    ScrollFrame,
    Segmented,
    heading,
    label,
    switch,
)

#: The list's name for ``default.toml``, which no aircraft profile can have.
DEFAULT = Path(DEFAULT_PROFILE).stem
#: The list's name for the form that makes a new one. Not a possible file name.
NEW = "<new>"

BOXES = (("com", "COM"), ("nav", "NAV"))

#: What an aircraft's window box says when Default's name is used.
SAME = "Same as Default"

Regions = dict[tuple[str, str], tuple[float, float, float, float]]


def regions_of(boxes: Iterable[RadioRegion]) -> Regions:
    return {(b.display, b.box): (b.x, b.y, b.w, b.h) for b in boxes}


def describe_boxes(boxes: Iterable[RadioRegion]) -> str:
    """``COM on the PFD, NAV on the MFD``."""
    return ", ".join(f"{b.box.upper()} on the {b.display.upper()}" for b in boxes) or "None"


def open_windows() -> list[str]:
    """The titles of X-Plane's open windows.

    Read in this process, not by a child: asking Windows for its list touches
    no pixels, and ``list-windows`` would arrange the pop-outs.
    """
    try:
        return sorted({window.title for window in capture.list_windows()
                       if window.class_name == capture.XPLANE_WINDOW_CLASS})
    except (capture.CaptureError, OSError):
        return []


# ---------------------------------------------------------------------------
# the list
# ---------------------------------------------------------------------------


class ProfileList(tk.Frame):
    """The profiles down the left, one of them chosen."""

    WIDTH = 196

    def __init__(self, parent: tk.Misc, on_choose: Callable[[str], None]) -> None:
        super().__init__(parent, background=theme.BG, width=px(self.WIDTH))
        self.pack_propagate(False)
        self.on_choose = on_choose
        self.chosen = ""
        self._rows: dict[str, tuple[tk.Frame, ...]] = {}
        self._entries: list[tuple[str, str, str, str]] = []

    def show(self, entries: list[tuple[str, str, str, str]], chosen: str) -> None:
        """``entries`` are (key, title, what is said under it, its colour)."""
        if entries != self._entries:
            self._entries = entries
            for child in self.winfo_children():
                child.destroy()
            self._rows = {}
            for key, title, note, colour in entries:
                row = tk.Frame(self, background=theme.BG, cursor="hand2")
                row.pack(fill="x", pady=px(1))
                parts = [row, tk.Label(row, text=title, anchor="w", justify="left",
                                       wraplength=px(self.WIDTH - 24),
                                       foreground=theme.ACCENT if key == NEW else theme.TEXT)]
                if note:
                    parts.append(tk.Label(row, text=note, anchor="w", font=theme.SMALL_FONT,
                                          foreground=colour))
                for index, label in enumerate(parts[1:]):
                    label.pack(fill="x", padx=px(10), pady=(
                        px(6) if index == 0 else 0, px(6) if index == len(parts) - 2 else 0))
                for part in parts:
                    part.bind("<Button-1>", lambda _e, k=key: self.on_choose(k))
                    part.bind("<Enter>", lambda _e, k=key: self._paint(k, theme.HOVER))
                    part.bind("<Leave>", lambda _e, k=key: self._paint(k))
                self._rows[key] = tuple(parts)
        self.chosen = chosen
        for key in self._rows:
            self._paint(key)

    def _paint(self, key: str, hover: str = theme.BG) -> None:
        for part in self._rows[key]:
            part.configure(background=theme.SELECTED if key == self.chosen else hover)

    def entries(self) -> dict[str, tuple[str, str]]:
        """key -> (title, what is said under it)."""
        return {key: (title, note) for key, title, note, _colour in self._entries}


# ---------------------------------------------------------------------------
# the page
# ---------------------------------------------------------------------------


class AircraftPage(Page):
    key, title, icon = "aircraft", "Aircraft", ""

    def __init__(self, app) -> None:
        super().__init__(app)
        self.chosen = ""
        #: Whether that was the user's doing. Until it is, the page shows the
        #: loaded aircraft.
        self._picked = False
        self._view: tk.Frame | None = None

        # The list and the form; an editor takes the place of both.
        self.overview = tk.Frame(self, background=theme.BG)
        self.banner = tk.Frame(self.overview, background=theme.PANEL, padx=px(16), pady=px(10))
        self.banner_text = label(self.banner)
        self.banner_text.pack(side="left")
        self.add_button = ttk.Button(self.banner, text="", style="Accent.TButton",
                                     command=self._add_loaded)
        columns = tk.Frame(self.overview, background=theme.BG)
        columns.pack(side="bottom", fill="both", expand=True)
        self.list = ProfileList(columns, self.choose)
        self.list.pack(side="left", fill="y", padx=(0, px(24)))
        self.form = ProfileForm(columns, self)
        self.new_form = NewAircraft(columns, self)
        self.broken = BrokenProfile(columns, self)

        self.page_editor = PageEditor(self)
        self.radio_editor = RadioEditor(self)
        self._show_view(self.overview)

    def _show_view(self, view: tk.Frame) -> None:
        if view is not self._view:
            if self._view is not None:
                self._view.pack_forget()
            self._view = view
            view.pack(fill="both", expand=True)

    def back(self) -> None:
        self._show_view(self.overview)
        self.refresh()

    # -- what there is -------------------------------------------------------

    def profile(self, key: str | None = None) -> Profile | None:
        """The profile called ``key``, or the chosen one; None for Default and
        the rest."""
        key = key or self.chosen
        return next((p for p in self.app.profiles.profiles if p.key == key), None)

    def path(self, key: str | None = None) -> Path:
        return profileio.path_for(self.app.profiles.directory, key or self.chosen)

    def _errors(self) -> dict[str, tuple[Path, str]]:
        found = self.app.profiles
        errors = {path.stem: (path, reason) for path, reason in found.errors}
        if found.default.error:
            errors[DEFAULT] = (found.default.path, found.default.error)
        return errors

    def loaded_key(self) -> str:
        """The profile the running daemon is using."""
        return self.app.daemon_status.loaded_profile

    def choose(self, key: str) -> None:
        self.chosen, self._picked = key, True
        self.refresh()
        if key == NEW:
            self.new_form.start()

    def refresh(self) -> None:
        errors, loaded = self._errors(), self.loaded_key()
        entries = [(DEFAULT, "Default", "Every aircraft", theme.MUTED)]
        for profile in self.app.profiles.profiles:
            if profile.key == "example" and not profile.enabled:
                # The commented example for people who write these by hand.
                continue
            note, colour = "", theme.MUTED
            if profile.key == loaded:
                note, colour = "Loaded now", theme.OK
            elif not profile.enabled:
                note = "Off"
            entries.append((profile.key, profile.name, note, colour))
        for key, (path, _reason) in errors.items():
            entries = [entry for entry in entries if entry[0] != key]
            entries.append((key, "Default" if key == DEFAULT else path.name, "Will not load",
                            theme.ERROR))
        entries.append((NEW, "+  Add aircraft", "", ""))
        known = [entry[0] for entry in entries]
        if loaded in known and not self._picked:
            self.chosen = loaded
        elif self.chosen not in known:
            self.chosen, self._picked = DEFAULT, False
        if self.form.commit_before(self.chosen):
            return  # saving that refreshed the page again, from the new file
        self.list.show(entries, self.chosen)

        if self.chosen in errors:
            view = self.broken
            view.show(*errors[self.chosen])
        elif self.chosen == NEW:
            view = self.new_form
        else:
            view = self.form
            view.show()
        for other in (self.form, self.new_form, self.broken):
            if other is view:
                if not other.winfo_manager():
                    other.pack(side="left", fill="both", expand=True)
            else:
                other.pack_forget()
        self._show_banner()
        if self._view is self.radio_editor:
            self.radio_editor.refresh()

    def status_changed(self) -> None:
        if self._view is self.overview:
            self.refresh()
        elif self._view is self.radio_editor:
            self.radio_editor.status_changed()

    def entered(self) -> None:
        super().entered()
        if self._view is self.radio_editor:
            self.radio_editor.entered()

    def _show_banner(self) -> None:
        """The loaded aircraft has no profile, or two that tie: the one thing
        this page puts in front of the user."""
        text, add = "", ""
        line = self.app.daemon_status.unprofiled()
        current = self.app.daemon_status.profile
        if line is not None and not self._has_one(line.icao, line.acf):
            name = Path(line.acf).stem or line.icao
            text, add = f"{name} is loaded and has no profile of its own.", f"Add {name}"
        elif (self.app.daemon_status.running and current is not None
              and current.outcome == PROFILE_AMBIGUOUS):
            text = f"More than one profile fits this aircraft, so none is used: {current.tied}."
        if not text:
            self.banner.pack_forget()
            return
        self.banner_text.configure(text=text)
        if add:
            self.add_button.configure(text=add)
            self.add_button.pack(side="right")
        else:
            self.add_button.pack_forget()
        if not self.banner.winfo_manager():
            self.banner.pack(side="top", fill="x", pady=(0, px(14)))

    def _has_one(self, icao: str, acf: str) -> bool:
        """Whether a file here already fits the aircraft: one just added, which
        the daemon takes a few seconds to pick up, or one turned off. Adding a
        second would tie with it, and then neither is used."""
        from ..profiles import AircraftIdentity  # noqa: PLC0415

        identity = AircraftIdentity(icao, acf)
        return any(replace(p, enabled=True).rank(identity)
                   for p in self.app.profiles.profiles)

    # -- changing a file -----------------------------------------------------

    def edit(self, key: str, change: Callable[[str], str], said: str) -> bool:
        """Put the profile's text through ``change`` and save it, if the daemon
        would still load it. Says why not in the status bar."""
        path = self.path(key)
        try:
            if key == DEFAULT and not path.exists():
                text = profileio.new_default_text()
            else:
                text = configio.read_text(path)
            changed = change(text)
            profileio.check_text(changed, path, self.app.all_display_keys())
            if changed != text:
                configio.write_text(path, changed)
        except (ProfileError, configio.ConfigIoError) as exc:
            self.app.set_status(f"Not saved: {exc}", "error")
            self.refresh()
            return False
        self.app.set_status(said)
        self.app.notify_profiles_changed()
        return True

    def _add_loaded(self) -> None:
        line = self.app.daemon_status.unprofiled()
        if line is not None:
            self.add(line.acf, line.icao)

    def add(self, acf: str, icao: str) -> bool:
        taken = [*(p.key for p in self.app.profiles.profiles), *self._errors()]
        key = profileio.suggest_key(icao, acf, taken)
        path = self.path(key)
        try:
            configio.write_text(path, profileio.new_profile_text(icao, acf), backup=False)
        except (ProfileError, configio.ConfigIoError) as exc:
            self.app.set_status(f"Not added: {exc}", "error")
            return False
        self.chosen, self._picked = key, True
        self.app.set_status(f"Added {Path(acf).stem or icao}.")
        self.app.notify_profiles_changed()
        return True

    def ask_delete(self) -> None:
        profile = self.profile()
        if profile is None or not messagebox.askokcancel(
                "GlassLinkXP", f"Delete {profile.name}?\n\nIts file is kept beside the others, "
                "renamed so that it is not used.", parent=self.app.root, icon="warning"):
            return
        try:
            kept = profileio.put_away(profile.path)
        except OSError as exc:
            self.app.set_status(f"Not deleted: {exc}", "error")
            return
        self._picked = False
        self.app.set_status(f"Deleted {profile.name}. Its file is now {kept.name}.")
        self.app.notify_profiles_changed()

    # -- the editors ---------------------------------------------------------

    def screens(self, key: str | None = None) -> tuple[Screen, ...]:
        """A profile's softkey pages; the chosen one's, unless ``key`` is given."""
        profile = self.profile(key)
        return profile.screens if profile is not None else self.app.profiles.default.screens

    def open_page(self, name: str | None) -> None:
        """Edit the softkey page called ``name``, or a new one."""
        self._to_editor()
        screen = next((s for s in self.screens() if s.name == name), None)
        self._show_view(self.page_editor)
        self.page_editor.open(self.chosen, screen)

    def _to_editor(self) -> None:
        """What is being typed applies first; and the profile being edited is the
        user's choice now, whatever aircraft is loaded meanwhile."""
        self.form.commit()
        self._picked = True

    def unsaved_work(self) -> str:
        if self._view is self.page_editor and self.page_editor.unsaved():
            return "the softkey page"
        if self._view is self.radio_editor and self.radio_editor.unsaved():
            return "the NAV/COM boxes"
        return ""

    def open_radios(self) -> None:
        self._to_editor()
        self._show_view(self.radio_editor)
        self.radio_editor.open(self.chosen)


# ---------------------------------------------------------------------------
# one profile
# ---------------------------------------------------------------------------


class ProfileForm(ScrollFrame):
    """The chosen profile. Each field applies when it is changed."""

    def __init__(self, parent: tk.Misc, page: AircraftPage) -> None:
        super().__init__(parent)
        self.page = page
        #: The profile in the form: what its fields are written to, whichever
        #: one is chosen by the time they are.
        self._showing = DEFAULT
        body = self.body

        self.identity = tk.Frame(body, background=theme.BG)
        top = tk.Frame(self.identity, background=theme.BG)
        top.pack(fill="x")
        self.name = Field(top, 34, self._set_name)
        self.name.configure(font=theme.HEADING_FONT)
        self.name.pack(side="left")
        self.use = tk.BooleanVar(value=True)
        switch(top, "Use this profile", self.use, self._set_use).pack(
            side="left", padx=(px(20), 0))
        fits = tk.Frame(self.identity, background=theme.BG)
        fits.pack(anchor="w", pady=(px(12), 0))
        self.acf = Field(fits, 22, lambda text: self._set_fits(acf=text))
        self.icao = Field(fits, 10, lambda text: self._set_fits(icao=text))
        for text, field in (("Aircraft file", self.acf), ("or type code", self.icao)):
            label(fits, text).pack(side="left", padx=(0, px(10)))
            field.pack(side="left", padx=(0, px(16)))

        self.default_note = label(body, "What every aircraft uses unless its own profile says otherwise.",
                                      color=theme.MUTED)

        self.windows = tk.Frame(body, background=theme.BG)
        self.windows.pack(fill="x", pady=(0, px(22)))
        heading(self.windows, "Pop-out windows").grid(row=0, column=0, columnspan=3, sticky="w",
                                                      pady=(0, px(4)))
        #: display -> the box naming its window, and what is said beside it.
        self.window_boxes: dict[str, Choice] = {}
        self.window_notes: dict[str, tk.Label] = {}

        pages = tk.Frame(body, background=theme.BG)
        pages.pack(fill="x", pady=(0, px(2)))
        self._pages_heading = pages
        heading(pages, "Softkey pages").pack(side="left")
        Link(pages, "Add page", lambda: page.open_page(None)).pack(side="left",
                                                                   padx=(px(18), 0))
        self.falls_back = label(body, "Pages not found here come from Default.",
                                    color=theme.MUTED)
        self.pages = PageList(body, page.open_page)
        self.pages.pack(fill="x", pady=(px(6), px(10)))

        radios = tk.Frame(body, background=theme.BG)
        radios.pack(fill="x")
        heading(radios, "NAV/COM boxes").pack(side="left")
        Link(radios, "Change", page.open_radios).pack(side="left", padx=(px(18), 0))
        self.radios = label(body, color=theme.MUTED)
        self.radios.pack(anchor="w", pady=(px(4), 0))

        self.delete_link = Link(body, "Delete aircraft", page.ask_delete, color=theme.ERROR)

    def show(self) -> None:
        page, app = self.page, self.page.app
        profile = page.profile()
        # A box being typed in is left alone, but only for the same profile.
        swap = page.chosen != self._showing
        put = Field.put if swap else Field.show
        if swap:
            self._showing = page.chosen
            self.scroll_to(0)
        try:
            defaults = describe_boxes(configio.radios_in(app.document))
        except ConfigError:
            defaults = "None"
        if profile is None:
            self.identity.pack_forget()
            self.falls_back.pack_forget()
            self.delete_link.pack_forget()
            self.default_note.pack(anchor="w", pady=(0, px(16)), before=self.windows)
            self.radios.configure(text=defaults)
        else:
            self.default_note.pack_forget()
            self.identity.pack(fill="x", pady=(0, px(22)), before=self.windows)
            self.falls_back.pack(anchor="w", before=self.pages)
            self.delete_link.pack(anchor="w", pady=(px(28), px(8)))
            put(self.name, profile.name)
            self.use.set(profile.enabled)
            put(self.acf, ", ".join(profile.acf))
            put(self.icao, ", ".join(profile.icao))
            self.radios.configure(
                text=f"Same as Default: {defaults}" if profile.radios is None
                else describe_boxes(profile.radios))
        self._show_windows(profile, swap)
        displays = app.display_keys()
        screens = page.screens()
        order = [*displays, *sorted({s.display for s in screens} - set(displays))]
        self.pages.show([
            (display.upper(), [PageRow(s.name, {**s.labels, **s.match}, frozenset(s.match))
                               for s in screens if s.display == display])
            for display in order if any(s.display == display for s in screens)])

    def _show_windows(self, profile: Profile | None, swap: bool) -> None:
        """The windows of the displays in use, which are turned on in Settings."""
        app = self.page.app
        keys = app.display_keys()
        if list(self.window_boxes) != keys:
            for widget in self.windows.grid_slaves():
                if int(widget.grid_info()["row"]):
                    widget.destroy()
            self.window_boxes, self.window_notes = {}, {}
            for row, key in enumerate(keys, start=1):
                label(self.windows, key.upper()).grid(row=row, column=0, sticky="w",
                                                      padx=(0, px(16)))
                box = Choice(self.windows, 28, lambda text, k=key: self._set_window(k, text),
                             self._window_choices)
                box.grid(row=row, column=1, sticky="w", pady=px(4))
                note = label(self.windows, color=theme.MUTED)
                note.grid(row=row, column=2, sticky="w", padx=(px(14), 0))
                self.window_boxes[key], self.window_notes[key] = box, note
        for key, box in self.window_boxes.items():
            usual = app.config.display(key).window_title
            own = usual if profile is None else profile.windows.get(key, "")
            (box.put if swap else box.show)(own or (SAME if profile is not None else ""))
            self.window_notes[key].configure(text="" if own else usual)

    def _window_choices(self) -> list[str]:
        return [*([] if self._showing == DEFAULT else [SAME]), *open_windows()]

    def _set_window(self, display: str, text: str) -> None:
        if self._showing != DEFAULT:
            title = None if text in ("", SAME) else text
            self.page.edit(self._showing,
                           lambda held: profileio.set_window(held, display, title), "Saved.")
        elif not text or not self.page.app.save_settings(
                {("display", display, "window_title"): text}):
            self.show()

    def _fields(self) -> tuple[Field | Choice, ...]:
        """What is typed in, for the profile in the form."""
        boxes = tuple(self.window_boxes.values())
        if self._showing == DEFAULT:
            return boxes
        if self.page.profile(self._showing) is None:
            return ()
        return (self.name, self.acf, self.icao, *boxes)

    def commit(self) -> None:
        """Save what is typed and not yet applied, to the profile it is for."""
        for field in self._fields():
            if field.winfo_exists():  # saving one can rebuild the others
                field.commit()

    def commit_before(self, chosen: str) -> bool:
        """The same, if ``chosen`` is another profile and there is anything."""
        if chosen == self._showing or not any(field.pending for field in self._fields()):
            return False
        self.commit()
        self.page.refresh()
        return True

    def _edit(self, **values) -> None:
        self.page.edit(self._showing, lambda text: profileio.set_aircraft(text, **values),
                       "Saved.")

    def _set_name(self, text: str) -> None:
        if text:
            self._edit(name=text)
        else:
            self.show()

    def _set_use(self) -> None:
        self._edit(enabled=bool(self.use.get()))

    def _set_fits(self, **typed: str) -> None:
        profile = self.page.profile(self._showing)
        values = {key: profileio.names(text) for key, text in typed.items()}
        left = {"acf": profile.acf, "icao": profile.icao, **values}
        if not any(left.values()):
            self.page.app.set_status(
                "A profile needs an aircraft file or a type code to go by.", "error")
            self.show()
            return
        self._edit(**values)


class NewAircraft(tk.Frame):
    """The two ways of naming an aircraft that is not loaded."""

    def __init__(self, parent: tk.Misc, page: AircraftPage) -> None:
        super().__init__(parent, background=theme.BG)
        self.page = page
        self.acf = Field(self, 28)
        self.icao = Field(self, 10)
        for row, (text, field, example) in enumerate((
                ("Aircraft file", self.acf, "All or part of its .acf file's name"),
                ("or type code", self.icao, "Such as SR22"))):
            label(self, text).grid(row=row, column=0, sticky="w", pady=px(6),
                                            padx=(0, px(16)))
            field.grid(row=row, column=1, sticky="w")
            label(self, example, color=theme.MUTED).grid(
                row=row, column=2, sticky="w", padx=(px(14), 0))
            field.bind("<Return>", lambda _e: self.add())
        self.add_button = ttk.Button(self, text="Add aircraft", style="Accent.TButton",
                                     command=self.add)
        self.add_button.grid(row=2, column=1, sticky="w", pady=(px(14), 0))

    def start(self) -> None:
        self.acf.put("")
        self.icao.put("")
        self.acf.focus_set()

    def add(self) -> None:
        acf, icao = self.acf.get().strip(), self.icao.get().strip()
        if acf or icao:
            self.page.add(acf, icao)
        else:
            self.page.app.set_status("Give its file name or its type code.", "warning")


class BrokenProfile(tk.Frame):
    """A file that will not load: why, and the file."""

    def __init__(self, parent: tk.Misc, page: AircraftPage) -> None:
        super().__init__(parent, background=theme.BG)
        self._path = Path()
        self.name = heading(self, "")
        self.name.pack(anchor="w")
        self.reason = label(self, color=theme.WARN, wraplength=px(520),
                                justify="left")
        self.reason.pack(anchor="w", pady=(px(8), px(16)))
        self.open_button = ttk.Button(
            self, text="Open file",
            command=lambda: page.app.set_status(open_file(self._path), "error"))
        self.open_button.pack(anchor="w")

    def show(self, path: Path, reason: str) -> None:
        self._path = path
        self.name.configure(text=f"{path.name} will not load")
        self.reason.configure(text=reason)


def back_row(parent: tk.Misc, back: Callable[[], None]) -> tk.Label:
    """The top of an editor: the way back, and what is being edited."""
    row = tk.Frame(parent, background=theme.BG)
    row.pack(fill="x", pady=(0, px(16)))
    Link(row, "‹ Back", back).pack(side="left")
    title = heading(row, "")
    title.pack(side="left", padx=(px(18), 0))
    return title


# ---------------------------------------------------------------------------
# one softkey page
# ---------------------------------------------------------------------------


class PageEditor(tk.Frame):
    """A softkey page: its twelve keys, and which of them identify it."""

    MARKED, UNMARKED = "◉", "○"
    HINT = ("◉ marks the 2 or 3 keys that identify the page. Pick keys that always read "
            "clearly and never change while it is up.")

    def __init__(self, page: AircraftPage) -> None:
        super().__init__(page, background=theme.BG)
        self.page = page
        self.app = page.app
        #: The profile the page belongs to, and the page being replaced.
        self._profile = DEFAULT
        self._original: Screen | None = None
        self._opened_as: tuple = ()
        self._marked: set[int] = set()
        self._shaky: frozenset[int] = frozenset()
        self._reading = 0
        #: The keys as last read off the display, untouched by the user.
        self._as_read: tuple | None = None

        self.heading = back_row(self, self.cancel)
        top = tk.Frame(self, background=theme.BG)
        top.pack(fill="x")
        label(top, "Page name").pack(side="left", padx=(0, px(12)))
        self.name = Field(top, 24, on_edit=lambda _t: self._judge())
        self.name.pack(side="left")
        self.display = Segmented(top, [("pfd", "PFD"), ("mfd", "MFD")],
                                 lambda _key: self._display_chosen())
        self.display.pack(side="left", padx=(px(16), 0))
        self.read_button = ttk.Button(top, text="Read from display", command=self.read)

        keys = tk.Frame(self, background=theme.BG)
        keys.pack(fill="x", pady=(px(24), px(6)))
        self.fields: dict[int, Field] = {}
        self.marks: dict[int, tk.Label] = {}
        for cell in range(1, 13):
            keys.columnconfigure(cell, weight=1, uniform="key")
            tk.Label(keys, text=str(cell), font=theme.SMALL_FONT,
                     foreground=theme.MUTED).grid(row=0, column=cell)
            field = Field(keys, 1, on_edit=lambda _t, c=cell: self._typed(c))
            field.configure(justify="center", font=theme.KEY_FONTS[1], borderwidth=px(6),
                            background="#060606")
            field.grid(row=1, column=cell, sticky="ew", padx=px(2), pady=px(4))
            mark = tk.Label(keys, text=self.UNMARKED, font=theme.BIG_FONT, cursor="hand2",
                            foreground=theme.MUTED, takefocus=1)
            mark.grid(row=2, column=cell)
            for event in ("<Button-1>", "<Return>", "<space>"):
                mark.bind(event, lambda _e, c=cell: self.toggle(c))
            self.fields[cell], self.marks[cell] = field, mark

        self.note = label(self, color=theme.MUTED, justify="left")
        self.note.pack(anchor="w", pady=(px(8), 0))
        bottom = tk.Frame(self, background=theme.BG)
        bottom.pack(fill="x", pady=(px(28), 0))
        self.save_button = ttk.Button(bottom, text="Save", style="Accent.TButton",
                                      command=self.save)
        self.save_button.pack(side="left")
        ttk.Button(bottom, text="Cancel", command=self.cancel).pack(side="left",
                                                                    padx=(px(8), 0))
        self.delete_link = Link(bottom, "Delete page", self.ask_delete, color=theme.ERROR)

    # -- opening -------------------------------------------------------------

    def open(self, profile: str, screen: Screen | None) -> None:
        self._profile, self._original = profile, screen
        self._reading += 1  # an answer still on its way is for something else
        self._as_read = None
        self._enable_keys(True)
        self.display.set_choices([(key, key.upper()) for key in self.app.all_display_keys()])
        if screen is not None:
            self.name.put(screen.name)
            self.display.select(screen.display)
            self._fill({**screen.labels, **screen.match}, screen.match, ())
            self.delete_link.pack(side="right")
        else:
            self.name.put(self._free_name())
            self._fill({}, (), ())
            self.delete_link.pack_forget()
        owner = self.page.profile(profile)
        self.heading.configure(text=("New softkey page" if screen is None else "Softkey page")
                               + f" for {owner.name if owner is not None else 'every aircraft'}")
        self._opened_as = self._state()
        self._show_read_button()
        if screen is None and self.app.displays_live():
            self.read()
        self.name.focus_set()
        self.name.select_range(0, "end")

    def _display_chosen(self) -> None:
        """The other display's keys, if these were only ever what was read."""
        if (self._original is None and self.app.displays_live()
                and self._keys() in (self._as_read, ({}, {}))):
            self.read()
        else:
            self._judge()

    def _free_name(self) -> str:
        taken, number = {screen.name for screen in self._siblings()}, 1
        while f"page-{number}" in taken:
            number += 1
        return f"page-{number}"

    def _siblings(self) -> tuple[Screen, ...]:
        """The pages of the profile this one belongs to."""
        return self.page.screens(self._profile)

    def _show_read_button(self) -> None:
        if self.app.displays_live():
            self.read_button.pack(side="right")
        else:
            self.read_button.pack_forget()

    def _fill(self, labels, match, shaky) -> None:
        self._marked, self._shaky = set(match), frozenset(shaky)
        for cell, field in self.fields.items():
            field.put(labels.get(cell, ""))
        self._judge()

    # -- editing -------------------------------------------------------------

    def screen(self) -> Screen:
        """The page as the editor holds it."""
        labels = {cell: field.get().strip().upper() for cell, field in self.fields.items()
                  if field.get().strip()}
        return Screen(
            name=self.name.get().strip(), display=self.display.value,
            match={cell: labels[cell] for cell in sorted(self._marked) if cell in labels},
            labels=labels)

    def _state(self) -> tuple:
        screen = self.screen()
        return (screen.name, screen.display, screen.match, screen.labels)

    def _keys(self) -> tuple:
        screen = self.screen()
        return (screen.match, screen.labels)

    def _enable_keys(self, enabled: bool) -> None:
        for field in self.fields.values():
            field.configure(state="normal" if enabled else "disabled")
        self.read_button.state(["!disabled" if enabled else "disabled"])

    def _typed(self, cell: int) -> None:
        self._shaky = self._shaky - {cell}
        if not self.fields[cell].get().strip():
            self._marked.discard(cell)
        self._judge()

    def toggle(self, cell: int) -> None:
        if cell in self._marked:
            self._marked.discard(cell)
        elif self.fields[cell].get().strip():
            self._marked.add(cell)
        self._judge()

    def problem(self) -> str:
        others = [s for s in self._siblings()
                  if self._original is None or s.name != self._original.name]
        width = self.app.config.publish.field_width
        return profileio.page_problem(self.screen(), others,
                                      width if isinstance(width, int) else 16)

    def advice(self) -> str:
        """Something worth knowing about a page that can be saved as it is."""
        screen = self.screen()
        others = [s for s in (*self._siblings(), *self.app.profiles.default.screens)
                  if self._original is None or s.name != self._original.name]
        alike = profileio.lookalikes(screen, others)
        if alike:
            return f"{alike[0]} also has these keys. Mark one that only this page has."
        if len(screen.match) == 1:
            return "One key is enough only if no other page has it in the same place."
        return ""

    def _judge(self) -> None:
        """Colour the keys and say the one thing most worth saying."""
        for cell, field in self.fields.items():
            field.flag(theme.WARN if cell in self._shaky else
                       theme.ACCENT if cell in self._marked else None)
            on = cell in self._marked
            mark = self.marks[cell]
            mark.configure(text=self.MARKED if on else self.UNMARKED,
                           foreground=theme.ACCENT if on else
                           theme.MUTED if field.get().strip() else theme.BORDER)
        problem = self.problem()
        self.save_button.state(["disabled" if problem else "!disabled"])
        waiting = not self.screen().labels
        amber = "Check the amber keys: they were hard to read." if self._shaky else ""
        text = amber or ("" if waiting else problem or self.advice())
        self.note.configure(text=text or self.HINT,
                            foreground=theme.WARN if text else theme.MUTED)

    # -- reading the display -------------------------------------------------

    def read(self) -> None:
        self._reading += 1
        ticket = self._reading
        self._enable_keys(False)
        self.note.configure(text=f"Reading the {self.display.value.upper()}…",
                            foreground=theme.MUTED)
        # The command prints the name into TOML as it is given.
        name = re.sub(r'["\\]', "", self.name.get().strip()) or "page"
        self.app.run_task(
            commands.SCREEN_TEMPLATE, {"display": self.display.value, "name": name},
            lambda worked, lines: self._read_done(ticket, parse_page(lines) if worked else None))

    def _read_done(self, ticket: int, found: PageReading | None) -> None:
        if ticket != self._reading:
            return
        self._enable_keys(True)
        if found is None:
            self._judge()
        else:
            self._fill(found.labels, found.match, found.shaky)
            self._as_read = self._keys()

    # -- done ----------------------------------------------------------------

    def save(self) -> None:
        if self.problem():
            return
        screen = self.screen()
        original = self._original.name if self._original is not None else None
        if not self.page.edit(
                self._profile, lambda text: profileio.put_page(text, screen, original),
                f"Saved {screen.name}."):
            return
        self.app.learn_labels(screen.labels.values())
        self.page.back()

    def ask_delete(self) -> None:
        name = self._original.name
        if messagebox.askokcancel("GlassLinkXP", f"Delete the page {name}?",
                                  parent=self.app.root, icon="warning") and self.page.edit(
                self._profile, lambda text: profileio.remove_page(text, name),
                f"Deleted {name}."):
            self.page.back()

    def unsaved(self) -> bool:
        """Whether there is anything here that somebody put in. For a new page,
        what was read off the display is not."""
        if self._original is not None:
            return self._state() != self._opened_as
        return self._keys() not in (self._as_read, ({}, {}))

    def cancel(self) -> None:
        if not self.unsaved() or messagebox.askokcancel(
                "GlassLinkXP", "Leave without saving this page?", parent=self.app.root):
            self._reading += 1
            self.page.back()


# ---------------------------------------------------------------------------
# the NAV/COM boxes
# ---------------------------------------------------------------------------


class RadioEditor(tk.Frame):
    """Where an aircraft draws its NAV and COM frequencies, drawn on a picture.

    What the box would read is measured by ``dump-radios`` on that picture,
    by itself, whenever the box stops moving.
    """

    HINT = "Draw the box around the standby frequencies, both rows of them."

    def __init__(self, page: AircraftPage) -> None:
        super().__init__(page, background=theme.BG)
        self.page = page
        self.app = page.app
        self._profile = DEFAULT
        #: Every box as drawn, and as saved; and whether the aircraft has none
        #: of its own and goes by Default's.
        self.regions: Regions = {}
        self._saved: tuple[bool, Regions] = (False, {})
        self._asked = False
        self._check_timer: str | None = None
        #: (display, box, rectangle) last measured -> the row it found.
        self._verdicts: dict[tuple, int] = {}

        self.heading = back_row(self, self.close)
        bar = tk.Frame(self, background=theme.BG)
        bar.pack(fill="x", pady=(0, px(10)))
        self.display = Segmented(bar, [("pfd", "PFD"), ("mfd", "MFD")], lambda _k: self._show())
        self.display.pack(side="left")
        self.box = Segmented(bar, BOXES, lambda _k: self._show())
        self.box.pack(side="left", padx=(px(12), 0))
        self.inherits = tk.BooleanVar(value=False)
        self.inherit_box = switch(bar, "Same as Default", self.inherits, self._inherit_changed)
        Link(bar, "New picture", self.take_picture).pack(side="right")
        self.remove_link = Link(bar, "Remove box", self.remove)

        bottom = tk.Frame(self, background=theme.BG, height=px(38))
        bottom.pack(side="bottom", fill="x", pady=(px(8), 0))
        bottom.pack_propagate(False)
        self.save_button = ttk.Button(bottom, text="Save", style="Accent.TButton",
                                      command=self.save)
        self.undo_button = ttk.Button(bottom, text="Undo", command=self.undo)
        self.note = label(bottom, color=theme.MUTED)
        self.note.pack(side="left")

        options = {"on_change": self._drawn, "on_grab": self._grabbed}
        side = tk.Frame(self, background=theme.BG, width=px(250))
        side.pack(side="right", fill="y", padx=(px(10), 0))
        side.pack_propagate(False)
        self.closeup = RegionCanvas(side, view="box", height=250, **options)
        self.closeup.pack(fill="x")
        self.picture = RegionCanvas(self, height=120, **options)
        self.picture.pack(side="left", fill="both", expand=True)
        self.canvases = (self.picture, self.closeup)
        for view in self.canvases:
            for key, x, y in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
                view.canvas.bind(f"<{key}>", lambda _e, x=x, y=y: self.nudge(x, y))
                view.canvas.bind(f"<Shift-{key}>", lambda _e, x=x, y=y: self.nudge(5 * x, 5 * y))

    # -- opening -------------------------------------------------------------

    def open(self, profile: str) -> None:
        self._profile = profile
        self.display.set_choices([(key, key.upper()) for key in self.app.display_keys()])
        if profile == DEFAULT:
            self.heading.configure(text="NAV/COM boxes for every aircraft")
            self.inherit_box.pack_forget()
        else:
            self.heading.configure(text=f"NAV/COM boxes for {self.page.profile(profile).name}")
            self.inherit_box.pack(side="left", padx=(px(16), 0))
        self._load()
        # Open on a box there is, if there is one.
        first = next(iter(sorted(self.regions)), None)
        if first is not None and first[0] in self.app.display_keys():
            self.display.select(first[0])
            self.box.select(first[1])
        self._show()
        self.entered()

    def _in_default(self) -> Regions:
        try:
            return regions_of(configio.radios_in(self.app.document))
        except ConfigError:
            return {}

    def _in_file(self) -> tuple[bool, Regions]:
        if self._profile == DEFAULT:
            return False, self._in_default()
        profile = next((p for p in self.app.profiles.profiles if p.key == self._profile), None)
        if profile is None or profile.radios is None:
            return True, self._in_default()
        return False, regions_of(profile.radios)

    def _load(self) -> None:
        self._saved = self._in_file()
        self.inherits.set(self._saved[0])
        self.regions = dict(self._saved[1])

    def refresh(self) -> None:
        """The files changed: take that up, with what is drawn here on top."""
        if self.unsaved():
            edits = self._edits()
            self._saved = self._in_file()
            self.regions = self._with(self._saved[1], edits)
        else:
            self._load()
        self._show()

    def _edits(self) -> dict[tuple[str, str], tuple[float, float, float, float] | None]:
        """The boxes that differ from what was saved; None for one taken away."""
        saved = self._saved[1]
        return {key: self.regions.get(key) for key in {*saved, *self.regions}
                if self.regions.get(key) != saved.get(key)}

    @staticmethod
    def _with(regions: Regions, edits) -> Regions:
        return {key: rect for key, rect in {**regions, **edits}.items() if rect is not None}

    def entered(self) -> None:
        self._asked = False
        self.status_changed()
        self.picture.canvas.focus_set()

    def status_changed(self) -> None:
        live = self.app.displays_live()
        self.picture.set_placeholder(
            "Taking a picture…" if live else "The displays appear here once they are "
            "popped out in X-Plane.")
        if live and not self._asked:
            self.take_picture()

    def take_picture(self) -> None:
        self._asked = True
        self.app.pictures.take(lambda worked: worked and self._show())

    # -- the box -------------------------------------------------------------

    def current(self) -> tuple[str, str]:
        return (self.display.value, self.box.value)

    def unsaved(self) -> bool:
        return (bool(self.inherits.get()), self.regions) != self._saved

    def _show(self) -> None:
        display, box = self.current()
        rect = self.regions.get((display, box))
        others = [(b.upper(), r, RADIO_COLORS[b]) for (d, b), r in sorted(self.regions.items())
                  if d == display and b != box]
        image = self.app.pictures.image(display)
        for view in self.canvases:
            view.set_image(image)
            view.show_box(box.upper(), RADIO_COLORS[box],
                          geometry.region_geometry(*rect) if rect else None, others)
        self._show_state()

    def _show_state(self) -> None:
        key = self.current()
        rect = self.regions.get(key)
        if rect:
            self.remove_link.pack(side="right", padx=(0, px(20)))
        else:
            self.remove_link.pack_forget()
        if self.unsaved():
            self.save_button.pack(side="right")
            self.undo_button.pack(side="right", padx=(0, px(8)))
        else:
            self.save_button.pack_forget()
            self.undo_button.pack_forget()
        row = self._verdicts.get((*key, rect))
        for view in self.canvases:
            view.set_picked(row)
        if rect is None or row is None or not self.picture.frame_size[0]:
            self.note.configure(text=self.HINT if self.picture.frame_size[0] else "",
                                foreground=theme.MUTED)
            if rect is not None and self.picture.frame_size[0]:
                self._check_soon()
        elif row:
            self.note.configure(text=f"{key[1].upper()} row {row} is selected here.",
                                foreground=theme.OK)
        else:
            self.note.configure(text=f"No selected {key[1].upper()} row found. " + self.HINT,
                                foreground=theme.WARN)

    def _own(self) -> None:
        """Whatever was drawn makes the boxes this aircraft's own."""
        self.inherits.set(False)

    def _drawn(self, value) -> None:
        self._own()
        self.regions[self.current()] = tuple(
            round(v, profileio.RECT_DECIMALS) for v in geometry.region_fractions(value))
        for view in self.canvases:
            view.set_geometry(value)
        self._show_state()

    def _grabbed(self, handle: str) -> None:
        for view in self.canvases:
            view.set_grabbed(handle)

    def nudge(self, x: int, y: int) -> None:
        rect, size = self.regions.get(self.current()), self.picture.frame_size
        if rect is None or not size[0]:
            return
        moved = geometry.region_geometry(*rect)
        edges = geometry.HANDLES.get(self.picture.grabbed)
        if edges is None:
            moved = geometry.move(moved, x, y, *size)
        else:
            for edge, pixels in zip(edges, (x, y)):
                if edge and pixels:
                    moved = geometry.nudge_edge(moved, edge, pixels, *size)
        self._drawn(moved)

    def remove(self) -> None:
        self._own()
        self.regions.pop(self.current(), None)
        self._show()

    # -- what it reads -------------------------------------------------------

    def _check_soon(self) -> None:
        if self._check_timer is not None:
            self.after_cancel(self._check_timer)
        self._check_timer = self.after(400, self.check)

    def check(self) -> None:
        """Measure the box on the picture in front of the user."""
        self._check_timer = None
        key = self.current()
        rect = self.regions.get(key)
        if rect is None:
            return
        self.app.run_task(
            commands.DUMP_RADIOS,
            {"image": str(self.app.pictures.path(key[0])),
             "out": str(self.app.pictures.folder / "boxes"),
             "region": [region_argument(RadioRegion(*key, *rect))]},
            lambda worked, lines: self._checked((*key, rect), worked, lines))

    def _checked(self, asked: tuple, worked: bool, lines: list[str]) -> None:
        found = parse_radio_dump(lines)
        if worked and found and found[0].verdict is not None:
            self._verdicts = {asked: found[0].verdict}
            if (*self.current(), self.regions.get(self.current())) == asked:
                self._show_state()

    # -- saving --------------------------------------------------------------

    def _boxes_for(self, text: str) -> list[RadioRegion]:
        """What to write into ``text``: the boxes it has now, with only what was
        changed here on top -- somebody may have moved another in the meantime."""
        there = profileio.radios_of(text)
        regions = self.regions if there is None else self._with(regions_of(there), self._edits())
        return [RadioRegion(*key, *rect) for key, rect in sorted(regions.items())]

    def _inherit_changed(self) -> None:
        if self.inherits.get():
            # A switch, so it applies now; the boxes themselves are a draft.
            if not self._saved[0] and not self.page.edit(
                    self._profile, lambda text: profileio.set_radios(text, None), "Saved."):
                return
            self._load()
        self._show()

    def save(self) -> None:
        if self._profile == DEFAULT:
            changes = {("radios", *key): rect and dict(zip("xywh", rect))
                       for key, rect in self._edits().items()}
            before, self._saved = self._saved, (False, dict(self.regions))
            if self.app.save_settings(changes, "Boxes saved."):
                self._load()
            else:
                self._saved = before
        elif self.page.edit(
                self._profile,
                lambda text: profileio.set_radios(text, self._boxes_for(text)), "Boxes saved."):
            self._load()
        self._show()

    def undo(self) -> None:
        self._load()
        self._show()

    def close(self) -> None:
        if self.unsaved() and not messagebox.askokcancel(
                "GlassLinkXP", "Leave without saving the boxes?", parent=self.app.root):
            return
        self._load()
        self.page.back()
