# Warm workspace

Selected by the user from the interactive openATS preview on 9 November 2026.

## Intent

The authenticated openATS is a daily working tool for recruiters, hiring managers,
interviewers and administrators. Keep the familiar sidebar and every existing
role boundary. Let candidate decisions, evidence and interviews carry the page.

## Visual system

- Figtree, self-hosted through the existing font package. Fixed type scale:
  28px page headings, 20px section headings, 14px working text, 12px metadata.
- Warm stone navigation, white work surfaces, forest-green actions and sage
  selection. Consume the semantic tokens in `src/design-system.css`.
- Eight-pixel control corners and twelve-pixel evidence containers. Use divided
  rows for lists and settings navigation. Reserve elevation for overlays.
- Green marks primary actions and current selection. Amber marks waiting and
  warnings; red marks errors and destructive actions. Always include text.
- Native fields, visible keyboard focus, restrained state transitions and the
  existing reduced-motion fallback. Tabs retain their normal browser behavior.

## Screen composition

Overview places actual weekly figures above the work queue. Candidate decisions
sit beside the interview agenda on desktop and stack on smaller screens. A
waiting application links directly into its screening context. Empty, loading,
error and populated states must remain available.

Candidate search and tables retain filters, selection scope and saved column
preferences. The pipeline retains drag, keyboard and explicit action controls.
Settings use grouped rows and search. Other workspace screens share the same
tokens, button vocabulary, tabs and status labels.

The global workspace finder opens with Ctrl/Cmd K or the header button. It
filters destinations and creation actions by the signed-in role, with an explicit
handoff to candidate search for typed names, skills and companies.
Workspace matches come first; candidate search follows as an explicit action and
becomes the default only when there are no workspace matches. Keep native
dialog focus containment, arrow-key selection, Escape and focus restoration.
It never fetches or stores candidate previews. Setup on the overview shows the
next unfinished step by default; the full checklist remains one click away.

Do not copy illustrative people, figures or interview times from the preview into
the application. Public careers pages continue to respect tenant branding.

## Source of truth

`src/design-system.css` owns values. `src/studio.css` applies the visual language.
Pages and components own real content, permissions, data and actions. Keep design
changes in those layers rather than adding another competing stylesheet.

Workspace colours, type sizes (12, 13, 14, 16, 20, 28px) and corners (6px chips,
8px controls, 12px containers) come from tokens. `tests/design-tokens.test.tsx`
counts the values still written by hand and fails when one is added; lower its
limits as you remove them. The careers pages redefine some colour tokens for the
dark theme and the employer's colour, so check a dark, branded careers site
before swapping a hand-written colour for a token in a rule those pages share.

## Careers site

The employer's identity takes precedence over openATS's own look. Keep spacing
generous, controls compact and detail pages easy to read.

Use an editorial headline beside the supplied company image, explicit filter
labels, divided job rows and a readable description beside the role summary.
The chosen company font carries headings; the existing self-hosted UI font
carries form controls and working text. Company colour, theme, button shape,
job layout, section order, social links and footer copy remain configurable.

Careers settings offer six style templates under Look and feel: Studio,
Editorial, Meadow, After hours, Terracotta and Noir. Each applies only existing
colour, font, theme, button and role-layout fields. Preserve employer content
and images, preview changes immediately, and publish through the existing Save
action. Recognise the selected template from its field values; custom edits
return the chooser to Custom style.
The chooser spans the editor width with three columns on desktop, two at
intermediate widths and a horizontally scrollable gallery on phones. Thumbnails
use the employer headline and preview role titles, with explicit theme, layout
and selection labels. The `?tab=look` URL opens the chooser directly and survives
reloads; other settings tabs use the same URL state.

Dark themes use a readable light action colour with dark labels. Uploaded logos
get a white backing rather than being recoloured. Preserve application steps,
CV review, conditional questions, separate consent, source tracking, structured
job data, portal links and the live job-alert signup. Never replace employer
content or salary values with the proposal's demo content.
