"""The see-through window: asked of Windows once, and solid whenever that does not work."""
import sys
import types

import pytest

from token_tracker import widget


class Dwm:
    def __init__(self, result=0, region=77):
        self.result, self.region, self.calls, self.deleted, self.attributes = result, region, [], [], []
        self.windll = types.SimpleNamespace(
            gdi32=types.SimpleNamespace(CreateRectRgn=self.create, DeleteObject=self.delete),
            dwmapi=types.SimpleNamespace(DwmEnableBlurBehindWindow=self.blur,
                                         DwmSetWindowAttribute=self.attribute),
        )

    def attribute(self, hwnd, attribute, ref, size):
        self.attributes.append((hwnd.value, attribute, ref._obj.value))
        return 0

    def create(self, *bounds):
        self.bounds = bounds
        return self.region

    def delete(self, region):
        self.deleted.append(region.value)

    def blur(self, hwnd, ref):
        blur = ref._obj
        self.calls.append((hwnd.value, blur.dwFlags, blur.fEnable, blur.hRgnBlur))
        return self.result


def fake_window(alpha=0):
    view = types.SimpleNamespace(DefaultBackgroundColor=types.SimpleNamespace(A=alpha))
    native = types.SimpleNamespace(browser=types.SimpleNamespace(webview=view), BackColor="solid")
    scripts = []
    return types.SimpleNamespace(native=native, evaluate_js=scripts.append, scripts=scripts)


@pytest.fixture
def dwm(monkeypatch):
    fake = Dwm()
    monkeypatch.setattr(widget.ctypes, "windll", fake.windll, raising=False)
    drawing = types.SimpleNamespace(Color=types.SimpleNamespace(Black="black"))
    monkeypatch.setitem(sys.modules, "System", types.SimpleNamespace(Drawing=drawing))
    monkeypatch.setitem(sys.modules, "System.Drawing", drawing)
    return fake


def test_success_asks_dwm_for_the_alpha_alone_and_paints_the_host_black(dwm):
    window = fake_window()
    assert widget._enable_see_through(window, 5) is True
    assert dwm.bounds == (0, 0, -1, -1)  # an empty blur region
    assert dwm.calls == [(5, widget.DWM_BB_ENABLE | widget.DWM_BB_BLURREGION, 1, 77)]
    assert dwm.deleted == [77]
    assert window.native.BackColor == "black"


def test_the_grey_mica_backdrop_is_removed_and_a_theme_change_cannot_bring_it_back(dwm):
    window = fake_window()

    def mica():
        dwm.attributes.append("mica")

    window.native.update_title_bar_theme = mica
    assert widget._enable_see_through(window, 5) is True
    window.native.update_title_bar_theme()
    assert dwm.attributes == [(5, 38, 1)]  # DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_NONE


def test_a_refused_call_keeps_the_window_solid(dwm):
    dwm.result = -2147024809
    window = fake_window()
    assert widget._enable_see_through(window, 5) is False
    assert dwm.deleted == [77]
    assert window.native.BackColor == "solid"


@pytest.mark.parametrize("break_it", ["opaque web view", "no window handle", "no region", "no dwmapi", "no web view"])
def test_anything_missing_keeps_the_window_solid(dwm, break_it):
    window, hwnd = fake_window(), 5
    if break_it == "opaque web view":
        window.native.browser.webview.DefaultBackgroundColor.A = 255
    elif break_it == "no window handle":
        hwnd = None
    elif break_it == "no region":
        dwm.region = 0
    elif break_it == "no dwmapi":
        del dwm.windll.dwmapi
    else:
        del window.native.browser
    assert widget._enable_see_through(window, hwnd) is False
    assert dwm.calls == []
    assert window.native.BackColor == "solid"


def app(monkeypatch, *, system="nt", notch=True, compact=True):
    instance = widget.WidgetApp.__new__(widget.WidgetApp)
    instance.window, instance.notch_mode, instance.compact_profile = fake_window(), notch, compact
    instance._native_window_handle = lambda: 5
    monkeypatch.setattr(widget.os, "name", system)
    return instance


def test_the_page_is_told_only_after_the_window_is_see_through(dwm, monkeypatch):
    instance = app(monkeypatch)
    instance._mark_see_through()
    assert instance.window.scripts == []
    instance._see_through_main_window()
    instance._mark_see_through()
    assert instance.window.scripts == ["document.body.classList.add('see-through')"]


def test_a_failed_attempt_leaves_the_page_solid(dwm, monkeypatch):
    dwm.result = 1
    instance = app(monkeypatch)
    instance._see_through_main_window()
    instance._mark_see_through()
    assert instance.window.scripts == []


@pytest.mark.parametrize("other", [{"system": "posix"}, {"notch": False}, {"compact": False}])
def test_only_the_compact_widget_on_windows_is_see_through(dwm, monkeypatch, other):
    instance = app(monkeypatch, **other)
    instance._see_through_main_window()
    assert dwm.calls == []


def test_a_see_through_window_is_neither_rounded_nor_clipped(monkeypatch):
    regions, attributes = [], []
    windll = types.SimpleNamespace(
        user32=types.SimpleNamespace(SetWindowRgn=lambda hwnd, region, redraw: regions.append(region)),
        gdi32=types.SimpleNamespace(), dwmapi=object())
    monkeypatch.setattr(widget.ctypes, "windll", windll, raising=False)
    monkeypatch.setattr(widget, "_set_dwm_attribute",
                        lambda dwmapi, hwnd, attribute, value: attributes.append((attribute, value)))
    instance = app(monkeypatch)
    instance._see_through = True
    instance.apply_native_window_region()
    assert regions == [None]
    assert attributes == [(widget.DWMWA_WINDOW_CORNER_PREFERENCE, widget.DWMWCP_DONOTROUND),
                          (widget.DWMWA_BORDER_COLOR, widget.DWMWA_COLOR_NONE),
                          (widget.DWMWA_SYSTEMBACKDROP_TYPE, widget.DWMSBT_NONE)]
