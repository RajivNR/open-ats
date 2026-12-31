---
name: openATS Marketing
description: A clear, product-led hiring workspace on your terms.
colors:
  bg: "#f7faf8"
  surface: "#fff"
  ink: "#153c35"
  soft: "#45645b"
  muted: "#526c63"
  mint: "#b8f1cf"
  green: "#216651"
  green-hover: "#174b3b"
  line: "#ccdad3"
  paper: "#e0f1e7"
  paper-line: "#b4cebd"
  lilac: "#eaeaf5"
  principles: "#123d36"
  principles-text: "#f5f9f6"
  principles-soft: "#c0e6d4"
  principles-line: "#42675b"
  focus: "#387861"
typography:
  display:
    fontFamily: "Figtree, sans-serif"
    fontSize: "clamp(3.5rem, 6.2vw, 5.75rem)"
    fontWeight: 450
    lineHeight: 1.04
    letterSpacing: "-.035em"
  headline:
    fontFamily: "Figtree, sans-serif"
    fontSize: "clamp(2.25rem, 4.1vw, 3.75rem)"
    fontWeight: 450
    lineHeight: 1.06
    letterSpacing: "-.035em"
  title:
    fontFamily: "Figtree, sans-serif"
    fontSize: "1.5rem"
    fontWeight: 550
    lineHeight: 1.25
    letterSpacing: "-.015em"
  body:
    fontFamily: "Figtree, sans-serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.6
  label:
    fontFamily: "Figtree, sans-serif"
    fontSize: ".875rem"
    fontWeight: 600
    lineHeight: 1.6
rounded:
  focus: "4px"
  tab: "6px"
  control: "8px"
  screen: "12px"
spacing:
  compact: "12px"
  control: "20px"
  gutter-mobile: "24px"
  gutter-tablet: "38px"
  gutter-desktop: "64px"
  section-mobile: "60px"
  section-tablet: "80px"
  section-desktop: "100px"
components:
  button-primary:
    backgroundColor: "{colors.green}"
    textColor: "{colors.surface}"
    rounded: "{rounded.control}"
    padding: "12px 20px"
    typography: "{typography.label}"
  button-primary-hover:
    backgroundColor: "{colors.green-hover}"
  text-link:
    textColor: "{colors.green}"
  screen-tab:
    textColor: "{colors.soft}"
    rounded: "{rounded.tab}"
    padding: "9px 16px"
  screen-tab-selected:
    backgroundColor: "{colors.ink}"
    textColor: "{colors.surface}"
  product-screen:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.screen}"
  traveller:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.control}"
    padding: "10px"
---

# Design System: openATS Marketing

## Overview

**Creative North Star: "The Connected Hiring Workspace"**

A calm, approachable marketing system makes the hiring product tangible. Mist-white space, deep teal text and rounded Figtree headings create an open frame around real product evidence. Compact controls and divided rows keep the interface practical rather than ornamental.

Large tonal stages provide contrast without competing with the product. Mint supports product inspection, lilac distinguishes the illustrative journey, and deep teal gives principles a quieter, more deliberate register. This records the shipped marketing system; the application and tenant careers sites have their own visual scope. The original openATS wordmark and open-door symbol remain binding identity assets.

**Key Characteristics:**
- Generous display typography paired with compact, sentence-case controls.
- Broad tonal sections and fine dividers instead of repeated floating cards.
- Real product imagery, restrained depth and explicit interactive states.
- Self-hosted Figtree throughout.

## Colors

A green-led palette combines a mist-white canvas, eucalyptus actions and a pale lilac counterpoint. Token values in the frontmatter are normative; matching paper text aliases in CSS reuse ink and soft.

### Primary
- **Eucalyptus Green** (`green`): primary actions, links and emphasized words; `green-hover` deepens actions on hover.
- **Deep Teal Ink** (`ink`): main text, selected product tabs and compact identity tiles.

### Secondary
- **Pale Mint Stage** (`paper`): broad product surfaces; `paper-line` separates controls within them.
- **Fresh Mint** (`mint`): selection highlight, icons and links on dark sections.

### Tertiary
- **Pale Lilac** (`lilac`): the illustrative journey's tonal field.

### Neutral
- **Mist White** (`bg`): page canvas; **White Surface** (`surface`): screenshot and moving candidate surfaces.
- **Soft Green Text** (`soft`) and **Muted Green Text** (`muted`): supporting copy and smaller metadata respectively.
- **Green Divider** (`line`): light-surface rules and borders.
- **Principles Teal** (`principles`), **Principles White** (`principles-text`), **Principles Mint Text** (`principles-soft`) and **Principles Divider** (`principles-line`): the dark surface's coordinated contrast set.
- **Focus Green** (`focus`): keyboard outlines on light surfaces; dark surfaces use mint.

### Named Rules
**The Tonal Stage Rule.** Give broad regions their own tonal ground while keeping controls and product evidence legible within it.

## Typography

**Display Font:** Figtree (sans-serif fallback).
**Body Font:** Figtree (sans-serif fallback).

**Character:** The self-hosted variable face uses gently weighted, tightly tracked display text and compact working labels. No separate display, serif or monospace family is introduced.

### Hierarchy
- **Display:** the frontmatter desktop role is the hero; at 1100px it uses `clamp(3.5rem, 6.4vw, 5rem)`, at 850px `clamp(3.5rem, 8.5vw, 5.5rem)`, and at 600px `clamp(2.75rem, 11.5vw, 4rem)`.
- **Headline:** fluid section headings; the closing invitation uses `clamp(2.75rem, 4.7vw, 4.25rem)` and becomes `2.75rem` on mobile.
- **Title:** compact component headings. Editorial row titles use `1.25rem` with weight 550; principles headings use `1.375rem` with weight 500.
- **Body:** default text uses the frontmatter body role. Supporting section introductions use `1.0625rem`; hero supporting copy uses `1.125rem`. Paragraphs cap at `70ch`, with contextual introductory copy typically `34–45ch`.
- **Label:** action labels use the frontmatter role. Navigation uses `.875rem` at inherited normal weight; metadata uses `.75rem` or `.8125rem`. Labels stay in sentence case.

### Named Rules
**The One Family Rule.** Build hierarchy with Figtree's size, weight and spacing, preserving the supplied logo treatment.

## Layout

The primary container caps at 1440px, centered with 64px side gutters. Gutters become 38px at 1100px and 24px at 600px. The header uses the same alignment. Beyond 1440px, the full-width journey aligns its inner content with `max(64px, 50vw - 656px)` side padding.

Desktop compositions pair explanatory text and working content in asymmetric or equal two-column grids. At 850px, major grids stack while some introductory content remains paired; at 600px these introductions become single-column. Content and controls wrap rather than disappear. The mobile menu replaces the horizontal navigation at 600px when JavaScript is available; without it, links remain visible.

Use the observed spacing steps rather than treating the page as a strict mathematical scale. Major desktop sections use 80–110px vertical breathing room, reducing commonly to 60px on mobile. The product stage is denser. Preserve 44px minimum interactive targets; primary actions use a 50px minimum height. The sticky header updates anchor clearance from its measured height.

## Elevation & Depth

Depth comes primarily from tonal layers and one-pixel rules. Shadows are limited to the product frame and the moving candidate card, where separation explains the object. They are diffuse rather than offset graphic decoration.

### Shadow Vocabulary
- **Product frame:** `0 12px 32px #13372a14` grounds the screenshot in its mint stage.
- **Candidate traveller:** `0 3px 12px #2c324b1a` separates the moving white candidate card from lilac lanes.

### Named Rules
**The Evidence Depth Rule.** Reserve the shipped shadow vocabulary for product and journey objects; use flat divided rows for supporting information.

## Shapes

Controls and small identity tiles share gently curved control corners. Tabs and zoom hints use the smaller tab corner; the wide product frame uses the larger screen corner and reduces to the control corner at 600px. Circular status dots and initial avatars are functional status and identity marks. One-pixel dividers structure capability rows, principles, FAQ and navigation. Inline SVG strokes supply icons.

## Components

### Buttons
Compact, solid and confidently labeled. Primary controls combine the green action surface, white text, control corners and frontmatter padding; mobile horizontal padding becomes 16px. Hover deepens the background and shifts arrow icons 3px. Transitions use `.2s` and the shared easing. Disabled buttons use opacity `.65` and a wait cursor. Keyboard focus uses a 3px outline, 5px offset and focus corners; dark regions switch outline color to mint.

### Text Links
Quiet inline actions retain 44px minimum targets. Green text, weight 550 and small inline SVG arrows distinguish them from prose. Hover adds an underline; arrows shift slightly. Dark-surface links use mint.

### Cards / Containers
The product screen is a white, clipped frame with its larger radius, browser strip, image and separated caption. The candidate traveller is a small white card with control corners, compact padding and the candidate shadow. Supporting information uses divider rows, not the product frame's elevation.

### Navigation
The sticky page header has a mist-white background, bottom divider and 82px desktop minimum height, reducing to 68px on mobile. Desktop links underline on hover or current-location state. Mobile disclosure uses a bordered 44px square menu control, an accessible expanded state and Escape-to-close behavior.

### Product Tabs and Image Inspection
Product tabs use transparent backgrounds by default and ink with white text when selected. Unselected hover introduces the paper divider border. Arrow keys, Home and End move through tabs. The screenshot supports 1.65× inspection, a reset state, a full-image link and retry feedback if loading fails. These are real images containing synthetic demo data.

### Journey Controls
A four-column tab row communicates the illustrative stages with a bottom rule and a stronger selected underline. The candidate card travels between lanes; a separate next-stage control and play/pause control keep it operable. Stage changes use the shared easing, with 280ms feedback and 550ms card travel. Auto-advance uses a seven-second interval only while visible, unpaused, unhovered and unfocused. Reduced motion starts paused and removes CSS motion.

### FAQ
Native disclosures use separated editorial rows and inline SVG plus icons that rotate 45 degrees when open. Summary text is medium weight; expanded copy remains soft and constrained. The script enhances expansion with a 300ms height transition while retaining native disclosure state and immediate reduced-motion operation.

## Do's and Don'ts

### Do:
- **Do** use the existing openATS wordmark and open-door symbol.
- **Do** use self-hosted Figtree and the recorded fluid heading roles.
- **Do** preserve tonal section contrast, compact controls and divided supporting rows.
- **Do** provide visible focus, keyboard tab operation and reduced-motion behavior.
- **Do** keep real product screenshots and identify synthetic demonstration data clearly.

### Don't:
- **Don't** replace the supplied identity with a new logo treatment.
- **Don't** make fictional journey material appear to be customer evidence.
- **Don't** introduce fabricated metrics or testimonials as visual proof.
- **Don't** turn the product frame's shadow into the default treatment for every row.
