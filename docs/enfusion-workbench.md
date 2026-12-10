# Enfusion Workbench (Arma Reforger): merged reference

Reviewed and merged on 2026-12-10 from two research notes (world/terrain, and assets/scripting). Nothing here
was run in Workbench. Workbench is Windows-only and was not available. Every behaviour claim is documented or
inferred, not tested.

Wiki check, 2026-12-10: every [WIKI] claim was checked against the full wiki pages (read in a browser), not
search snippets. What changed is in §0.3.

Second check, 2026-12-10 (§0.4): the wiki blocked every automated request (HTTP 403 bot check), so this pass
could only read the search index's copy of each page, not the full pages. It fixed four errors in §4 and §6 and
added facts marked **[WIKI-idx]** (seen in the search index, not on the live page). Sections 2, 3, 5 and 7 could
not be checked at all on this pass.

---

## 0. Review summary

### 0.1 What was corrected
1. **`BeginTerrainAction` has no tool-type argument any more.** The world note gave
   `BeginTerrainAction(TerrainToolType toolType, ...)` and `BeginTerrainAction(TerrainToolType.HEIGHT_EXACT)`.
   The official script dump for build 1.9.0.42 declares
   `bool BeginTerrainAction(string historyPointName = "", string historyPointIcon = "")`, and its own example
   calls `api.BeginTerrainAction();`. A third-party tool says `TerrainToolType`, `ModifyHeightMap` and
   `TerrainToolDesc` were removed in 1.9.0.37. Old wiki snippets that list `TerrainToolType` values
   (HEIGHT_ADD, HEIGHT_EXACT, HEIGHT_SMOOTH, HEIGHT_NOISE, SURFACE_PAINT, HOLES_ADD_REMOVE, ...) describe older
   builds. [FILE] dump `scripts/Core/generated/WorkbenchAPI/WorldEditorAPI.c`
2. **The exact terrain tile method signatures are now known** (the world note said they could not be found):
   `bool GetTerrainSurfaceTile(int terrainIndex, int tileX, int tileY, out notnull array<float> surfaceY)` and
   `bool SetTerrainSurfaceTile(int terrainIndex, int tileX, int tileY, notnull array<float> surfaceY)`. [FILE] dump
3. **`WorldEditorAPI.GetEntityLayerId(int subscene, string name)` does not exist** in 1.9.0.42. Use
   `GetCurrentEntityLayerId()` or `GetSubsceneLayerId(int subscene, string layerPath)`. [FILE] dump
4. **Floaters Finder:** its shortcut is **Ctrl+Alt+Page Up**, and its source is `SCR_FloatersFinderPlugin.c`, not
   `SCR_SnapAndOrientToTerrainPlugin.c` (that file is a separate plugin, "Snap and Orient Entities to Terrain",
   Ctrl+PageDown). The **Floaters Fixer** plugin's attribute is commented out in 1.9.0.42, so it is not in the
   menu. [FILE] dump `scripts/WorkbenchGame/WorldEditor/`
5. **"angleX/Y/Z and scale are written only when not default" is not strict.** Sample layers contain
   `angleX 0` and `angleY 0` lines. Read it as "usually left out when zero". [FILE] samples
6. **The `.terr` header is now decoded** (the world note only listed chunk names). See §4.4. The sample terrain is
   129 x 129 vertices at 2 m spacing (256 m square). [FILE] + decoding [INF]
7. **The `.ttile` chunk list is VERS, HGHT, BERR, LRS2, TMAT, BMAT x16** in the sample. The world note's
   chunk list for `.terr` was right; there was no `HOLE` chunk in the sample (holes add one). [FILE]
8. **The `EntityFlags` script enum does not decode `.layer` `Flags` numbers.** The enum in the dump has 19
   names and no explicit values, while layer values such as `1048576` use bits 20-22. Do not invent `Flags`.
   [FILE] dump `scripts/Core/generated/Entities/EntityFlags.c`
9. **The sample plugin's `shortcut: "Ctrl+T"` clashes with the Terrain Tool's Ctrl+T.** Pick another shortcut
   when you copy it. [FILE] + [WIKI]
10. **Script module folders:** the assets note's list ("core, gameLib, game, workbench, workbenchGame") was
    inference. The official dump has these folders: `Autotest`, `Core`, `Game`, `GameCode`, `GameLib`,
    `Workbench`, `WorkbenchCommon`, `WorkbenchGame`, `WorkbenchGameCommon`. [FILE] dump
11. **Several claims went up from inference to confirmed:** the `ScriptComponentClass` / `ScriptComponent` and
    `[ComponentEditorProps]` pattern, the `CallLater` signature, `Workbench.ScriptDialog`, the full
    `WorkbenchPluginAttribute` parameter list, every `WorldEditorTool` event, and the existence of every helper or
    plugin class the notes named. [FILE] dump. "No ternary operator" is consistent with the dump (no `? :`
    found in `Game/`), but that is not proof.
12. **New facts that fill gaps (the trench section depends on them):**
    - The real `.layer` syntax for a spline with a road generator child, plus ocean keys. [FILE]
      `BohemiaInteractive/Arma-Reforger-Misc`
    - `SCR_LineTerrainShaperGeneratorEntity`, plus `PrefabGeneratorEntity` and `WallGeneratorEntity`, can sculpt
      terrain along a shape through `WorldEditorAPI.AddTerrainFlatterEntity`. [FILE] dump
    - A plugin can create shape points with `CreateObjectArrayVariableMember(src, null, "Points", "ShapePoint", i)`.
      [FILE] dump
    - The public `WorldEditorAPI` has **no** method that paints surfaces or cuts holes. [FILE] dump (by absence)
13. **Trench pitfalls:** the world note's "dig first, then place" row is kept. Its "see-through gaps" row was pure
    inference; it is now backed by the material and terrain-hole facts in §6.

### 0.2 Still unverified
- Whether the built-in Terrain Tool can sculpt or paint a **sub-scene of a vanilla map** (Everon, Arland). One
  community tool says the terrain tools stay locked on vanilla terrains; the world note assumed sub-scene edits
  work. Check in Workbench before you promise anything. See §4.7.
- Whether `SCR_LineTerrainShaperGeneratorEntity` has a ready prefab in `Prefabs/WEGenerators/` (its class is
  marked `visible: false`), and whether a hand-written shape+generator in a `.layer` re-sculpts the terrain when
  the world is opened. The code calls the terrain update from `_WB_OnInit`, so it should. [INF]
- Whether terrain holes keep walkable collision. The full wiki pages do not say either way (see §0.3).
- The single-flag values in `.layer` `Flags` (only the combined example 524291 is on the wiki, §4.1).
- The keyboard shortcut for Ground Manipulation (Q) is not on its wiki page.
- `.layout` and `.bt` text syntax (no official sample).
- Whether `Scripts/GameModded/` (used by one sample) is compiled.

### 0.3 Wiki check (full pages, 2026-12-10)
Corrected:
1. **Cell size:** the wiki's recommended terrain settings use **1.5 m** cells (block 33 x 33 vertices = 48 m, tile
   129 x 129 = 192 m, 8193 x 8193 vertices = 12,288 m, height step 3.125 cm, range -204.781..1843.188 m), and it
   says these are "similar to the ones used on Everon". The 2 m figure is from a community tool, for Arland. See §4.3.
   https://community.bistudio.com/wiki/Arma_Reforger:Terrain_Tutorial
2. **Bake Selection** is documented: it bakes the selected entities' terrain changes (e.g. a building flattening
   a slope) into the base heightmap, so they stay if the entity moves or is deleted. §4.5
3. **Sculpt brushes are Sculpt, Flatten, Smooth and Noise** (Perlin noise). Sculpt Strength is 0..500 (0..40 is
   Paint's). §4.5
4. **Fix block border** is under **Manage > Surface Map**, not Paint. §4.5, §8
5. **Holes:** the wiki says holes and disabled blocks hide the terrain, with a "show terrain in holes" option. It
   does **not** say the hidden terrain can still be walked on; that claim is removed. §4.5
6. **Origin:** it is the GenericTerrainEntity's position that should be [0,0,0]
   (World_Editor:_Terrain_Preparation_Tutorial), not "the world's position". §4.2
7. **Road generator needs a spline**; polylines are not supported. §4.8
8. **Operators page:** it confirms integer division floors. It does **not** mention float-to-int truncation or
   division by zero crashing; those are now marked unverified. §5.1
9. **Dummy material** on import is described on the Prop Creation page, not Materials Preview. §6.1, §7.2
10. **Reload WB Scripts** is listed on the Resource Manager page (Plugins menu), not the Script Editor page. §5.3

Confirmed by the full pages: project name characters (plus: never create a project in OneDrive), only the GUID
matters to the engine (Workbench_Metadata), runtime files without `.meta` warn (.ent, .et, .json, .edds; not
.fbx, .tiff, .tga), Copy Resource Name(s)/GUID(s), 5 surfaces per block and 500% totals, Ctrl+X diagnostics,
Rebuild Height Map and Rebuild terrain materials, Flatten with Space, Alt+LMB lowers, generators must be a direct
child of their shape since 1.0.0 (7 generators), Floaters Finder Ctrl+Alt+PgUp, Object Brush (Space, per
hectare), Vector Tool Ctrl/Alt clicks, Relative Y flag, red/blue hierarchy colours, Esc/F10, only same-module
classes can be modded, OnPostInit/EOnInit, BeginEntityAction and comma-separated array values
(WorldEditorAPI_Usage), collider prefixes incl. UCS_/UCL_/OCC_, BTRLike navmesh, Export Map Data, `_NHO`
textures, Workshop name max 30 characters.


### 0.4 Second wiki check (search index only, 2026-12-10)
Every community.bistudio.com request (pages, `?action=raw`, `api.php`, script API docs) returned HTTP 403 behind
a bot check, and the web archive could not be fetched. The bot check was not bypassed. Sections 4 and 6 were
checked against the search index's copy of each page instead; sections 2, 3, 5 and 7 were not checked.

Corrected:
1. Default height step is **0.03125 m**, not 0.0315 m. §4.3
2. **Forest generator** treats every shape as closed, treats splines as polylines, needs 3+ points. §4.8
3. **Terrain holes** are in the Terrain Tool's Holes section, not Paint > Extra Surface Layer Operations. §6.2
4. "64 m block" is only true at 2 m cells (48 m at the recommended 1.5 m). §6.1

Added [WIKI-idx]: Static and Feature flags, `.layer` Flags example 524291, Vector Tool V, `GenericTerrain_Default.et`,
`.bttile` vs `.ttile`, Reforger's 2 m structure grid.

Open questions, per the search index:
- Terrain Tool on a sub-scene of Everon/Arland: not found.
- A text-written terrain generator re-sculpting on world open: not found.
- Walking where a hole is cut: not found.
- Sculpt brushes: Sculpt, Flatten, Smooth, Noise (already in §4.5).
- Fixing texture smear on steep slopes: not found.
- `.layout` and `.bt` syntax, decal material properties, full script module list: not checked.

Not found in the index (may still be on the full pages): about 25 claims in §4 and §6, including Claim/Release
Tiles, brush shapes, the first-layer-cannot-be-removed rule and the dummy-material note.

---

## 1. Sources and tags

| Tag | Meaning |
|---|---|
| **[FILE]** | Seen directly in an official Bohemia file. Strongest evidence. |
| **[WIKI]** | From a BI wiki page (URL given). Checked against the full page on 2026-12-10. |
| **[WIKI-idx]** | From the search index's copy of a BI wiki page (URL given). Not checked against the live page. |
| **[API]** | From a search snippet of the online Script API docs. |
| **[COMM]** | Community source (Workshop page, forum, third-party GitHub). |
| **[INF]** | Reviewer or researcher inference. Not confirmed. |

Official files used:
- Samples: https://github.com/BohemiaInteractive/Arma-Reforger-Samples (commit `83f1239`, 16 Apr 2025, 2,392
  files, 13 addons). Paths below like `SampleMod_Main/...` are relative to its root.
- **Script dump, build 1.9.0.42**: https://github.com/BohemiaInteractive/Arma-Reforger-Script-Diff (commit
  `47ce41b`, 26 Nov 2026). It holds the full vanilla script source and the generated engine API declarations.
  It is the best way to check any class or method name, and it is searchable with `gh search code`.
- Misc: https://github.com/BohemiaInteractive/Arma-Reforger-Misc (`Terrains/TestWorld/TestWorld_default.layer`).
- Wiki hub: https://community.bistudio.com/wiki/Category:Arma_Reforger
- Online API: https://community.bistudio.com/wikidata/external-data/arma-reforger/ArmaReforgerScriptAPIPublic/
  (game, `SCR_*`) and https://community.bistudio.com/wikidata/external-data/arma-reforger/EnfusionScriptAPIPublic/
  (engine). The API docs also ship with Arma Reforger Tools in `Workbench\docs`. [WIKI]

---

## 2. Projects, resources, GUIDs

### 2.1 Projects (.gproj)
- An addon is a folder with a `.gproj` at its root. Create it in the launcher with **Create New**. Arma Reforger
  is the default dependency. Names may only use letters, numbers, spaces, dashes, underscores and dots. If you
  rename the `.gproj`, add it to the launcher's Projects list again. **Never put a project in a OneDrive folder**
  (it fails to load), and pick a folder the Windows user can write to (Documents, not Program Files). [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:Mod_Project_Setup
- A project will not load if a dependency (or a dependency's dependency) is missing. Find a missing one by
  appending its GUID to `https://reforger.armaplatform.com/workshop/`. [WIKI] same URL;
  https://feedback.bistudio.com/T167592
- To load vanilla data: **Add Project > Add Existing Project**, pick `ArmaReforger.gproj` in the game's
  `addons/data`. [COMM] https://forums.bohemia.net/forums/topic/287110-tutorial-how-to-setup-a-coop-mission/
- Syntax [FILE] `SampleMod_WorkbenchPlugin/addon.gproj`:
```
GameProject {
 ID "SampleMod_WorkbenchPlugin"
 GUID "5614E4816F653D1A"
 TITLE "Sample Mod - Workbench Plugin"
 Dependencies {
  "58D0FB3206B6F859"
 }
 Configurations {
  GameProjectConfig PC {
  }
  GameProjectConfig HEADLESS {
  }
  GameProjectConfig XBOX_ONE {
  }
  GameProjectConfig XBOX_SERIES {
  }
  GameProjectConfig PS4 {
  }
 }
}
```
- `58D0FB3206B6F859` is in 12 of the 13 sample gprojs, so it is the base game's GUID. [FILE count; meaning INF]
  A dependency can be indirect (`SampleMod_Replacement` depends only on SampleMod_Main). The file name can be
  anything. [FILE]
- String tables are registered under `GameProjectConfig PC { WidgetManagerSettings ... StringTables ... }`.
  [FILE] `SampleMod_NewProp/SampleMod_NewProp.gproj`
- Mods load in dependency order; without a dependency the order is not guaranteed. [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:Scripting_Modding
- Folder layout mirrors vanilla: `Assets/ Prefabs/ PrefabsEditable/ Configs/ Scripts/<Module>/ UI/ Language/
  Sounds/ Particles/ Worlds/ Missions/ Common/Materials/Game/`. [FILE]
  https://community.bistudio.com/wiki/Arma_Reforger:Directory_Structure

### 2.2 ResourceName, GUIDs, .meta
- Every reference is `"{16-hex GUID}relative/path.ext"`. [FILE]
- **The GUID is authoritative and the path is a hint.** The wiki: the path is "informational, only the GUID is
  relevant to the engine". Samples also refer to the same GUID with different paths, and several `.meta` `Name`
  lines hold stale paths. [WIKI + FILE] https://community.bistudio.com/wiki/Arma_Reforger:Workbench_Metadata
- A `.meta` is created when a resource is registered or created in Workbench. Scripts have none. The GUID is
  generated from path and name. Moving or renaming in Workbench keeps it. [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:Workbench_Metadata .
  Moving a file in Explorer without its `.meta` breaks links. [INF]
- Two addons that create a file at the same path can get the same GUID. [COMM] https://feedback.bistudio.com/T165870
- The Log Console warns when a runtime file (`.ent`, `.et`, `.json`, `.edds`) has no `.meta`. Source files
  (`.fbx`, `.tiff`, `.tga`) are exempt. [WIKI]
- Resource Browser: **Copy Resource GUID(s)** copies the GUID only; **Copy Resource Name(s)** copies
  `{GUID}path`. [WIKI] https://community.bistudio.com/wiki/Arma_Reforger:Resource_Manager
- `.meta` syntax [FILE] `SampleMod_Replacement/Prefabs/Weapons/Rifles/Rifle_AK74.et.meta`:
```
MetaFileClass {
 Name "{FA5C25BF66A53DCF}Prefabs/Weapons/Rifles/Rifle_AK74.et"
 Configurations {
  EntityTemplateResourceClass PC {
  }
  EntityTemplateResourceClass XBOX_ONE : PC {
  }
  EntityTemplateResourceClass PS4 : PC {
  }
  EntityTemplateResourceClass HEADLESS : PC {
  }
 }
}
```
  Resource-class keyword by type: `EntityTemplateResourceClass` (.et), `EMATResourceClass` (.emat),
  `FBXResourceClass` (.xob), `TIFFResourceClass`/`PNGResourceClass`/`TGAResourceClass`/`HDRResourceClass`
  (.edds, named after the source), `TXAResourceClass` (.anm), `TerrainResourceClass` (.terr). [FILE]
- **Register** creates the `.meta`. **Register and Import** also converts the source. **Reimport** converts again
  (`.fbx` to `.xob`, `.tif` to `.edds`). Other tools: Find Linked Resources, Validate Prefabs, Batch Resource
  Processor, Resave plugins. [WIKI] Resource_Manager URL

### 2.3 Changing vanilla data [WIKI] https://community.bistudio.com/wiki/Arma_Reforger:Data_Modding_Basics
| Method | Effect | GUID | For |
|---|---|---|---|
| Override ("Override in <addon>") | new file, same GUID, only your changes, merged | same | .et, .conf, .layout |
| Replace | whole resource swapped | same | binary .xob, .edds |
| Duplicate | full copy | new | .et, .conf, .layout |
| Inherit | child storing only differences | new | .et, .conf, .layout (.emat per table summary) |

- Worked override [FILE] `SampleMod_NewProp/Prefabs/Editor/Modes/EditorModeEdit.et`: same GUID as vanilla
  `{59EF8ECAE1DCD417}`, holds only the added registry.
- Hand override rule [INF]: copy the original's GUID into the `.meta`, keep the parent line and `ID`, write only
  changed components, and reuse the original component GUIDs, or they are added as new components. Prefer
  Workbench's "Override in".
- **Never copy a `.et` together with its `.meta` in Explorer.** Two files would share one GUID. [INF]

---

## 3. The text file format (prefabs, layers, configs, materials)

### 3.1 Text versus binary [FILE, checked with `file`]
| Text (hand-editable with care) | Binary (never hand-edit; regenerate in Workbench) |
|---|---|
| `.gproj .meta .et .ct .conf .emat .gamemat .ptc .st .layer .ent .pap .siga .sig .acp .aw .ast .asi .agr .agf .txo .txa .c .desc` | `.xob` (IFF), `.anm` (IFF), `.edds/.dds`, `.terr`, `.ttile`, `.bterr` (IFF), `.nmn`, `.ntile`, `.topo` (not checked) |

`.layout` and `.bt` are probably text [INF, no sample]. Sources: `.fbx`, `.tif`, `.tga`, `.png`, `.wav`.

### 3.2 Grammar [FILE, all text samples]
- `ClassName [Name] ["{GUID}"] [: "{parentGUID}path"] { ... }`
- Properties: `Key value`, `Key "string"`, `Key x y z`, `Key { v1 v2 }`, `Key ClassName "{GUID}" { ... }`,
  `Key ClassName "{GUID}" : "{confGUID}path.conf" { }`, named element `EntitySlotInfo Wing_L { ... }`.
- Keys with spaces are quoted: `"Initial Day Time" 10.009`.
- One-space indent. No semicolons, commas or `=`. Booleans `0/1`. Enums are bare words. Localised strings start
  with `#`. No `//` comments seen in data files.

### 3.3 Prefabs (.et) [FILE] `SampleMod_NewProp/Prefabs/Props/Military/Camps/PortableDesk_01_Base.et` (shortened)
```
GenericEntity : "{4CC2C69DE1AEF103}Prefabs/Props/Core/Destructible_Props_Base.et" {
 ID "5244BAE9DBC0BBF7"
 components {
  MeshObject "{5872F0EB7FA40561}" {
   Object "{411A617924FC3D61}Assets/Props/Military/Camps/PortableDesk_01/PortableDesk_01.xob"
  }
  RigidBody "{5872F0EB7DFB5A9D}" {
   ResponseIndex "SmallDestructible"
  }
  RplComponent "{5624A88DC2D9928D}" {
   Enabled 1
  }
 }
 coords 9.563 6.016 2.712
 Flags 3
}
```
- A child prefab overrides a parent component by repeating the same class and the same component GUID with only
  the changed members. A child prefab keeps the parent's `ID`. [FILE]
- Material override on a prefab (the `.xob` is untouched) [FILE] `PortableDesk_01_Olive.et`:
  `MeshObject "{...}" { Materials { MaterialAssignClass "{...}" { SourceMaterial "portabledesk_01_olive_co"
  AssignedMaterial "{B99A38534DECBF62}.../portabledesk_01_olive.emat" } } }`
- Slots: `SlotManagerComponent { Slots { EntitySlotInfo Wing_L { Prefab "{GUID}x.et" } } }`. [FILE]
- Inherit from a vanilla base prefab where you can. Duplicate only for a fully independent copy. Instance changes
  stay on the instance until **Apply to prefab**. Prefab edits are written on **save** (Ctrl+S). [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:Prefabs_Basics

### 3.4 Configs, string tables
- `.conf` [FILE] `SampleMod_Main/Configs/Arsenal/ArsenalConfig_SampleMod.conf`:
  `SCR_ArsenalItemListConfig { m_aArsenalItems { SCR_ArsenalItem "{GUID}" { m_ItemResourceName "{...}.et"
  m_eItemType RIFLE } } }`. Configs and elements can inherit (`: "{GUID}path.conf"`). `.ct` (component templates)
  use the same syntax. [FILE]
- `.st`: `StringTable { Items { CustomStringTableItem "{GUID}" { Id "..." Target_en_us "..." } } }`. Refer to it as
  `"#<Id>"`. [FILE]

### 3.5 Hand-editing rules [INF]
1. Close the world/resource in Workbench first, or Workbench may overwrite your edit on save.
2. Never invent a `{GUID}` for an existing resource; copy it from its `.meta` `Name` line.
3. Keep component GUIDs, child `ID`s and parent lines intact. Do not touch `BSP`. Do not invent `Flags`.
4. Afterwards, open in Workbench and save there so it parses and normalises the file.

---

## 4. World Editor and terrain

### 4.1 Interface [WIKI] https://community.bistudio.com/wiki/Arma_Reforger:World_Editor
- Top bar: basic actions, basic tools, scripted tools, plus Navmesh Tool, Weather Editor and Measure Tool.
- Hierarchy: entities grouped in **layers**; red = plain entity, blue = prefab instance.
- Object Properties > General > Flags: Traceable, Visible, Proxy, Editor Only, **Relative Y** ("altitude relative
  to the surface below it"). The list also has **Static** and **Feature** (drawn at any distance). [WIKI-idx]
- `.layer` `Flags` is one integer combining these checkboxes; the wiki's example **524291 = Traceable + Visible +
  Relative Y**. Single-flag values are not listed (524291 = 0x80003 suggests Relative Y = 0x80000 [INF]).
  [WIKI-idx] https://community.bistudio.com/wiki/Arma_Reforger:BaseContainer_Usage
- Shortcuts from snippets: Load World Ctrl+O, Save World Ctrl+S, Esc leaves play preview (F10 hard-coded too),
  Terrain Tool Ctrl+T.
- Transform tools: **Ground Manipulation** moves across surfaces (the Q shortcut is not on its wiki page); on the
  gizmo Ctrl+drag = elevation, Shift+drag = 2D rotation; off the gizmo Ctrl or Shift+drag = 3D rotation; settings
  for horizontal/vertical/rotation snap steps, Snap separately, Rotate separately. **Move (W)**,
  **Rotate (E)**, gizmo space toggle X. [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:World_Editor:_Ground_Manipulation_Tool
- Known bug: on 1.4.0.48, "Snap entities to terrain" could not be turned off and sometimes distorted objects.
  [COMM] https://feedback.bistudio.com/T193685
- Entity-check plugins [FILE] dump `scripts/WorkbenchGame/WorldEditor/`: **Floaters Finder** (Ctrl+Alt+Page Up),
  **Normal Aligned Floaters Finder** (Ctrl+Alt+Shift+PageUp), **Snap and Orient Entities to Terrain**
  (Ctrl+PageDown), **Terrain Edges Finder** ("Detect rough vertices on terrain", category Terrain),
  `SCR_TerrainSlopeViewerPlugin`, `SCR_EntityFlagsManagerPlugin`. Wiki page:
  https://community.bistudio.com/wiki/Arma_Reforger:Floaters_Finder_Plugin
- **Object Brush** (`SCR_ObjectBrushTool`): paints prefabs; Radius, Strength (per hectare), Alt+LMB straight line,
  hold Space to delete what it placed. [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:World_Editor:_Object_Brush_Scripted_Tool
- Shapes: Polyline or Spline, open or closed. Vector Tool: Ctrl+LMB adds a point after, Alt+LMB before; snap to
  terrain option. Right-click a shape to create generators on it. Vector Tool shortcut **V**. [WIKI; V: WIKI-idx]
  https://community.bistudio.com/wiki/Arma_Reforger:World_Editor:_Vector_Tool

### 4.2 Create a world
- "Create new World": **Base scene** (new) or **Sub-scene** (a layer set on top of an existing world). [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:World_Editor:_Terrain_Preparation_Tutorial ;
  https://community.bistudio.com/wiki/Arma_Reforger:New_Terrain_Setup
- Set the **GenericTerrainEntity's** position to [0,0,0]; terrain collision and Terrain Tools can misbehave
  otherwise. [WIKI] https://community.bistudio.com/wiki/Arma_Reforger:World_Editor:_Terrain_Preparation_Tutorial
- A world has at most one terrain. [WIKI] Terrain:_Terrain_Entity
- Use the `GenericTerrain_Default.et` prefab: it sets the Terrain Layer Preset; without it vehicle wheels can
  misbehave. [WIKI-idx] https://community.bistudio.com/wiki/Arma_Reforger:New_Terrain_Setup
- `.bttile` holds the imported heightmap without road/script edits; `.ttile` holds the runtime version with baked
  changes. [WIKI-idx] https://community.bistudio.com/wiki/Arma_Reforger:World_Editor:_Terrain_Creation_Tool
- Right-click the terrain entity > "Create new terrain", set grid values. [WIKI]
- **Always save and reload the world after importing a heightmap.** [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:Terrain_Tutorial

### 4.3 Terrain grid
- **Terrain size = grid size x cell size.** Grid size counts faces: 512 faces = 513 vertices. [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:Terrain:_Terrain_Entity
- Heights are 16-bit integers; default step 0.03125 m (3.125 cm; smaller step = more precision, less range). Example: 3.125 cm
  step gives -204.781..1843.188 m. [WIKI] Terrain_Tutorial; default step [WIKI-idx]
  https://community.bistudio.com/wiki/Arma_Reforger:Terrain:_Terrain_Entity
- The same tutorial says Reforger structures are designed around a **2 m grid** and suggests about 2 m resolution
  for your own data. [WIKI-idx] https://community.bistudio.com/wiki/Arma_Reforger:Terrain_Tutorial
- Blocks are 33 x 33 vertices (32 x 32 cells); tiles group blocks. [WIKI, generic Enfusion]
  https://community.bistudio.com/wiki/Game_Editor_(Workbench)_Creating_New_Terrain . The sample confirms
  33-vertex blocks (§4.4).
- **Vanilla maps use 1.5-2 m cells.** The wiki's recommended settings are 1.5 m cells, block 33 x 33 vertices
  (48 m), tile 129 x 129 (192 m), 8193 x 8193 vertices (12,288 m), "similar to the ones used on Everon", and it
  advises staying close to them because engine optimisation and QA assume them. [WIKI] Terrain_Tutorial.
  A community tool's code says Arland is 16 x 16 tiles of 129 x 129 vertices with 2 m cells (4,096 m). [COMM]
  https://github.com/steffenbk/Arma-Reforger-Terrain-Deformation-Builder-Plugin (`Tools/mud_holes.py`,
  `ttile_holes.py`)
- **Consequence for trenches:** a 1.5-2 m grid cannot form a vertical wall or a 1 m wide trench by itself. One
  vertex step spans a whole cell horizontally, so the steepest possible "wall" is a slope across a cell. [INF from
  the grid facts]

### 4.4 Terrain files [FILE] `SampleMod_Main/Worlds/Modding/Terrain/`
| File | Type | Content |
|---|---|---|
| `Terrain.terr` (170 bytes) | binary IFF `FORM..TERR` | chunks `VERS HEAD TEXS MATS GRAS`; MATS lists surface `.emat` paths |
| `Terrain.terr.meta` | text | `TerrainResourceClass PC { BlocksPerTile 4 TilesCount 1 LayerSource/NormalSource/SuperSource ... }` |
| `.Data/Terrain_0.ttile` | binary IFF | chunks `VERS HGHT BERR LRS2 TMAT BMAT x16` (16 blocks) |
| `.Data/Terrain_0_normal.edds` | binary | runtime normal map |
| `.EditorData/Terrain.bterr`, `Terrain_0.bterr` | binary IFF (`EDTR`) | editor source data |
| `.EditorData/Terrain_0_normal.dds` | DDS | editor normal map |
| `.EditorData/NormTex.desc` | text | `NormGenDescClass { Interpolation vertices MinDegAngle 30 MaxDegAngle 45 Intensity 1 TexSize 256 }` |

- Decoded `HEAD` (little-endian values; chunk sizes are big-endian): `129, 129, 33, 4, 2.0, 0.03125, -204.78125, 7`.
  Read as: 129 x 129 vertices, 33 vertices per block, 4 blocks per tile side, **2.0 m cell**, **0.03125 m height
  step**, height offset -204.78 m (matches the wiki's range example). [FILE bytes; field meanings INF]
- Holes add a `HOLE` chunk to `.ttile` (per block a 32 x 32 bitmask), inserted after `BERR`. [COMM, unofficial
  "throwaway test"] steffenbk `Tools/ttile_holes.py`
- **Do not hand-edit terrain binaries.** [INF]
- `.topo` = 2D map data. [WIKI] https://community.bistudio.com/wiki/Arma_Reforger:File_Types

### 4.5 Terrain Tool (Ctrl+T): Manage, Sculpt, Paint, Info & Diags
[WIKI] https://community.bistudio.com/wiki/Arma_Reforger:World_Editor:_Terrain_Creation_Tool
- **Manage:** Import heightmap (`.asc` or 16-bit `.png`; PNG needs Resampling to set real altitude), flip X/Z;
  Export **Base** (raw) or **Modified** (with generator/script changes); **Rebuild Height Map** (re-syncs with roads
  and buildings); **Bake Selection** (bakes the selected entities' terrain changes into the base heightmap, so a
  building's flattening stays when the building is moved or deleted); **Generate Normal Map** (interpolation angles
  only in Auto mode); **Import satellite map**; under Surface Map, **Fix block border** (hard edges between
  neighbouring blocks) and **Rebuild terrain materials** (bad layer reimport, missing clutter, broken material
  tracing); **Claim/Release Tiles** (lock tiles to your account). The page warns to save often: imported height
  maps, normal maps and layer maps are not saved to file by the operation itself. [WIKI] The "Set normal map
  options" prompt on the first edit is not on this page. [unverified]
- **Sculpt:** Sculpt (LMB raise, **Alt+LMB lower**), **Flatten** (to an absolute Height; **Space** picks the
  height under the cursor), **Smooth** (softens edges), **Noise** (Perlin noise). Settings: Strength 0..500,
  Radius 0..200 m, Falloff 0..100, Angle 0..360; shape Linear/Smooth/Sphere/Inverted Sphere, type
  Round/Rect/User (the Sculpt section says user brushes come from `Data\Brushes`, the Paint section says
  `root/Brushes`, e.g. `root/Brushes/blot.png`). Controls: Shift+mouse up/down = strength (or height),
  Ctrl+mouse = radius, Ctrl+Shift+mouse = falloff, Ctrl+Shift+wheel = angle. No Ramp, Erosion or Terrace brush is
  listed. Official tip: work large first, set depth with Flatten, then Smooth. [WIKI]; Smooth is CPU-heavy [COMM]
  https://steamcommunity.com/sharedfiles/filedetails/?id=2811365502
- **Paint:** paints surface materials; each surface is a mask, importable/exportable as PNG. Strength 0..40,
  Radius 0..200, Falloff 0..100, Angle 0..360. **Limit: 5 surfaces per block** (as of 0.9.5); per-block
  percentages can total 500%. The first surface layer is the default and cannot be removed. Extra Surface Layer
  Operations: change a layer's material, clear a mask, fill all, remove a layer, import/export a mask (one or all).
  [WIKI]
- **Holes** (section marked 1.7): Add/Remove Hole and Enable/Disable Block hide the terrain; options show terrain
  in holes and disabled blocks, and highlight them. Whether the hidden terrain can still be walked on is **not
  stated**. [WIKI]
- **Info & Diags:** surface layers per block under the cursor; **Ctrl+X** shows painted layers in diagnostic
  colours; right-click a surface to **Merge** or **Replace** it in a block; a 3 x 3 grid shows red where a block
  has hit the 5-surface limit. [WIKI]
- Script API equivalents (1.9.0.42) [FILE dump]: heights yes (`Get/SetTerrainSurfaceTile`), surface masks only
  export (`ExportSurfaceMasks`) and list (`GetSurfaceMaterials`). **No public method to paint surfaces or cut
  holes.**

### 4.6 Terrain surface materials
[FILE] `SampleMod_Main/Terrains/Common/Surfaces/Ground_Checker_01.emat`:
```
TerrainMaterial {
 SurfaceProperties "{B701566F3B8A0DF6}Common/Materials/Game/metal_sheet.gamemat"
 BCRMap "{CEC22BEFF6039E37}Terrains/Common/Surfaces/Data/BasicSurface_checker_BCR.edds"
 NHOMap "{E9F560ABF545D820}Terrains/Common/Surfaces/Data/BasicSurface_checker_NHO.edds"
 WetnessScale 0
 PorosityScale 0
 WaterAccumDetail 0
 WaterAccumMiddle 0
}
```
`SurfaceProperties` links the `.gamemat` (physics, sound, hit effects). Clutter is tied to terrain materials;
"Rebuild terrain materials" fixes missing clutter. [WIKI] The exact clutter key was not found.

### 4.7 Editing an existing map (Everon, Arland): CONFLICTING
- Placing and hiding objects: make your world a **sub-scene** of the map and work in your own layers. [FILE]
  `CTI_Campaign_Eden_base.ent` (`SubScene { Parent "{853E92315D1D9EFE}worlds/Eden/Eden.ent" }`); [COMM]
  https://reforger.armaplatform.com/workshop/5113E88E6AD20A2E
- **Sculpting a vanilla map's terrain is not confirmed to work.** The Terrain Deformation tool's code says that for
  terrains from the game's paks the World Editor terrain tools stay locked (user-tested), and that it writes cut
  copies of the tiles into the mod at the same path to override them. [COMM] steffenbk `Tools/mud_build.py`. A
  Steam thread reports a locked Eden world. [COMM]
  https://steamcommunity.com/app/1874880/discussions/0/3419934180307700242 . Treat "sculpt a trench on Everon"
  as unverified until the user tries the Terrain Tool in a sub-scene.

### 4.8 Generators
[WIKI] https://community.bistudio.com/wiki/Category:Arma_Reforger/Modding/Official_Tools/World_Editor_Generators
- Seven generators: Forest, Lake, Power Line, Prefab, River, Road, Wall. **Since 1.0.0 a generator must be a
  direct child of its Shape.** Generator prefabs live under `Prefabs/WEGenerators/`.
- Road: **spline only (polylines are not supported)**; Shape > RoadGeneratorEntity > RoadEntity; terrain options
  adjust height map, falloff widths; can dig or extrude terrain along the spline. [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:World_Editor:_Road_Generator
- Lake: closed shape; crossing lines render the surface upside down. River: open shape (at least 2 points).
  Prefab/Wall/Power Line: polyline or spline; Prefab and Wall need at least 2 points. **Forest treats every shape
  as closed, treats a spline as a polyline, and needs at least 3 points.** [WIKI-idx]
  https://community.bistudio.com/wiki/Arma_Reforger:World_Editor:_Forest_Generator ;
  https://community.bistudio.com/wiki/Arma_Reforger:World_Editor:_Prefab_Generator ;
  https://community.bistudio.com/wiki/Arma_Reforger:World_Editor:_Wall_Generator
- **Terrain-shaping generators** [FILE] dump `scripts/Game/Generators/`:
  `SCR_LineTerrainShaperGeneratorBaseEntity` adds the attributes `m_bSculptTerrain` ("Adjust terrain's Y around
  the track to fit the spline's location"), `m_iTerrainSculptingPriority`, `m_fTerrainSculptingPathWidth`
  (default 10, flat width) and `m_fTerrainSculptingFallOffWidth` (default 20). Its subclasses are
  **`SCR_LineTerrainShaperGeneratorEntity`** (pure terrain shaper), **`PrefabGeneratorEntity`**,
  **`WallGeneratorEntity`** and `SCR_PowerlineGeneratorEntity`. It calls
  `WorldEditorAPI.AddTerrainFlatterEntity(this, mins, maxs, priority, pathWidth*0.5, falloff, ...)` from
  `_WB_OnInit`, `_WB_OnCreate` and on shape changes, and `RemoveTerrainFlatterEntity` on delete. The code is
  inside `#ifdef WORKBENCH`, so it runs only in the editor.
- Generator terrain edits go into the **Modified** heightmap, not Base. Use Rebuild Height Map if out of sync.
  [WIKI]
- Spline + generator `.layer` syntax [FILE] Arma-Reforger-Misc `TestWorld_default.layer` (shortened):
```
$grp SplineShapeEntity {
 {
  coords 1014.258 0 1855.624
  Points {
   ShapePoint "{38226765C248EAA4}" {
    Position -49.408 -3.939 6.697
   }
   ShapePoint "{382267653FDF25AB}" {
    Position 104.518 12.508 -39.753
    Data {
     SplinePointData SplinePointData {
      InTangent 157.108 20.292 -3.393
      OutTangent 157.108 20.292 -3.393
     }
    }
   }
  }
  {
   RoadGeneratorEntity {
    coords -0.191 0 -0.101
    RoadWidth 4
    FalloffStartWidth 1
    RoadFalloffWidth 4
    {
     RoadEntity {
      ...generated copy of the points, Width, Material...
     }
    }
   }
  }
 }
}
```
  Point `Position` values are relative to the shape's `coords`. [INF] The `RoadEntity` block is generator output.
  [INF]

### 4.9 Environment, map, navmesh, game mode
- World entity keys [FILE] `Assets_Showcase_Base_Layers/default.layer` and Misc `TestWorld_default.layer`:
  `SkyPreset`, `PlanetPreset { ... }`, `CloudsRenderer SkyVolCloudsRenderer`, `CloudsPreset`, `LensFlaresConfig`,
  `OceanMaterial "{5BD82BC098CB7A2C}Terrains/Common/Water/Ocean/ocean.emat"`, `OceanSimulation "...oceanSimFlat.emat"`.
  `BSP`, `boundMins`, `boundMaxs` are generated; never edit them.
- Base layer system entities [FILE]: `GenericTerrainEntity`, `ChimeraSunAndMoon` (MainLighting.et),
  `TimeAndWeatherManagerEntity`, `EnvironmentProbeEntity`, `SCR_CameraManager`, `SCR_AIWorld`,
  `DestructionManager`, `SCR_MPDestructionManager`, `ScriptedChatEntity`, PrefabCache, ForestSyncManager, sound
  entities. Set latitude/longitude; sun and weather depend on them. [WIKI] New_Terrain_Setup. One report says
  placing TimeAndWeatherManager crashed the tools; save first. [COMM] https://feedback.bistudio.com/T167095
- 2D map: place a **MapEntity** (`.topo` geometry + satellite `.edds`); export via **Export Map Data**
  (Geometry2D). "Could not export 2D map data" is usually a missing MapEntity. [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:2D_Map_Creation ; [COMM]
  https://forums.bohemia.net/forums/topic/238798-tutorial-creating-a-ingame-map-for-your-custom-terrain/
- Navmesh: Navmesh Tool, pick a project (Soldiers, BTRLike), generate, set the file in `SCR_AIWorld >
  NavmeshWorldComponent > NavmeshSettings > NavmeshFilesConfig > NavmeshFile` [FILE wiring, default.layer].
  Partial regeneration patches the base navmesh with an override file. [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:Navmesh_Tutorial . Soldiers and vehicles are separate
  navmeshes; patch both. [COMM] https://feedback.bistudio.com/T183536 . `.nmn`/`.ntile` are binary.
- Game mode: `SCR_BaseGameMode` + Faction Manager + Loadout Manager + respawn component. [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:General_Game_Mode_Setup . Full minimal example [FILE]
  `Assets_Showcase_Base_Layers/mission.layer`. Plugins > Game Mode Setup wizard [COMM].
- A scenario needs a mission header [FILE] `SampleMod_Main/Missions/SampleMod_ShowcaseBasic.conf`:
  `SCR_MissionHeader { World "{AA1C7FBA7756E0AC}Worlds/Modding/Assets_Showcase_Basic.ent" m_sName "..." }`.

### 4.10 `.ent` and `.layer` syntax [FILE]
- Layout: `Worlds/X.ent` (can be 0 bytes) + `X.ent.meta` + `X_Layers/<name>.layer`. Older layout:
  `<World>_default.layer` next to the `.ent`. Layers open only through the `.ent`. [FILE]; [WIKI] File_Types
- Sub-scene `.ent`: `SubScene { Parent "{GUID}path.ent" }` then optional `Layer <name> { Index N }` blocks.
  A sub-scene can be the parent of another sub-scene (`CTI_Campaign_Eden_SampleFaction_01.ent`). [FILE]
- Entity:
```
<Class> [<Name>] [: "{PREFABGUID}Path/Prefab.et"] {
 [components { <ComponentClass> "{COMPGUID}" { <member> <value> } }]
 coords X Y Z
 [angleX pitch] [angleY yaw] [angleZ roll]
 [scale S]
 [Flags N]
 [<member overrides>]
 [{ <child entities or child overrides> }]
}
```
- `coords` in metres, **Y up**; children's coords are relative to the parent [INF from small values].
  `angle*` in degrees; `angleY` = heading [INF, matches the sample tool]. Angles and scale are usually left out
  when default, but `angleY 0` lines do occur.
- `$grp <Class> : "{GUID}prefab" { { coords ... } { coords ... } }` groups instances of one prefab; named members
  use `Name { ... }`.
- Child overrides of a prefab/composition: nested `{ <Class> { ID "<16 hex>" ... } }`. Component overrides by GUID:
  `RigidBody "{5872F0EB7DFB5A9D}" { Static 0 }`.
- Non-prefab entities can carry inline components: `MeshObject { Object "{GUID}x.xob" }` +
  `RigidBody { ModelGeometry 1 Static 1 }`. [FILE] blocks.layer
- `Flags` values seen: 3, 1027, 1048576, 1048579, 1049603, 2097155, 4194307. Meanings not confirmed.
- Coords Y is absolute (unless Relative Y). Moving X/Z by hand does not follow terrain; use
  `GetTerrainSurfaceY(x, z)` in a plugin, or snap in the editor. [INF]

---

## 5. Enforce Script, plugins and the World Editor API

### 5.1 Language [WIKI unless marked]
- C#-like, case-sensitive, strongly typed. Integer division floors (`5 / 3` is 1); `%` works on integers only;
  `"test" + 3` is fine but `3 + "test"` is a parse error; `>>` keeps the sign. [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:Scripting:_Operators . Float-to-int truncation and division by
  zero crashing are not on that page. [unverified]
- No ternary operator. [COMM] https://stardz-team.github.io/DayZ-Modding-Wiki/en/01-enforce-script/12-gotchas ;
  consistent with the official dump (none found).
- Reference counting, no GC. Variables are weak by default; `ref` marks strong and is only valid on class members
  and template args, never in signatures or on value types. A new object held only by a weak member is deleted at
  once. https://community.bistudio.com/wiki/Arma_Reforger:Scripting:_Automatic_Reference_Counting ;
  https://reforger.armaplatform.com/news/modding-update-scripting-1-1
- `out`/`inout` params; overloads need exact matches; null check `if (!obj)`; `Print` not `print`;
  `foreach (int i, T e : arr)`; `string.Format("%1", a)`; `Type.Cast(x)`; `thread Fn(); Sleep(ms)`. [WIKI + FILE]
- **Always use braces.** Bohemia's own `SampleResourceManagerPlugin.c` (lines 180-182) has
  `if (!handle) Print(...); return;` on separate lines, so the `return` always runs. [FILE]
- Keywords: `modded override super sealed proto native external event notnull static private protected const`.
  https://community.bistudio.com/wiki/Arma_Reforger:Scripting:_Keywords
- Conventions: own mod tag prefix (BI uses `SCR_`), `m_` + type letter (`m_s m_i m_f m_b m_a m_e`).
  https://community.bistudio.com/wiki/Arma_Reforger:Scripting:_Conventions

### 5.2 Modules and modding
- Scripts live in `Scripts/<Module>/`: gameplay in `Scripts/Game/`, Workbench plugins in `Scripts/WorkbenchGame/`.
  [FILE samples]. Official module folders: Autotest, Core, Game, GameCode, GameLib, Workbench, WorkbenchCommon,
  WorkbenchGame, WorkbenchGameCommon. [FILE dump] Workbench plugin code is wrapped in `#ifdef WORKBENCH`. [FILE]
- Only classes in the same module can be modded. [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:Object_Oriented_Programming_Advanced_Usage
- `modded class X : Base { override void M(...) { super.M(...); ... } }`; signatures must match exactly,
  including defaults; leaving out `super` replaces the body. [FILE]
  `SampleMod_ModdedScript/Scripts/Game/GameMode/Scoring/Modded/SCR_BaseScoringSystemComponent.c`. Since 1.1 modded
  classes can access private members. [WIKI] 1.1 news URL. `modded enum` adds values. [FILE]
- Components: `class TAG_XClass : ScriptComponentClass {}` + `class TAG_X : ScriptComponent`, optional
  `[ComponentEditorProps(category:, description:)]`. [FILE dump, e.g. `Game/Destruction/`]
- Lifecycle: constructor > `OnPostInit` > `EOnInit`; `EOn*` events need `SetEventMask`; FRAME costs CPU;
  Workbench-only hooks start `_WB_`. [WIKI] https://community.bistudio.com/wiki/Arma_Reforger:Entity_Lifecycle
- User actions: extend `ScriptedUserAction` and override `Init`, `CanBeShownScript`, `CanBePerformedScript`,
  `PerformAction`, `GetActionNameScript(out string)`. [FILE] `SCR_DrawerUserAction.c`
- Attributes: `[Attribute(defvalue, uiwidget, desc, params, enums, category, precision, enumType, prefabbed)]`;
  configs need `[BaseContainerProps()]`. [API/WIKI]
- `GetGame().GetCallqueue().CallLater(fn, delay = 0, repeat = false, params...)`. [FILE dump `GameLib/tools.c`]

### 5.3 Script Editor [WIKI] https://community.bistudio.com/wiki/Arma_Reforger:Script_Editor
- Build > **Validate Scripts**, **Compile and Reload Scripts**. Debugger with breakpoints and watch.
- **Reload WB Scripts** is in the Plugins menu, listed on the Resource Manager page (with Ctrl+Shift+R). [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:Resource_Manager

### 5.4 Workbench plugins and tools [FILE dump `GameLib/workbench/workbench.c`, samples]
- `WorkbenchPluginAttribute(string name, string description = "", string shortcut = "", string icon = "",
  array<string> wbModules = null, string category = "", int awesomeFontCode = 0, array<string> resourceTypes = null)`.
  Null `wbModules` = all modules. `resourceTypes` + `OnResourceContextMenu` puts it in the Resource Manager context
  menu. `WorkbenchToolAttribute` inherits it unchanged.
- Base classes: `WorkbenchPlugin`, `WorldEditorPlugin`, `ResourceManagerPlugin`, `LocalizationEditorPlugin`; tools
  extend `WorldEditorTool`. Plugin overrides: `Run()`, `Configure()`, `RunCommandline()`,
  `OnRegisterResource(...)`. Dialog: `[Attribute]` members + `[ButtonAttribute("OK")]` methods +
  `Workbench.ScriptDialog(caption, text, this)`.
- `WorldEditorTool` [FILE dump `GameLib/generated/WorkbenchAPI/Plugins/WorldEditorTool.c`]: member
  **`WorldEditorAPI m_API`**; static `UpdatePropertyPanel()`, `GetModifierKeyState(ModifierKey)`; events
  `OnKeyPressEvent/OnKeyReleaseEvent(KeyCode, bool isAutoRepeat)`, `OnMouseMoveEvent(float x, float y)`,
  `OnMousePressEvent/OnMouseReleaseEvent/OnMouseDoubleClickEvent(float x, float y, WETMouseButtonFlag)`,
  `OnWheelEvent(int)`, `OnEnterEvent`, `OnLeaveEvent`, `OnActivate`, `OnDeActivate`, `OnAfterLoadWorld`,
  `OnBeforeUnloadWorld`.
- Samples: `SampleMod_WorkbenchPlugin/Scripts/WorkbenchGame/SamplePlugins/SampleWorldEditorPlugin.c` and
  `SampleWorldEditorTool.c`. Change the plugin's `Ctrl+T` shortcut.

### 5.5 WorldEditorAPI (1.9.0.42) [FILE dump `scripts/Core/generated/WorkbenchAPI/WorldEditorAPI.c`]
Get it with `Workbench.GetModule(WorldEditor).GetApi()` or `m_API` in a tool.
- **Undo/edit wrapping:** `BeginEntityAction(string historyPointName = "", string icon = "", void userData = NULL)`
  / `EndEntityAction(string = "")`. Every entity edit goes inside. [FILE + WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:WorldEditorAPI_Usage
- **Entities:** `CreateEntity(string className, string name, int layerId, IEntitySource parent, vector coords,
  vector angles)` (className may be a prefab ResourceName, as in the sample), `CreateEntityExt(..., int traceFlags)`,
  `CreateClonedEntity`, `DeleteEntity`, `DeleteEntities(array<IEntitySource>)`, `ParentEntity`,
  `RenameEntity`, `FindEntityByName`, `FindEntityByID`, `EntityToSource`, `SourceToEntity`,
  `GetSelectedEntitiesCount`, `GetSelectedEntity(n)`, `AddToEntitySelection`, `SetEntitySelection`,
  `ClearEntitySelection`, `CreateComponent`, `DeleteComponent`, `CreateEntityTemplate`, `SaveEntityTemplate`.
- **Values:** `SetVariableValue(BaseContainer topLevel, array<ref ContainerIdPathEntry> path, string key, string
  value)`: path null for root, values are strings (`"1.5"`, vectors `"x y z"`). Nested:
  `{ new ContainerIdPathEntry("Points", 0) }`. Also `ClearVariableValue`, `CreateObjectVariableMember`,
  `CreateObjectArrayVariableMember(top, path, key, baseClassName, index)`, `RemoveObjectArrayVariableMember`,
  `SetObjectVariableMember`, `ChangeObjectClass`. `ModifyEntityKey` and `ModifyComponentKey` are `[Obsolete]`.
  The wiki says array values are comma-separated strings. [WIKI]
- **Layers:** `GetCurrentEntityLayerId()`, `GetSubsceneLayerId(int subscene, string layerPath)`,
  `CreateSubsceneLayer`, `SetEntitySubsceneLayer`, `Lock/UnlockEntityLayer`, `GetCurrentSubScene()`.
- **Picking:** `TraceWorldPos(int x, int y, TraceFlags, out start, out end, out dir, out IEntity hit = null)`,
  `GetEntityUnderCursor()`, `SetCamera(pos, lookVec)`.
- **Terrain:**
  - `float GetTerrainSurfaceY(float x, float z)` and `bool TryGetTerrainSurfaceY(x, z, out y)`: world-space height.
  - `GetTerrainResolutionX/Y(int terrainIndex = 0)`, `GetTerrainTilesX/Y(int = 0)`, `GetTerrainUnitScale(int = 0)`.
  - `bool BeginTerrainAction(string historyPointName = "", string historyPointIcon = "")`,
    `void EndTerrainAction(string = "")`.
  - `GetTerrainSurfaceTile(int terrainIndex, int tileX, int tileY, out notnull array<float> surfaceY)`: heights in
    world space, "in final form, with applied roads and other modifiers". Array size
    `(ResolutionX/TilesX) * (ResolutionY/TilesY)`.
  - `SetTerrainSurfaceTile(int terrainIndex, int tileX, int tileY, notnull array<float> surfaceY)`: array must be
    exactly that size; use inside Begin/EndTerrainAction. Official example:
```c
WorldEditorAPI api = Workbench.GetModule(WorldEditor).GetApi();
array<float> heightMap = {};
api.BeginTerrainAction();
if (api.GetTerrainSurfaceTile(0, 1, 8, heightMap))
{
	for (int i = 0; i < heightMap.Count(); i++)
		heightMap[i] = heightMap[i] + Math.RandomFloat(-0.3, 0.3);
	api.SetTerrainSurfaceTile(0, 1, 8, heightMap);
}
api.EndTerrainAction();
```
    The index order inside the array (row-major X or Z first) is not documented. Check it with a test write before
    a real edit. [INF] Writing tile "final form" heights back into the base map may bake road modifiers in. [INF]
  - `AddTerrainFlatterEntity(IEntity, vector mins, vector maxs, int priority, float falloffStart, float falloff,
    bool forceUpdate = true, ...)` / `RemoveTerrainFlatterEntity(IEntity, bool = true)`: the non-destructive
    modifier that generators use.
  - `ExportSurfaceMasks(int terrainIndex, string dir)`, `GetSurfaceMaterials(int, out array<ResourceName>)`.
  - **No public method to paint surfaces or to add holes.**
- Runtime (not editor) terrain helpers: `SCR_TerrainHelper.GetTerrainY`, `GetTerrainNormal`, `SnapToTerrain`,
  `OrientToTerrain`, `SnapAndOrientToTerrain`. [FILE dump `Game/Helpers/SCR_TerrainHelper.c`]
- Editor helpers: `SCR_WorldEditorToolHelper`, `SCR_EntitySourceHelper`, `SCR_WorldFilesHelper`. [FILE dump]

---

## 6. Building trenches and editing terrain correctly

### 6.1 Why the past trench failed (causes and fixes)
The known failure: right shape, **no ground texture inside**, **open sides you could see through**.

| Symptom | Likely cause | Fix | Confidence |
|---|---|---|---|
| Inside of the trench has no ground texture (black, grey, default checker or sky) | The trench was made from **mesh/prefab pieces with no proper material**: on import, an FBX material with no matching `.emat` gets a **dummy material** | Assign a real `.emat` in the `.xob.meta` `MaterialAssigns` or in the prefab's `MeshObject { Materials { ... } }` | [WIKI] https://community.bistudio.com/wiki/Arma_Reforger:Prop_Creation ; link to this case [INF] |
| Same | **Terrain holes** were cut and nothing fills the floor. A hole hides the terrain surface, so its texture is gone too | Do not cut holes for a trench. Lower the terrain instead, or add a floor mesh with a ground material | hole behaviour [WIKI]; link [INF] |
| Same | The floor is lowered terrain, but the trench floor and walls were never **painted** (Paint tab) with a dirt/mud surface. On steep sculpted sides, the planar-projected texture smears | Paint the trench with a dirt surface by hand in Workbench. No script API paints surfaces | [WIKI] Paint tab; API absence [FILE]; smear [INF] |
| Patches show the default layer after painting | **5 surfaces per block** limit hit | Use fewer surfaces in that block (32 x 32 cells: 64 m at 2 m cells, 48 m at 1.5 m) (Info & Diags, Ctrl+X); **Manage > Rebuild terrain materials** | [WIKI]; link [INF] |
| Walls visible from one side only; from the other side you see through | **Single-sided material** (back faces culled) or **flipped normals**. A wall seen from behind (from the field or from inside the earth) renders as nothing | Use `Cull none` on the `.emat` (double-sided), or fix normals in the 3D tool. Better: model a closed wall with thickness | `Cull none` [FILE] `SampleMod_NewWeapon/.../SampleCollimator_01/Data/glass.emat`; cull default [INF] |
| Gaps between the top of the wall and the ground | The sculpted terrain edge stops short of, or below, the prefab's top lip | Let the terrain edge overlap the wall top by a few cm, sink the prefab slightly, cover the seam with sandbags/dirt props | [INF] |
| Terrain pokes through the trench floor or walls | Terrain not dug deep or wide enough, or the cells are too coarse for the shape (1.5-2 m cells on vanilla maps) | Dig wider and deeper than the prefab footprint; kits were tested at **0.5 m and 1 m** cells | [COMM] kO_trenches https://reforger.armaplatform.com/workshop/60F65774B5CA0D1A |
| Sky visible through the ground near holes | Engine terrain occlusion still uses the hidden heights under holes | A community tool lowers the hidden heights under its holes by 1 m ("TRENCH SKY GAP") | [COMM] steffenbk `Tools/mud_build.py` |
| Light leaks / see-through gaps in dugout or module joints | Gaps in the mesh itself, or no closed back wall | Close the mesh; add hidden colliders behind walls so players cannot clip into the earth | [COMM] Sammys Trench System 0.0.6 changelog https://reforger.armaplatform.com/workshop/6A0EC90DFE43E67B/changelog |
| Players walk or shoot through walls | Collider missing, no `UBX_/UCX_/UTM_` prefix, no LayerPreset or `.gamemat` | Add colliders with a LayerPreset and SurfaceProperties, reimport | [WIKI] https://community.bistudio.com/wiki/Arma_Reforger:FBX_Import |
| Open trench ends | The line of modules has no end caps | Close every end with an end piece or a sloped ramp of terrain | [INF] |
| Bots walk through the trench | Stale navmesh | Regenerate (or partially regenerate) both Soldiers and BTRLike navmeshes | [WIKI]/[COMM] |
| Props float or sink after re-sculpting | Entity Y is absolute | Floaters Finder (Ctrl+Alt+Page Up), Snap and Orient to Terrain (Ctrl+PageDown), or Relative Y | [FILE] dump |

### 6.2 What can be written as text and what must be done by hand
| Task | Text (can be written as files) | Workbench by hand (user) |
|---|---|---|
| Place trench prefabs, sandbags, props | Yes: `.layer` entities with correct `{GUID}path`, coords, angleY | Check placement, snap to ground, save |
| Height of each prop | Only approximately (needs terrain Y) | Snap to ground / Floaters Finder |
| Spline + terrain-shaping generator | Yes: `SplineShapeEntity` with `ShapePoint`s and a child generator in `.layer` (syntax §4.8) | Open the world so it re-sculpts, check, save; prefab GUID of the generator must come from the Resource Browser |
| A plugin that digs exact heights | Yes: a `.c` WorldEditorPlugin using `Get/SetTerrainSurfaceTile` | User reloads WB scripts (Ctrl+Shift+R), runs it, checks, saves |
| Sculpt by brush (Flatten, Smooth) | No | Yes |
| **Paint ground textures** | No (no API, `.ttile` is binary) | Yes: Paint tab. A mask PNG could be prepared outside and imported by hand |
| Terrain holes | No (no API; binary) | Terrain Tool **Holes** section (Add/Remove Hole, Enable/Disable Block), not Paint. Avoid for trenches |
| New trench mesh | FBX must be modelled in a 3D tool | Register and Import, set materials and colliders |
| Materials (.emat) | Yes, text | Check in Material Editor |
| Navmesh | No (binary) | Navmesh Tool |
| Compile and test | No | Validate Scripts, play mode |

### 6.3 Step-by-step method
1. **Check the terrain.** Own terrain (base scene) or a vanilla map? On a vanilla map, first confirm that the
   Terrain Tool can sculpt in your sub-scene (§4.7). If it cannot, you need your own terrain, or a trench design
   that sits on top of the ground (raised parapets/sandbags) instead of in it. Note the cell size; 1.5-2 m cells
   cannot make a narrow trench from terrain alone.
2. **Pick the walls.** Use an existing trench prefab kit (vanilla fortifications, or Workshop kits such as
   kO_trenches or Sammys Trench System) rather than inventing geometry. Check that the walls are closed solid
   meshes, double-sided or thick, with colliders, and with real materials, not dummies. [COMM kits; checks INF]
3. **Mark the line.** Place a spline along the trench centre.
4. **Dig the terrain**, by one of these:
   a. **By hand:** Terrain Tool > Sculpt. Flatten (Space to sample the height, then set Height lower) to the floor
      depth, wider than the prefab footprint by at least one cell each side, then Smooth the rim. [WIKI]
   b. **By generator:** a terrain-shaping generator as a direct child of the spline with `m_bSculptTerrain 1`, the
      spline points set at floor depth, a narrow `m_fTerrainSculptingPathWidth` and a small
      `m_fTerrainSculptingFallOffWidth`. `PrefabGeneratorEntity` can place the wall modules along the same line.
      Sammys Trench System digs a corridor 2.25 m below its line this way and returns the ground to grade when the
      option is unticked. [FILE code; COMM kit; exact keys in a `.layer` INF]
   c. **By plugin:** read tiles with `GetTerrainSurfaceTile`, lower vertices inside the trench footprint, write
      them back in one `BeginTerrainAction`/`EndTerrainAction`. [FILE API]
5. **Place the wall prefabs** in the dug ground. Sink them a few cm so the terrain rim overlaps the top lip. Close
   both ends.
6. **Paint the ground** in the trench and on the spoil with a dirt/mud surface (Paint tab), keeping within 5
   surfaces per block. If texture is missing afterwards: Rebuild terrain materials, check Ctrl+X diagnostics.
7. **Inspect from every side**, including from outside and below the rim at low angles, from inside looking out,
   and at distance (LODs). Look for sky, see-through faces and floating props. Run Floaters Finder.
8. **Save, then reload the world** (required after heightmap changes per the wiki), and regenerate the navmesh
   (both Soldiers and BTRLike) for the area.
9. **Test in play mode.** Walk the trench, shoot the walls, check from a vehicle at range. Only call it working
   after this.

---

## 7. Assets: meshes, materials, textures

### 7.1 FBX to .xob
- FBX > Register and Import as Model > `.xob` (binary), `.txo` (text intermediate), `.xob.meta`. [FILE + WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:Prop_Creation
- LODs: suffix `_LODn` (LOD0 most detailed). [WIKI + FILE] Colliders: `UBX_` box, `UCX_` convex, `USP_` sphere,
  `UCS_` capsule, `UCL_` cylinder, `UTM_` trimesh; `OCC_` occluder; `COM_` centre of mass. Invalid colliders are
  skipped with a warning. [WIKI] https://community.bistudio.com/wiki/Arma_Reforger:FBX_Import . Sockets/snap
  points: `socket_*`, `snap_*`. Blender `name.001` duplicates can be skipped. [WIKI/FILE]
- Each collider needs a LayerPreset (`usage` custom property, or Import Settings) and a `.gamemat`. Presets seen:
  FireGeo, PropFireView, ItemFireView, Weapon, Vehicle, BuildingFireView, PropView, Prop, ... [FILE + WIKI]
- `.xob.meta` [FILE] `PortableDesk_01.xob.meta`: `FBXResourceClass PC { SourceFile "x.fbx" MaterialAssigns {
  MaterialAssignClass "{GUID}" { SourceMaterial "..." AssignedMaterial "{GUID}x.emat" } } GeometryParams {
  GeometryParam UBX_Component01 { LayerPreset "PropFireView" SurfaceProperties { "{GUID}x.gamemat" } } } ... }`.
  Other keys: `ExportSceneHierarchy 1`, `MergeMeshes 0`, `Rotate 0 180 0`.

### 7.2 Materials (.emat)
- Unmatched FBX materials get a **dummy material** in a data folder next to the FBX. [WIKI]
  https://community.bistudio.com/wiki/Arma_Reforger:Prop_Creation
- New materials default to `MatPBRBasic`. [WIKI] Classes in samples: `MatPBRBasic` 39, `MatPBRCamo` 22,
  `MatPBRMulti` 5, `MatPBR2Layers` 4, `MatPBRBasicGlass` 3, `MatSkyBox`, `MatAtmosphere`, `MatSkyDomeSimple`,
  `TerrainMaterial`, `HDREffect`. `MatPBRDecal` exists [WIKI] but not in samples. [FILE]
- Opaque example: `MatPBRBasic { AlphaTest 0.252 BCRMap "{..}_BCR.edds" OpacityMap "{..}_A.edds" NMOMap "{..}_NMO.edds" }`.
  Alpha blend: add `BlendMode AlphaBlend`, `AlphaMul`. [FILE]
- **Double-sided = `Cull none`.** Only 4 of 79 sample materials set it (three sky materials and one glass), so the
  default is presumably back-face culling. [FILE count; default INF]
- Too high `AlphaTest` or a wrong `OpacityMap` also makes meshes see-through. [INF]

### 7.3 Textures
- The suffix drives import settings: `_BCR` > TextureColorMap.conf, `_NMO`/`_NHO` > TextureNType.conf, `_A` >
  TextureOneChannel.conf, masks > TextureMask.conf, UI > TextureUnspecified.conf. Source TIFF, 8 bpc. [WIKI + FILE]
  https://community.bistudio.com/wiki/Arma_Reforger:Textures . `.edds` is binary DDS (e.g. BC7). [FILE]

### 7.4 Other editors (short)
Particle `.ptc` (`EffectDef { Emitters { EmitterDef ... } }`) [FILE]; Audio `.acp`/`.sig` [FILE/WIKI]; Procedural
Animation `.pap`/`.siga` [FILE]; Animation `.aw .ast .asi .agr .agf`, `.anm` binary [FILE]; UI Layout `.layout`
(no sample; syntax unverified) [WIKI]; Behavior `.bt` (no sample) [WIKI]; Config Editor `.conf` [WIKI]; String
Editor `.st` [FILE]. Wiki pages: https://community.bistudio.com/wiki/Arma_Reforger:Particle_Editor ,
https://community.bistudio.com/wiki/Arma_Reforger:Audio_Editor ,
https://community.bistudio.com/wiki/Arma_Reforger:Animation_Editor ,
https://community.bistudio.com/wiki/Arma_Reforger:Behavior_Editor ,
https://community.bistudio.com/wiki/Arma_Reforger:Layout_Creation

### 7.5 Publishing
Workbench > Publish Project; name max 30 chars, summary max 1024; needs a Bohemia account. [WIKI]
https://community.bistudio.com/wiki/Arma_Reforger:Publishing_Process . That the Workshop ID equals the gproj GUID
is inference.

---

## 8. Other common errors

| Symptom | Cause | Fix | Source |
|---|---|---|---|
| Project will not load | Missing dependency (or its dependency) | Add Existing Project or subscribe | [WIKI] Mod_Project_Setup |
| Broken reference | `.meta` lost, file copied outside Workbench, GUID clash | Move files only in the Resource Browser; Find Linked Resources; re-register | [WIKI] Workbench_Metadata |
| Texture washed out | Wrong suffix | Rename and reimport | [WIKI] Textures |
| `modded class` does nothing | Wrong module folder or non-matching signature | Same module, exact signature | [WIKI] |
| Object vanishes after `new` | Held only by a weak member | Declare the member `ref` | [WIKI] |
| Plugin missing from context menu | `resourceTypes` not set | Add it, Ctrl+Shift+R | [FILE] attribute docs |
| Generator does nothing | Not a direct child of the shape | Re-parent | [WIKI] |
| Lake upside down | Shape lines cross | Fix points | [WIKI] |
| Roads and terrain out of sync | Modified heightmap stale | Manage > Rebuild Height Map | [WIKI] |
| Hard texture seams at block edges | Block border mismatch | Manage > Surface Map > Fix block border | [WIKI] |
| Shading wrong after sculpting | Normal map stale | Accept/regenerate the normal map | [WIKI] prompt; cause [INF] |
| Scenario not listed | No mission header | Add `SCR_MissionHeader` `.conf` | [FILE] |

## 9. Checklist
1. Read the `.gproj` (GUID, dependencies; vanilla is `58D0FB3206B6F859`).
2. Get every `{GUID}path` from the target's `.meta`. Trust the GUID.
3. Check class and method names against the official script dump
   (https://github.com/BohemiaInteractive/Arma-Reforger-Script-Diff), not against old wiki snippets.
4. Only hand-edit text formats. Never edit terrain, navmesh, mesh or texture binaries.
5. Say plainly what must be done by hand in Workbench (sculpting, painting, holes, navmesh, testing).
6. Nothing is tested until the user compiles it in Workbench and checks it in play mode.
