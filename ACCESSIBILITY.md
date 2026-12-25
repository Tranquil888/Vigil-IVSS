# Accessibility

Vigil's desktop console is built with native Qt widgets and aims to remain
usable with a keyboard, high-contrast displays, and both light and dark
themes.

## What is implemented

- Keyboard access to the main navigation and the left panel toggle (`Ctrl+B`).
  Focusable controls receive a visible accent focus outline.
- High-contrast structural borders, field outlines, table gridlines, splitter
  handles, and video tile borders using the existing palette tokens.
- Text contrast is checked by the test suite against WCAG AA ratios for all
  declared text and background pairs in both schemes.
- Every page has empty, loading, and error states, and action results appear
  in an in-page feedback banner and the status bar.
- Primary controls, form fields, role management, camera filters, and video
  tiles have accessible names or tooltips where their icon alone is not
  self-describing.
- Both the dark and light schemes are exercised by tests and screenshot
  checks; neither depends on color alone for focus or selection.

## Known limitations

- Automated screen-reader testing on Windows and Linux is not part of CI.
- The live video grid is a custom-painted widget. Overlays and camera state
  are also written as text in the Events page and diagnostics, but the canvas
  itself is not a substitute for those logs.
- Tray notifications are supplied by the operating system and may vary by
  desktop environment.
- The Qt desktop console has a minimum window size. Mobile access is provided
  by the responsive local web UI/PWA (`/live`, `/events`, `/playback`) rather
  than the Qt window; automated mobile screen-reader testing is not part of CI.

## Reporting a barrier

If a control, label, theme, or keyboard path is difficult to use, open an
issue with the `accessibility` label or use the private reporting channel in
[SECURITY.md](SECURITY.md) for security-sensitive matters. Include the
operating system, display scaling, theme, and the steps where the barrier
occurs.
