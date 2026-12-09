"""The window's Windows identity: what a notification is headed with.

The two Windows calls are faked; that Windows then shows "GlassLinkXP" on the
toast is in docs/DEVELOPER.md's *Verified on Windows*.
"""

from glasslinkxp.gui import appid


class FakeRegistry:
    def __init__(self, fail=False):
        self.values = {}
        self.fail = fail

    def read(self, name):
        return self.values.get(name)

    def write(self, name, value):
        if self.fail:
            raise PermissionError("access is denied")
        self.values[name] = value

    def delete(self, name):
        self.values.pop(name, None)


def test_the_id_is_set_and_named_glasslinkxp():
    ids, registry = [], FakeRegistry()
    assert appid.register(ids.append, registry, platform="win32") is None
    assert ids == [appid.APP_ID]
    assert registry.values == {"DisplayName": "GlassLinkXP"}


def test_the_display_name_is_recorded_where_windows_looks_it_up():
    assert appid.REGISTRY_KEY == r"Software\Classes\AppUserModelId\GlassLinkXP.GUI"
    assert " " not in appid.APP_ID and len(appid.APP_ID) <= 128


def test_a_failure_is_a_reason_not_an_exception():
    """The window opens as "Python" rather than not at all."""
    def refuse(_):
        raise OSError("E_FAIL")

    assert "display name" in appid.register(lambda _: None, FakeRegistry(fail=True), "win32")
    assert "application ID" in appid.register(refuse, FakeRegistry(), "win32")


def test_nothing_is_touched_off_windows():
    ids, registry = [], FakeRegistry()
    assert appid.register(ids.append, registry, platform="linux") == "not Windows"
    assert ids == [] and registry.values == {}
