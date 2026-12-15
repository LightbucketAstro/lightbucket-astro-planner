<div align="center">

<img src="docs/logo.png" alt="Lightbucket Astro Planner" width="140">

# Lightbucket Astro Planner

### Plan tonight's deep-sky imaging session in five minutes — and hand the list straight to NINA.

[![Latest release](https://img.shields.io/github/v/release/LightbucketAstro/lightbucket-astro-planner?include_prereleases&label=download)](https://github.com/LightbucketAstro/lightbucket-astro-planner/releases/latest)
[![Platforms](https://img.shields.io/badge/platforms-macOS%20%7C%20Windows-blue)](#installation)
[![License](https://img.shields.io/github/license/LightbucketAstro/lightbucket-astro-planner)](LICENSE)
[![Free](https://img.shields.io/badge/price-free-brightgreen)](#)
[![Downloads](https://img.shields.io/github/downloads/LightbucketAstro/lightbucket-astro-planner/total)](https://github.com/LightbucketAstro/lightbucket-astro-planner/releases)

**[⬇ Download for macOS](https://github.com/LightbucketAstro/lightbucket-astro-planner/releases/latest)** &nbsp;·&nbsp; **[⬇ Download for Windows](https://github.com/LightbucketAstro/lightbucket-astro-planner/releases/latest)** &nbsp;·&nbsp; [Documentation](#first-run-setup) &nbsp;·&nbsp; [Report a bug](https://github.com/LightbucketAstro/lightbucket-astro-planner/issues/new)

</div>

---

## What it does

Lightbucket is a free, local desktop app that closes the gap between **"what should I image tonight?"** and **"NINA, run this list."** Built for amateur deep-sky astrophotographers who already use [N.I.N.A.](https://nighttime-imaging.eu/) to drive their rigs, but great for anyone who wants to plan their evening of astrophotography.

In one window it:

- 🔭 **Searches NGC, IC, Messier, Caldwell, and Sharpless** from one box, with auto-complete on common names ("Orion Nebula" → M42 → NGC 1976) and a per-catalog filter to narrow suggestions to just the lists you care about
- 🎯 **Frames the target on your sensor** with a draggable, rotatable FOV overlay on a live DSS image, in a dedicated Frame dialog — zoom out past the downloaded picture, **⊡ Fit** the whole frame in view, or load a wider field in one click — and your final framing carries through to the export, so if you nudge the frame off-center or rotate it, NINA centers and rotates to match
- 🗺️ **Opens an interactive sky map** centered on your target — a wide-field view with constellations, the Milky Way, and every deep-sky symbol labeled without overlap, plus a callout lens for crowded regions. Click any object for tonight's altitude curve and how it fits your rig, then drag and rotate your sensor frame on the map and send that framing straight to Tonight's Plan
- 🧭 **Compares rigs on a target** on the Explore tab — overlay up to six color-coded scope/camera/reducer sensor frames on one DSS image, with a legend showing each rig's FOV, image scale, and how big the target sits in the frame (its span across the frame and its share of the sensor area); apply a saved preset from your Rig Library in one click
- ⏱️ **Recommends a sub-exposure length** from your camera's read noise and your Bortle-class sky background — with read-noise vs sky-flux regime detection so you know *why*
- 🌙 **Calculates tonight's imaging window** inside astronomical darkness (sun below −18°), with moonrise/moonset, per-target altitude, each target's moon-free hours, and an hour-by-hour cloud forecast for the night
- ⭐ **Scores every target for tonight** — a 0–100 ring on each search-list row weighs dark hours, the Moon, peak altitude and how well it fits your active rig, so **Best tonight** puts the night's best targets first
- 📍 **Saves named location profiles** so dark-site travelers can switch between home and remote sites in a click from the header — each site keeps its own Bortle class, and every twilight, moon, cloud and altitude calculation follows the active site
- 📊 **Schedules the night on the Night Strip** — drag a target from the search list straight into a free gap on a rig's lane (or onto a new lane), take a one-click **gap pick**, and see the whole night as one lane per rig: drag a block to move it, double-booked cameras are flagged, and one click packs every rig's night around each target's transit. Click a block to fine-tune its sub-exposures and hours in the Inspector
- ☄️ **Plans comets and bright asteroids** alongside deep-sky targets — scored for tonight, framed with their track and tail drawn in, and exported to NINA re-aimed in legs or tracked by the Orbitals plugin; tonight's planets and Moon are shown for reference
- 🚀 **Exports a `.ninaTargetSet` file** you double-click into NINA's Sequencer — multi-rig plans split automatically into one file per telescope, with filters written exactly as your NINA filter wheel has them
- 📄 **Exports a printable plan** as a plain-text summary or a self-contained HTML report that embeds each target's altitude chart and prints to PDF straight from your browser
- 🧩 **Imports your NINA profile** — pulls in your filter wheel (names, positions and settings; LRGB + narrowband, with a bandwidth prompt) and your configured telescope, showing a preview of exactly what will be added or updated before anything is saved, and never touches whichever filter you currently have selected
- 🛠️ **Saves reusable equipment "rigs" and filter sets** — build a Rig Library of one-click scope + camera + reducer + filter combinations, and a Filter Library of Filter Sets that can mix LRGB and narrowband channels under a single saved filter wheel
- 💾 **Saves and reloads sessions** as JSON, with a prompt on close so an evening's planning is never lost by accident
- 🔴 **Switches between day and night themes** so it's legible outdoors under a red torch and indoors at a desk — in night mode even the DSS sky images turn dim red, so a bright galaxy core never spoils your dark adaptation
- 🌆 **Keeps Bortle class as one control** — change the single header dropdown (it's remembered per site) and every already-planned target's recommended exposure rescales automatically, so a plan never silently goes stale under a different sky

No account, no cloud, no subscription. Your data stays on your machine. Built as a Tkinter desktop app and shipped as native installers — no Python install required on either platform.

## Screenshots

<table>
  <tr>
    <td width="50%">
      <img src="docs/screenshots/explore-single-rig.png" alt="Explore tab analyzing a single rig's framing on a target, with a live DSS preview">
      <p align="center"><sub><b>Explore</b> — search a target, pick your gear, and see the sensor frame drawn to scale on a live DSS image</sub></p>
    </td>
    <td width="50%">
      <img src="docs/screenshots/tonights-plan-cards.png" alt="Tonight's Plan tab showing the live browsing grid alongside the committed plan">
      <p align="center"><sub><b>Tonight's Plan</b> — browse what's up, then frame or one-click add a target to tonight's plan</sub></p>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/screenshots/frame-dialog.png" alt="The Frame dialog: an altitude chart with a hover crosshair above a rotated sensor frame on a DSS image, with a caption showing fit, span and position angle">
      <p align="center"><sub><b>Frame dialog</b> — drag to pan, grab a corner to rotate; the caption shows fit, span and PA, and the chart reads out time and altitude on hover</sub></p>
    </td>
    <td width="50%">
      <img src="docs/screenshots/explore-rig-cards.png" alt="Explore tab legend cards showing span and area framing tiles and the catalog size for each rig">
      <p align="center"><sub><b>Rig cards</b> — span and area tiles show at a glance how big the target sits in each rig's frame</sub></p>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/screenshots/explore-multirig.png" alt="Explore tab comparing three color-coded sensor frames overlaid on one target, with per-rig legend cards">
      <p align="center"><sub><b>Explore</b> — stack color-coded sensor frames from different rigs on one target to pick the best equipment for it</sub></p>
    </td>
    <td width="50%">
      <img src="docs/screenshots/html-export.png" alt="Exported HTML plan report showing per-target details with an embedded altitude chart">
      <p align="center"><sub><b>HTML export</b> — a printable night's-plan report with each target's altitude chart, ready for Print → Save as PDF</sub></p>
    </td>
  </tr>
  <tr>
    <td colspan="2">
      <img src="docs/screenshots/skymap.png" alt="The interactive sky map with collision-free labels, a pinned callout lens listing objects in a crowded region, an open object card, and the rig's sensor frame with the frame composer bar">
      <p align="center"><sub><b>Sky map</b> — collision-free labels, a callout lens for crowded fields, object cards with tonight's altitude curve, and a draggable sensor frame you can send straight to Tonight's Plan</sub></p>
    </td>
  </tr>
</table>

## Why I built this

I kept finding myself on imaging nights doing the same routine — checking Stellarium for what's up, doing sub-exposure math on a napkin, opening Telescopius to check a frame, then hand-typing it all into NINA's Sequencer. So I built the planner I wanted.

If it's useful to you too, [grab the latest release](https://github.com/LightbucketAstro/lightbucket-astro-planner/releases/latest). If something's broken or missing, [open an issue](https://github.com/LightbucketAstro/lightbucket-astro-planner/issues/new) — I read all of them.

---

## Installation

> **A note on code signing.** The builds are **not currently signed** by
> Apple or Microsoft. Both operating systems will warn you the first time you
> run the app. The steps below show you how to bypass those warnings for an
> unsigned build — this is a one-time action per install.

### macOS

**Requirements:** macOS 11 (Big Sur) or later. Apple Silicon only (Apple Intel support coming in a future release).

1. Download **`LightbucketAstroPlanner-2.5.0.dmg`** from the release page.
2. Open the DMG and drag **Lightbucket Astro Planner** into your
   **Applications** folder.
3. The first time you launch it:
   - Open **Applications** in Finder.
   - **Right-click** (or Ctrl-click) **Lightbucket Astro Planner** and choose
     **Open**.
   - When macOS warns that the app is from an unidentified developer, click
     **Open**.
   - *(Alternatively, if macOS blocks it outright: open* **System Settings →
     Privacy & Security**, *scroll down, and click* **Open Anyway** *next to
     the block notice.)*
4. After the first successful launch, you can open the app normally from
   Launchpad or the Dock.

### Windows

**Requirements:** Windows 10 (1909 or later) or Windows 11, 64-bit.

1. Download **`LightbucketAstroPlanner-2.5.0-setup.exe`** from the
   release page.
2. Run the installer. If **Windows Defender SmartScreen** appears:
   - Click **More info**.
   - Click **Run anyway**.
3. Follow the installer prompts. The app installs to
   `%LOCALAPPDATA%\Programs\LightbucketAstroPlanner` by default and adds a
   Start Menu entry.
4. Launch **Lightbucket Astro Planner** from the Start Menu.

---

## First-Run Setup

When you launch the app for the very first time, it has no idea who you are,
where you are, or what gear you own. A guided first-run flow walks you through
the three things it needs before it can plan anything useful.

### 1. Welcome dialog

A welcome dialog appears explaining that the inventory is empty. Dismiss it to
begin — with nothing in your inventory yet, the app also opens straight on
the **Equip** tab, so there's nowhere else to navigate to first. Behind the
scenes, the app is already geolocating you by IP address so your observer
location is roughly correct by the time you reach the Settings tab.

> **macOS tip:** on first launch, the equipment-entry fields can occasionally
> render blank until the window is clicked. If you see empty fields, click
> once inside the tab to wake them up.

### 2. Add your equipment — *Equip* tab

You must add at least:

- **One camera** (pixel size, resolution, read noise, gain — values are
  usually in the manufacturer's data sheet).
- **One telescope** (aperture and focal length — the app computes the
  focal ratio from these).

Optionally, add **reducers / flatteners** and **filters**. These can be
assigned per-target when you plan.

Once you've added a camera and telescope, consider saving them together —
plus a reducer and a filter set — as a named preset in the **Rig Library**
underneath the inventory. That turns four dropdown selections into one click
every time you switch gear later.

### 3. Verify your location — *Settings* tab

Open the **Settings** tab. The **Observer Location** card shows the latitude
and longitude detected from your IP address. If these are off — IP
geolocation sometimes lands on your ISP rather than your home — edit them
manually and click **Save**, or click **📍 Auto-detect** to try again.

Accurate coordinates matter for twilight times, moon altitude, and the
per-target imaging window, so it's worth getting right.

If you observe from more than one place, save each as a **named location
profile**: get the coordinates right, then use the **Location** dropdown's
**☆ Save** to name the site (your first one is created automatically as
*Home*). Switch sites anytime from that dropdown — or from the **⌖ Home ▾** site
name in the header — and use **⚙ Manage** to rename, update, or delete them.
Each site remembers its own Bortle class.
Auto-detect fills the fields and leaves saving to you, so detecting a new
spot never overwrites a saved site.

### 4. (Optional) Import your NINA profile — *Settings* tab

In the **Data Management** card, click **Import NINA Profile** and point the
dialog at your NINA `.profile` file. On Windows the picker opens in
`%LOCALAPPDATA%\NINA\profiles` by default.

The importer reads three things:

- **Your filter wheel** — names sorted into LRGB and narrowband, plus each
  filter's wheel position, focus offset and autofocus / flat settings, so
  exports match NINA exactly. If narrowband
  filters are found, you'll be asked for their **bandwidth in nm** — this
  sharpens the sub-exposure recommendation, since narrower filters suppress
  sky background more.
- **Your telescope** (name, focal length, f-ratio; aperture is derived).
  It's added to — or updated in — your Equip inventory.

Before anything is saved, a preview lists every item with a **NEW**,
**UPDATE**, or **EXISTS** badge so you can confirm exactly what will change.
The import only ever merges filter names into your Filter Library — it never
changes whichever filter you currently have selected, even if the bandwidth
prompt is answered for a different one. Imported filter names are also
written into the NINA export so exported targets slot straight into your
filter wheel.

### 5. (Optional) Tune your analysis preferences — *Settings* tab

The **Analysis Preferences** card exposes:

| Setting                              | Default             | What it does                                                                  |
| ------------------------------------ | ------------------- | ----------------------------------------------------------------------------- |
| **C-constant (sub-exposure factor)** | `10`                | Multiplier in the recommended-sub-length formula. Higher = longer subs.       |
| **Default Bortle class**             | `4 (Rural/Suburban)`| Sets the Bortle class the header's SKY control starts on.                     |
| **Default allocated hours**          | `4.0`               | How many hours each target added to Tonight's Plan is allocated. `0` = use its full dark window. |
| **Minimum altitude**                 | `20°`               | The one altitude floor used everywhere: the 🌙 **Tonight** grid, imaging windows, altitude charts and exports. **⚙ Filters** edits the same value. |

Click **Save Preferences** to persist. The NGC / IC catalog downloads
automatically in the background on first launch; if the download fails, the
app falls back to a built-in catalog of all 110 Messier objects and you can
retry from **Data Management → Re-download**.

### 6. (Optional) Decide about update checking — *Settings* tab

The app is distributed only through GitHub Releases, so it has no installer
that can update itself. Instead, the **Updates** card checks GitHub once a day
for a newer release and tells you if one exists.

| Setting                          | Default | What it does                                                            |
| --------------------------------- | ------- | ----------------------------------------------------------------------- |
| **Check for updates on launch** | On      | Contacts GitHub at most once every 24 hours to compare release versions. |

Nothing is ever downloaded or installed automatically. When a newer version is
found, a dismissible strip appears under the header — **What's new** opens the
release notes, **Download** opens the release page in your browser. You stay in
control of when (and whether) to install.

The check is a single request to GitHub's public releases API. It sends no
personal data and no telemetry; the app version travels in the request's
User-Agent string, as it does for the catalog and image downloads. If you'd
rather it made no network calls at launch, untick the box — the change saves
immediately, no **Save Preferences** click needed.

If you're offline, the check fails silently and the app carries on normally.
**Check now** runs an immediate check and reports what it finds, including
"you're up to date."

You are now ready to plan a session. The app opens on the **Explore** tab —
search a target there to compare it across your gear — or switch straight to
**Tonight's Plan** and search there (try **M42**, **NGC 7000**, or
**IC 1318**) to jump into framing and add it to tonight's list.

---

## Using the App

The app opens on **Explore**, and a compact icon sidebar switches between
four workspaces: **Explore**, **Tonight's Plan**, **Equip**, and
**Settings**. A slim header line stays visible across all of them: your site
(**⌖ Home ▾** — click it to switch sites; each lists its Bortle class and
coordinates) and a single **Bortle-class** control, remembered per site, the planning date (◀ ▶, **↩ Today**),
tonight's Dusk/Dawn (hover for civil and nautical times), the Moon (hover for
its age and an imaging hint), **Night Mode**, and a **⋯** menu with **Open Data
Folder** and **Clear Outside**.

### 🧭 Explore

Explore is where you evaluate a target against your gear before committing to
it — search, frame, and compare, all in one canvas.

Type a target name into the search box — auto-complete works against the
NGC / IC catalog and the bundled common-name map (Orion Nebula → M42 → NGC
1976) — and use the **▽ catalog filter** to limit suggestions to any
combination of NGC, IC, Messier, Caldwell, Sharpless, or Other, each shown
with its live object count. The button gains a dot (▽•) whenever a catalog
is switched off, and your choice is remembered between sessions.

Below the search box, the **Rig Builder** lets you pick a scope, camera, and
(optionally) a reducer and filter, then press **⊕ Analyze**. The rig's
sensor frame is drawn to true angular scale over a DSS image of the target,
centered at position angle 0°. Press Analyze again with different equipment
and each combination stacks up as another color-coded frame (solid, dashed,
and dotted outlines double as a color-blind-safe distinguisher), up to six
rigs side by side. If you've saved a preset in the Rig Library, **Add saved
rig…** applies and analyzes it in a single click.

Each analyzed rig gets a **legend card** in the left rail showing its FOV,
image scale, focal ratio and effective focal length, plus two big-number
**framing tiles** — the numbers that usually settle the "which rig?"
question:

- **Span** — the target's long axis as a percentage of the frame's short
  side. It answers "how big is it in my frame?" and works at any rotation.
  The tile's edge bar matches that rig's frame color on the image.
- **Area** — the catalog ellipse's area as a share of the whole sensor.
  This always reads much lower than span (a target spanning 30% of the
  frame covers only about 7% of its area).

A card that matches one of your saved rigs is titled with the rig's name, with
the scope · camera · reducer · filter on the line beneath. A combination you
haven't saved is tagged **TRIAL** and gets a **☆ Save as rig** chip on its
tile row — name it and the card switches to the saved look. The card for the
equipment Tonight's Plan is currently using carries an **● ON TONIGHT** badge.

Next to the tiles is the catalog size those numbers came from, e.g.
*9.9′ · OpenNGC*, so a surprising figure can be traced to its source —
different catalogs disagree on how big a cluster or nebula is. A rig too
small for the target shows a single red tile with its span (e.g. *412% ·
too big*). The same span and area figures appear in the rig's report on the
right, which also lists the target size. Hover a card to highlight its frame
and dim the others; use the 👁 toggle to hide a frame without losing its
color, ✕ to remove it, or **✕ clear all** to start over.

Grab any frame's corner handle to turn every frame together (hold **Shift**
to snap to 15°); drag anywhere else to pan. Under the image, the same
**rotator tape** as the Frame dialog turns them too; its **Match** chip uses the selected rig's sensor shape to line
the long side up with the target's long axis.

The zoom pill in the image's top-right corner zooms from **0.25×** to 16×
(the scroll wheel works too). Below 1× the picture shrinks onto a dark
margin, a dashed line marks the downloaded image's edge, and the span line
adds the visible field (*view 10.9°*). **⊡** under the zoom readout fits
every visible frame on screen. Zooming keeps the frames on the same stars.
When a frame runs off screen, a pill next to the zoom pill offers the next
step: **⊡ Fit to frames** while it's still on the picture, or **⤢ Load N°
field** once it's past the edge — that downloads a wider image in the
background and zooms out to show all of it, frames unmoved on the sky.

The image is fetched at whatever span your largest analyzed FOV needs — there's
no fixed size cap, so a wide-FOV rig frames correctly instead of clipping at
the edge. A span wide enough to take a while server-side shows an explicit
"Fetching wide field…" status with an elapsed timer, rather than substituting
a small placeholder image that could be mistaken for the final result; a
**Show 5° field instead** option is there if you'd rather not wait. Switching
targets keeps your whole rig stack and re-frames it over the new object, so
you can sweep one set of equipment across a season's worth of candidates.
Offline, the tab falls back to a geometric ellipse preview, with the frames
still drawn to scale and the target outline at its catalog angle. The Frame
dialog does the same, and its frame still rotates and pans without an image.

<a id="sky-map"></a>

#### 🗺️ Sky map

**Show Sky Map** opens a wide-field, interactive map centered on the target
you've loaded in Explore, with the active rig's sensor frame drawn on it at
true size and position angle. Analyze a target first — the button needs
coordinates to center on.

The map opens with the rig card you have selected in Explore, and that rig
becomes Tonight's Plan's active equipment too (a short toast tells you), so a
framing you send back lands on the rig you were looking at. An unsaved
combination is applied as-is and the rig chip reads *Custom…*. Targets already
in your plan keep their own equipment.

**Layers and labels.** The **Layers** panel (top-left) toggles constellation
lines and names, the coordinate grid, the Milky Way, and constellation
boundaries, plus five deep-sky groups — galaxies, bright nebulae, dark
nebulae, clusters, and remnants & planetaries — each with a live count of
how many are in view. Every label on the map is placed in one shared pass so
names never overlap at any zoom; the **Labels** HUD (top-right) sets the
density (**Sparse** / **Balanced** / **Dense**) and turns star names (★) and
deep-sky labels (**DSO**) on or off. Bright stars get proper names when zoomed
out, Bayer/Flamsteed designations as you zoom in. Sharpless, LBN and other
nebulae with no cataloged magnitude are drawn too — along with supernova
remnants — so H II regions and big emission clouds actually show up.
Your Layers, deep-sky group, label and magnitude settings (and **Hide
planned**) are remembered, so the map opens the way you left it.

**Callout lens.** With **◎ Lens** on, hovering the map shows a circle that
lists every object under it in tidy columns beside it, with leader lines back
to each one — the way to read a crowded patch of Milky Way. Click to pin it in
place, **Esc** to release, **L** to switch it on or off.

**Object cards.** Click any object (or a row in a pinned lens) for its card:
tonight's altitude curve with dusk, dawn, your best window and peak; a moon
chip (separation and illumination, color-coded by impact); a fit chip that
tells you whether it **fits one frame**, is **small in frame**, or **needs a
~N×M mosaic** on the current rig; and whether it's in the app's catalog or
would be added as a custom target. **⌖ Frame here** moves your sensor frame
onto it; **＋ Tonight** adds it to Tonight's Plan centered at PA 0° with the
current rig — or shows **✓ In Tonight** if it's already planned on this rig.
Right-click anywhere for a menu: open an object's card, frame an object,
**Frame this spot** (an empty patch of sky), or pin/release the lens.

**Frame composer.** The bar along the bottom turns the map into a framing
tool. Drag inside the sensor frame to move it, drag the knob above its top
edge to rotate it (hold **Shift** to snap to 15°), or type a position angle —
**[** and **]** nudge it by 1°, **Shift** by 10°. A status chip tells you
whether the frame is **on target**, offset from an object (e.g. *⌁ NGC 7000 ·
offset 12′*), or a **custom field**, which is named from its coordinates
(*Field J2058+4420*) — rename it in the name box if you like. **↺** snaps back
to the launched target and angle. The frame is drawn in its rig's color (the
same color as that rig's lane and blocks on the Night Strip) with the rig's name
tagged on its corner. Click the **rig chip** at the left of the bar to switch
rigs: the frame resizes in place, keeping its center, angle and name, and
Tonight's Plan switches to that rig too. An unsaved setup is listed at the top
with **☆ Save as rig…**. **Send framing → Tonight** adds the framing
to Tonight's Plan with the rig shown on the bar, exactly like the Frame
dialog's Confirm: center and PA go straight through to the NINA export, and
re-sending a target that's already planned updates its framing (with an
**Add anyway** option when it would otherwise be a duplicate).

A framing sent from the map behaves like any other plan entry back in the
app: it's pinned under **Recently touched** in Tonight's Plan's browsing grid
(a custom field gets a **FLD** type chip), opening **🖼 Frame** on it shows the
center and rotation you set on the map, and its DSS preview is fetched by
coordinates, so even a custom field gets a real sky image.

**Your plan on the map.** Targets already in Tonight's Plan are labeled with
a green **✓**, and every planned framing — on any rig — is drawn as a dashed
outline at that rig's true size, in its color, tagged *✓ planned · rig name*,
so you can see what's covered and frame neighbors around it. **◌ Hide
planned** on the bar clears those outlines when you want a clean view. The
markers refresh every few seconds while the map is open.

**Solar system.** The Layers panel's *Solar system · tonight* section draws
the planets, the Moon with its phase, and comets and asteroids with
tonight's dotted track and hour ticks (a magnitude limit keeps faint ones
out). Everything is drawn at the middle of tonight's dark. Click a comet for
its card (with **⌖ Frame here** and **＋ Tonight**); frame one and the bar
offers **⦿ comet / ✦ stars**, sent with the framing. Planets and the Moon
have info cards only.

**Navigation and detail.** Drag to pan, scroll or use **− / +** to zoom (the
field width is shown between them and in the status bar), and **Recenter on
target** to snap back. The magnitude slider (bottom-left) sets the faintest
stars shown; its range follows the catalog tier you've installed — the app
bundles a **Lean** tier (stars to mag 6, Messier objects) and can download
**Extended** or **Full** tiers for fainter stars and the full deep-sky list
from **Settings → Sky-map catalog**. The ◐ in the title bar switches the map
between the day and red night themes.

The map renders fully offline from assets bundled with the app and opens in
its own window. On Windows that window uses the Microsoft Edge WebView2
runtime, which ships with essentially all current Windows 10 / 11 systems; if
it isn't available, the map falls back to opening in your default browser, so
the button never dead-ends — though sending framings to Tonight's Plan needs
the map to have been opened from the app. macOS uses the built-in system web
view — nothing extra to install.

Explore itself doesn't add anything to tonight's plan — once you know which
rig you want, switch to **Tonight's Plan** to frame and commit it, or send a
framing straight from the sky map.

### 🌙 Tonight's Plan

This is where a night actually gets built. Across the top, the **Night
Strip** shows the plan as one lane per rig, with the **Plan dock** along its
bottom edge; below it, the live browsing grid on the left and the
**Inspector** for the selected target on the right.

**The browsing grid** shows what's visible tonight by default; the 🌙
**Tonight** / 🔭 **All** toggle drops the altitude gate so you can browse — or
search for — any catalog object regardless of whether it clears the horizon
right now. Its own search box works the same way as Explore's, and
submitting it (or picking a suggestion) jumps straight into framing that
target, whether or not it's in the visible-tonight list. Each card shows a
color-coded object-type chip, a small altitude sparkline, a moon-condition
icon, a capped "peak ##° · HH:MM–HH:MM" readout, and a **visibility pill**
("up now" / "rises HH:MM" / "—").

**Tonight score.** A 0–100 ring at the left of each row (green 80+, amber
55–79, gray below) rates the target for tonight on your active rig. Hover it
for the breakdown: **Dark** (hours above your minimum altitude), **Moon**
(moon-free hours, or its distance and % lit when it's up), **Altitude** (peak
and time) and **Framing** (how big it sits on the sensor, or *too big*). A
narrowband filter set minds the Moon less than LRGB, and switching rigs
rescores straight away. The **Sort** line picks the order: **★ Best tonight**
(highest score first), **Altitude** (highest peak) or **Transit** (earliest
peak); the choice is remembered. Targets you've just touched stay pinned at
the top under **RECENTLY TOUCHED**.

Two icons on each card handle adding it to your plan. **🖼 Frame** opens the
**Frame dialog** — an altitude/moon chart above a draggable, rotatable
sensor-frame preview on a live DSS image. Drag to pan the frame off-center,
grab a corner to rotate it, or use the **rotator tape** under the image: drag
it (hold **Shift** for fine steps), scroll it, use the arrow keys, or type an
angle. The tape reads the position angle in NINA's own convention
(counter-clockwise from north, 0° upright), so the number matches NINA's
framing assistant. An amber mark on the tape shows the angle that lines your
sensor's long side up with the target's long axis (from the catalog), and the
**Match** chip jumps straight to it (for a round target, or one the catalog
gives no angle for, a note says so instead); **0°**, **90°** and **Flip 180°** are one
click too. **−** / **+** (or the scroll wheel) zoom from **0.25×** to 16×,
keeping a dragged frame on the same stars; below 1× the picture sits on a dark
margin with its edge marked. **⊡ Fit** zooms so the whole frame is in view,
however it's rotated or dragged. When the frame runs off screen, a pill in the
image's corner offers **⊡ Fit to frame**, or — once the frame or the view is
past the downloaded picture — **⤢ Load N° field**, which fetches a wider
image in the background and zooms out to show all of it. The caption under
the image reads, e.g., *M52 ✅ fits · 23% span · PA 0.0° · img 1.2°* (plus
*view N°* when zoomed out), and
hovering the altitude chart shows a crosshair with the time and altitude
under the cursor (plus moonrise/moonset when you're over those markers).
**Confirm Framing**
(relabeled **Update Framing** if the target's already in your plan under this
exact rig — scope, camera and reducer — and filter) commits that exact center
and rotation to the export.
**＋ Add to Tonight** skips the dialog entirely, adding the target
immediately at its catalog coordinates with no rotation — useful when you
don't need to fine-tune the framing.

The equipment **rig chip** in the toolbar opens a slide-in **Equipment
drawer** — scope, reducer, camera, and filter dropdowns, plus a **Manage
Rigs** button — so you can swap gear without leaving the tab. Whatever's
selected there is what the next **Frame** or **Add to Tonight** action uses.
The reducer counts as part of the rig: switch from 0.80× to 0.75× and a target
planned at 0.80× shows **＋** again (not ✓). Adding it then *moves* its plan
entry to the new reducer — same place, hours, start time and framing, with the
sub-exposures recalculated — since a scope and camera shoot through one
reducer at a time; **Undo** puts it back.

**The Night Strip** (collapsible) shows the night as **one lane per rig**
(scope, camera and reducer — the same scope and camera at 0.80× and 0.75×
are two lanes). Each lane is titled with the saved rig's name, with scope ·
camera · reducer under it. Each target is a block on its rig's lane —
all its filters together. An amber **▼ cap** on a block marks its target's
peak (transit, highest in the sky), and the block's time line reads *peak
22:42*; a hollow cap in the same row shows a peak that falls outside the
booked time. Hover a block for its peak time and altitude, window and booked
time. A camera can only
shoot one target at a time, so blocks that overlap stack inside the lane
with a red outline and a hatched strip under the clash, and the lane's pill
reads *4 targets overlap* (or *runs past window*, or *OK · 1.1h free*). Above the
lanes, a sky band shows astronomical dark, when the Moon is up, and the
moon-free stretch, and a **CLOUD** row shows the hour-by-hour cloud forecast
for that night (dark cells clear, light gray overcast) with the clearest
stretch in the dark labeled, e.g. *clear 23:00–03:00*. Hover an hour for its
cloud cover by layer (*01:00 · 8% cloud (low 2 · mid 0 · high 6)*). The
forecast comes from [Open-Meteo](https://open-meteo.com/) (no account
needed), covers up to 16 days ahead, and is refreshed hourly; offline, the
row says so. Changing the date or the site redraws the whole strip for that
night. Drag a block to change its start; it stays inside that
target's window. Click a block to open it in the Inspector; a small **✕** on
the selected block's corner takes it off tonight's plan (**Undo** puts it
back), and it stays pinned at the top of the search list with **＋**, ready
to drag back.

**Comets, asteroids and planets.** Comets and bright asteroids appear in
the search list with a violet ring, a *comet* / *asteroid* tag and their
motion (″/min), and are scored like any target (**⚙ Filters** has Comets and
Asteroids switches). Colored dots on the **Sort** line show tonight's planets
and the Moon — click one for magnitude, size, % lit, rise, peak and set;
they're for reference only. Framing a comet, the Frame dialog draws the
comet (coma, tail away from the Sun), tonight's track with hour ticks and a
time scrubber, and lets the frame **⦿ follow the comet** (default) or
**✦ hold the star field**. On the Night Strip a comet's block shows a drift
streak and a *trails* badge when a sub would smear; the Inspector adds its
motion, a TRAIL column, **☄ Cap subs at N s**, an editable coma size, and a
**☄ NINA** line saying how NINA will follow it (with a **change** link).

**Drag to schedule.** Press a search-list row (anywhere but its icons) and
drag it onto a lane. While you drag, the target's window shows as an amber
line, the lane's free gaps glow, and a dashed ghost block snaps into the gap
under the pointer, with a note such as *→ Quattro300 · fills the 2.8h gap*.
Drop it and the target is added on **that lane's rig** (scope, camera,
reducer and filter set), starting on a 5-minute step and sized to the gap or
your default hours, whichever is shorter, so it never overlaps a block. Hold
**Shift** to keep the full default hours wherever you point. Let go off the
strip and nothing is added. When the active rig has no lane yet, a dashed
**＋ New lane** row appears under the lanes; drop there to start one.
Dragging a planned target onto another reducer's lane moves it there.

If the rig chips show **Custom…** (a scope, camera or reducer combination
that isn't a saved rig), the new lane is marked **TRIAL** with a **☆ Save as
rig** chip; save it and the lane takes the new rig's name.

**Gap picks.** Every free gap of 45 minutes or more in the dark offers up to
three dashed **＋ NAME · score** chips — the best unplanned targets for that
gap, scored on that lane's rig. Hover for the breakdown, click to add it
sized to the gap. **＋ Gap picks** on the strip toolbar turns them off and
on.

**The Inspector** shows the selected target and its rig, a **sky strip** — a
DSS cutout with that block's sensor frame at its saved angle and the target's
outline at its catalog angle (a drawn view when you're offline, red in night
mode) — then a readout (PA, span, image scale, field), the booked time, window
and peak, a **Moon line** (*🌑 moon-free 3.1 h of 7.9 h · Moon 58° away, 96%
lit*, or *moon-free all night*), and the **acquisition table**: one row per filter. Type a new
**Sub (s)** or **Hours** and **Subs** and **Integ** follow straight away (subs =
hours ÷ sub-exposure, rounded down), and the target's total integration
shows on the ACQUISITION line. When the value you just typed differs from the
other filters in the set, the button row asks *1.50 h on the other 2?* —
**Match** copies it (each filter keeps its own sub-exposure when you match
hours, and its own hours when you match sub-exposures), ✕ leaves them. In a
set that mixes LRGB and narrowband filters, the offer stays within the type
you edited (*… on the other 2 narrowband?*).
Edits show as **● unsaved** until you press **Update plan** (or Enter); Esc
discards them, and **Undo** reverses an update. **⌖ Frame** makes the
block's rig the active one and opens the Frame dialog (**Update Framing**);
**🗑 Remove** takes the target off tonight's plan — **Undo** puts it back.
A long filter list scrolls (the column headings stay put, and Tab brings the
next row into view), so the sky strip always stays on screen.

Switch the rig chips to a different scope, camera or reducer and the
Inspector clears to **⚙ Rig changed**, listing **On this rig tonight** — every
block already on the new rig with its booked time, one click each to inspect
— plus a hint when a target sits on the same scope and camera at another
reducer. ⌖ Frame and a filter-set-only change don't clear it, and unsaved
edits wait for **Update plan** or Esc first.

**Auto-schedule all rigs** packs each lane for you: targets are taken in the
**Order by** choice (*Transit*, *Sets first* or *Plan order*), each goes in
the earliest free time inside its own window, and if there's slack every
block slides toward its transit. You see a preview first, with dashed blocks
at the new times, then **Apply** or **Cancel**. Anything that won't fit is
listed in a **Won't fit** tray: **Shorten** it to the free time left in its
window, or **Remove** it from tonight (the row turns into a calm ✓ with a **Change** button). A row you leave alone stays where it was when you Apply; **Cancel** drops the whole preview. After an Apply or a drag, the plan re-sorts by start time (each target's
filters stay together), so the Report and the NINA export run in the order you'll shoot. **Undo** reverses
an Apply or a drag, order included; it won't undo past a later change to the plan (a target
added, removed or edited), so it can't lose your work.

**The Plan dock** along the bottom of the Night Strip shows the plan's totals
(allocated hours, integration, subs) and holds every plan action: **💾 Save**
(Ctrl+S, ⌘S on Mac) and **📂 Load** (Ctrl+O / ⌘O) session files, **📄 Report**,
**🔭 Send to NINA**, and **✕ Clear**.

- **Report** — saves the night's plan as a readable report. Pick the
  format in the Save dialog's file-type list: a plain-text summary you can
  paste into a notes app, or a self-contained HTML page that embeds each
  target's altitude chart and prints straight to PDF from any browser
  (**Print → Save as PDF**).
- **Send to NINA** — writes a `.ninaTargetSet` file you can open directly
  in NINA's Sequencer. If your plan spans multiple telescopes, the app
  detects this and writes one file per scope into a folder you choose. Each
  target carries J2000 coordinates — the framed center if you moved the FOV
  box, otherwise the catalog position — the FOV rotation as NINA's position
  angle, and your filters exactly as NINA has them (after **Import NINA
  Profile**) so sequences drop in already framed and matched to your
  filter wheel.
- **Comets and asteroids in NINA** — a fast mover is either **re-aimed in
  legs** (consecutive targets along its path; works in any NINA) or, with
  NINA's **Orbitals** plugin, written to `<name>_orbitals.json` beside the
  target set for the Advanced Sequencer, where Orbitals tracks it with your
  guider or your mount. The first export with a fast comet asks which you
  use; **Settings → Solar system** changes it.

Plans are saved as JSON session files in a `sessions` subfolder. When you
close the app with entries still in the plan, you're prompted to save first.

### 🔭 Equip

Equipment inventory, plus two library panels for reusable presets:

- **Camera / Telescope / Reducer inventory** — add, edit, and delete the
  individual pieces of gear that populate every equipment dropdown in the
  app.
- **Rig Library** — save a scope + camera + reducer + filter-set combination
  as a named preset (`+` add, `✎` edit, `✕` delete). Double-click a rig in
  the list to apply it to the active equipment chips instantly. This is the
  same underlying data the toolbar's **Manage Rigs** dialog edits.
- **Filter Library** — manage **Filter Sets** rather than individual
  filters: a set is what's actually loaded in your filter wheel, and it can
  mix LRGB and narrowband channels. Adding or editing a narrowband set fills
  in Hα / S2 / O3 slots plus a single **shared bandwidth** for the whole set
  — narrower filters suppress sky background more, which sharpens the
  sub-exposure recommendation. A mixed set fans "Add to Tonight" out into one
  plan row per filter, each with its own exposure; a pure-LRGB set uses the
  flat broadband factor instead.

### ⚙ Settings

Observer location — including named **location profiles** for multiple
observing sites, with ☆ to save the current coordinates and ⚙ to rename,
update, or delete saved sites — analysis preferences, data management
(NINA profile import, NGC / IC catalog re-download, DSS image cache clear),
the **Sky-map catalog**, **Updates**, and the ☄ **Solar system** card —
how old the comet and asteroid orbits are (**⟳ Refresh now**), whether
comets and asteroids show in the search list, and how NINA follows them
(re-aim in legs, Orbitals · guider, or Orbitals · mount). Comet orbits come
from the Minor Planet Center and asteroid orbits from JPL; a snapshot ships
with the app and refreshes quietly once a week when online.

The **Sky-map catalog** card picks how much detail the sky map loads:

| Tier         | Contents                         | Size          |
| ------------ | -------------------------------- | ------------- |
| **Lean**     | Stars to mag 6, Messier objects  | Bundled       |
| **Extended** | Stars to mag 8, deep-sky to mag 6| ~7 MB download|
| **Full**     | Stars to mag 14, deep-sky to mag 14 | ~19 MB download |

Each tier downloads once, with a progress bar, and is then selectable offline.

Bortle class is the single **SKY:** control in the header, next to the
twilight readout, and it's saved with the active site: switch sites and it
switches too (Settings shows the same control beside the Location picker).
Changing it immediately
re-runs analysis wherever it matters, including rescaling the exposure time
and sub-count on every target already sitting in tonight's plan, so a plan
built under one sky never silently goes stale under another.

The **Updates** card holds the *Check for updates on launch* toggle and a
**Check now** button that runs an immediate check and reports the result.
See the [First-Run Setup](#first-run-setup) section for details on each field.

---

## Where Your Data Lives

All user data — equipment inventory, preferences, the NGC catalog, and
saved sessions — is kept in a single folder outside the app bundle, so
uninstalling or upgrading the app never touches your library.

| Platform | Location                                              |
| -------- | ----------------------------------------------------- |
| macOS    | `~/LightbucketAstroPlanner/`                          |
| Windows  | `%LOCALAPPDATA%\LightbucketAstroPlanner\`             |

Inside that folder you'll find:

- `astro_gear.json` — equipment, preferences, last session state, and your
  Rig Library and Filter Sets
- `astro_gear.json.bak` — a copy of `astro_gear.json` as it was when the app
  last started. If the main file is ever unreadable the app loads this copy,
  keeps the damaged file as `astro_gear.corrupt-<date>.json`, and tells you.
- `ngc_catalog.csv` — downloaded NGC / IC catalog
- `ngc_addendum.csv` — extra non-NGC/IC objects (downloaded alongside the main catalog)
- `sessions/` — saved `.json` session plans
- `skymap_catalog/` — Extended / Full sky-map catalog tiers, if you've
  downloaded them
- `solar_system/` — downloaded comet and asteroid orbits (`comets.txt`,
  `asteroids.json`, `meta.json`); the app falls back to its bundled snapshot
- `crash.log` — written only when something goes wrong (a toast tells you,
  once per session); it rolls over to `crash.log.1` past 512 KB. Useful for
  bug reports
- `skymap.log` — a short trail of sky-map events (opens, catalog loads,
  framings sent to the plan); useful for sky-map bug reports

To fully reset the app, quit it and delete the folder above. It will be
re-created on next launch.

---

## Upgrading From an Earlier Version

Upgrading is safe: install the new build over the top of the old one. All
your data — equipment, sessions, preferences, and catalog — lives outside
the app in your data folder (see [Where Your Data Lives](#where-your-data-lives))
and is never touched by an install.

Two notes on the new catalogs:

- **Sharpless arrives automatically.** It ships inside the app, so it's
  available the first time the new version launches. No action needed.
- **Messier and Caldwell need a one-time catalog refresh.** These are merged
  into the NGC/IC data when the catalog is downloaded, so your existing
  catalog file won't include them yet. Open **Settings → Data Management**
  and click **Re-download** next to *NGC/IC catalog*. This also pulls in a
  few non-NGC/IC objects (e.g. the Double Cluster) and refreshes the Messier
  cross-references.

  > **Do this while connected to the internet.** If the re-download runs
  > offline it falls back to a built-in 110-object Messier list until you
  > retry online.

After the refresh, the status line under *NGC/IC catalog* shows a per-catalog
breakdown (NGC · IC · Messier · Caldwell · Sharpless counts) — a quick way to
confirm everything loaded.

Nothing needs migrating for NINA: any filter names you imported previously
still work. To pick up the new telescope-import and bandwidth features, just
re-run **Import NINA Profile**.

New in 1.1.0, the **Sky Map** needs nothing migrated — it's available as soon
as you've installed the update and analyzed a target. On Windows, if the
embedded window can't start, the map opens in your default browser instead.

New in 1.1.1, nothing needs migrating either:

- **Your location becomes a profile automatically.** On first launch the
  update folds your existing coordinates into a named *Home* profile, so
  nothing changes until you add more sites. Save extra dark-site profiles from
  **Settings → Observer Location**.
- **FOV framing now reaches NINA.** Panning or rotating the framing box on the
  Planner is carried into the `.ninaTargetSet` as the target center and
  position angle (J2000) — no setup required.
- **Mono filters export correctly.** Filter names for mono LRGB/narrowband
  sequences now match NINA's target-set format, so they slot straight into the
  filter wheel on import. Re-export any older plans to pick this up.
- **Visible Tonight gained a Rise column and sortable headers.** No migration
  needed — open the dialog and click a header to sort.

New in 1.1.2, nothing needs migrating:

- **Plans export to HTML, not just text.** The **Export Session** button now
  offers a self-contained HTML report alongside the plain-text one — choose
  the format from the Save dialog's file-type list. The HTML page embeds a
  per-target altitude chart (dark window, the night's altitude track, moon
  rise/set, and your imaging window) and is styled to print cleanly, so
  **Print → Save as PDF** in any browser produces a PDF with no extra tools.
- **FOV rotation matches NINA.** The framing box's rotation readout now shows
  the sky position angle in NINA's convention — counter-clockwise from north,
  0° with the frame upright — so the number on the preview matches NINA's
  framing assistant, and the same value is written to the `.ninaTargetSet`.
  Earlier builds used an internal screen angle that ran the opposite way; if a
  plan's exact rotation matters, re-export it to pick up the corrected angle.

New in 1.2.0, nothing needs migrating:

- **The Explore tab arrives ready to use.** It reads the cameras, telescopes,
  and saved rig presets you already have — open the new 🧭 sidebar entry,
  search a target, and start stacking sensor frames.
- **A 0.75× reducer joins the reduction dropdown** on both the Planner and
  Explore tabs. Sessions saved with it restore correctly on relaunch.

New in 1.2.1, nothing needs migrating:

- **Minor fix to Explore panel image update routine.** Images now refresh
  correctly when changing to a different object with the same FOV.

New in 1.2.2, nothing needs migrating:

- **The app now tells you when a new version is out.** On launch it checks
  GitHub at most once a day and, if a newer release exists, shows a dismissible
  strip under the header with **What's new** and **Download**. Nothing is
  downloaded or installed automatically — the buttons just open the release
  notes and the release page. Turn the whole thing off under
  **Settings → Updates**, or run a check on demand with **Check now**.

New in 2.0.0:

- **The sidebar is down to four tabs.** **Explore**, **Tonight's Plan**,
  **Equip**, and **Settings** — the old Planner and Targets tabs are
  retired. Searching, framing, and adding a target to your plan now all
  happen on Tonight's Plan; comparing gear on a target happens on Explore,
  which is also the tab the app opens on. See [Using the App](#using-the-app)
  for the full tour of both.
- **Tonight's Plan is now the single hub for building your night.** Its left
  pane is a live, searchable grid of what's visible tonight — toggle 🌙
  Tonight / 🔭 All to browse the whole catalog regardless of altitude — and
  each card shows an altitude sparkline, a moon-condition icon, and a
  visibility pill ("up now" / "rises HH:MM"). Click 🖼 to open the Frame
  dialog, or ＋ to add a target straight to plan with no dialog at all.
- **A dedicated Frame dialog replaces inline framing.** Opening 🖼 on any
  target pops up its altitude/moon chart above a drag-and-rotate FOV
  preview, with **Confirm Framing** (or **Update Framing**, if it's already
  in your plan under this exact rig). Confirming commits the framed center
  and rotation straight to the plan.
- **An Equipment drawer slides in from the toolbar's rig chip** on Tonight's
  Plan — swap scope, reducer, camera, or filter without losing your place,
  and jump to Manage Rigs from the same panel.
- **Bortle class is now one control, not several.** It lives once, in the
  header, next to the twilight readout — no more separate Bortle dropdowns
  in the equipment drawer or Explore's rig builder. Changing it immediately
  re-runs analysis everywhere it matters, including rescaling the exposure
  time and sub-count on every target already sitting in tonight's plan.
- **Rig Library.** Save a scope + camera + reducer + filter-set combination
  as a named, one-click preset on the Equip tab, or apply one straight from
  Explore's **Add saved rig…** picker.
- **Filter Library and Filter Sets.** Filters are now grouped into named
  Filter Sets instead of managed one at a time, and a set can mix LRGB and
  narrowband channels under one saved filter wheel. Every narrowband member
  of a set shares one bandwidth value, so editing it updates the whole set
  at once. "Add to Tonight" with a mixed set fans out to one plan row per
  member filter, each with its own exposure; a pure-LRGB set uses the flat
  broadband factor instead. **On first launch, your existing filters are
  folded into a starter Filter Set automatically — nothing to re-enter.**
- **Plan cards drag-to-reorder.** Grab a card's ⠿ grip handle to reorder
  tonight's plan directly — the existing ↑ / ↓ / ★ Order by Transit controls
  are all still there too.
- **Wide-field previews no longer clip — or stall.** A rig with a large
  sensor FOV (say, 6° × 4°) used to get its DSS preview clipped at a hard 5°
  cap; that cap is gone. Fetching a genuinely wide field can take a while
  server-side, so instead of guessing or hanging, the preview now shows an
  explicit "Fetching wide field…" status with an elapsed timer, rather than
  silently substituting a small placeholder image that could be mistaken for
  the final result — a **Show 5° field instead** option is there if you'd
  rather not wait. Applies to both the Frame dialog and the Explore tab.
- **Switching gear always shows the right preview now.** Fixed a bug where
  moving from a wide-FOV rig to a narrower one on the same target could
  leave the old, wider image stuck on screen indefinitely — it looked like
  the fetch had hung, but it had actually completed; a stale internal guard
  was refusing to display the new, correct image just because it was
  smaller than the one already showing.
- **Importing a NINA profile no longer touches your active filter.** It
  still merges filter names into your Filter Library and updates your
  telescope, but it no longer silently reassigns whichever filter you
  currently have selected to a leftover bandwidth value from the import.
- **Changing the header's Planning Date now always refreshes what you're
  browsing.** A date change used to update twilight and moon times but leave
  the browsing grid's peak-altitude values stale until something else forced
  a refresh.
- **First run is a little smarter.** If your equipment inventory is empty,
  the app now opens straight on the Equip tab instead of Explore, so
  there's nothing to search or compare against yet.
- **Re-adding a target under a different rig is tracked correctly.**
  Tonight's Plan now recognizes "already added" per target *and*
  scope/camera/filter combination, not just by target — so a card correctly
  shows ＋ again if you want to add the same object under a second setup.
- **Tonight's Plan's action toolbar no longer shrinks when the plan is
  empty.** Clearing every target used to squeeze the Export / NINA / reorder
  buttons down to a sliver — icons and labels included — until something was
  added back and the layout recovered.
- **Loading a session now pins its targets to the top of the browsing grid.**
  Previously only manually-added targets got this treatment; targets
  restored from a saved session were left to fall wherever the grid's normal
  sort happened to place them.
- **Framing now survives a session reload properly.** The saved pan and
  rotation were always written correctly to the session file and to NINA
  exports — but re-opening the Frame dialog on an already-framed target
  right after loading a session used to show the preview reset to centered
  and unrotated instead of your saved framing, and clicking **Update
  Framing** from that view would have overwritten the good saved data with
  the reset values. Reopening Frame now restores the saved pan and rotation
  correctly.

Nothing about your saved data needs migrating by hand for any of the above —
sessions, gear, rigs, and filter sets all upgrade automatically the first
time you launch 2.0.0.

New in 2.1.0, nothing needs migrating:

- **Explore's rig cards show framing at a glance.** Each card now has
  big-number **span** and **area** tiles instead of a single "fills N%"
  line, plus the catalog size behind them (see [Explore](#-explore)). The
  old figure was area-based, which made compact targets look tiny — M52 on
  a 0.72° frame read "fills 4%" while actually spanning 23% of the frame.
- **The Frame dialog's caption shows the span too**, and labels the
  position angle (*PA 0.0°*) so it isn't mistaken for another measurement.
- **The Frame dialog's altitude chart responds to the mouse** — hover for
  a crosshair with the time and altitude under the cursor.
- **Night mode dims the sky images.** The DSS pictures in Explore and the
  Frame dialog turn dim red in night mode instead of staying full brightness.
- **Fixes:** the browsing grid on Tonight's Plan no longer reverts to day
  colors when you switch back to that tab in night mode; a high-peaking
  target's "▲ peak @ time" label no longer collides with the chart title;
  objects whose catalog lists only one dimension (like M52) no longer draw as
  a flat line in the offline framing preview.
- **The sky map became a planning tool, not just a viewer.** Click any
  object for a card with tonight's altitude curve, moon and rig-fit chips,
  and one-click **＋ Tonight**; drag and rotate your sensor frame on the map
  and **Send framing → Tonight** to add it (center and PA carry through to
  NINA); planned targets show a ✓ and a ghost of their framing. A **callout
  lens** reads crowded regions, all labels are now collision-free with a
  **Sparse / Balanced / Dense** setting, the Layers panel can show or hide
  each deep-sky group with live counts, and Sharpless / LBN nebulae with no
  cataloged magnitude — about 900 of the bright-nebula catalog, plus the
  supernova remnants, which were silently skipped before — are finally drawn.
  See [Sky map](#sky-map).
- **Framings from the sky map carry through.** They're pinned in Tonight's
  Plan's grid, reopen in the Frame dialog with the map's center and
  rotation, and custom fields get a proper DSS preview.
- **The sky map opens reliably on Windows.** It no longer comes up with no
  stars or deep-sky objects on the first open: Windows was refusing some of
  the map's simultaneous catalog requests, and the map was sometimes built
  before its window had finished sizing. Catalog files that fail to load are
  now retried instead of silently leaving a layer blank, and the map writes a
  short `skymap.log` in your data folder to help diagnose anything that's
  still off.
- **The sky map knows which rig you're framing with.** It opens with the rig
  card selected in Explore and makes it Tonight's Plan's equipment; the frame
  is drawn in the rig's color with its name on it; the bar's rig chip
  switches rigs in place; and planned framings from every rig are drawn at
  their own size and labeled, with a **Hide planned** toggle. Previously a
  framing planned on one rig showed as an unlabeled outline that looked like
  the live frame after switching rigs.
- **The sky map remembers your settings.** Layers, deep-sky groups, label
  density and toggles, the magnitude slider and Hide planned now stick
  between opens instead of resetting every time.
- **Explore's rig cards show your rig names.** Saved rigs are titled by
  name, unsaved combinations are tagged **TRIAL** with a **☆ Save as rig**
  chip, and the card Tonight's Plan is using is marked **● ON TONIGHT**.
  **Add saved rig…** now carries the rig's filter as well.
- **One setting retired.** *Auto-update analysis on equipment change* is
  gone from **Settings** — it only affected the old Planner tab, which no
  longer exists, so it had no effect.

New in 2.1.1, nothing needs migrating (a backup of your equipment file,
`astro_gear.json.bak`, is created automatically the first time you change
anything):

- **Faster Plan tab.** The catalog scan is about 4× faster, and its result is
  kept: switching tabs, day/night mode, or removing a target no longer
  rescans the whole catalog — only changing the date, site or filters does,
  or pressing Rescan. The browsing grid's rows build about 5× faster.
- **Cleaner catalog.** About 660 duplicate or non-existent catalog entries
  are gone. A duplicate name now finds the real object (searching NGC 2244
  opens NGC 2239's entry instead of an empty "Other"). Cataloged stars show
  as STAR and stellar associations as AST instead of "Other". Messier numbers
  come from the catalog itself, so they're there even if the extra
  cross-reference site was down when you downloaded it. No re-download is
  needed.
- **Calmer startup screen.** The Explore welcome animation pauses while
  you're on another tab, and in night mode it's a still, dim-red mark.
- **Everything uses astronomical darkness.** Imaging windows, the dark band
  on every chart, the Gantt timeline and the header's Dusk/Dawn now all use
  the sun at −18°. Before, the header showed astronomical twilight while the
  windows used nautical (−12°), so windows started about 30 minutes earlier
  than the header's Dusk.
- **Times are right for any planning date.** After you stepped the date with
  ◀ / ▶, transit times were off by your UTC offset (M31 showed 04:40 instead
  of 00:38 in Ohio), and observers east of Greenwich lost about 3 hours of
  evening. Dates on the other side of a daylight-saving change were also an
  hour off. All fixed.
- **One minimum altitude.** **⚙ Filters** and **Settings** now edit the same
  value, and every window, chart and export uses it.
- **Your equipment file is protected.** Saves are atomic, a backup is kept,
  and an unreadable file is recovered from the backup instead of being
  silently replaced with empty equipment.
- **More fixes:** the Gantt no longer shrinks a plan's hours when its bar runs
  past the window (the overflow is drawn and flagged instead) and shows every
  rig, not just the first 8; canceling "save first" when loading a session
  keeps your plan; a damaged session file can't half-load; renaming a Filter
  Set, camera or telescope updates the rigs and plan rows that use it;
  equipment needs a name and sensible values; a filter change during a scan
  is no longer lost; the first-run catalog download and location auto-detect
  no longer freeze the window; Messier names no longer depend on the SEDS
  website; the moon hint says "Full in N days" while the moon is waxing; and
  the mouse wheel over the browsing grid scrolls the grid (it used to scroll
  Tonight's Plan instead).
- **Downloads are security-checked.** Every internet connection (catalog,
  sky images, update check, location lookup) now verifies the server's
  certificate. Before, checking was switched off, so on shared Wi-Fi a fake
  server could have posed as the update check. The catalog and sky images
  still download on networks that block the check; the update check never
  skips it.
- **One color per filter and per object type.** The Filter Library's
  member list now uses the same filter colors as the plan cards (Ha is
  violet in both), and the search suggestions use the same object-type
  colors as the grid's type chips.

New in 2.2.0, nothing needs migrating — your equipment, sessions and plans
carry over as they are:

- **The schedule timeline is now Rig Lanes.** One lane per rig (scope +
  camera), each target one block with all its filters. A camera can only
  shoot one target at a time, so double-bookings stack in the lane with a
  red outline and a hatched strip, and the lane says how many targets
  overlap; otherwise it shows how much of the night is free. A sky band
  above the lanes shows astronomical dark, when the Moon is up and the
  moon-free stretch. See [Tonight's Plan](#-tonights-plan).
- **Auto-schedule all rigs.** Packs every rig's night — ordered by transit,
  by which target sets first, or by your plan order — keeping each target
  inside its own window and sliding it toward its transit when there's
  room. You see the new times first and choose **Apply** or **Cancel**. A
  **Won't fit** tray offers to shorten a target to the time left or remove
  it from tonight. **Undo** reverses an Apply or a drag.
- **Peak markers.** An amber cap on each block marks when its target is
  highest in the sky, and hovering a block shows its peak time and
  altitude, window and booked time.
- **The plan list follows the schedule.** After an Apply or a drag, the
  plan cards — and the NINA export — run in start-time order.
- **Rotator tape for the position angle**, in the Frame dialog and in
  Explore: drag, scroll, use the arrow keys or type an angle. **Match**
  lines your sensor's long side up with the target's long axis from the
  catalog (it works with the built-in offline catalog too, for the
  elongated Messier galaxies). In Explore you can now also grab a frame's
  corner to rotate every frame together.
- **Framing works offline.** Without internet, the Frame dialog's frame
  still turns, pans and zooms, and both tabs draw the target at its
  catalog angle instead of always level, in night mode too.

New in 2.3.0, nothing needs migrating — your equipment, sessions and plans
carry over as they are:

- **Night Strip layout for Tonight's Plan.** The Rig Lanes move to the top of
  the tab, with a **Plan dock** for totals, Save, Load, Report, Send to NINA
  and Clear (Ctrl/⌘ S and O). The plan card list is replaced by the
  **Inspector**: click a block to see its sky strip and framing, type new
  sub-exposures and hours (subs follow, with an offer to match the other
  filters of the same type), frame it, or remove it. Switching to another
  rig clears it and lists what's already planned on the new rig.
  The ↑ / ↓ and ★ Order by Transit buttons are gone — the lanes and
  **Auto-schedule → Order by Transit** do that job.
- **Slimmer header.** Everything it showed is still there on one line;
  Open Data Folder and Clear Outside are in the **⋯** menu, which now
  follows night mode and stays open on macOS.
- **Zoom out, Fit and wider fields** in the Frame dialog and Explore: zoom
  down to 0.25× with the image edge marked, **⊡ Fit** the whole frame in
  view, and **⤢ Load N° field** when a frame runs past the picture. Zooming
  now keeps a dragged frame on the same stars (before, it could slide, and
  Update Framing then saved a slightly different center — re-frame any
  target where that matters).
- **The reducer is part of the rig.** After switching reducers, a target
  planned at the old one shows ＋, and adding it moves the plan entry to the
  new reducer.
- **Fixes:** ⌖ Frame in the Inspector selects the block's saved rig instead
  of "Custom…" (color-camera rigs, and reducers like 0.75×); "Session loaded
  with N targets" counts targets, not filter rows; a sky-map label no longer
  borrows another object's common name; and the app uses US spelling
  throughout.

New in 2.4.0, nothing needs migrating — your equipment, sessions and plans
carry over as they are:

- **Tonight score.** Every search-list row gets a 0–100 ring for tonight on
  your active rig (dark hours, Moon, peak altitude, framing — hover for the
  breakdown), and a new **Sort** line: ★ **Best tonight**, Altitude or
  Transit.
- **Drag to schedule.** Drag a target from the search list into a free gap on
  a rig's lane; it's sized to fit and added on that lane's rig. Drop below
  the lanes to start a lane for the active rig — an unsaved rig gets a
  **TRIAL** lane with **☆ Save as rig**. **Gap picks** suggest the best
  targets for each free gap, one click to add.
- **✕ on a block** removes it from tonight; it stays pinned in the search
  list with ＋ so you can drag it back.
- **The reducer makes a separate lane.** The same scope and camera at two
  reducers are two lanes; lanes show the saved rig's name.
- **Cloud forecast** on the Night Strip: a CLOUD row with the night's
  hour-by-hour cloud cover and the clearest dark stretch.
- **Moon-free hours** for the selected target in the Inspector.
- **Bortle per site**, and a site switcher on the header's site name.
- **crash.log** now catches every error, including ones in background jobs,
  and a toast tells you when one's been saved.
- **Fixes:** changing the date or site now redraws the Night Strip for that
  night; the sky band's labels no longer print over each other.

New in 2.5.0, nothing needs migrating — your equipment, sessions and plans
carry over as they are. To get the new filter export, re-run **Import NINA
Profile** once (see below).

- **Comets and bright asteroids are full targets.** They're in the search
  list with a violet ring, a *comet* / *asteroid* tag and their motion
  (″/min), scored for tonight like everything else, and **Filters** has
  Comets and Asteroids switches. Drag one onto a lane, take it as a gap
  pick, frame it, inspect it and send it to NINA.
- **Planets and the Moon at a glance.** Colored dots on the search list's
  Sort line show tonight's planets and the Moon; click one for magnitude,
  size, % lit, rise, peak and set. They're for reference — planetary imaging
  sessions come in a later version.
- **Framing a comet.** The Frame dialog draws the comet itself (DSS plates
  are old), with its coma and its tail away from the Sun, tonight's dotted
  track with hour ticks, and a time scrubber. Choose whether the frame
  **⦿ follows the comet** (the default) or **✦ holds the star field** while
  the comet drifts through.
- **Night Strip and Inspector know it moves.** A comet's block gets a ☄, a
  drift streak and a *trails* badge when a sub would smear; the Inspector
  shows its motion, a TRAIL column per filter, **☄ Cap subs at N s**, an
  editable coma size, and how NINA will follow it.
- **Comets in NINA, two ways.** Without plugins, a fast comet is **re-aimed
  in legs**: the export splits its block into consecutive targets, each
  aimed at the comet's position at that point. With NINA's **Orbitals**
  plugin, comets and asteroids go into an advanced-sequence file beside the
  target set (`<name>_orbitals.json`) and Orbitals tracks them — with your
  **guider** (PHD2 shift rate) or your **mount** (custom tracking rate, e.g.
  PlaneWave on PWI4). The first export with a fast comet asks which you
  use; change it any time in **Settings → Solar system**. EQMOD users with
  mount tracking: set *Quirks mode* to EQMOD in the Orbitals plugin options.
- **Filters exported exactly as NINA has them.** **Import NINA Profile** now
  keeps your whole filter wheel — names, positions, focus offsets,
  autofocus and flat settings — and both export files write each filter
  the way NINA saves it. A plan using short names (L, R, G, B…) exports with
  your wheel's names (Lum, Red, Grn, Blu…).
- **The sky map shows the solar system.** A *Solar system · tonight* section
  in Layers draws the planets, the Moon with its phase, and comets and
  asteroids with tonight's tracks; click one for its card, frame a comet
  (with the same comet / stars choice) and send it to Tonight.
- **The report lists a comet's path** — its position at the start, middle
  and end of its block, with drift and how NINA follows it.
- **Orbit data, online and off.** Comet orbits come from the Minor Planet
  Center (minorplanetcenter.net) and bright-asteroid orbits from JPL
  (ssd-api.jpl.nasa.gov). A snapshot ships with the app, so it works
  offline; when online it refreshes quietly once a week. **Settings → Solar
  system** shows how old the orbits are and has **⟳ Refresh now**.
- **Fixes:** the Moon's % lit now matches planetariums, and "tonight" rolls
  over at sunrise instead of noon in live mode; typing in the narrowband
  bandwidth box after picking a NINA profile works on Windows.

New in 2.5.1, nothing needs migrating — your equipment, sessions and plans
carry over as they are.
- **Only one change** - Tonight's plan search results are now sortable by
  rise time.
  
---

## Reporting Bugs

If something breaks, please include:

1. Your OS and version.
2. The app version (shown in the title bar, and under **Settings → Updates**).
3. A copy of `crash.log` from the data folder if one exists — and
   `skymap.log` too if the problem is with the sky map.
4. A short description of what you were doing when the problem occurred.

---

## Contributing

PRs welcome on small fixes and clear-cut improvements. For anything larger —
new features, architectural changes, refactors — please open an issue first
so we can discuss the approach before code gets written. That saves both of
us time if the change isn't a fit, and helps shape it if it is.

---

## License

Released under the MIT License. See [LICENSE](LICENSE) for the full text.

In short: you may use, copy, modify, and redistribute this software freely,
including in commercial projects, provided the original copyright notice and
license text travel with it. The software is provided as-is, with no warranty.

## Credits

Target catalog derived from the [OpenNGC](https://github.com/mattiaverga/OpenNGC)
project. DSS thumbnails courtesy of the STScI Digitized Sky Survey. NINA
interoperability via the public `.ninaTargetSet` XML schema. Sharpless H II
regions derived from VizieR VII/20. Caldwell cross-references per Patrick
Moore (Sky & Telescope, 1995). Interactive sky map powered by
[d3-celestial](https://github.com/ofrohn/d3-celestial) by Olaf Frohn
(BSD-3-Clause). Comet orbits from the IAU
[Minor Planet Center](https://minorplanetcenter.net/); asteroid orbits from
JPL's [Small-Body Database](https://ssd.jpl.nasa.gov/). Comet and asteroid
tracking in NINA via the [Orbitals plugin](https://github.com/ghilios/NINA.Joko.Plugin.Orbitals)
by George Hilios.
