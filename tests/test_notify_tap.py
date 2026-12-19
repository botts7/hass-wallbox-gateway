"""Unit tests for where a notification tap goes. HA-free.
Run:  py tests/test_notify_tap.py
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "custom_components", "wallbox_gateway"))
import notify_tap as T  # noqa: E402

CASES = []
def case(fn):
    CASES.append(fn); return fn


@case
def test_user_path_wins():
    assert T.target(" /lovelace/ev ", ["local_wallbox_gateway"], "dev1") == "/lovelace/ev"


@case
def test_app_panel_then_device_page():
    assert T.target(None, ["lovelace", "d51184cc_wallbox_gateway"], "dev1") == "/d51184cc_wallbox_gateway"
    assert T.target("", ["lovelace", "local_wallbox_gateway"], "dev1") == "/local_wallbox_gateway"
    assert T.target(None, ["lovelace", "my_wallbox_gateway_x"], "dev1") == "/config/devices/device/dev1"
    assert T.target(None, [], "dev1") == "/config/devices/device/dev1"
    assert T.target(None, None, None) is None


@case
def test_non_admin_skips_the_admin_only_app_panel():
    assert T.target(None, ["local_wallbox_gateway"], "dev1", admin=False) == "/config/devices/device/dev1"
    assert T.target("/lovelace/ev", ["local_wallbox_gateway"], "dev1", admin=False) == "/lovelace/ev"


@case
def test_mobile_app_name():
    assert T.mobile_app_name("notify.mobile_app_main_phone") == "main_phone"
    assert T.mobile_app_name(" notify.mobile_app_x ") == "x"
    assert T.mobile_app_name("notify.mobile_app_") is None
    assert T.mobile_app_name("notify.telegram") is None
    assert T.mobile_app_name(None) is None


@case
def test_with_tap_sets_android_and_ios_keeps_existing():
    d = T.with_tap({"actions": [1]}, "/x")
    assert d == {"actions": [1], "clickAction": "/x", "url": "/x"}
    assert T.with_tap({"clickAction": "/mine"}, "/x")["clickAction"] == "/mine"
    assert T.with_tap(None, None) == {}


def main():
    for fn in CASES:
        fn(); print(f"  ok  {fn.__name__}")
    print(f"\n{len(CASES)}/{len(CASES)} passed")


if __name__ == "__main__":
    main()
