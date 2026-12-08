# -*- coding: utf-8 -*-
"""Format Project Table for 2025 ACCS Iditarod Data

Process source data to align it the AKVEG Database schema.

Author: Rhiannon Glover, Alaska Center for Conservation Science
Last Updated: 2026-11-12
Usage: Python 3.13+
"""

# -------- Load Packages -----------------------------------------------
from pathlib import Path
import polars as pl
from user_tools.utils_init import load_system_paths
from utils.utils import get_template
# -------- Set Up Environment ------------------------------------------
# Load absolute file paths
paths = load_system_paths()


# Define inputs
plot_folder = paths.cloud_assets.plots / "56_accs_iditarod_2025"
project_input = plot_folder / "source" / '01_project.xlsx'
template_input = paths.cloud_assets.templates / '01_project.xlsx'

# Define output
project_output = plot_folder / '01_project_accsiditarod2025.csv'



# -------- Load Data ---------------------------------------------------

# Read source data
project_original = pl.read_excel(project_input)
template = pl.read_excel(template_input, schema_overrides={"year_start": pl.Int16,
                                                           "year_end": pl.Int16,
                                                           "private": pl.Boolean,
                                                           "source_date": pl.Date,
                                                           "acquisition_date": pl.Date})





# -------- Prepare Input Data ---------------------------------------
# Check that values for id columns exist in data dictionary
# Create project_description, source_type, source_date, acquisition_date df.with_columns(new=pl.col("a") + 1)
# Convert private column to all caps: private = pl.DataFrame()
# pl.col("private").str.to_uppercase() # make all-caps
# Change project code to accs_iditarod_2025
# Include 'Invasive Plant Inventory of Iditarod National Historic Trail' in project name
# originator column should be 'ACCS'
# h_datum value in site form does not have value in database dictionary
# change project code in site and site visit forms (accs_iditarod_2025)
# data_tier in site form should be changed to match database dictionary value of 'map development & verification'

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

# No null values
print(project_new.null_count().glimpse())




# -------- Export Data -------------------------------------------------
project_new.write_csv(project_output)
