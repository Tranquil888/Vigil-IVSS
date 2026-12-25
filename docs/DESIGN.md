# DESIGN.md - UI/UX Guidelines

## 1. Core Aesthetic
A professional, high-density surveillance interface modeled on Frigate's
dashboard density while keeping Vigil's existing color palette. The UI must
prioritize clarity, speed, and data over decoration.
*   **Dark, rounded cards:** near-black surfaces, one-pixel dividers, and
    tightly rounded cards/controls (4-16 px). No drop shadows, no gradients, no blur.
*   **Instant Feedback:** Visual changes (hovering, selecting) appear instantly,
    with no slow transitions or animations.
*   **Dual Theme:** Support both a high-contrast Dark theme and a clean Light theme.

## 2. Color & Typography
*   **Palette:** Strictly grayscale (backgrounds, panels, text) paired with a single, high-visibility **Green** accent. Use Green only for active states, primary actions, selection accents, and slider thumbs.
*   **Forbidden Colors:** No blue, no purple, no pastels.
*   **Typography:** Clean sans-serif for general text. Use a monospace font for data-heavy elements (timestamps, IDs) to keep columns aligned.
*   **Separators:** Thin solid lines separate panels and elements. Structural
    borders, field outlines, table gridlines, and splitter handles use the
    palette's brightest neutral (`muted`) so grids and fields remain clearly
    visible in both schemes; the palette hex values themselves stay fixed.
    Never use drop shadows for depth.

## 3. Layout & Components
*   **Desktop shell:** a slim dark icon rail on the left (56x56 rounded active
    buttons, tooltips, version at bottom), a top bar with page title and an
    **Open Web UI** action, and a content area of rounded cards. The first-run
    wizard uses the same palette and card treatment.
*   **Web shell:** matching sidebar/topbar density, gallery cards on Events,
    tabbed Essentials/Advanced Settings, and a canvas zone/rule editor.
*   **Buttons & Inputs:** solid backgrounds with tight rounded corners. Primary
    buttons use the Green accent with dark text. Checkboxes/radios use small
    rounded indicators; focus states use Green borders.
*   **Event gallery:** Frigate-style snapshot cards with time/type chips and a
    compact detail panel. The accessible table remains the backing model.
*   **Data Tables:** alternating row backgrounds to aid scanning. Unrecognized
    stranger events are marked with a solid Green stripe on the left edge.

## 4. Prohibited Elements
1. Blue/purple accents or theme colors outside the documented palette.
2. Drop shadows or gradients.
3. Heavy decorative graphics (use minimalist line icons).
4. Motion/animations that delay interaction feedback.
