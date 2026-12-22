# -*- coding: utf-8 -*-
# ---------------------------------------------------------------------------
# Prepare data for upload
# Author: Timm Nawrocki, Amanda Droghini, Alaska Center for Conservation Science
# Last Updated: 2026-12-21
# Usage: Script should be executed in R 4.5.1+.
# Description: "Prepare data for upload" parses the aggregate tables into SQL INSERT statements that can be used to add data to the AKVEG database.
# ---------------------------------------------------------------------------

# Import required libraries ----
library(DBI)
library(dplyr, warn.conflicts = FALSE)
library(fs)
library(here)
library(glue)
library(lubridate)
library(purrr)
library(readr)
library(readxl)
library(RPostgres)
library(stringr)
library(tidyr)

# Set up environment ----

# Source utility functions
source(here("user_tools", "utils_init.R"))
source(here("user_tools", "utils_database.R"))

helpers <- new.env()
source(path(here("03_data_insert", "helper_functions.R")), local = helpers)
execute_sql_build <- helpers$execute_sql_build
upload_to_database <- helpers$upload_to_database

# Define directories
local_paths <- load_system_paths("paths.yaml")

# Define input files
metadata_input <- path(here("03_data_insert", "config", "tables_metadata.csv"))
citations_input <- path(local_paths$metadata, "project_source.xlsx")

# Connect to AKVEG database
db_conn <- connect_database_postgresql(local_paths$credentials)

# Read in data ----
config_table <- read_csv(metadata_input, col_select = c(
  "table_name",
  "combined_table_csv", "serial_key_id"
))
citations_original <- read_excel(citations_input, sheet = "project_citations") |> select(project_code, citation_short)

# Prepare individual tables ----
build_list <- function(table_name, combined_table_csv,
                       serial_key_id, db_conn) {
  # Get table schema from AKVEG database
  column_names <- dbListFields(db_conn, table_name)

  # Remove auto-incrementing ID field for tables that use it
  if (!is.na(serial_key_id)) {
    column_names <- column_names[column_names != serial_key_id]
  }

  # Define input paths
  corrected_path <- path(local_paths$plots, "processed", "corrected", combined_table_csv)
  processed_path <- path(local_paths$plots, "processed", combined_table_csv)

  # Read corrected table if it exists
  if (file_exists(corrected_path)) {
    message(paste("Reading in corrected file for", table_name))
    df <- read_csv(corrected_path, show_col_types = FALSE)
  } else {
    df <- read_csv(processed_path, show_col_types = FALSE)
  }

  # Enforce integer data type if entire column only contains integers and NAs
  df <- df %>%
    mutate(across(where(is.numeric), ~ {
      if (all(.x == floor(.x), na.rm = TRUE)) {
        as.integer(.x)
      } else {
        .x # Leave as numeric
      }
    }))

  # Ensure the dataframe only contains the columns in the database
  df |>
    select(all_of(column_names))
}

# Combine tables into list ----
final_tables <- pmap(config_table, build_list, db_conn) |>
  set_names(config_table$table_name)

# Execute SQL build ----
## This will drop existing metadata tables and create new (empty) ones

# Define build scripts
build_scripts <- c("03_Project.sql", "04_Site.sql", "05_Vegetation.sql", "06_Abiotic.sql", "07_Environment.sql")

# Execute each build script in turn
walk(build_scripts, execute_sql_build,
  database_connection = db_conn,
  repository_folder = local_paths$repository
)

# Prepare project_citations junction table ----

# Get citations table
db_citations <- dbGetQuery(db_conn, "SELECT citation_id, citation_short FROM citations")

# Retrieve citation id
citations_junction <- citations_original |>
  left_join(db_citations, by = "citation_short") |>
  select(project_code, citation_id) |>
  distinct()

# Ensure there are no null values
print(colSums(is.na(citations_junction)))

# Add to data tables list
final_tables$project_citations <- citations_junction

# Upload data to SQL database ---
upload_to_database(db_conn, final_tables)

# Add check constraints ----
constraint_script <- "08_Add_Constraints.sql"
execute_sql_build(db_conn, local_paths$repository, script_name = constraint_script)

# Close database connection ----
dbDisconnect(db_conn)
message("Data insertion and check constraints complete.")

# Clear workspace
rm(list = ls())
