# -*- coding: utf-8 -*-
"""Format Project Table for 2025 ACCS Iditarod Data

Formats project-level metadata for the ACCS Iditarod Trail 2025 dataset by populating missing fields, updating
existing values, and performing quality control checks. The resulting dataframe is exported as a CSV for
ingestion into the AKVEG Database.

Author: Rhiannon Glover, Alaska Center for Conservation Science
Last Updated: 2026-12-17
Usage: Python 3.13+
"""

# -------- Load Packages -----------------------------------------------
import polars as pl

from user_tools.utils_init import load_system_paths

# -------- Set Up Environment ------------------------------------------
paths = load_system_paths()

# Define inputs
plot_folder = paths.cloud_assets.plots / "56_accs_iditarod_2025"
project_input = plot_folder / "source" / '01_project.xlsx'
template_input = paths.cloud_assets.templates / '01_project.xlsx'

# Define output
project_output = plot_folder / '01_project_accsiditarod2025.csv'

# -------- Load Data ---------------------------------------------------
project_original = pl.read_excel(project_input)
template = pl.read_excel(template_input, schema_overrides={"year_start": pl.Int16,
                                                           "year_end": pl.Int16,
                                                           "private": pl.Boolean,
                                                           "source_date": pl.Date,
                                                           "acquisition_date": pl.Date})

# -------- Prepare Input Data ---------------------------------------
project_new = project_original.with_columns(pl.lit("Ground surveys targeting invasive plant species along parts of the "
                                                   "Iditarod National Historic Trail."
                                                   ).alias("project_description"),
                                            pl.lit("akveg origin").alias("source_type"),
                                            pl.lit("2025-09-16").alias("acquisition_date"),
                                            pl.lit("2025-09-16").alias("source_date"),
                                            pl.lit("accs_iditarod_2025").alias("project_code"),
                                            pl.lit("Invasive Plant Inventory of Iditarod National Historic Trail")
                                            .alias("project_name"),
                                            pl.lit("ACCS").alias("originator"),
                                            pl.col("manager").str.extract(r"(.*),")
                                            ).select(template.columns).cast(template.schema)

# -------- Perform Quality Checks --------------------------------------
print(project_new.null_count().glimpse())

# -------- Export Data -------------------------------------------------
project_new.write_csv(project_output)
