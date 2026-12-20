# -*- coding: utf-8 -*-
""" Format Site Table for BLM AIM 2018–2021 Data

Filters projects to keep from BLM AIM TerrADat GeoDatabase, standardizes project and site codes,
ensures all site coordinates are in Alaska, adds required metadata field, and performs quality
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
from utils.utils import filter_sites_in_alaska, get_template

# -------- Set Up Environment ------------------------------------------
paths = load_system_paths()

# Define inputs
plot_folder = paths.cloud_assets.plots / "32_aim_various_2021"
gdb_input = plot_folder / "source" / "BLM AIM 2022 TerrADat.gdb"
project_input = plot_folder / "01_project_aimvarious2021.csv"

# Define output
site_output = plot_folder / "working" / "02_site_aimvarious2021.csv"

# -------- Load Data -------------------------------------

# Specify columns and projects to include
site_cols = ["PlotID", "ProjectName", "Latitude_NAD83", "Longitude_NAD83", "Design"]
where_clause = ("ProjectName IN ('Alaska Anchorage FO 2018','ALASKA_GMT2_2021','KobukSeward-WEST "
                "2020', 'KobukSeward-NORTHEAST 2021')")

# Load filtered GeoDatabase table
site_original = pl.DataFrame(
    read_dataframe(
        gdb_input, layer="TerrADat", columns=site_cols,
        where=where_clause,
        read_geometry=False, use_arrow=True,
    ),
)

# Load schema template and Project table
template = get_template("site")
project_original = pl.read_csv(project_input, columns="project_code").to_series()

# -------- Prepare Data ---------------------------------------

project_mapping = ({
    'Alaska Anchorage FO 2018': 'aim_campbell_2018',
    'ALASKA_GMT2_2021': 'aim_gmt2_2021',
    'KobukSeward-WEST 2020': 'aim_kobukwest_2021',
    'KobukSeward-NORTHEAST 2021': 'aim_kobuknortheast_2021',
})

# Ensure all sites are in Alaska + re-project coordinates
site = filter_sites_in_alaska(
    site_df=site_original, input_crs="6318",
    longitude_col="Longitude_NAD83", latitude_col="Latitude_NAD83",
)

# Format site code
# For GMT-2 sites, match formatting used in other GMT-2 project
site = (site.with_columns(
    pl.col("PlotID").str.strip_chars().str.replace_all(pattern=" ", value="", literal=True),
).with_columns(
    pl.when(pl.col("ProjectName") == "ALASKA_GMT2_2021")
    .then(pl.concat_str([pl.lit("GMT2"), pl.col("PlotID").str.zfill(length=3)], separator="-"))
    .otherwise(pl.col("PlotID")).alias("site_code"),
))

# Populate missing columns
site = site.with_columns(
    pl.lit("line-point intercept").alias("cover_method"),
    pl.lit("NAD83").alias("h_datum"),
    pl.lit(3).alias("h_error_m"),
    pl.lit("consumer grade GPS").alias("positional_accuracy"),
    pl.lit("30 radius").alias("plot_dimensions_m"),
    pl.lit("ground").alias("perspective"),
    pl.col("Design").str.to_lowercase().alias("location_type"),
)

# Generate project code
site = site.with_columns(
    pl.col("ProjectName").replace_strict(project_mapping).alias(
        "establishing_project_code",
    ),
)
# Select and cast columns to match schema
site = site.select(template.columns).cast(template.schema)

# -------- Perform Quality Checks --------------------------------------

# No null values
print(site.null_count().glimpse())

# Ensure project codes match those in Project table
set_project = set(project_original)
set_site = set(site.select("establishing_project_code").unique().to_series())
print(set_project ^ set_site)  # GMT-2 project included through another project table

# Ensure all site codes are unique (should only be false)
print(site.select('site_code').is_duplicated().value_counts())

# -------- Export Data -------------------------------------------------
site.write_csv(site_output)
