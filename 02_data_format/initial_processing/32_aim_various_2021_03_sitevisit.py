# -*- coding: utf-8 -*-
""" Format Site Visit Table for BLM AIM 2018–2021 Data

Filters projects to keep from BLM AIM TerrADat GeoDatabase, standardizes project and site codes,
adds required metadata field, and performs quality
control controls. The resulting dataframe is exported as a CSV for insertion into the AKVEG
Database.

Author: Amanda Droghini, Alaska Center for Conservation Science
Last Updated: 2026-12-19
Usage: Python 3.13+.
"""

# -------- Load Packages -----------------------------------------------
import polars as pl
from pyogrio import read_dataframe

from user_tools.utils_init import load_system_paths
from utils.utils import get_template, plot_survey_dates

# -------- Set Up Environment ------------------------------------------
paths = load_system_paths()

# Define inputs
plot_folder = paths.cloud_assets.plots / "32_aim_various_2021"
gdb_input = plot_folder / "source" / "BLM AIM 2022 TerrADat.gdb"
site_input = plot_folder / "02_site_aimvarious2021.csv"

# Define output
visit_output = plot_folder / "working" / "03_sitevisit_aimvarious2021.csv"

# -------- Load GeoDatabase Tables -------------------------------------

# Specify which projects to include
where_clause = ("ProjectName IN ('Alaska Anchorage FO 2018','ALASKA_GMT2_2021','KobukSeward-WEST "
                "2020', 'KobukSeward-NORTHEAST 2021')")

gdb_dict = {
    "TerrADat": [
        "PrimaryKey",
        "PlotID",
        "ProjectName",
        "EcologicalSiteId",
        "DateEstablished",
        "DateVisited",
    ],
    "tblLPIHeader": ["Observer", "Recorder", "PrimaryKey", "RecKey"],
    "tblSoilPits": ["Observer", "PrimaryKey"],
}

# Iteratively load shapefiles and tables as DataFrames
gdb_layers = {
    layer_name: pl.DataFrame(
        read_dataframe(
            gdb_input, layer=layer_name, columns=cols,
            where=where_clause if layer_name == "TerrADat" else None, read_geometry=False,
            use_arrow=True,
        ),
    )
    for layer_name, cols in gdb_dict.items()
}

# Sequentially join DataFrames
# Ensure appropriate order (metadata first, data second) for left join to return expected results
visit_original = (
    gdb_layers["TerrADat"]
    .join(
        gdb_layers["tblLPIHeader"].unique(subset=["PrimaryKey"], keep="any").rename({
            "Observer":
                "veg_observer", "Recorder": "veg_recorder",
        }),
        on="PrimaryKey",
        how="left",
    )
    .join(
        gdb_layers["tblSoilPits"]
        .rename({"Observer": "soils_observer"}),
        on="PrimaryKey",
        how="left",
    )
)

# -------- Load Remaining Data -------------------------------------------
template = get_template("site_visit")
site_original = pl.read_csv(site_input, columns="site_code").to_series()

# -------- Prepare Data ---------------------------------------
project_mapping = ({
    'Alaska Anchorage FO 2018': 'aim_campbell_2018',
    'ALASKA_GMT2_2021': 'aim_gmt2_2021',
    'KobukSeward-WEST 2020': 'aim_kobukwest_2021',
    'KobukSeward-NORTHEAST 2021': 'aim_kobuknortheast_2021',
})

# Format site code
visit = (visit_original.with_columns(
    pl.col("PlotID").str.strip_chars().str.replace_all(pattern=" ", value="", literal=True),
).with_columns(
    pl.when(pl.col("ProjectName") == "ALASKA_GMT2_2021")
    .then(
        pl.concat_str([pl.lit("GMT2"), pl.col("PlotID").str.zfill(length=3)], separator="-"),
    )
    .otherwise(pl.col("PlotID")).alias("site_code"),
))

# Generate project code
visit = visit.with_columns(
    pl.col("ProjectName").replace_strict(project_mapping).alias("project_code"),
)

# Populate missing columns
visit = visit.with_columns(
    pl.lit("exhaustive").alias("scope_vascular"),
    pl.lit("non-trace species").alias("scope_bryophyte"),
    pl.lit("non-trace species").alias("scope_lichen"),
    pl.lit("not assessed").alias("structural_class"),
    pl.lit(False).alias("homogeneous"),
    pl.when(pl.col("project_code") == "aim_campbell_2018")
    .then(pl.lit("vegetation classification"))
    .otherwise(pl.lit("ecological land classification"))
    .alias("data_tier"),
    pl.when(pl.col("project_code") == "aim_campbell_2018")
    .then(pl.col("DateEstablished").dt.date()).otherwise(pl.col("DateVisited").dt.date())
    .alias("observe_date"),
    pl.when(pl.col("soils_observer").is_null())
    .then(pl.col("veg_observer"))
    .otherwise(pl.col("soils_observer"))
    .alias("env_observer"),
)

# Correct personnel names & fill nulls with missing value code
personnel_columns = ["veg_observer", "veg_recorder", "env_observer", "soils_observer"]
print(visit.select(personnel_columns).null_count().glimpse())
visit = visit.with_columns(
    pl.col(personnel_columns).fill_null("none").str.replace(
        "Sue Ives", "Susan Ives",
        literal=True,
    ),
)

# Populate site visit code
visit = (visit.with_columns(
    pl.col("observe_date").cast(pl.String)
    .str.replace_all(pattern="-", value="", literal=True).alias("date_string"),
).with_columns(
    pl.concat_str(
        [pl.col("site_code"), pl.col("date_string")],
        separator="_",
    ).alias("site_visit_code"),
))

# Select and cast columns to match schema
visit = visit.select(template.columns).cast(template.schema)

# -------- Perform Quality Checks --------------------------------------

# No null values (except for soils_observer)
print(visit.null_count().glimpse())

# Examine distribution of visit dates
print(visit.select("observe_date").describe())
print(visit.select("observe_date").with_columns(pl.col("observe_date").dt.month()).unique())
dates_plot = plot_survey_dates(visit)
# print(dates_plot.show())

# Ensure site codes reference those in Site table
set_site = set(site_original)
set_visit = set(visit.select("site_code").to_series())
print(set_site ^ set_visit)

# -------- Export Data -------------------------------------------------
visit.write_csv(visit_output)
