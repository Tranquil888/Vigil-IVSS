# DESIGN.md - UI/UX Guidelines

## 1. Core Aesthetic
A professional, high-density surveillance interface modeled on Frigate's
dashboard density. The UI must prioritize clarity, speed, and data over
decoration.
*   **Flat graphite surfaces:** near-black neutral surfaces, one-pixel whitish
    dividers, and tightly rounded cards/controls (8-12 px). No drop shadows, no
    gradients, no blur.
*   **Instant Feedback:** Hover, keyboard focus, and pressed states appear
    instantly, with no slow transitions or animations.
*   **Dual Theme:** Support both a high-contrast Dark theme and a clean Light theme.
*   **Brand mark:** the red-and-cream Vigil eagle emblem and weathered wordmark
    from `docs/images/logo-assets/` appear in the rail, login screen, first-run
    wizard, application icon, and README.

## 2. Color & Typography
*   **Palette:** Strictly neutral grayscale (backgrounds, panels, borders,
    text) with off-white primary buttons. Use muted Green only for active
    indicators, live dots, selection accents, and slider thumbs; red is reserved
    for alerts and destructive actions.
*   **Forbidden Colors:** No blue, no purple, no pastels.
*   **Typography:** Clean sans-serif for general text. Use a monospace font for
    data-heavy elements (timestamps, IDs) to keep columns aligned.
*   **Separators:** Thin solid lines separate panels and elements. Structural
    borders, field outlines, table gridlines, and splitter handles use the
    palette's bright neutral (`muted`) so grids and fields remain clearly
    visible in both schemes. Never use drop shadows for depth.

## 3. Layout & Components
*   **Desktop shell:** a slim dark icon rail on the left (56x56 rounded active
    buttons, tooltips, version at bottom), a top bar with page title and an
    **Open Web UI** action, and a content area of rounded cards. The first-run
    wizard uses the same palette and card treatment.
*   **Web shell:** matching sidebar/topbar density, gallery cards on Events,
    tabbed Essentials/Advanced Settings, and a canvas zone/rule editor.
*   **Buttons & Inputs:** neutral solid/hairline backgrounds with tight rounded
    corners. Primary buttons are off-white in dark mode and dark neutral in
    light mode with dark/light text. Checkboxes/radios use small rounded
    indicators; focus states use bright neutral borders/outlines so buttons
    stay quiet while remaining obvious for keyboard users.
*   **Event gallery:** Frigate-style snapshot cards with time/type chips and a
    compact detail panel. The accessible table remains the backing model.
*   **Data Tables:** alternating row backgrounds to aid scanning. Unrecognized
    stranger events are marked with a solid stripe on the left edge.

## 4. Prohibited Elements
1. Blue/purple accents or theme colors outside the documented palette.
2. Drop shadows or gradients.
3. Heavy decorative graphics (use minimalist line icons and the supplied emblem).
4. Motion/animations that delay interaction feedback.
