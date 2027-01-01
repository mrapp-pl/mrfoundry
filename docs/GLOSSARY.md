# Glossary

Foundry terms used in mrFOUNDRY, with the English term to use in documentation and code. The team works in Polish, so the Polish column helps keep names consistent. This file is the only place in the repo where Polish appears on purpose, apart from the app's UI translation files (`packages/mrf-app/src/mrfoundry/app/i18n/*.ts`), which also use these terms.

Use American English spelling (`mold`, `license`, `anonymized`). In identifiers, use the term from the "Identifier" column with a unit suffix where it holds a quantity (see rule 1 in [AGENTS.md](../AGENTS.md)). In formulas, use English subscripts too, e.g. `M_riser ≥ 1.2·M_hot_spot`, `M_riser : M_neck : M_casting`.

Add new terms here in the same PR that first uses them.

## General

| Polish | English | Identifier | Notes |
|---|---|---|---|
| odlew | casting | `casting` | |
| odlewnia | foundry | `foundry` | |
| model odlewu | casting model | `casting_model` | Input geometry (STL/STEP). |
| siatka powierzchniowa | surface mesh | `surface_mesh` | Triangulated surface of a casting model (STL, tessellated STEP), owned by `mrf-geometry`. Not a computational mesh. |
| TODO(term) | self-crossing surface | `self_crossing` | Closed surface of one body that runs through itself, so that it encloses places more than once or inside out. |
| szczelna (siatka) | watertight | `watertight` | Every edge is shared by exactly two triangles, so the surface encloses a volume. |
| bryła | solid | `solid` | CAD solid, e.g. exported STEP body. |
| technolog (odlewnik) | casting engineer | — | The user of Cast Design. |
| silnik reguł | rules engine | — | Deterministic, see rule 5 in AGENTS.md. |
| karta technologiczna | process sheet | — | |
| braki | scrap | — | |
| uzysk | yield | `yield_ratio` | `yield` is a Python keyword. |
| naddatek (na obróbkę) | machining allowance | `machining_allowance_m` | |
| projekt | project | `project` | A `.mrcast` file: the casting model, the analyses run on it and their provenance. |
| analiza | analysis | `analysis` | One run of a computation on the casting model, stored in the project with its provenance. |

## Alloys

| Polish | English | Identifier | Notes |
|---|---|---|---|
| staliwo | cast steel | `cast_steel` | |
| żeliwo szare | gray iron | `gray_iron` | EN-GJL. |
| żeliwo sferoidalne | ductile iron | `ductile_iron` | EN-GJS. |
| żeliwo ciągliwe | malleable iron | `malleable_iron` | |
| modyfikacja (żeliwa) | inoculation | `inoculation` | |
| przegrzanie | superheat | `superheat_k` | |
| ATD (analiza termiczno-derywacyjna) | thermal analysis (ATD) | `atd` | Keep the acronym ATD; gloss it once per document. |

## Mold and pattern

| Polish | English | Identifier | Notes |
|---|---|---|---|
| forma | mold | `mold` | |
| forma piaskowa | sand mold | `sand_mold` | |
| kokila | permanent mold | `permanent_mold` | |
| masa formierska | molding sand | `molding_sand` | |
| masa bentonitowa | green sand (bentonite-bonded) | `green_sand` | |
| rdzeń | core | `core` | |
| model / rdzennica | pattern / core box | `pattern` / `core_box` | |
| skrzynka (górna / dolna) | flask (cope / drag) | `flask` / `cope` / `drag` | |
| płaszczyzna podziału | parting plane | `parting_plane` | "parting line" for the trace on the casting. |
| pochylenie odlewnicze | draft (angle) | `draft_angle_rad` | |
| podcięcie | undercut | `undercut` | |
| kierunek wyjęcia | draw direction | `draw_direction` | |

## Solidification and feeding

| Polish | English | Identifier | Notes |
|---|---|---|---|
| krzepnięcie | solidification | `solidification` | |
| czas krzepnięcia | solidification time | `solidification_time_s` | Time from the filled mold until a cell is fully solid, for each metal cell (`mrfoundry.solid`). |
| TODO(term) | liquidus time | `liquidus_time_s` | Time at which a metal cell begins to freeze. |
| TODO(term) | local freezing time | `local_freezing_time_s` | Solidification time minus liquidus time of a cell. For an alloy that freezes at one temperature it depends on the voxel size and is not how long the cell stays at that temperature. |
| TODO(term) | instant fill | `InstantFill` | Start of a solidification run with the mold already full: one temperature for the metal and one for the mold. |
| TODO(term) | step limit | `StepLimit`, `limit_s` | Largest time step of the solidification solver for which no temperature leaves the range of the initial and outer temperatures. |
| TODO(term) | safety factor (of the time step) | `safety_factor` | Time step over the step limit, at most 1. |
| entalpia | enthalpy | `enthalpy_j_per_m3` | Heat stored per unit volume; what the solidification solver keeps in every cell. Per unit mass in the material files (`enthalpy_j_per_kg`). |
| ciepło utajone | latent heat | `latent_heat_j_per_kg` | Heat the alloy releases when it freezes, per unit mass, on top of the heat from its cooling. |
| TODO(term) | enthalpy plateau | `plateau_temperature_k` | Part of the enthalpy curve of an alloy that freezes at one temperature: the enthalpy changes and the temperature does not. |
| TODO(term) | contact resistance | `contact_resistance_m2_k_per_w` | One over the heat transfer coefficient between metal and mold. |
| bilans cieplny | heat balance | `stored_heat_change_j`, `outer_heat_j` | Change of the heat stored in the domain against the heat through its outer faces; equal up to rounding. |
| TODO(term) | solidification results file | `save_solidification_result`, `save_solidification_run`, `load_solidification_result` | HDF5 file with the whole result of one solidification run; see [solidification-results-format.md](solidification-results-format.md). |
| TODO(term) | liquid region | `LiquidRegion` | Connected metal cells that are not fully solid at one time of a solidification run (`mrfoundry.solid.liquid_regions`). |
| TODO(term) | split (of a liquid region) | `RegionSplit` | A liquid region falls apart into two or more parts while it freezes. |
| TODO(term) | isolated liquid region | `Isolation`, `isolated_regions` | A liquid region without a riser cell that is not fully solid: a split cut it off, its riser froze first, it never had one, its metal melted again, or it came from an isolated region (`IsolationCause`). A thermal result, not a verdict on porosity. Not the isolated hot spot below, which comes from the geometry alone. |
| TODO(term) | last-to-freeze region | `LastToFreeze` | The cells of a liquid region that were not fully solid the last time the region was seen. |
| TODO(term) | connectivity | `connectivity` | Which neighbors count as connected: 6 (shared face) or 26 (shared edge or corner as well). |
| gradient temperatury | thermal gradient | `gradient_k_per_m` | In the metal, when a cell passes the evaluation point of the Niyama value. |
| TODO(term) | cooling rate | `cooling_rate_k_per_s` | How fast a cell cools at that moment, above zero. |
| kryterium Niyamy | Niyama value (criterion) | `niyama_sqrt_k_sqrt_s_per_m` | Thermal gradient over the square root of the cooling rate, in K^0.5*s^0.5/m. The literature uses (degC*s)^0.5/mm, which is 1000 times larger as a unit. A value, not a porosity verdict (`mrfoundry.solid.niyama`). |
| TODO(term) | freezing width | `freezing_width_k` | Heat released from liquid to solid over the largest slope of H(T) on the way; the freezing range for a straight curve. Compared with the temperature step from cell to cell. |
| TODO(term) | evaluation point | `EvaluationTemperature`, `EvaluationSolidFraction` | Temperature or solid fraction at which the Niyama value is taken. No agreed source yet, so always an input. |
| wirtualna termopara | virtual thermocouple | `Thermocouple` | Point where a solidification run records the temperature of every step. |
| moduł krzepnięcia | solidification modulus | `modulus_m` | Volume-to-cooling-surface ratio, in meters. |
| powierzchnia oddawania ciepła | cooling surface | `cooling_area_m2` | The part of the casting surface a region (zone) gives off heat through; the area A in the modulus V/A. |
| przekrój styku | contact section | `contact_area_m2` | Section a zone shares with a neighboring zone; not a cooling surface. |
| współczynnik kształtu | shape factor | `SHAPE_FACTORS` | k in M = r/k: 1 plate, 2 cylinder, 3 sphere (V/A of the ideal solids). |
| gorący węzeł, węzeł cieplny | hot spot | `hot_spot` | A local maximum of the distance field whose prominence is larger than the hot spot threshold, or the highest maximum of its body (`mrfoundry.analysis.hot_spots`). |
| strefa zasilania | feeding zone | `feeding_zone` | |
| zasięg zasilania | feeding distance | `feeding_distance_m` | |
| strefa dwufazowa | mushy zone | `mushy_zone` | |
| skurcz | shrinkage | `shrinkage` | |
| jama skurczowa | shrinkage cavity | `shrinkage_cavity` | "pipe" for the cavity in a riser. |
| porowatość skurczowa | shrinkage porosity | `shrinkage_porosity` | |
| nadlew | riser (feeder) | `riser` | Use "riser" in code; "feeder" only in prose when needed. |
| nadlew górny / boczny | top / side riser | `top_riser` / `side_riser` | |
| nadlew otwarty / zakryty | open / blind riser | `open_riser` / `blind_riser` | |
| szyjka nadlewu | riser neck | `riser_neck` | The connection between a riser and the casting. Not the neck between two feeding zones (see "neck" below). |
| wysokość maksimum | prominence | `prominence_m` | Of a local maximum of the distance field: how far the field must descend from it before a higher maximum can be reached, `d_peak - d_saddle`. `None` for the highest maximum of a connected body. |
| próg gorącego węzła | hot spot threshold (prominence threshold) | `min_prominence_m` | The prominence a maximum needs to count as a hot spot. Default: one voxel diagonal (`DEFAULT_MIN_PROMINENCE_DIAGONALS`), a numerical tolerance, not a physical constant; recorded in the provenance. |
| jądro gorącego węzła | hot spot core | `core_voxel_count`, `core_centroid_m` | The voxels of a hot spot's zone whose distance is within the hot spot threshold of the peak and, when the zone holds an unresolved maximum, strictly above the highest saddle of the unresolved maxima of the zone (`HotSpot.unresolved_saddle_m`), connected to the peak through such voxels within the zone: those that cannot be told from the peak on this grid. The voxels are selected first and connectivity is checked through those that remain, so the core does not cross the saddle to the unresolved maximum, even though that maximum's top voxels are also above the saddle; the cut changes the core only when that saddle lies within the hot spot threshold of the peak. The reported position is not the core centroid but is taken at the peak (`HotSpot.position_m`, `mrfoundry.analysis.hot_spots`, "Core and position"). |
| TODO(term) | unresolved maximum | `UNRESOLVED_PROMINENCE_FRACTION`, `HOT_SPOT_UNRESOLVED_PROMINENCE_QUANTITY`, `unresolved_saddle_m` | A local maximum of the distance field whose prominence is larger than half the hot spot threshold (`UNRESOLVED_PROMINENCE_FRACTION`) but not larger than the threshold. It is not a hot spot: its basin belongs to the feeding zone of a hot spot. With the default threshold its prominence is above the bound of a spurious prominence on the distance to the surface (half a voxel diagonal), so it may be a real hot spot that the grid does not resolve, e.g. a thick section joined to an equally thick one by a neck only slightly thinner. The hot spot whose zone holds it carries a warning (`hot_spot_unresolved_prominence`, the largest such prominence in meters): its zone, and the zone modulus, may cover two hot spots. Its saddle is `d_saddle` of its prominence, the highest pass on the way to a higher maximum; `HotSpot.unresolved_saddle_m` is the highest such saddle in the zone (`None` when the zone holds no unresolved maximum), and the hot spot core and the position region stop at it. A finer grid (grid convergence) may resolve it. |
| TODO(term) | undecided metal | `HOT_SPOT_UNDECIDED_VOLUME_QUANTITY`, `UNDECIDED_PASS_DIAGONALS`, `UNDECIDED_VOLUME_FRACTION` | Metal without a hot spot of its own that is joined to several feeding zones equally well within the accuracy of the grid, e.g. a wall between equal bosses. It goes as a whole to one zone; the zone warns when it is more than a tenth of its volume. |
| kula wpisana | inscribed sphere | `inscribed_radius_m` | Largest sphere inside the casting around a point; its radius is the distance field there. |
| przewężenie | neck | `neck_radius_m` | Narrowest passage between two touching feeding zones: the highest pass of the distance field between them. Two separate bodies have none, unless the gap between them is too narrow for the grid. Not the riser neck. |
| TODO(term) | near bodies | `NearBodies`, `NEAR_BODIES_QUANTITY`, `NEAR_GAP_VOXELS`, `gap_m` | Two separate bodies of the model with a gap between them narrower than two voxel edges. *Joined* bodies share a voxel face, directly or by way of other bodies, so the voxel grid makes one body of them, and a neck or a feeding route between them can run through the mold; bodies *kept apart* do not feed each other. Voxel edges smaller than the narrowest gap keep all bodies apart. Bodies that touch or overlap are one body, not near bodies. |
| TODO(term) | uncertainty (of the neck radius) | `neck_radius_uncertainty_m`, `neck_radius_uncertainty_above_m` | How much smaller, and how much larger, than `neck_radius_m` the true radius of a neck can be at most because of the voxel grid. Two limits, not an estimate of the error; `None` when the distances were not measured to the surface. |
| strefa z nadlewem | riser zone | `riser_zone` | The feeding zone a riser is assumed to sit in (at its hot spot); the zone a `FeedingRoute` ends at. Column "Riser zone" in the routes table. |
| niedobór | deficit | `deficit_m`, `max_deficit_m` | Of a neck on a feeding route: `max(0, r_far_peak - r_neck)`, how much thinner the neck is than the thickest hot spot it has to feed, i.e. the padding it would need. A value, not a pass/fail check. The voxel grid can make it too small, by at most `deficit_error_m` (`None` when the distances were not measured to the surface). |
| odwrócenie | inversion | `inversion`, `inversion_m` | On a feeding route: a zone farther from the riser has a larger hot spot than a zone nearer to it. `inversion_m` is that excess of radius. An excess that the voxel grid cannot tell from 0 is an undecided inversion (`undecided_inversion`, `undecided_inversion_m`). |
| kryterium Heuversa | Heuvers criterion | — | The inscribed spheres must grow toward the riser (Heuvers' circle method). |
| izolowany gorący węzeł | isolated hot spot | — | A hot spot that cannot be fed by the Heuvers criterion: it needs its own riser, padding or a chill. |
| droga zasilania | feeding route | `FeedingRoute` | The feeding zones and necks from a zone to a riser zone. ADR 0011 (proposed) says "feeding path"; not yet settled. |
| naddatek technologiczny | padding | `padding` | Metal added to a section so that it can feed a thicker one; not the machining allowance. |
| otulina | sleeve | `sleeve` | |
| współczynnik wydłużenia modułu | modulus extension factor | `modulus_extension_factor` | MEF, f = M_A/M_G. |
| ochładzalnik | chill | `chill` | "end chill" at the end of a section. |
| metoda modułów | modulus method | — | Riser sizing from the solidification modulus, `mrfoundry.rules.riser`. |
| zapas modułu | modulus margin | `margin` | M_riser ≥ margin·M_zone (`basis="modulus"`) or t_riser ≥ margin·t_zone (`basis="time"`). Always passed with its source. |
| smukłość nadlewu | height-to-diameter ratio | `height_to_diameter` | H/D of a cylindrical riser. |
| sprawność nadlewu | riser feed efficiency | `feed_efficiency` | Largest fraction of the riser volume the pipe may take up. |
| skurcz objętościowy | volumetric shrinkage | `shrinkage` | Fraction of the volume lost on solidification; input to the feed volume check. |
| TODO(term) | hot spot check | `check_hot_spots`, `HotSpotCheckResult` | Comparison of the hot spots of the geometry with the last-to-freeze regions of a solidification run of the same casting (`mrfoundry.workflow.hot_spot_check`), with the verdict "agrees", "disagrees" or "undecided". Neither side is the truth, and agreement is not a verdict on soundness. |
| TODO(term) | extended hot spot | `HotSpotPair.extended`, `Circumstance.EXTENDED` | A hot spot that is a middle plane or an axis, as in a plate or a bar, on which the geometry prefers no place. |

## Grid convergence of hot spots

The check that finds the hot spots again on a grid with half the voxel spacing (h/2) and compares them with those at h (ADR 0011; `mrfoundry.analysis.hot_spot_convergence`).

| Polish | English | Identifier | Notes |
|---|---|---|---|
| zbieżność (względem siatki) | grid convergence | `hot_spot_convergence` | Whether the hot spots depend on the voxel spacing. In the app: "Check convergence (h/2)" ("Sprawdź zbieżność (h/2)"). |
| współczynnik zagęszczenia siatki | refinement factor | `REFINEMENT_FACTOR` | Ratio of the two voxel spacings, 2 (h to h/2). The voxel count grows with its cube. |
| dopasowana para | matched pair | `HotSpotMatch` | A hot spot at h and one at h/2 that can be the same hot spot, as far as the two grids can tell. |
| przesunięcie | shift | `shift_m` | Distance between the positions of a matched pair on the two grids. Not what decides convergence: where the geometry does not fix one position (the mid-plane of a plate) it can be several voxels. |
| obszar położenia | position region | `POSITION_REGION_DEPTH_DIAGONALS` | Of a hot spot: the connected set of voxels of its feeding zone, containing the peak, whose distance is at least the peak distance minus one voxel diagonal and, like the hot spot core, above the highest saddle of an unresolved maximum of the zone (`HotSpot.unresolved_saddle_m`). Without that cut the region would reach past the saddle into the other maximum, which may be a separate hot spot the grid does not resolve. |
| odsunięcie | offset | `offset_m` | Distance from the position at h to the nearest voxel center of the position region at h/2. |
| granica (odsunięcia) | offset limit | `offset_limit_m` | Half the sum of the two voxel diagonals. The position counts as converged when the offset is within it. Not the cell limit of the voxel grid ("limit liczby komórek"). |
| TODO(term) | widest way | `NeckComparison.coarse_way_m`, `NeckComparison.fine_way_m` | Between two feeding zones: the way through any zones whose narrowest neck is the widest; its radius is that of this neck, 0 when no way joins the zones. A feeding route is the widest way to a riser zone. |
| TODO(term) | radius limit | `NeckComparison.limit_m` | The largest change of the widest way between two zones from h to h/2 with which both grids allow the same true radius. A change within it does not show that a radius is accurate. |
| TODO(term) | deficit limit | `RouteComparison.limit_m` | The largest change of the largest deficit of a zone from h to h/2 that is no difference. On the same route: the change with which both grids allow the same true deficit. On another route: how much more than the smaller deficit its own grid allows at most. |

## Mold filling simulation

| Polish | English | Identifier | Notes |
|---|---|---|---|
| wypełnianie formy | mold filling | `mrfoundry.flow` | Calculated flow of the liquid metal into the mold. Not the fill volume profile of the gating calculation, which has no flow. |
| TODO(term) | fill (of a cell) | `FillingState.fill` | Share of a cell that holds metal, 0 to 1. |
| powierzchnia swobodna | free surface | `mrfoundry.flow.surface_planes` | Surface of the metal toward empty space. |
| TODO(term) | reference solver | `ReferenceFillingSolver` | Slow solver for small grids that a faster one has to agree with. Not a validated one. |

## Gating

| Polish | English | Identifier | Notes |
|---|---|---|---|
| układ wlewowy | gating system | `gating_system` | |
| zbiornik wlewowy | pouring basin | `pouring_basin` | |
| wlew główny | sprue | `sprue` | |
| belka wlewowa | runner | `runner` | |
| wlew doprowadzający | ingate | `ingate` | |
| TODO(term) | gating part | `GatingPartGeometry` | One sprue, runner, ingate or filter as a solid (`mrfoundry.cad.gating_parts`). |
| TODO(term) | overlap | `runner_overlap_m`, `casting_overlap_m` | How far an ingate goes into the runner and into the casting, so that they share a volume. |
| TODO(term) | contact | `gating_contacts` | Two gating parts, or a part and the casting, have a face or a volume in common. An edge, a point or a gap is not contact. |
| zwężka | choke | `choke` | |
| przełożenie układu | gating ratio | `gating_ratio` | |
| układ ciśnieniowy / bezciśnieniowy | pressurized / unpressurized system | `SystemType` | Values `pressurized`, `unpressurized`, `naturally_pressurized` (`mrfoundry.rules.gating`). |
| układ naturalnie ciśnieniowy | naturally pressurized system | `naturally_pressurized` | Runs full without a downstream restriction; the sprue bottom is the choke. |
| poziom odniesienia wlewów doprowadzających | reference gate level | `gate_level_m` | Level along the mold's up direction from which the metal head is measured, e.g. the parting plane. |
| poziom metalu | metal level | `metal_level_m` | Level of the metal in the pouring basin along the mold's up direction. |
| wysokość ciśnienia metalostatycznego | metal head | `head_m` | Metal level above the reference gate level, H. |
| efektywna wysokość ciśnienia metalostatycznego | effective head | `effective_head_m` | H_eff = H − P²/(2·C) (ADR 0016). |
| profil objętości wypełniania | fill volume profile | `fill_volume_profile` | Volume of the casting below a series of levels along the mold's up direction (`mrfoundry.analysis.fill_profile`). |
| efektywna wysokość ciśnienia z rzeczywistego kształtu | effective head from the real shape | `effective_head_from_fill_profile` | Constant head that fills the casting in the same time as the falling head, from the fill volume profile (`mrfoundry.rules.fill_profile`). Uses the same choke formula as `effective_head_m`, which knows only P and C; the two values differ, so a μ calibrated with one belongs to that one. |
| udział wypełnionej objętości | filled volume fraction | `filled_volume_fraction` | Share of the casting volume below the metal level; under 1 the casting cannot fill. |
| stosunek przepływu największego do średniego | peak-to-mean flow ratio | `peak_to_mean_flow_ratio` | Largest volume flow during the pour over the mean flow, at least 1. |
| kolejność wypełniania (podgląd) | order of filling (preview) | `fill_order` | Approximate order in which the voxels of a casting fill, from level pools without inertia (`mrfoundry.analysis.fill_order`, ADR 0023). Not a filling simulation. |
| czas dotarcia metalu | fill time | `fill_time_s` | Per voxel: time from the start of the pour at which the metal level stands at its middle, for the given flow. Not the pour time. |
| miejsca wypełniane na końcu | last places to fill | `last_places` | Connected voxels that fill with about the last 10 % of the metal. |
| TODO(term) | calculated filling | `simulate_filling` | The filling of a casting calculated as a flow (`mrf fill --method flow`), in the same form as the order of filling. Not validated. |
| TODO(term) | results file of the order of filling | `fill_results_bytes`, `load_fill_results` | HDF5 file with the result of `mrf fill`; see [filling-results-format.md](filling-results-format.md). |
| współczynnik wydatku (strat) | loss coefficient | `loss_coefficient` | μ in the choke formula, in (0, 1]. |
| zbieżność wlewu głównego | sprue taper | `sprue_top_area_m2` | Sprue shaped like the falling stream. |
| prędkość w wlewie doprowadzającym | ingate velocity | `ingate_velocity_m_per_s` | Mean velocity Q_i/A_i at one ingate. An ingate at the metal level or above it is left out (`left_out`) and has none. |
| filtr piankowy | foam filter | `filter` | |
| wydajność filtra | filter capacity | `capacity_kg_per_m2` | Mass of metal one square meter of filter face passes. |
| forma piaskowa / trwała | sand / permanent mold | `MoldClass` | Mold class for the applicability of the choke formula. |
| czas zalewania | pour time | `pour_time_s` | |
| wydajność zalewania | pour rate | `pour_rate_kg_per_s` | |
| masa zalewana (brutto) | (gross) poured mass | `poured_mass_kg` | |

## Computational mesh

| Polish | English | Identifier | Notes |
|---|---|---|---|
| siatka obliczeniowa | computational mesh | `mrfoundry.mesh` | The mesh an analysis runs on, generated by `mrf-mesh` (voxel grids now, solver meshes later). "Mesh" alone means this. |
| siatka wokselowa | voxel grid | `VoxelGrid` | Origin, spacing per axis, cell counts and material mask, in SI units. |
| woksel | voxel | `voxel` | One cell of a voxel grid; edge lengths as `spacing_m`. |
| TODO(term) | volume fraction | `CutCellFractions`, `attribute_volume` | The part of a voxel that is metal, from 0 to 1. The volume V of a modulus is the sum of the fractions of a region times the volume of one voxel. |
| TODO(term) | voxel count | `VolumeMethod.VOXEL_COUNT` | The number of voxels of a region times the volume of one voxel. The volume V of a modulus where the volume fractions are not known (bodies whose surfaces cross inside a voxel). |
| obszar obliczeniowy (odlew z formą) | material domain | `MaterialDomain`, `generate_material_domain` | The voxel grid of the casting enlarged by the mold: one material ID per cell. Input of the solidification solver (ADR 0014). |
| TODO(term) | material ID | `material_ids`, `MaterialTable` | A number from 0 to 255 in each cell of a material domain; 0 is outside the domain. Not the `id` text of a material in the materials data: the material table of the run maps one to the other. |
| grubość masy (wokół odlewu) | sand thickness | `sand_thickness_m` | Sand between the metal cells and each side of the material domain. Always given by the user; there is no default. Above an open top `mold_above_open_top_m` can replace it. |
| TODO(term) | voxel interface area ratio | `MetalInterface.area_ratio` | Area of the voxel faces between metal and mold over the area of the metal surface. 1 for a surface along the grid, up to √3 for an oblique one. |
| TODO(term) | contact area factor | `ContactAreaFactors`, `contact_area` | Factor for the heat transfer coefficient of one voxel face between metal and mold: the area of the metal surface near the face over the area of the voxel faces that show it. 1 along the grid, down to 1/√3 on an oblique surface. |
| rozmiar woksela | voxel spacing | `spacing_m` | Edge length of a voxel along each axis. |
| pole odległości | distance field | `DistanceField`, `distance_m` | Distance from the center of each voxel inside the solid to the surface of the casting, 0 outside (for a voxel grid without a surface mesh, or with separate bodies less than a voxel diagonal apart or meeting in a sharp notch: to the center of the nearest voxel outside). Not the modulus. |
| najcieńsza ścianka | thinnest wall | `thinnest_wall_m` | Thickness of the thinnest relevant wall, given or estimated on the voxel grid. |
