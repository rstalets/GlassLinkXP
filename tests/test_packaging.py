"""What ships is exactly ``src/``, and it is self-sufficient.

``src/`` is zipped as-is and handed to a user, so anything the installer needs
at install time has to be inside it -- pyproject.toml and uv.lock included.
This was wrong once: the manifest sat at the repository root, outside the zip,
so the installer would have had nothing to `uv sync` from.

Nothing here needs Tk or a display; it is a check on the tree.
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHIPPED = ROOT / "src"

#: Everything the user needs at install time or afterwards.
MUST_SHIP = (
    "install.cmd",                        # what they double-click
    "install.ps1",
    "pyproject.toml",                     # what uv sync reads
    "uv.lock",
    ".python-version",
    "glasslinkxp/main.py",                # the app
    "glasslinkxp/labels.txt",             # the vocabulary it ships with
    "glasslinkxp.cmd",                    # the launchers
    "glasslinkxp-gui.cmd",
    "config.example.toml",                # what a new config is seeded from
    "profiles/default.toml",              # the pages every aircraft falls back to
    "profiles/example.toml",              # the aircraft profile to copy
    "profiles/c172.toml",                 # the built-in C172's recorded page and boxes
    "profiles/sr22.toml",                 # the SR22s' recorded pages and boxes
    "xppython3/PI_GlassLinkXP.py",        # the X-Plane side
    "scripts/install-xplane-plugin.ps1",
    "README.md",
    "LICENSE",
)

#: Development-only, and must not be dragged into the zip.
MUST_NOT_SHIP = ("tests", "docs", "CLAUDE.md", "PLAN.md")


@pytest.mark.parametrize("relative", MUST_SHIP)
def test_the_zip_contains_everything_install_time_needs(relative):
    assert (SHIPPED / relative).exists(), f"src/{relative} is missing from what ships"


@pytest.mark.parametrize("relative", MUST_NOT_SHIP)
def test_development_only_things_stay_out_of_the_zip(relative):
    assert not (SHIPPED / relative).exists(), f"src/{relative} would ship to users"
    assert (ROOT / relative).exists(), f"{relative} should still be in the repository"


def test_the_licence_github_shows_is_the_one_that_ships():
    """GitHub only reads a LICENSE at the repository's root, and the zip is
    only what is in src/, so there are two copies."""
    assert (ROOT / "LICENSE").read_text(encoding="utf-8") == (
        SHIPPED / "LICENSE").read_text(encoding="utf-8")


def test_the_installer_only_requires_files_that_ship():
    """The installer's own sanity check, read out of it rather than restated.

    It refuses to run if one of these is missing next to it, so every one has
    to be a file the zip actually contains.
    """
    text = (SHIPPED / "install.ps1").read_text(encoding="utf-8")
    match = re.search(r"foreach \(\$item in ([^)]+)\) \{", text)
    assert match, "could not find the installer's sanity check"
    required = re.findall(r"'([^']+)'", match.group(1))
    assert required, "the sanity check names nothing"
    for name in required:
        assert (SHIPPED / name).exists(), f"install.ps1 requires {name}, which does not ship"


def test_the_installer_never_reaches_outside_its_own_folder():
    """Its folder is the whole of what was downloaded; there is no above."""
    text = (SHIPPED / "install.ps1").read_text(encoding="utf-8")
    assert "$SourceRoot\\.." not in text
    assert "Join-Path $SourceRoot '..'" not in text


def test_the_launchers_find_the_venv_the_installer_builds():
    """uv sync runs at the install root, so .venv is beside the launchers."""
    for name in ("glasslinkxp.cmd", "glasslinkxp-gui.cmd"):
        text = (SHIPPED / name).read_text(encoding="utf-8")
        assert "%~dp0.venv\\Scripts\\" in text, f"{name} looks for the venv somewhere else"
        assert "%~dp0..\\" not in text, f"{name} reaches above the install root"


# ---------------------------------------------------------------------------
# The two installers are one flow, and neither can see the other's mistakes
# ---------------------------------------------------------------------------

def _plugin_script() -> str:
    return (SHIPPED / "scripts" / "install-xplane-plugin.ps1").read_text(encoding="utf-8")


def test_the_installer_passes_the_plugin_script_only_switches_it_declares():
    """install.ps1 launches the plugin script as a *separate* powershell.

    So a switch the plugin script does not declare is not a syntax error
    anybody sees here -- it is a failed X-Plane side at the end of a real
    install, on a machine with no way to debug it.
    """
    installer = (SHIPPED / "install.ps1").read_text(encoding="utf-8")
    match = re.search(r"-File \$pluginScript((?: -\w+)*)", installer)
    assert match, "install.ps1 no longer launches the plugin script"
    passed = re.findall(r"-(\w+)", match.group(1))
    assert "Yes" in passed, (
        "install.ps1 asks about the X-Plane side itself, so it must answer the "
        "plugin script's own question rather than have the user asked twice"
    )
    declared = re.findall(r"\[switch\]\$(\w+)", _plugin_script())
    for switch in passed:
        assert switch in declared, f"install.ps1 passes -{switch}, which the plugin script does not accept"


def test_a_single_x_plane_is_not_taken_for_its_first_letter():
    """PowerShell returns a one-item list as the item itself, and [0] of a
    path is "D": the plugin went into a folder called that, and it said it had
    worked."""
    calls = re.findall(r"=\s*(.*Find-XPlane.*)", _plugin_script())
    assert calls == ["@(Find-XPlane)"]


def test_xppython3_is_checked_for_before_our_plugin_is_copied_in():
    """Order, because a PI_ file with no XPPython3 to load it does nothing.

    XPPython3 is what runs Python plugins at all; installing ours into a
    PythonPlugins folder that nothing reads looks like success and is not, so
    the check and the offer come first.
    """
    text = _plugin_script()
    check = text.index("Checking for XPPython3")
    offer = text.index("Download and install XPPython3 now?")
    ours = text.index("Installing PI_GlassLinkXP.py")
    assert check < offer < ours
    # The download location named by the XPPython3 documentation itself.
    assert "https://maps.avnwx.com/data/x-plane/$zipName" in text
    assert "https://xppython3.readthedocs.io/en/latest/usage/installation_plugin.html" in text


def test_declining_xppython3_is_a_state_the_summary_can_report():
    """Answering no still installs our plugin, so the end of the run has to
    say the X-Plane side will not load yet -- otherwise the next thing the
    user sees is 48 datarefs missing and no reason given."""
    text = _plugin_script()
    assert "NOT INSTALLED -- nothing will load the plugin until it is" in text


def test_the_version_file_is_package_data():
    """The release build puts it inside the package, so setuptools has to know.

    It is not in the tree -- `tests/test_release.py` is where that is pinned --
    but the zip is what a user installs, and a file setuptools does not know
    about would be missing from the installed copy while still being in the
    zip, which is the sort of difference nobody looks for. Declaring package
    data that is not there is harmless; not declaring it is not.
    """
    assert not (SHIPPED / "glasslinkxp" / "VERSION").exists(), \
        "a checkout must not carry a version -- see tests/test_release.py"
    manifest = (SHIPPED / "pyproject.toml").read_text(encoding="utf-8")
    match = re.search(r"(?m)^glasslinkxp = \[([^\]]*)\]", manifest)
    assert match, "no package-data entry for glasslinkxp"
    assert "VERSION" in match.group(1)


def test_the_installer_keeps_the_users_aircraft_profiles():
    """Profiles are the user's files, one per aircraft, in a folder.

    So the folder has to be in the list kept across an update, and copied
    with -Recurse both ways: Copy-Item copies a folder without it as an empty
    folder, which would put back a profiles directory with nothing in it.
    """
    text = (SHIPPED / "install.ps1").read_text(encoding="utf-8")
    keep = re.search(r"\$Keep = ((?:'[^']+',?\s*)+)", text)
    assert keep, "could not find the installer's list of files to keep"
    assert "profiles" in re.findall(r"'([^']+)'", keep.group(1))
    set_aside = re.search(r"Copy-Item \$from \(Join-Path \$kept \$name\)([^;]*);", text)
    assert set_aside and "-Recurse" in set_aside.group(1)
    put_back = re.search(r"Copy-Item \(Join-Path \$kept '\*'\) \$Target([^\n]*)", text)
    assert put_back and "-Recurse" in put_back.group(1)


def test_the_installer_puts_the_profiles_where_the_migration_looks():
    """migrate-config decides what goes into the kept folder, so it needs three
    things the installer alone can give it: this version's profiles on their
    own, the kept folder without them mixed in, and the record of the last
    version's -- which has to outlive the old install being deleted."""
    from glasslinkxp.configmigrate import NEW_PROFILES_DIR, SHIPPED_PROFILES_DIR

    text = (SHIPPED / "install.ps1").read_text(encoding="utf-8")
    copied = text.index("Copy-Item (Join-Path $SourceRoot 'profiles') "
                        f"(Join-Path $Target '{NEW_PROFILES_DIR}') -Recurse")
    cleared = text.index("Remove-Item -Recurse -Force (Join-Path $Target 'profiles')")
    restored = text.index("Copy-Item (Join-Path $kept '*') $Target -Recurse -Force\n")
    assert copied < cleared < restored < text.index("-m glasslinkxp.main migrate-config")
    keep = re.search(r"\$Keep = ((?:'[^']+',?\s*)+)", text).group(1)
    assert f"'{SHIPPED_PROFILES_DIR}'" in keep and f"'{NEW_PROFILES_DIR}'" not in keep


def test_the_example_profile_loads_and_can_never_apply():
    """It ships into the folder the daemon reads, so it must be inert there."""
    from glasslinkxp.profiles import AircraftIdentity, load_profile, select

    example = load_profile(SHIPPED / "profiles" / "example.toml")
    assert example.enabled is False
    assert example.screens, "an example with no page in it shows nothing"
    # Even switched on, nothing real is called this: ICAO type codes are at
    # most four characters.
    enabled = type(example)(**{**example.__dict__, "enabled": True})
    for code in example.icao:
        assert len(code) > 4
    assert select([example], AircraftIdentity(icao=example.icao[0])).profile is None
    assert select([enabled], AircraftIdentity(icao=example.icao[0])).profile is enabled


def test_the_shipped_sr22_profile_loads_applies_and_carries_its_measured_boxes():
    """A shipped aircraft profile is live in every install, so it must load,
    and select the aircraft it was recorded on. The PFD pages are default.toml's,
    and repeating one here would hide a later fix to it from this aircraft.

    Its [radios] are a measurement, not a guess: drawn on live captures of
    1280x960 pop-outs, which is the size window management sets by default.
    So they must be the SR22's layout (COM on the PFD, NAV on the MFD), and
    the shipped window size must still be the size they were measured at --
    change that default and these rectangles fall off the standby column."""
    from glasslinkxp.config import DEFAULT_WINDOW_SIZE
    from glasslinkxp.profiles import AircraftIdentity, load_default, load_profile, select

    sr22 = load_profile(SHIPPED / "profiles" / "sr22.toml")
    assert sr22.enabled
    assert DEFAULT_WINDOW_SIZE == (1280, 960)
    boxes = {(r.display, r.box): r for r in sr22.radios or ()}
    assert set(boxes) == {("pfd", "com"), ("mfd", "nav")}
    com, nav = boxes["pfd", "com"], boxes["mfd", "nav"]
    # The pixel rectangles they were measured as, at 1280x960.
    assert (round(com.x * 1280), round(com.y * 960)) == (998, 75)
    assert (round(nav.x * 1280), round(nav.y * 960)) == (217, 83)
    assert {screen.name for screen in sr22.screens} == {
        "mfd-main", "mfd-engine", "mfd-engine-builtin"}
    default = load_default(SHIPPED / "profiles")
    assert {"pfd-main", "pfd-options", "xpdr", "xpdr-code"} <= {
        screen.name for screen in default.screens}


def test_the_shipped_c172_profile_carries_its_measured_boxes():
    """As above: measured on live 1280x960 pop-outs. This aircraft frames the
    selected frequency in cyan where the SR22 colours its digits, so each
    rectangle holds the whole frame of both rows, and the midline falls
    between them."""
    from glasslinkxp.profiles import load_profile

    c172 = load_profile(SHIPPED / "profiles" / "c172.toml")
    assert c172.enabled
    boxes = {(r.display, r.box): r for r in c172.radios or ()}
    assert set(boxes) == {("pfd", "com"), ("pfd", "nav")}
    com, nav = boxes["pfd", "com"], boxes["pfd", "nav"]
    assert (round(com.x * 1280), round(com.y * 960)) == (978, 84)
    assert (round(nav.x * 1280), round(nav.y * 960)) == (210, 84)
    assert {screen.name for screen in c172.screens} == {"mfd-engine"}


@pytest.mark.parametrize("icao, acf, key", [
    # (type code, file name) as X-Plane reported them, live.
    ("SR22", "SR22.acf", "sr22"),                    # TorqueSim
    ("S22T", "SR22TN.acf", "sr22"),                  # TorqueSim
    ("SR22", "Cirrus SR22.acf", "sr22"),             # comes with X-Plane
    ("C172", "Cessna_172SP_G1000.acf", "c172"),      # comes with X-Plane
    ("C172", "Cessna_172SP.acf", None),              # round dials
    ("E55P", "phenom300.acf", None),
])
def test_each_aircraft_gets_the_shipped_profile_recorded_on_it(icao, acf, key):
    """Over all the shipped profiles at once: two that claim one aircraft tie,
    and then neither is used."""
    from glasslinkxp.profiles import AircraftIdentity, load_profiles, select

    shipped = [p for p in load_profiles(SHIPPED / "profiles").profiles
               if f"profiles/{p.path.name}" in MUST_SHIP]
    chosen = select(shipped, AircraftIdentity(icao=icao, acf=acf))
    assert not chosen.tied
    assert (chosen.profile.key if chosen.profile else None) == key


def test_the_default_profile_ships_no_mfd_page():
    """A default page applies to every aircraft, and the MFD's keys differ:
    ENGINE in the SR22 is SYSTEM in the Phenom 300, and the ENGINE page is
    different in each of X-Plane's own C172 and SR22 and the TorqueSim's."""
    from glasslinkxp.profiles import load_default

    assert {s.display for s in load_default(SHIPPED / "profiles").screens} == {"pfd"}


def test_every_shipped_page_is_found_by_a_few_keys_and_labels_the_rest():
    """`match` is the two or three keys that say which page this is; `labels`
    is the page. Every match cell has to read confidently on the same frame,
    and lookup only runs on frames where something read badly, so a page
    matched on all its keys is lost exactly when it is needed. The SR22
    profile shipped that way once: matched on all eight PFD keys, it stopped
    being found whenever XPDR -- 86% live, against a floor of 85 -- dipped.
    And a page whose `labels` stop at its `match` cells corrects nothing."""
    from glasslinkxp.profiles import load_profiles
    from glasslinkxp.screens import MATCH_CELLS

    shipped = load_profiles(SHIPPED / "profiles")
    assert not shipped.default.error and not shipped.errors
    pages = [(shipped.default.path, s) for s in shipped.default.screens]
    assert pages
    pages += [(p.path, s) for p in shipped.profiles for s in p.screens
              if f"profiles/{p.path.name}" in MUST_SHIP]
    for path, screen in pages:
        where = f"{path.name}: page {screen.name!r}"
        assert 2 <= len(screen.match) <= MATCH_CELLS, f"{where} matches on {sorted(screen.match)}"
        assert set(screen.labels) - set(screen.match), f"{where} labels only its match cells"


# ---------------------------------------------------------------------------
# Updating over a running copy
# ---------------------------------------------------------------------------
#
# With start at login the app is normally running from %APPDATA%\GlassLinkXP
# while an update replaces it, and Windows will not delete an open file. These
# read the script as text: there is no PowerShell here, so whether the checks
# work on a real desktop is in docs/DEVELOPER.md's *Not verified here*.


def _installer() -> str:
    return (SHIPPED / "install.ps1").read_text(encoding="utf-8")


def test_the_installer_looks_for_a_running_copy_before_it_touches_anything():
    text = _installer()
    check = text.index("Get-InstalledProcesses $Target")
    assert check < text.index("Write-Step 'Setting your configuration aside'"), \
        "a cancel at the running-copy question must leave nothing behind"
    assert check < text.index("Remove-Item -Recurse -Force $Target")


def test_a_running_copy_is_found_by_its_path_and_its_children_are_taken_too():
    """The venv's python.exe is a launcher; the interpreter holding the venv's
    files open is its child, running from uv's own Python folder."""
    text = _installer()
    body = text[text.index("function Get-InstalledProcesses"):]
    body = body[:body.index("\n}\n")]
    assert "Win32_Process" in body
    assert "ExecutablePath" in body and "CommandLine" in body
    assert "ParentProcessId" in body, "descendants of a match are included"
    assert "$PID" in body, "and the installer never counts itself"


def test_the_user_is_asked_to_close_it_and_offered_a_stop():
    text = _installer()
    assert "Stop-Process" in text
    assert re.search(r"Read-Host '[^']*stop it now[^']*'", text)


def test_a_failed_removal_puts_the_users_files_back_and_says_where_they_are():
    text = _installer()
    removal = text[text.index("Write-Step 'Removing the installed app'"):]
    removal = removal[:removal.index("New-Item -ItemType Directory -Force -Path $Target | Out-Null\n\n")]
    assert "try {" in removal and "catch {" in removal
    assert "Remove-Item -Recurse -Force $Target -ErrorAction Stop" in removal
    failed = removal[removal.index("if (-not $removed)"):]
    assert "Copy-Item (Join-Path $kept '*') $Target -Recurse" in failed
    assert 'Write-Host "    $kept"' in failed, "the set-aside copy is named, not lost in %TEMP%"
    assert "Fail " in failed


def test_the_installers_help_says_what_happens_to_a_running_copy():
    help_text = _installer().split("#>", 1)[0]
    description = help_text[help_text.index(".DESCRIPTION"):help_text.index(".PARAMETER")]
    assert "running" in description and "close it" in description
    force = help_text[help_text.index(".PARAMETER Force"):]
    assert "stopping" in force.split(".PARAMETER", 2)[1]
