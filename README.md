# Packs Be Slippin'

A standalone macOS app that turns the weekly order spreadsheet (.xlsx) into one
print-ready PDF, one branded pack slip per customer. It runs fully offline, with no
Python, terminal, or subscriptions needed on the Operator's Mac.

- **Operator instructions (one page):** [`docs/OPERATOR_GUIDE.md`](docs/OPERATOR_GUIDE.md).
  The build turns this into `How to use Packs Be Slippin'.pdf` inside the download zip.
- **Download the app:** [latest release](https://github.com/joshwechsler/pdf-packslip-maker/releases/latest)
  → `Packs-Be-Slippin-mac.zip`. Installed apps update themselves (see *Updates* below).

## The main window

- **Three file boxes:** Orders CSV (pack slips + bag labels), Driver list (optional), Meal label CSV. Drop a file on
  its box or use **Browse…**; a file dropped anywhere else on the window is sorted into the right box.
- **Delivery date**, then one row per job: **Pack slips** (template, *Remap Fields*), **Bag labels** (template),
  **Meal labels** (custom and regular templates, *Sort & filter*), each with its **Generate** button. A Generate
  button is greyed out until the file it needs is loaded.
- **Templates** (top right) opens the template builder; **Building:** picks Pack Slips, Bag Labels or Meal Labels.

## How it works

| Stage | Module | SRS |
| --- | --- | --- |
| Load `.xlsx` (drag-and-drop, Dock drop, or Browse) | `packslip/spreadsheet.py`, `app.py` | FR-1, FR-9 |
| Match columns → pack-slip fields, saved and reused | `mapping.py`, `mapping_dialog.py` | FR-2, FR-3 |
| Layout designer: drag, resize, style, live preview | `designer.py`, `layout.py` | FR-4, FR-6 |
| Named layout templates (JSON), logo, brand colors | `template.py` | FR-5, FR-10 |
| One combined PDF, one page per row | `pdfgen.py` | FR-7, FR-8, NFR-5 |

The designer preview and the PDF use the same text-fitting code (reportlab font
metrics), so lines wrap in the same places on screen and on paper. Long values shrink
to fit their box, then truncate with "...".

**Snap-to-align** (`packslip/snapping.py`): while dragging or resizing, a box's edges and centre snap to other
boxes' edges and centres and to the page's 0.5 in margins and centre (within 5 screen pixels), with a pink guide
line. Hold ⌥ Option (Alt elsewhere) to move freely; arrow-key nudges never snap.

**Designer extras:** an **Item List** element (tick box, quantity, dish name), text items accept `{Field Name}` placeholders (for example
`{City}, {State} {Zip}`), and field items can split a cell into one line per item
(at newlines, commas, or semicolons) with optional bullets. Page sizes: Letter,
Half Letter, 6 × 9 in, A4, and 4×6 label, each in **Portrait** or **Landscape** (the dropdown next to the
page size; turning the page stretches the layout to fit, text sizes stay the same).

**Built-in Landscape layout** (`template.landscape_template`), added once on update as an extra choice in the
Layout dropdown (the selected layout doesn't change; it copies the current layout's column matches):
- Left: a bordered **Order Details** box with the item list.
- Right: delivery address (+ access code), delivery instructions.
- Bottom right: **Total Items** with the count in a box, then a bordered panel with last name (large),
  first name, delivery date and driver.

**Bags** (per layout, Templates → *Max items per bag*, 0 = off; the built-in Landscape layout starts at 10):
- A delivery order with more items than that gets one slip per bag, right after each other:
  1–10 items = 1 slip, 11–20 = 2, 21–30 = 3. Pickup orders always get one slip.
- The **Bag** field prints "1/2", "2/2"… (label it "Bag:"). Total Items shows the whole order on every slip.
- Extra bag slips leave out every item ticked **First bag only** (on the Landscape layout: the Order
  Details box, its title and the item list), so only the right-hand column prints.
- Before generating, the app warns if the layout has a Bag line but bags are off, or a Driver line but no
  driver list matched (Generate Anyway / Cancel).
- Layouts saved before this feature are not changed: set the number, add the Bag field and tick
  First bag only yourself.

**Address / Pickup Location** and **Address Heading** fields: deliveries show the address under
"DELIVERY ADDRESS"; orders whose Delivery / Pickup value contains "pickup" show the pickup location
(e.g. "Chapel Haven- RESIDENTS ONLY", exactly as in the sheet) under "PICKUP LOCATION". A store location
on a delivery (where it ships from) is never shown. The built-in Landscape layout uses them; saved layouts
swap them in via Templates. Generate warns if Delivery / Pickup isn't matched.

**First Name / Last Name** fields: matched to their own columns if the sheet has them, otherwise split
from Customer Name ("Jane Q. Smith" → "Jane Q." / "Smith"; "Smith, Jane" works too).

### Where data lives

Everything stays on the Operator's Mac (NFR-7):

```
~/Library/Application Support/Packs Be Slippin'/
    mappings/*.json     column matches, one file per layout (FR-3)
    templates/*.json    layouts (FR-5)
    assets/             copied logo files
    settings.json       last folder / selected layout
    error-log.txt       only written if something unexpected happens
    diagnostics.txt     breadcrumbs (screens/actions, no customer data) + stack dump if the UI hangs >10s
```

PDFs are saved next to the spreadsheet as
`Pack Slips - <spreadsheet name> - delivery <YYYY-MM-DD>.pdf`. Existing files are never
overwritten. If that folder is read-only, PDFs go to `~/Documents/Pack Slips`.

## Developing

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python main.py                      # run the app
.venv/bin/python -m pytest -q                 # unit tests
.venv/bin/python tools/make_sample.py         # regenerate sample/sample_orders.xlsx
.venv/bin/python main.py --generate sample/sample_orders.xlsx --out /tmp/test.pdf
.venv/bin/python main.py --selftest           # 300-row end-to-end check
```

## Building the .app

CI (`.github/workflows/build-macos.yml`) builds on every push. To build locally on a Mac:

1. Install Python 3.12 from **python.org** (its "universal2" build is needed for an
   Intel + Apple Silicon app; Homebrew Python is single-architecture).
2. Run these commands:
   ```bash
   /Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12 -m venv venv && source venv/bin/activate
   pip install delocate pyinstaller==6.16.0
   python packaging/install_universal2_deps.py requirements.txt   # fuses arm64 + x86_64 wheels
   pyinstaller --noconfirm packaging/PackSlipMaker.spec
   codesign --force --deep --sign - "dist/Packs Be Slippin'.app"     # ad-hoc signature
   ```

`packaging/hooks/hook-tkinterdnd2.py` replaces the stock hook so both the Intel and
Apple Silicon drag-and-drop libraries are bundled.

## Version numbers

The app shows **Version MAJOR.FEATURES.FIXES**, e.g. 2.4.1, worked out automatically on every build by
`tools/version.py` from the labels on saved changes since `MAJOR_VERSION` last changed:

| Change label | Example |
| --- | --- |
| `feat:` (new feature) | 2.3.1 → 2.4.0 |
| `fix:` or `change:` | 2.4.0 → 2.4.1 |
| anything else (`refactor:`, `test:`) | no change |

`MAJOR_VERSION` (now 2) is changed by hand only for a big milestone; that resets to X.0.0. Edits made inside the
app (layouts, settings) never change the version. The hidden build number still goes up with every update, and
that is what the updater compares.

## Updates (in-app)

Every successful build of `claude/packslip-app` or `main` publishes a GitHub Release tagged
`build-<run number>` with the zip attached. CI stamps the number into `packslip/_build.py`.

- On launch (and via **Check for Updates**), the Mac app asks
  `api.github.com/repos/joshwechsler/pdf-packslip-maker/releases/latest`. If that build is
  newer, it offers **Update Now**. Offline, nothing happens.
- Install steps (`packslip/updater.py`):
  1. Download with `/usr/bin/curl`, so there's no quarantine flag and no second Gatekeeper prompt.
  2. Check the release's SHA-256.
  3. Unzip with `ditto`.
  4. Run `codesign --verify` on the new app.
  5. A small script waits for the app to quit, swaps the bundle (restoring the old one on
     failure) and reopens it.
- Only the version check goes to GitHub. No spreadsheet or customer data is sent.
- If macOS runs the app from a translocated path (not moved into Applications), or the
  folder isn't writable, the app explains what to do instead.
- CI runs `--selftest-update` on macOS against the freshly built zip before publishing.

The first build with the updater has to be installed by hand once.

## Differences from the SRS

- **Config location:** files live in `~/Library/Application Support`, not "alongside the
  app". macOS app bundles are read-only once installed, and Gatekeeper may run unsigned
  apps from a randomized read-only path.
- **No pandas:** spreadsheets are read with openpyxl alone. pandas and numpy would add
  about 60 MB and complicate the universal2 build without adding anything this app needs.
- **Gatekeeper on macOS 15 (Sequoia) and later:** right-click → Open no longer bypasses
  the warning. The Operator uses **System Settings → Privacy & Security → Open Anyway**
  once. The Operator guide covers both paths.
- **Fonts:** the built-in PDF fonts are Helvetica, Times, and Courier, so the app needs
  no font files. Characters outside Western European (such as emoji or CJK) print as `?`.

## Several businesses

Column matches are stored **per layout** (`mappings/<layout>.json`), so each business gets a
layout with its own columns, logo, brand colors and remembered delivery weekday.

- On loading a spreadsheet, the app keeps the selected layout if its matches fit. Otherwise it
  switches to the layout that fits best (`Mapping.fit_score`).
- If nothing fits, it asks: "different business → new layout" or "headings changed → re-match".
- In Templates, **Duplicate** copies a layout *with* its matches (a variation for the same
  business). **New** starts with no matches and no logo (a different business).
- The old app-wide `mapping.json` is copied to every existing layout on first launch.

## One row per item (store exports)

Fulfillment exports list **one row per item**, with the customer details repeated on each row
(e.g. `Order, Customer, …, Product, Variant, Quantity, Modifiers, …, Full Address, Customer Phone,
Driver Instructions, Delivery Zone, Delivery Window`). In this "rows" mode:

- Rows with the same **Order** value become one pack slip. Customer details come from the
  order's first row. The mode is detected automatically when a column repeats on neighbouring rows.
- Each item shows its quantity and name, plus its **Variant** unless it's Default/Regular/Standard
  (so "Small" stands out). **Modifiers** print smaller underneath (custom-meal components;
  "(1x)" is dropped).
- **Delivery / Pickup**, **Pickup Location** (blanked on delivery orders, where it's the
  kitchen), **Delivery Window** and **Route / Zone** are available, and the default layout
  shows them top-right.
- `.csv` files are read directly (UTF-8 or Windows encoding; leading zeros in ZIP codes kept).
- If the file has a single **Fulfillment/Delivery Date**, the date picker pre-selects it.

## Whole order in one cell

Some exports put each customer's whole order in a single **Items** cell:

`Custom Chicken (2x Default); Modifiers: Grilled Chicken Breast 4oz (1x); Broccoli 1 cup (1x); Teriyaki Steak Tips (1x Regular); $10 delivery (1x Default);`

`parse_item_list` (in `mapping.py`) splits this at semicolons:
- `Name (Nx Size)` starts an item.
- Parts after `Modifiers:` (written `(Nx)`) attach to the item before them.
- Sizes show unless Regular/Default/Standard.
- Lines starting with `$` (fees) are skipped.

This applies automatically when the item column is in that format. A plain list still works.

## Drivers (driver list file)

Drivers aren't assigned in the app. They come from a separate **driver list** (.csv/.xlsx) with at least
a driver name and an order number or customer name (other columns are ignored).

1. Load the week's orders.
2. Drop it on the **Driver list** box (or its **Browse…**). Dropped elsewhere on the window, it is
   recognised by having a driver column and no item columns.
3. Check the columns on the small screen (Order number, Customer name, Driver name, optional Stop #).
   It previews how many orders matched, lists the driver names found, and names the orders that didn't match.
   Columns about the driver but not their name ("Driver Instructions", phone, notes…) are never guessed. The choices are remembered
   per layout (`drivers.json` → `route_columns`).

Matching (`routes.join_routes`):
- By normalised order number (`#05704919` = `5704919` = `5704919.0`).
- Rows **without** an order number match by customer name, only if that name appears once.
- A row with an order number is never reused for another order by the same customer.
- A driver that is just a number (the delivery software's `Route#`) shows as **Route 1**.
- Home deliveries folded into a drop-off (e.g. Chapel Haven) take that drop-off line's driver
  (`routes.drop_off_drivers`), pre-set in a dropdown you can change.
- Deliveries the file doesn't cover get a **driver dropdown each** on the same screen. Picks apply to
  this week only (cleared with the orders file).

Then:
- Each pack slip shows **Driver: Mike** (`driver_stop` field), or **Driver: Mike · Stop 5** when the
  file has stop numbers. Orders not in the list print without a driver.
- The PDF starts with a landscape **delivery list**: one section per driver (stops in the file's
  order, else by zip/town/street), then deliveries without a driver, then pickups by location.
  The pack slips after it are always A–Z by last name, then first name (orders with no name last).
- The driver list is per week: loading a new orders file clears it.

## Bag labels (Zebra roll labels)

Layouts come in two kinds: **pack slips** and **bag labels** (`Template.kind`). Bag labels use the same
loaded spreadsheet and the selected pack-slip layout's column matches; nothing extra to upload.

- Main window → **Bag labels:** pick a label layout → **Generate Bag Labels** (**Edit Label…** opens it in the editor). A separate PDF,
  `Bag Labels - <sheet> - delivery <date>.pdf`, one page per label, page size = label size.
- Built-in **Pickup Bag Label** (added once on update): 2.25 × 1 in, "Aguilera, Megan" / "Bag 2/3".
- Templates settings for label layouts: label size (2.25 × 1, 2.25 × 1.25, 4 × 2, 4 × 6 in),
  **Labels for** (Pickup / Delivery / All orders), **Max items per bag** (6 for pickups; 0 = one label per order).
- Labels are A–Z by last name, each customer's bags together. Pickups are found by "pickup" in the
  Delivery / Pickup column; if that column isn't matched, the app says so.
- New field **Last, First Name** (`last_first`). Variations: Duplicate the label layout in Templates.
- Print on the Zebra at **Actual size (100%)**.

## Delivery report (for the delivery software)

**Generate Delivery Report** (top job row) turns the Orders CSV into the delivery software's 15-column upload CSV
(`packslip/delivery_report.py`, deterministic): `Route#, Order, Customer, Customer First Name, Customer Last Name,
Fulfillment Date, Location, City, Full Address, Customer Email, Customer Phone, Driver Instructions, Shipper,
Goods, Total Items`.

- One row per order; names split at the first space ("Sarah Marie Johnson" → Sarah / Marie Johnson); email,
  phone and driver instructions copied exactly; Shipper = Honeyplate, Goods = Meals; Route# blank.
- Home deliveries keep the file's Full Address (4-digit ZIP fixed: 6405 → 06405).
- Pickup orders use the **Pickup locations** list (link next to the button; stored in `pickup_locations.json`).
  Matching: exact name or another spelling, capitals and spaces ignored, then again without a trailing "(Town)".
  Each location is *each order a stop*, *one drop-off for all its orders* (Chapel Haven: one "Chapel Haven" stop,
  items summed, no phone/email, and a made-up order number so the delivery software can track it: the stop's
  initials + delivery date, e.g. `CH110126` for Nov 1, 2026) or *not on the list* (Main). Unknown locations are listed with a blank address and flagged.
- Home deliveries addressed to a drop-off location (same street number and street name, and its town, e.g.
  "1040 Whalley Avenue, Apt 304, New Haven") are listed in the check window, ticked; ticked ones join that drop-off.
- A check window shows the counts and anything flagged before saving `Honeyplate_Delivery_Report_<date>.csv`
  next to the orders file. Wrong columns or counts block the save.
- Round trip: upload it, assign routes, and drop the returned file (same columns, Route# filled) on the **Driver
  list** box; Route# is read as the driver and orders match by Order.

## Meal labels (one per container)

Drop the *Fulfillment Label Data* CSV on the **Meal label CSV** box, pick the Custom and Regular templates,
then **Generate Meal Labels**. The export has one row per container: Customer, Product, Variant, Modifiers, Price, Calories, Protein,
Carbs, Fat, How to Prepare (`packslip/meal_labels.py`, deterministic, nothing skipped).

- **Custom meals** (Product starts with "Custom"): Modifiers are split at semicolons and "(1x)" removed.
  Fields: Custom Item 1–6 (in the order listed, as the Operator's spreadsheet does), Custom Protein / Carb /
  Veg / Sauce (by fixed word lists), Day and Meal ("Day 1", "Meal 2"; blank unless the meal has them).
- **Every label:** Customer, First / Last Name, Product, Size, Price, Calories, Protein (g), Carbs (g), Fat (g),
  How to Prepare, Delivery Date and Delivery Date (10/25/26).
- **Layouts:** a *meal* layout kind in the label designer with **Use for** (Custom / Regular / All meals) and a
  3 × 5 in page. Built-in **Custom Meal Label** (four boxed ingredient rows) and **Regular Meal Label**
  (size, calories and macros) follow the Operator's labels; duplicate them for variations.
- **Sort:** up to three of Product / Size / Customer last name / Customer first name, each A→Z or Z→A
  (default Product → Size → Customer last name). **Filters:** custom / regular, skip products containing
  words, only certain customers or products. Choices are remembered.
- Output: `Meal Labels - <file> - delivery <date>.pdf`, one page per label. Print at Actual size.

## Real spreadsheet format

The weekly Google Sheet (downloaded as .xlsx) has **one row per customer** and **one column per
menu item** with the quantity in the cell, then a `TOTALS` row:

`Order Received | Customer Name | Phone Number | Address | <dish> … <dish> | Delivery Fee | Total Cost | Paid | Delivery Instructions`

- Menu items are "every column after **Address** and before **Delivery Fee**". The rule is
  stored by those two anchor headings, not by dish names, so a new menu each week needs no
  remapping. Both anchors can be changed on the mapping screen.
- Only dishes with a quantity above 0 print. The **Item List** layout element shows a tick box,
  the quantity and the dish name, and `{Total Items}` gives the sum of quantities.
- Rows whose cell reads `TOTAL`, `TOTALS`, `Grand Total` or `Subtotal` are skipped.
- 10-digit phone numbers print as `(203) 555-0147`.
- **Delivery date** isn't in the sheet. The Operator picks it in the app (dropdown of the next 4
  weeks plus a calendar, defaulting to the next occurrence of the last-used weekday). It prints as
  `{Delivery Date}` / the "Delivery Date" field, and in the PDF filename.
- Sheets with all items in one column are still supported ("All items are listed in one column").

`sample/sample_orders.xlsx` is fake data in this exact shape.

## Open items (SRS §8)

| Item | Status |
| --- | --- |
| Real spreadsheet headers | ✅ Received. Default fields and layout are built around them |
| Logo + brand colors | ✅ Logo: black "MEAL + PREP" wordmark (`packslip/assets/meal_prep_logo.png`, redraw with `tools/make_logo.py`), installed as the default on first run. Brand colors: black `#000000` / dark gray `#555555` to match (Templates → Brand, no rebuild) |
| Field list for the slip | ✅ Name, address, phone, order date, items with tick boxes, total items, delivery instructions. Total Cost and Paid are matched but deliberately left off the slip |

## Save to Google Drive

The success screen for pack slips, bag labels and meal labels has a **Save to Google Drive** button
(`packslip/drive.py`). It needs **Google Drive for desktop**, which shows Drive as a normal folder
(`~/Library/CloudStorage/GoogleDrive-…/My Drive`); the button copies the PDF there and Drive uploads it.
- The first click asks for the folder; each kind (pack slips / bag labels / meal labels) remembers its own
  (`settings.json` → `drive_folders`), so they can share a folder or not. **Change Drive folder…** picks again.
- It never replaces a file: a second copy is saved as `name (2).pdf`, then `(3)`…
- No sign-in; works offline (Drive syncs later). The local PDF stays where it was saved.

## Fonts

The designer's **Font** list has the three PDF basics (Helvetica, Times, Courier), five bundled
fonts (Lato, Montserrat, Oswald, Playfair Display, Roboto Condensed: Regular/Bold/Italic/Bold Italic;
Oswald has no italic) and any fonts added with **Add Font…** (`packslip/fonts.py`).
- Bundled fonts: `packslip/assets/fonts/<Family>/`, SIL Open Font License (`OFL.txt` in each folder),
  built from Google Fonts by `tools/make_fonts.py` (variable fonts cut into fixed weights).
- **Add Font…** takes `.ttf` files (several at once, e.g. Regular + Bold). They're copied into
  `<data dir>/fonts/`, so they're on **that Mac only**. Refused, with the reason: variable fonts (use the
  "static" folder of a Google Fonts download), PostScript-style `.otf`, and `.ttc` collections.
- A style a font doesn't have uses its nearest style (Oswald italic → Oswald). A layout naming a font
  this Mac doesn't have keeps the name, prints that text in Helvetica, and warns before generating.
- On the Mac the fonts are registered for the app only (CoreText, process scope), so the designer
  preview draws them without installing anything system-wide.

## Settings and the ⓘ help icons

**Settings** (top right, next to Templates) has three tabs, saved in `settings.json` on that Mac only:
- **Help text (?)**: what each ⓘ on the main window shows (`packslip/help_text.py`): the three file
  boxes (under Browse…), the delivery date, and each job (Delivery report, Pack slips, Bag labels,
  Meal labels). Hover an ⓘ for a tooltip, click it for a small window. A spot never edited shows its
  starter text (**Starter text** puts it back); one saved blank hides its ⓘ.
- **Google Drive**: the folder for each kind of file (same as the Save to Google Drive button's choice).
- **Password**: optional; once set, Settings asks for it. Stored as a salted hash (`packslip/password.py`).
  It only guards Settings. Forgotten: quit the app, open `~/Library/Application Support/Packs Be Slippin'/settings.json`
  and delete the `"settings_password"` entry.

## Long product names on meal labels

The product box on both meal labels is two lines tall and centred vertically, so a long name
("Pay It Forward Loaf by / Downright Breads") wraps onto a second line at full size and only
shrinks if two lines aren't enough. Saved meal labels still exactly on the first layout are moved
to this once (`meal_wrap` upgrade); rearranged ones are left alone. Any text box can do the same:
make it taller and tick **Center vertically in the box** in the designer.

## Two-sided pack slips (front and back)

In the template designer, a pack slip template can be **Two-sided (a back on every slip)**. Then
**Editing: Front / Back** switches which side you design; the back uses the same boxes, fields and text.
- Every slip page (extra bag slips included) is followed by its back, so a double-sided print lines up.
- When the PDF starts with the delivery list and that list is an odd number of pages, a blank page is
  added so the first slip prints on a front.
- Print double-sided, "flip on long edge" for portrait pages (short edge for landscape), at Actual size.
- Saved as `two_sided` / `back_elements` in the template file; templates without it are one-sided as before.

## Designer: rulers, zoom, scrolling, fitting to the page

- **Rulers** along the top and left show inches (¼" marks) or mm (switch under the page); the selected
  box is shaded on them, and Position & size in the side panel uses the same unit (`designer_units` in settings).
- **Zoom** − / + / 100% (actual size) / Fit. The work area scrolls both ways (Shift + wheel or a sideways
  swipe for left/right) and always reaches every box, including ones past the page edge.
- Boxes that reach past the page edge have a **red dashed outline** (they would be cut off when printed).
- **Changing the page size rescales the layout** (both sides) to the new page, like turning it to landscape;
  text sizes are kept (`template.resize_page`).
- **Fit everything onto the page** squeezes a layout that's spilling off the page back onto it, keeping
  the arrangement (`template.fit_onto_page`). Not saved until you click Save.

## Moving templates between Macs (export / import)

Templates → **Manage ▾ → Export this template…** saves one `.pbs-template` file (a zip:
`template.json` front and back, `mapping.json` column matches, `assets/` its logos, `fonts/` fonts added
on this Mac that it uses). **Import a template file…** on another Mac adds it (`packslip/template_io.py`).
- A name already in use is never overwritten: it asks for another name.
- A different logo that happens to share a file name is saved under a new name.
- Only plain file names inside the zip are used; anything else in it is ignored.

## Import from PDF

Templates → **Manage ▾ → Import from PDF…** turns a PDF made by another program (Canva, Word, a browser's
Save as PDF…) into a template (`packslip/pdf_import.py`, screen in `import_window.py`). Deterministic, no AI:
- Page size from the PDF (a listed size, or a **custom** one such as "Custom (5.25 × 3.5 in)").
- Each piece of text becomes a box in the same place, size and bold/italic; one style over several lines is
  one paragraph box; a change of style in a line starts a new box. Filled/outlined rectangles and straight
  lines become boxes/lines; pictures become logos. Right-aligned and centred text is detected.
- The import screen asks, for each piece of text, **Keep as typed** or a field to fill from; "Label: value"
  text can keep the label in front. Pack slips: a 2-page PDF becomes front and back.
- Scanned / picture-only PDFs have no text to read and are refused with a plain reason.
- Known limits: one box can't mix bold and regular, so a bold lead-in ("INGREDIENTS:") is its own box with
  the paragraph beside it; text colour isn't read (black); rotated text is skipped.
