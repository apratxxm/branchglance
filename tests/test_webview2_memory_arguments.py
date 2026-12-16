"""The widget asks WebView2 for V8's size mode without overriding the user's own flags."""
from token_tracker import widget


def test_adds_size_mode_when_nothing_is_set():
    environ = {}
    widget.apply_webview2_memory_arguments(environ)
    assert environ[widget.WEBVIEW2_ARGUMENTS_ENV] == "--js-flags=--optimize-for-size"


def test_keeps_other_browser_arguments():
    environ = {widget.WEBVIEW2_ARGUMENTS_ENV: "--remote-debugging-port=9222"}
    widget.apply_webview2_memory_arguments(environ)
    assert environ[widget.WEBVIEW2_ARGUMENTS_ENV] == "--remote-debugging-port=9222 --js-flags=--optimize-for-size"


def test_leaves_the_users_own_v8_flags_alone():
    environ = {widget.WEBVIEW2_ARGUMENTS_ENV: "--js-flags=--lite-mode"}
    widget.apply_webview2_memory_arguments(environ)
    assert environ[widget.WEBVIEW2_ARGUMENTS_ENV] == "--js-flags=--lite-mode"


def test_is_idempotent():
    environ = {}
    widget.apply_webview2_memory_arguments(environ)
    widget.apply_webview2_memory_arguments(environ)
    assert environ[widget.WEBVIEW2_ARGUMENTS_ENV] == "--js-flags=--optimize-for-size"
