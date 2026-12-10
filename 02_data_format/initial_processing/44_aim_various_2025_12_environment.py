# -*- coding: utf-8 -*-
"""Process Environment Table for BLM AIM 2022–2025 data

Combines data from the BLM Riparian AIM GeoDatabase and from individual CSVs of "supplemental indicators" provided
by BLM Alaska. Appends unique site identifiers, re-classifies categorical values, converts missing values to
designated missing value codes, and performs quality control checks before exporting to CSV for ingestion into the
AKVEG Database. Requires output from 44_aim_various_2025_14_soilhorizons.py.

Author: Amanda Droghini, Alaska Center for Conservation
Last Updated: 2026-12-10
Usage: Python 3.13+
"""

# -------- Load Packages -----------------------------------------------
from functools import reduce

import polars as pl
import polars.selectors as cs
from pyogrio import read_dataframe

from user_tools.utils_init import load_system_paths
from utils.utils import clean_aim_table, get_template

# -------- Set Up Environment ------------------------------------------
paths = load_system_paths()

# Define constants
INDICATORS_COLS = {"MossActiveLayer 2022-25": ["Evaluation ID", "GlobalID"],
                   "MossActiveLayer_Details 2023-25": ["parentglobalid",
                                                       "Moss/Duff Thickness (cm)",
                                                       "Depth Soil to ActiveLayer (cm)",
                                                       "Notes"]
                   }
INDICATORS_RENAME_MAP = {"Overall Site Moisture Regime": "moisture_regime",
                         "Depth of Water (cm)": "depth_water_cm",
                         "Moss/Duff Thickness (cm)": "depth_moss_duff_cm",
                         "Depth Soil to ActiveLayer (cm)": "depth_restrictive_layer_cm",
                         "parentglobalid": "GlobalID"
                         }
SEVERITY_MAPPING = {0: None,
                    1: "low",
                    2: "moderate",
                    3: "high",
                    4: "high"
                    }

# Define inputs
plot_folder = paths.cloud_assets.plots / "44_aim_various_2025"
gdb_input = plot_folder / "source" / "BLM_Natl_AIM_RiparianWetland_Export_20260422.gdb"
indicators_input = plot_folder / "source" / "AK_Moss_and_Active_Layer_23Jan2026.xlsx"
visit_input = plot_folder / '03_sitevisit_aimvarious2025.csv'
horizons_input = plot_folder / '14_soilhorizons_aimvarious2025.csv'
disturbance_input = paths.repository / "02_data_format" / "crosswalks" / "44_aim_various_2025_disturbance.csv"

# Define output
environment_output = plot_folder / '12_environment_aimvarious2025.csv'

# -------- Load CSV Files -----------------------------------------
visit_original = pl.read_csv(visit_input, columns=["site_code", "site_visit_code"])
horizons_original = pl.read_csv(horizons_input, columns=["site_visit_code", "horizon_order", "depth_upper_cm",
                                                         "depth_lower_cm", "texture"])
disturbance_crosswalk = pl.read_csv(disturbance_input)
template = get_template("environment")

# -------- Load GeoDatabase Tables -------------------------------------

# Define nested dictionary (key: layer name, values: column names) for tables in GeoDatabase
# Separate source data tables by theme and relational type. Some tables e.g., DisturbancesDetail have >1 entry for each
# EvaluationID; combining it with a one-to-one table like PlotCharacterization makes it harder to handle duplicates
gdb_dict = {
    # Site & hdrology data
    "site_hydrology": {
        "AIM_Wetland__F_PlotCharacterization": ['EvaluationID', 'PlotID', 'Elevation_m', 'Slope',
                                                'AlaskaEcotypeClassification',
                                                'LandscapeType', 'LandscapeTypeSecondary', 'VerticalSlopeShape',
                                                'PlotDescription'],

        "AIM_Wetland__F_Hydrology": ['EvaluationID', 'PermafrostInfluence', 'DepthActiveLayer', 'SurfaceWaterPresent',
                                     'SurfaceWaterDepth']
    },
    # Soil horizons
    "restrictive_layer": {
        "AIM_Wetland__F_Soils": ['EvaluationID', 'ImpenetrableDescrip']
    },
    # Disturbance data
    "disturbance": {
        "AIM_Wetland__F_NaturalandHumanDisturbances": ['EvaluationID', 'DisturbancesObserved'],
        "AIM_Wetland__F_DisturbancesDetail": ['EvaluationID', 'Disturbance', 'OtherDisturbance',
                                              'MonitoringPlotScope', 'MonitoringPlotDegree', 'DisturbanceComment']
    }
}

# Use dictionary comprehension to iteratively load shapefiles as DataFrames
environment_layers = {
    group: {
        layer_name: pl.DataFrame(read_dataframe(gdb_input, layer=layer_name, columns=cols, read_geometry=False,
                                                use_arrow=True))
        for layer_name, cols in layers.items()
    }
    for group, layers in gdb_dict.items()
}

# Lightly clean tables & sequentially join DataFrames in each dict group (using reduce)
# Ensure appropriate order (metadata first, data second) for left join to return expected results
environment_cleaned = {
    group: clean_aim_table(reduce(lambda left, right: left.join(right, on="EvaluationID", how="left"),
                                  layers.values()), site_visit_table=visit_original)
    for group, layers in environment_layers.items()
}

# Unpack dictionary into separate DataFrames
hydrology_original, restrictive_original, disturbance_original = environment_cleaned.values()

del gdb_dict, environment_layers, environment_cleaned

# -------- Load Excel Sheets -------------------------------------------
indicators_raw = pl.read_excel(source=indicators_input, sheet_name=list(INDICATORS_COLS.keys()))

# Select and rename columns
indicators_cleaned = {sheet: indicators_raw[sheet].select(cols).rename(INDICATORS_RENAME_MAP, strict=False)
                      for sheet, cols in INDICATORS_COLS.items()}

# Drop duplicate visits (identical measurements)
indicators_cleaned["MossActiveLayer 2022-25"] = (
    indicators_cleaned["MossActiveLayer 2022-25"]
    .unique(subset=["Evaluation ID"], keep="first")
)

# Use left join to drop measurements associated with duplicate Evaluation ID
indicators_merged = (reduce(lambda left, right: left.join(right, on="GlobalID", how="left"),
                            indicators_cleaned.values())
                     .with_columns(cs.string().replace(old="<Null>", new=None))
                     .drop("GlobalID")
                     )

# -------- Classify Disturbance ------------------------------------

# The DisturbanceDetails table records multiple disturbances per site, and at two scales (plot scale and landscape
# scale). Because the AKVEG Database stores only the *primary* disturbance in the plot, we consider only the
# most severe plot-level disturbance at a plot.

# Examine Scope values; ensure 5_Present is absent (re-classification relies on a true ordinal scale from low to high)
print(disturbance_original.select("MonitoringPlotScope").unique())

disturbance = (disturbance_original
               # Extract numeric part of the severity scale and cast as Integer
               .with_columns(pl.col("MonitoringPlotScope", "MonitoringPlotDegree")
                             .str.extract(r"(^\d)")
                             .cast(pl.Int64)
                             )
               # Calculate total disturbance score (scope + degree); assign None if both scope and degree are null
               .with_columns(pl.when(pl.all_horizontal(pl.col("MonitoringPlotScope",
                                                              "MonitoringPlotDegree").is_null()))
                             .then(pl.lit(None))
                             .otherwise(pl.sum_horizontal("MonitoringPlotScope", "MonitoringPlotDegree"))
                             .alias("total_severity")
                             )
               # Keep the entry associated with the largest total severity (highest score)
               .sort(by=["site_visit_code", "total_severity"], descending=[False, True], nulls_last=True)
               .unique(subset=["site_visit_code"], keep="first")
               )

# Classify disturbance severity and create time since disturbance column (not recorded, fill with missing value code)
disturbance = disturbance.with_columns(pl.col("MonitoringPlotDegree").replace_strict(SEVERITY_MAPPING)
                                       .alias("disturbance_severity"),
                                       pl.lit(None, dtype=pl.Float64).alias("disturbance_time_y"))

# Classify disturbance type Combine Disturbance and OtherDisturbance values into a single column
disturbance = (disturbance.with_columns(pl.col("Disturbance").replace(old="other", new=None).alias("Disturbance"))
               .with_columns(pl.coalesce("Disturbance", "OtherDisturbance").str.strip_suffix(".")
                             .alias("original_disturbance"))
               .join(disturbance_crosswalk, how="left", on="original_disturbance")
               # Manually resolve ambiguous values
               .with_columns(pl.when(pl.col("DisturbanceComment").str.contains("historical winter trail"))
                             .then(pl.lit("historic anthropogenic"))
                             .when((pl.col("Disturbance") == "recreation") &
                                   (pl.col("DisturbanceComment").str.contains("apparent winter trail|hiking trail")))
                             .then(pl.lit("trail"))
                             .when((pl.col("Disturbance") == "recreation") &
                                   (pl.col("DisturbanceComment").str.contains("atv trail")))
                             .then(pl.lit("ATV use"))
                             .when(pl.col("original_disturbance") == "snow/ice road/pad disturbance")
                             .then(pl.lit("ATV use"))  # Based on DisturbanceComment
                             .when((pl.col("original_disturbance") == "soil disturbance animals") &
                                   (pl.col("DisturbanceComment").str.contains("trail")))
                             .then(pl.lit("wildlife trails"))
                             .when((pl.col("original_disturbance") == "soil disturbance animals") &
                                   (pl.col("DisturbanceComment").str.contains("burrow|digging")))
                             .then(pl.lit("wildlife digging"))
                             .when((pl.col("original_disturbance") == "soil disturbance animals") &
                                   (pl.col("DisturbanceComment").str.contains(r"caribou|forage")))
                             .then(pl.lit("wildlife foraging"))
                             .when((pl.col("original_disturbance") == "soil disturbance animals") &
                                   (pl.col("DisturbanceComment").str.contains(
                                       r"trample|moose tracks and disturbed soil")))
                             .then(pl.lit("wildlife trampling"))
                             .when((pl.col("original_disturbance") == "soil disturbance animals") &
                                   (pl.col("total_severity") <= 2))  # Comments only mention tracks
                             .then(pl.lit("none"))
                             .otherwise(pl.col("disturbance"))
                             .alias("disturbance")
                             )
               # Assign "none" when no disturbance was observed
               .with_columns(pl.when((pl.col("DisturbancesObserved") == "no") | (pl.col("total_severity") == 0))
                             .then(pl.lit("none"))
                             .otherwise(pl.col("disturbance"))
                             .alias("disturbance")
                             )
               )

# Create cryoturbation column using OtherDisturbance
# Use disturbance_original to evaluate all entries, then join to processed (1:1) disturbance table
cryoturbation = (disturbance_original.with_columns(pl.when(pl.col("OtherDisturbance").str.contains("cryoturbation"))
                                                   .then(pl.lit(True))
                                                   .otherwise(False)
                                                   .alias("cryoturbation"))
                 .filter(pl.col("cryoturbation"))
                 .select(["site_visit_code", "cryoturbation"])
                 )

disturbance = (disturbance.join(cryoturbation, how="left", on="site_visit_code")
               .select(["site_visit_code", "disturbance", "disturbance_severity",
                        "disturbance_time_y", "cryoturbation"]))

# Ensure no null values
print(disturbance.select("disturbance").null_count())

del cryoturbation

# -------- Classify Landforms & Hydrology ------------------------------

print(hydrology_original.select("LandscapeType").unique())
print(hydrology_original.select("AlaskaEcotypeClassification").unique())

# Classify geomorphology
hydrology = (hydrology_original
             .with_columns(pl.when(pl.col("PlotDescription").str.contains("coastal plain", literal=True))
                           .then(pl.lit("coastal plain"))
                           .when((pl.col("Elevation_m") <= 300) & (pl.col("LandscapeType") == 'hill mountain'))
                           .then(pl.lit("hill"))
                           .when(pl.col("LandscapeType") == 'floodplain basin')
                           .then(pl.lit("floodplain"))
                           .when((pl.col("LandscapeType") == 'flat plain') & (pl.col("Slope") <= 8))
                           .then(pl.lit("plain"))
                           .otherwise(None)
                           .alias("geomorphology")
                           )
             )

# Classify physiography
# Likely misattributes subalpine plots to upland because ecotype does not differentiate between the two
hydrology = (hydrology.with_columns(pl.col("AlaskaEcotypeClassification")
                                    .str.replace("riverine", "riparian", literal=True)
                                    .str.extract(r"(^[a-z]+\b)")
                                    .alias("physiography"))
             .with_columns(pl.when(pl.col("PlotDescription")
                                   .str.contains(r"(at|near)\streeline|near upland-alpine transition"))
                           .then(pl.lit("subalpine"))
                           .otherwise(pl.col("physiography"))
                           .alias("physiography")))

# Classify macrotopography (no changes made to alluvial fan or terrace)
hydrology = (hydrology.with_columns(pl.col("LandscapeTypeSecondary").replace(["tread", "riser", "backslope"],
                                                                             [None, None, "slope"])
                                    .alias("macrotopography"))
             .with_columns(pl.col("VerticalSlopeShape").replace(old="linear", new="planar")
                           .alias("VerticalSlopeShape"))
             .with_columns(pl.when(pl.col("macrotopography") == "slope")
                           .then(pl.concat_str([pl.col("macrotopography"), pl.col("VerticalSlopeShape")],
                                               separator=" "))
                           .otherwise(pl.col("macrotopography"))
                           .alias("macrotopography")
                           ))

# Convert surface water to Boolean
print(hydrology_original.select("SurfaceWaterPresent").unique())

hydrology = hydrology.with_columns(pl.col("SurfaceWaterPresent")
                                   .replace_strict(["yes", "no"], [True, False])
                                   .alias("surface_water")
                                   )

# Classify water depth using midpoint of range; only surface water is collected
hydrology = (hydrology.with_columns(pl.col("SurfaceWaterDepth")
                                    .str.split_exact("_", 1)
                                    .struct.rename_fields(["lower_range", "upper_range"])
                                    .cast(pl.Float64)
                                    .alias("fields")
                                    )
             .unnest("fields")
             .with_columns(pl.when(pl.all_horizontal(pl.col("lower_range",
                                                            "upper_range").is_null()))
                           .then(pl.lit(None))
                           .otherwise(pl.mean_horizontal("lower_range", "upper_range"))
                           .alias("depth_water_cm")
                           )
             .drop(["lower_range", "upper_range"])
             )

# Select all columns after (including) site_visit_code
hydrology = hydrology.select(hydrology.columns[hydrology.columns.index("site_visit_code"):])

# -------- Classify Restrictive Type -----------------------------------

# Classify restrictive type
print(restrictive_original["ImpenetrableDescrip"].value_counts())

# Drop duplicate rows (some visits had multiple soil pits, but the restrictive type was the same)
restrictive = (restrictive_original.unique(keep="any")
               .with_columns(pl.col("ImpenetrableDescrip")
                             .replace(old=["large boulders", "cemented layer", "other"],
                                      new=["rock unconsolidated", "unknown", "unknown"])
                             .alias("restrictive_type"))
               .select(["site_visit_code", "restrictive_type"])
               )

# Ensure frequency matches expectation from original ImpenetrableDescrip column
print(restrictive["restrictive_type"].value_counts())

# -------- Prepare Indicator Data (Depths & Moisture) ------------------

indicators = (indicators_merged.with_columns(pl.col("Notes").str.to_lowercase().alias("Notes"))
              # Convert "unmeasurable" depth values to null to exclude them from mean calculation
              .with_columns(pl.when(pl.col("Notes").str.contains(r"greater.*100"))
                            .then(pl.lit(None))
                            .otherwise(pl.col("depth_restrictive_layer_cm"))
                            .alias("depth_restrictive_layer_cm"))
              .with_columns(cs.numeric().replace([-999, 999, 9999, -9999], None))
              # Calculate mean depths
              .group_by("Evaluation ID").agg(cs.numeric().mean())
              # Drop rows for which all depths are null
              .remove(pl.all_horizontal(cs.numeric()).is_null())
              )

# Format Evaluation ID and join with Site Visit to obtain site visit code
indicators = (clean_aim_table(indicators, unique_id="Evaluation ID", site_visit_table=visit_original)
              .drop("Evaluation ID"))

# -------- Prepare Texture at 40cm ------------------

# For each site visit, grab the first horizon that includes 40cm
# If transition from one horizon to the other is exactly at 40cm, choose the lower horizon (False gets sorted before
# True, so horizons with a lower boundary at 40cm get relegated to second place)
texture_40 = (
    horizons_original
    .filter(pl.col("depth_lower_cm") >= 40)
    .sort(pl.col("depth_lower_cm") == 40, "horizon_order")
    .group_by("site_visit_code", maintain_order=True)
    .first()
    .filter(pl.col("texture") != "NULL")
    .select(["site_visit_code", "texture"])
    .rename({"texture": "dominant_texture_40_cm"})
)

# --- Combine Data & Add Missing Columns -------------------------------
environment = (disturbance.join(hydrology, on="site_visit_code")
               .join(restrictive, on="site_visit_code")
               .join(indicators, on="site_visit_code", how="left")
               .join(texture_40, on="site_visit_code", how="left")
               .with_columns(pl.lit(None).alias("microtopography"),
                             pl.lit(None).alias("moisture_regime"),
                             pl.lit(None).alias("drainage"),
                             pl.lit(None, dtype=pl.Float64).alias("microrelief_cm"),
                             pl.lit(None).alias("soil_class"),
                             pl.lit(None, dtype=pl.Float64).alias("depth_15_percent_coarse_fragments_cm")
                             )

               .select(template.columns)
               )

# -------- Perform Quality Checks --------------------------------------

# Ensure all site codes are associated with a site visit code
set_environment = set(environment.get_column("site_visit_code").unique().to_list())
set_visit = set(visit_original.get_column("site_visit_code").unique().to_list())
print(set_visit ^ set_environment)

# Ensure surface water depth is null for plots where surface water is False
print(environment.filter(~pl.col("surface_water")).select("depth_water_cm").unique())
print(environment.filter(pl.col("surface_water")).select("depth_water_cm").unique())

# Verify summary statistics for numeric columns
# All depth columns should have positive values only; depth_water_cm can be negative, but this dataset only
# collected surface water depths
print(environment.select(cs.numeric()).describe())

# View distribution of null values
# site_visit_code should not have any nulls
print(environment.null_count().glimpse())

# -------- Export Data -------------------------------------------------

# Replace null values with missing value codes and cast to appropriate data type
environment_final = (environment
                     .cast(template.schema)
                     .with_columns(cs.string().fill_null("NULL"),
                                   (cs.numeric() | cs.decimal()).fill_null(-999))
                     )
environment_final.write_csv(environment_output)
