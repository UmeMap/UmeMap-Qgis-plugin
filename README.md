# UmeMap-Qgis-plugin

UmeMap layer management is a QGIS plugin for managing styles and configurations for vector layers from UmeMap WFS servers, and for browsing and adding WFS layers via an integrated Layer Browser.

## Features

### Layer Browser

Dockable panel for browsing WFS layers organized by keyword hierarchy, with search, filtering and drag-and-drop support.

![Layer Browser tree](docs/images/layer-browser-tree.png)
![Add WFS source dialog](docs/images/layer-browser-add-source.png)
![Search and filter layers](docs/images/layer-browser-search.png)

### Style Management

Automatically load and save QML styles from/to UmeMap servers. Layers from a project file keep their own symbology, but their attribute settings (value maps, aliases, constraints, forms and attribute table) are refreshed from the server when the project is opened. They can also be updated from the server at any time without reloading the layer.

![Save style context menu](docs/images/style-context-menu.png)
![Style save confirmation](docs/images/style-save-confirm.png)

### Values Set by the Database

When new or changed features are saved on a UmeMap layer, the layer is reloaded from the server. Values the database sets, such as created date and user, revision date and generated attributes, are shown right away instead of empty fields. A layer that still has unsaved edits after the save is left as it is.

### Stored Values in the Attribute Table

Role fields such as Driftsansvarig list the whole actor hierarchy ("Gator och Parker / Parkdrift") but store only the actor ("Parkdrift"). The attribute table, identify results and labels show the stored value, while the form and the table editor still offer the hierarchical list. The server marks these fields; without the plugin they show the hierarchy everywhere.

### Overlaps Before Saving

The server refuses to save an area that overlaps objects in related layers. When an area is drawn or a geometry is changed in a UmeMap polygon layer, the plugin asks the server (`GetOverlaps`) where the overlaps are, while the layer is still being edited and before anything is saved. If there are overlaps they are drawn in a temporary layer named "Overlaps" ("Överlapp" with a Swedish QGIS) directly above the edited layer (red translucent fill, red outline, marked nodes; attributes `layerTitle`, `overlappingFeatureId`, `area` and `typeName`) and the dialog **Overlapping layers** opens. The map zooms to the overlap only if it is outside the visible map. The overlap layer is read-only, stays when the dialog is closed, and is removed when no overlap is left or the layer leaves edit mode.

The dialog has three steps (**Back** / **Next**), shown as numbered steps at the top: the current step is highlighted and finished steps show a check. The icons are Google Material Symbols (Apache License 2.0, see `src/UmeMap/icons/material/README.md`) and follow the text colour of the QGIS theme.

In every step the edited layer is shown in its own group **Your layer** (with "N other objects in the same layer") and the other layers in **Other layers**; a group without layers is left out.

1. **Affected layers** lists the layers involved. A layer that is not in the project yet has its own **Add** button at the right of its row, and **Add all layers to map** below the list adds every layer that is missing; layers are added using the same connection as the edited layer, directly below the edited layer so they do not hide the area. Each layer shows how many objects it has that the area overlaps ("2 objects"). "In the map" with a check mark means the layer is in the project already; "No permission" with a lock means the user can not read the layer. The column title **In the map** sits once, on the line of the first group that has a layer other than the edited one, above the **Add** buttons, starting at their left edge.
2. **Solution** has one choice per layer: **Clip my area** (the default; the overlap with that layer is cut off the edited area), **Clip the areas in the layer** (the edited area is cut off the overlapped objects of the layer; not offered for the edited layer itself or for layers the user may not change: the server tells this per hit with the property `writable`, and a missing or non-boolean value counts as false; those layers get a lock next to the choice) or **Do nothing**. A muted line under each choice says in one sentence what it means and changes with the choice. Choosing to clip a layer that is not in the map adds it.
3. **Summary** says what will happen per layer, with the same icon as the choice. If a neighbour layer is clipped it also says that the areas in that layer are not saved and that the layer must be saved before the edited layer. **Perform** carries it out.

Perform works in this order. First each neighbour layer that is clipped: its overlapped objects (found in the extent of the overlap, matched by their primary key, the attribute `OrgDataObjectGuid` (`gml_id` or `wktid` if a server has them instead), and only if they really intersect the edited area) get the whole edited area taken off, in one edit command, so one undo in that layer reverts it. The plugin puts the layer in edit mode if it is not, and leaves it there with unsaved changes: **the plugin never saves a neighbour layer, the user does**, before saving the edited layer. When a neighbour layer is to be clipped, step 3 shows an amber warning box that lists the order to save in as a numbered list (the neighbour layers first, the edited layer last), and after Perform a message box repeats that the areas are clipped but not saved, with the same list; it is not shown if no neighbour layer was clipped. Then the edited area is clipped for all layers chosen as **Clip my area**, in one edit command, so one undo reverts it; nothing is saved in the edited layer until the user saves. Parts smaller than 0.01 m2 are thrown away and the result is repaired if invalid. An object that would be left empty is left as it is. If the result has several parts, a *small* part is one under 1 m² or narrower than 10 cm (it is gone when shrunk by 5 cm); small parts are proposed for removal, but only those that touch the cut: a small part that was in the object before the cut stays. Whether the parts can stay in one object does not depend on the geometry type QGIS reports for the layer (UmeMap layers show as Polygon, although the server stores multipolygons): an object that exists in the data source already (it is not added in the edit buffer) can get a multipolygon, and QGIS saves it; a new object that is not saved yet can not, because QGIS refuses a multipolygon with several parts for a new object in a Polygon layer. For the edited area step 3 shows a green info box with a table, one row per part with its area and a choice: the largest part stays in the object; for a saved object every other part is **Same object** by default (the object becomes a multipolygon), and can instead become **Own object** (a new object in the same layer, in the same edit command, with a copy of every attribute but the primary key) or be removed (**Remove**; small parts are removed by default). For an area that is not saved yet the choices are **Own object** and **Remove**, and a muted line says why. The line above the table adds the choices up ("Your area becomes 2 parts in the same object." or "Your area becomes 4 parts: 1 is kept, 1 becomes a separate object, 2 are removed."), and a muted line says how many small parts are removed. Pointing at a row, or choosing in it, shows the part in the map; the highlight goes when step 3 is left. Choices made in the table only count for the same parts: if the areas of the parts have changed by the time Perform is clicked, the default choices are used. Step 3 scrolls when it is long, so the buttons stay in view. For a neighbour layer that is clipped the plugin does not read the layer in advance; its objects exist already (one that is not saved yet becomes objects of its own, like the edited area). Parts that become objects are saved as multipart geometries in a layer that QGIS sees as multipart. Small parts are removed there, and a muted line in the box says so. If several parts remain, they stay in one object with several parts, unless the checkbox in the info box (not ticked by default) is ticked: then the largest stays and the others become new objects. The primary key (`OrgDataObjectGuid`, `gml_id`, `wktid`) is not copied, so the server gives it a value (the QGIS WFS provider does not send empty attributes in an Insert, and the server ignores `OrgDataObjectGuid` there). To the overlap check a new part is sent with the primary key of the object it was cut from, so it does not count as overlapping that object. The plugin relies on QGIS saving changed geometries before added objects, so the cut object is saved before its parts. If a part can not be added, everything done in that layer is undone and a warning says so. Layers are matched to the project by WFS service URL and type name. The dialog stays open while Perform works (its buttons are locked meanwhile) and keeps the focus. What could not be done is listed, per layer, in a warning box in the dialog, on whichever step it lands on; the box stays until the user clicks Back, Next or Perform. If everything went well there is no warning. If nothing overlaps any more the dialog closes, unless it shows a warning: then it stays, with only the warning and **Cancel**, so the warning is not lost. Afterwards the normal check runs again, so the overlap layer is updated or removed.

The server sees the old areas of a neighbour layer until it is saved. So when a hit refers to an object in a project layer that is in edit mode with unsaved changes, the plugin compares the current geometry of that object with the edited area, with the same tolerance as the server (the shared area is at least 0.0001 m2 and the areas still meet after both are shrunk by 0.005 m). If they no longer overlap, the hit is left out and the dialog does not open again. A hit that can't be judged (the object is not found, or has no geometry) is kept. The hits come back if the clipping in the neighbour layer is undone and the edited area is changed again.

The dialog can be opened again, on step 1, from the **Overlaps** button in the UmeMap toolbar (enabled while there are overlaps) and from the context menu of the overlap layer (**Show the overlap dialog**).

A user action gives one request, with only the geometries drawn or changed in that action. Every request also lists the primary keys of the objects deleted in the edit buffer (`deletedFeatureIds`), which the server leaves out of the check, and a deletion or an undone deletion makes the plugin check the edited objects again. A layer in the project counts as the overlapped layer if its type name is one of the `typeNames` the server gives for the table (the `typeName` of the overlap when the server gives none), so a variant of the layer is found instead of added a second time. The request does not block QGIS. The overlaps are kept per edited object, so the layer and the dialog show all of them together; an object's overlaps are dropped when it is deleted or the edit is undone. The dialog does not take focus when it opens. While it is open and the same layers are involved, new checks keep its step and choices; when it is hidden, the choices are forgotten. The server must support `GetOverlaps`; if it does not, nothing is shown. More than 100 geometries are sent in groups of at most 100, one group after the other, each with 15 seconds to answer. After a network error, a timeout or a server error (5xx) no new requests go to that server for 30 seconds, the reason is written once to the UmeMap tab of the QGIS log panel, and the objects are checked again when the pause ends, at most 5 times in a row for a layer. A 401 or 403 is shown once in the message bar (until a request works again), and a 400 is a warning in the log with the text of the server; neither pauses the requests, and the objects are checked again at the next edit.

### Authentication

Integrates with QGIS authentication manager for secure WFS connections.

## Requirements

- **QGIS:** Version 3.0 or later
- **Python:** 3.x (included with QGIS)

---

# Build & Installation Guide

## Prerequisites

Install the required Python packages:

```bash
pip install pb_tool pyqt5 setuptools
```

> **Note:** If you're using QGIS's bundled Python, run pip from the OSGeo4W Shell (Windows) or use QGIS's Python environment.

---

## Building the Plugin

### Windows (PowerShell)

1. Open PowerShell and navigate to the plugin source folder:

   ```powershell
   cd src\UmeMap
   ```

2. Run the build script:

   ```powershell
   .\build.ps1
   ```

3. The ZIP file will be created in the `deploy` folder:
   ```
   deploy\UmeMap-{version}.zip
   ```

### Linux/macOS (Make)

1. Open a terminal and navigate to the plugin source folder:

   ```bash
   cd src/UmeMap
   ```

2. Compile resources and create the package:

   ```bash
   make compile
   make package
   ```

3. The ZIP file will be created in the current directory.

---

## Installing in QGIS

### Method 1: Install from ZIP (Recommended)

1. Open **QGIS**
2. Go to **Plugins** → **Manage and Install Plugins...**
3. Click the **Install from ZIP** tab
4. Click **Browse** and locate the ZIP file (e.g., `deploy/UmeMap-1.0.zip`)
5. Click **Install Plugin**
6. The plugin will appear under **Plugins** → **UmeMap layer management**

### Method 2: Manual Installation

1. Locate your QGIS plugins folder:
   - **Windows:** `%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\`
   - **Linux:** `~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/`
   - **macOS:** `~/Library/Application Support/QGIS/QGIS3/profiles/default/python/plugins/`

2. Extract the ZIP file contents to the plugins folder (the `UmeMap` folder should be directly inside `plugins`)

3. Restart QGIS

4. Go to **Plugins** → **Manage and Install Plugins...**

5. Find **UmeMap layer management** in the list and enable it

---

## Usage

### Layer Browser

1. Open via **Plugins** → **UmeMap layer management** → **Layer Browser** (or the **UmeMap** toolbar)
2. Click the **+** button to add a WFS source (URL + optional authentication)
3. The panel displays layers organized in folders based on WFS keywords
4. Use the search bar to filter layers
5. Double-click or drag-and-drop a layer to add it to the map

### Style Management

- When a WFS layer from a UmeMap server is added, styles are automatically loaded
- When a project is opened, attribute settings (value maps, aliases, constraints, forms, attribute table) on UmeMap layers are refreshed from the server while the layer's symbology is kept
- Right-click any UmeMap WFS layer → **Update Attribute Settings From UmeMap** to update value maps, aliases, constraints, form and attribute table from the server while keeping the layer's symbology. Fields added in WebAdmin are loaded as well, provided the layer has no unsaved edits
- If the server can't be reached, layers keep their last known attribute settings from the project file and the reason is written to the UmeMap tab of the QGIS log panel
- Right-click any UmeMap WFS layer → **Update Style From UmeMap** to replace the layer's style with the style from the server
- Right-click any UmeMap WFS layer → **Save Style To UmeMap** to save the current style back to the server
- **UmeMap** toolbar → **Update Styles On All UmeMap Layers** to replace the style on every UmeMap layer in the project (asks for confirmation)
- **UmeMap** toolbar → **Update Attribute Settings On All UmeMap Layers** to update the attribute settings on every UmeMap layer in the project

### Toolbar

The **UmeMap** toolbar contains:

- **UmeMap Layer Browser** – show/hide the Layer Browser panel
- **Update Styles On All UmeMap Layers** – reload the style from the server for all UmeMap layers
- **Update Attribute Settings On All UmeMap Layers** – reload value maps, aliases, constraints, forms and attribute table from the server for all UmeMap layers, keeping their symbology

### Translations

UI strings are written in English and translated via `tr()`. Translations are kept in `core/translations.py` (currently Swedish) and are used when QGIS runs with a matching locale. No `lrelease` build step is needed.

---

## Project Structure

```
src/UmeMap/
├── plugin.py                           # Main plugin class
├── core/                               # Shared core logic (no UI)
│   ├── api_client.py                   # UmeMap server API
│   ├── auth_manager.py                 # QGIS auth integration
│   ├── translations.py                 # UI string translations (Swedish)
│   └── wfs_utils.py                    # WFS URI parsing
├── features/
│   ├── layer_browser/                  # WFS Layer Browser feature
│   │   ├── browser_dock.py             # Dockable browser panel
│   │   ├── wfs_parser.py               # WFS GetCapabilities parser
│   │   ├── wfs_source.py               # WFS source data class
│   │   ├── layer_tree_model.py         # Tree model with keyword hierarchy
│   │   ├── settings_manager.py         # Persistent settings
│   │   └── source_dialog.py            # Add/edit WFS source dialog
│   ├── style_manager/                  # Style management feature
│   │   ├── style_service.py            # Save/load styles
│   │   └── style_actions.py            # Context menu and toolbar actions
│   └── value_map_display/              # Stored value shown outside the editor
│       └── stored_value_display.py     # Widget type and layer switching
├── ui/                                 # UI components
│   ├── dialogs.py                      # Dialog classes
│   └── utils.py                        # UI helpers
└── icons/                              # SVG icons
```

---

## Development

### Quick Deploy

During development, you can quick-deploy the plugin directly to your QGIS plugins folder:

```powershell
cd src\UmeMap
.\build.ps1
# Select [1] Quick deploy to QGIS
```

### Plugin Reloader

Install **Plugin Reloader** in QGIS (Plugins > Manage and Install Plugins > All > search "Plugin Reloader") to reload UmeMap without restarting QGIS. After a quick deploy, just click the reload button in the toolbar.

> **Note:** Changes to `metadata.txt` and `__init__.py` require a full QGIS restart.

---

## Verifying Installation

After installation, you should see:

- A new menu item under **Plugins** → **UmeMap layer management**
- A **UmeMap** toolbar with **Layer Browser**, **Update Styles On All UmeMap Layers** and **Update Attribute Settings On All UmeMap Layers**
- Right-click on any WFS vector layer → **Update Style From UmeMap**, **Update Attribute Settings From UmeMap** and **Save Style To UmeMap** options

---

## Troubleshooting

### Plugin not showing up

- Make sure the plugin is enabled in **Plugins** → **Manage and Install Plugins** → **Installed**
- Check that the folder structure is correct: `plugins/UmeMap/` (not `plugins/UmeMap/UmeMap/`)

### Build errors

- Ensure `pb_tool` is installed: `pip show pb_tool`
- On Windows, run PowerShell as Administrator if you get permission errors

### Missing dependencies

- Install requests if not present: `pip install requests`
