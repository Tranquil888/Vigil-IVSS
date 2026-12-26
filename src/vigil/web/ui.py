"""Server-rendered HTML shell. No Node toolchain, no inline script."""

from __future__ import annotations

import html
from typing import Dict, Iterable, List, Optional

from .. import __version__


def escape(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def asset_url(name: str) -> str:
    """Versioned static URL so upgrades bypass stale browser caches."""
    return "/static/%s?v=%s" % (escape(name), escape(__version__))


_asset = asset_url


def _nav_links(user: Optional[Dict]) -> List[tuple]:
    links = [
        ("live", "/live", "Live"),
        ("playback", "/playback", "Playback"),
        ("events", "/events", "Events"),
        ("people", "/people", "People"),
        ("cameras", "/cameras", "Cameras"),
    ]
    role = (user or {}).get("role", "")
    if role in ("admin", "operator"):
        links.extend(
            [
                ("zones", "/zones", "Zones & Rules"),
                ("notifications", "/notifications", "Notifications"),
                ("models", "/models", "Models"),
                ("diagnostics", "/diagnostics", "Diagnostics"),
            ]
        )
    if role == "admin":
        links.extend(
            [
                ("settings", "/settings", "Settings"),
                ("users", "/users", "Users"),
                ("audit", "/audit", "Audit"),
                ("backup", "/backup", "Backup"),
            ]
        )
    links.append(("licenses", "/licenses", "Licenses"))
    return links


def render_page(
    title: str,
    body: str,
    *,
    user: Optional[Dict] = None,
    csrf: str = "",
    active: str = "",
    login: bool = False,
    notice: str = "",
) -> str:
    notice_html = (
        '<div class="notice" role="status">%s</div>' % escape(notice)
        if notice
        else ""
    )
    head = (
        '<!doctype html>\n'
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="csrf-token" content="%s">'
        '<meta name="theme-color" content="#0e0e0e">'
        '<link rel="manifest" href="%s">'
        '<link rel="icon" href="%s" type="image/svg+xml">'
        '<link rel="apple-touch-icon" href="%s">'
        "<title>%s · Vigil</title>"
        '<link rel="stylesheet" href="%s">'
        "</head>"
        % (
            escape(csrf),
            _asset("manifest.webmanifest"),
            _asset("icon.svg"),
            _asset("icon-192.png"),
            escape(title),
            _asset("app.css"),
        )
    )
    emblem_url = _asset("emblem.png")
    wordmark_url = _asset("wordmark.png")
    app_js_url = _asset("app.js")
    if user is None or login:
        shell = (
            '<body class="auth-page"><main class="auth-shell">'
            '<div class="auth-brand"><img class="auth-emblem" src="%s" alt="">'
            '<img class="auth-wordmark" src="%s" alt="Vigil"></div>'
            '<section class="auth-card"><h1>%s</h1>%s%s</section>'
            "</main>"
            '<script src="%s" defer></script></body></html>'
        ) % (
            emblem_url,
            wordmark_url,
            escape(title),
            notice_html,
            body,
            app_js_url,
        )
        return head + shell
    items = "".join(
        '<a href="%s"%s><span class="nav-mark" aria-hidden="true"></span>%s</a>'
        % (
            href,
            ' class="active" aria-current="page"' if key == active else "",
            escape(label),
        )
        for key, href, label in _nav_links(user)
    )
    username = str(user.get("username") or "")
    initial = escape((username or "?")[:1].upper())
    nav = (
        '<div class="app-shell">'
        '<aside class="sidebar">'
        '<a class="brand" href="/live" aria-label="Vigil live view">'
        '<img class="brand-emblem" src="%s" alt="">'
        '<img class="brand-wordmark" src="%s" alt="Vigil"></a>'
        '<nav class="side-nav" aria-label="Main navigation">%s</nav>'
        '<div class="sidebar-foot">'
        '<div class="user-chip"><span class="user-avatar" aria-hidden="true">%s</span>'
        '<div><div class="who">%s</div><div class="role">%s</div></div></div>'
        '<form method="post" action="/logout" class="logout">'
        '<input type="hidden" name="_csrf" value="%s">'
        '<button type="submit" class="link-button">Sign out</button>'
        "</form></div></aside>"
        '<div class="main-shell">'
        '<header class="page-head"><div><h1>%s</h1></div>'
        '<span class="local-pill">Local · no cloud</span></header>'
        '<main class="page">%s%s</main>'
        "</div></div>"
        % (
            emblem_url,
            wordmark_url,
            items,
            initial,
            escape(username),
            escape(user.get("role")),
            escape(csrf),
            escape(title),
            notice_html,
            body,
        )
    )
    return (
        head
        + "<body>"
        + nav
        + '<script src="%s" defer></script></body></html>' % app_js_url
    )


def table(headers: Iterable[str], rows: Iterable[Iterable[str]]) -> str:
    head = "".join("<th>%s</th>" % escape(item) for item in headers)
    body = "".join(
        "<tr>%s</tr>" % "".join("<td>%s</td>" % cell for cell in row)
        for row in rows
    )
    return "<div class=\"table-wrap\"><table><thead><tr>%s</tr></thead><tbody>%s</tbody></table></div>" % (
        head,
        body,
    )
