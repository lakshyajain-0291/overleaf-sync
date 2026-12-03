"""Browser session reuse"""

##################################################
# MIT License
##################################################
# File: browsercookies.py
# Description: Reads the Overleaf session cookies from a browser that is logged in (`ols login --browser`)
# Author: Moritz Glöckl
# License: MIT
##################################################

import json
import os
from collections import namedtuple
from urllib.parse import urlsplit

# Browsers that can be read, in the order `ols login --browser` (without a name) tries them; the names are the
# functions of browser_cookie3
BROWSERS = [
    "chrome",
    "firefox",
    "edge",
    "brave",
    "chromium",
    "vivaldi",
    "opera",
    "opera_gx",
    "arc",
    "librewolf",
    "safari",
]

# browser_cookie3's class of each browser; an instance's `cookie_file` is the cookie file it reads by default
BROWSER_CLASSES = {
    "chrome": "Chrome",
    "firefox": "Firefox",
    "edge": "Edge",
    "brave": "Brave",
    "chromium": "Chromium",
    "vivaldi": "Vivaldi",
    "opera": "Opera",
    "opera_gx": "OperaGX",
    "arc": "Arc",
    "librewolf": "LibreWolf",
    "safari": "Safari",
}
FIREFOX_BASED = {"firefox", "librewolf"}

Profile = namedtuple("Profile", ["name", "cookie_file"])
Profile.__doc__ = """A browser profile: its name as the browser shows it (None if the browser has only one profile) and
its cookie file (None for browser_cookie3's default)"""

MISSING_LIBRARY_MESSAGE = (
    'Logging in with a browser\'s session needs browser-cookie3. Install it with: pip install "overleaf-sync[browser]"'
    "\nAlternatively, copy the session cookie yourself: ols login --cookie"
)


class MissingLibraryError(Exception):
    """browser-cookie3 (the `browser` extra) is not installed"""


class BrowserReadError(Exception):
    """The browser's cookie store could not be read (not installed, locked, or its cookies can't be decrypted)"""


def domain_matches(cookie_domain, host):
    """True if a cookie set for `cookie_domain` (e.g. `.overleaf.com`) is sent to `host` (e.g. `www.overleaf.com`)"""
    domain = cookie_domain.lstrip(".").lower()
    return host == domain or host.endswith("." + domain)


def load_library():
    try:
        import browser_cookie3
    except ImportError as e:
        if e.name != "browser_cookie3":
            raise
        raise MissingLibraryError(MISSING_LIBRARY_MESSAGE) from None
    return browser_cookie3


def split_chromium_cookie_file(cookie_file):
    """
    Split a Chromium cookie file into the browser's user data folder, the profile folder and the path inside it
    (`<user data>/<profile>/Cookies`, or `<profile>/Network/Cookies` on Windows)
    Returns: (user data folder, profile folder name, path inside the profile folder)
    """
    profile_dir, relative = os.path.split(cookie_file)
    if os.path.basename(profile_dir) == "Network":
        profile_dir, network = os.path.split(profile_dir)
        relative = os.path.join(network, relative)
    user_data_dir, folder = os.path.split(profile_dir)
    return user_data_dir, folder, relative


def is_chromium_profile_folder(folder):
    return folder == "Default" or folder.startswith("Profile ")


def profile_sort_key(folder):
    """`Default` first, then `Profile <n>` by n (so `Profile 10` comes after `Profile 9`)"""
    number = folder.removeprefix("Profile ")
    return (0, 0, "") if folder == "Default" else (1, int(number), "") if number.isdigit() else (2, 0, folder)


def chromium_profile_names(user_data_dir):
    """The names the browser shows for its profile folders, from its `Local State` file (empty if unreadable)"""
    try:
        with open(os.path.join(user_data_dir, "Local State"), encoding="utf-8") as f:
            info = json.load(f)["profile"]["info_cache"]
        return {folder: profile["name"] for folder, profile in info.items() if profile.get("name")}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def chromium_profiles(cookie_file):
    """
    All profiles of a Chromium-based browser, given the cookie file of one of them: the `Default` and `Profile <n>`
    folders of its user data folder. Browsers without profile folders (e.g. Opera) have just the one profile.
    Returns: list of Profile, the one of `cookie_file` first
    """
    user_data_dir, folder, relative = split_chromium_cookie_file(cookie_file)
    if not is_chromium_profile_folder(folder):
        return [Profile(None, cookie_file)]
    folders = sorted(
        (
            entry
            for entry in os.listdir(user_data_dir)
            if is_chromium_profile_folder(entry) and os.path.isfile(os.path.join(user_data_dir, entry, relative))
        ),
        key=profile_sort_key,
    )
    folders = [folder] + [entry for entry in folders if entry != folder]
    if len(folders) == 1:
        return [Profile(None, cookie_file)]
    names = chromium_profile_names(user_data_dir)
    return [Profile(names.get(entry, entry), os.path.join(user_data_dir, entry, relative)) for entry in folders]


def firefox_profiles(cookie_file):
    """
    All profiles of a Firefox-based browser, given the cookie file of one of them: the folders next to its profile
    folder that have a `cookies.sqlite` (`<profiles>/<random>.<name>/cookies.sqlite`)
    Returns: list of Profile, the one of `cookie_file` first
    """
    profile_dir = os.path.dirname(cookie_file)
    profiles_dir = os.path.dirname(profile_dir)
    folders = sorted(
        entry
        for entry in os.listdir(profiles_dir)
        if os.path.isfile(os.path.join(profiles_dir, entry, "cookies.sqlite"))
    )
    folders = [os.path.basename(profile_dir)] + [entry for entry in folders if entry != os.path.basename(profile_dir)]
    if len(folders) == 1:
        return [Profile(None, cookie_file)]
    return [Profile(entry.split(".", 1)[-1], os.path.join(profiles_dir, entry, "cookies.sqlite")) for entry in folders]


def list_profiles(browser):
    """
    The profiles of a browser, the one browser_cookie3 reads by default first (Chromium: `Default`; Firefox: the
    default profile)
    Params: browser (a name from BROWSERS)
    Returns: list of Profile
    Raises: BrowserReadError if the browser's cookies can't be found
    """
    browser_cookie3 = load_library()
    try:
        default = getattr(browser_cookie3, BROWSER_CLASSES[browser])()
    except Exception as e:  # BrowserCookieError (not installed), but also e.g. OS keyring errors
        raise BrowserReadError(str(e) or type(e).__name__) from e
    cookie_file = getattr(default, "cookie_file", None)  # Safari has one cookie file per user and no `cookie_file`
    if not cookie_file:
        return [Profile(None, None)]
    try:
        return firefox_profiles(cookie_file) if browser in FIREFOX_BASED else chromium_profiles(cookie_file)
    except OSError:
        return [Profile(None, cookie_file)]


def read_session_cookies(browser, server, cookie_names, cookie_file=None):
    """
    Read the session cookies of an Overleaf server from a browser's cookie store. Only cookies of the server's domain
    are requested from the browser, and only the given, unexpired ones are returned.
    Params: browser (a name from BROWSERS), server (base URL), cookie_names (names of the cookies to return),
            cookie_file (a profile's cookie file, see list_profiles; None for browser_cookie3's default)
    Returns: dict of cookie name to value, empty if the browser has no session for the server
    """
    browser_cookie3 = load_library()

    host = urlsplit(server).hostname.lower()
    # browser_cookie3 filters by substring: "overleaf.com" also finds cookies for ".overleaf.com" when the server is
    # www.overleaf.com. Cookies of lookalike domains are dropped by domain_matches below.
    domain_filter = host.removeprefix("www.")
    try:
        jar = getattr(browser_cookie3, browser)(cookie_file=cookie_file, domain_name=domain_filter)
        cookies = list(jar)
    except Exception as e:  # BrowserCookieError, but also e.g. sqlite3, OS keyring or decryption errors
        raise BrowserReadError(str(e) or type(e).__name__) from e
    return {
        cookie.name: cookie.value
        for cookie in cookies
        if cookie.name in cookie_names and domain_matches(cookie.domain, host) and not cookie.is_expired()
    }
