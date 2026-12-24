"""Server-rendered HTML shell. No Node toolchain, no inline script."""

from __future__ import annotations

import html
from typing import Dict, Iterable, List, Optional


def escape(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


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
                ("notifications", "/notifications", "Notifications"),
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
    nav = ""
    if user is not None and not login:
        items = "".join(
            '<a href="%s"%s>%s</a>'
            % (
                href,
                ' class="active"' if key == active else "",
                escape(label),
            )
            for key, href, label in _nav_links(user)
        )
        nav = (
            '<header class="topbar"><div class="brand">Vigil</div>'
            '<nav>%s</nav>'
            '<form method="post" action="/logout" class="logout">'
            '<input type="hidden" name="_csrf" value="%s">'
            '<span class="who">%s (%s)</span>'
            '<button type="submit" class="link-button">Sign out</button>'
            "</form></header>"
            % (items, escape(csrf), escape(user.get("username")), escape(user.get("role")))
        )
    notice_html = (
        '<div class="notice" role="status">%s</div>' % escape(notice)
        if notice
        else ""
    )
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="csrf-token" content="%s">'
        '<meta name="theme-color" content="#15181b">'
        '<link rel="manifest" href="/static/manifest.webmanifest">'
        '<link rel="icon" href="/static/icon.svg" type="image/svg+xml">'
        '<link rel="apple-touch-icon" href="/static/icon.svg">'
        "<title>%s · Vigil</title>"
        '<link rel="stylesheet" href="/static/app.css">'
        "</head><body>%s<main class=\"page\">"
        "<h1>%s</h1>%s%s</main>"
        '<script src="/static/app.js" defer></script>'
        "</body></html>"
        % (
            escape(csrf),
            escape(title),
            nav,
            escape(title),
            notice_html,
            body,
        )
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
