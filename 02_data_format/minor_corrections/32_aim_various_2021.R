# -*- coding: utf-8 -*-
# ---------------------------------------------------------------------------
# Minor corrections to the AIM Various 2021 upload
# Author: Timm Nawrocki, Alaska Center for Conservation Science
# Last Updated: 2026-12-19
# Usage: Script should be executed in R 4.0.0+.
# Description: "Minor corrections to the AIM Various 2021 upload" adds name_adjudicated, corrects some fields, updates project code, and enforces NODATA values on the AIM Various 2021 dataset.
# ---------------------------------------------------------------------------

# Set root directory
drive <- "N:"
root_folder <- "ACCS_Work"

# Define input folders
data_folder <- paste(drive,
  root_folder,
  "Projects/VegetationEcology/AKVEG_Database/Data/Data_Plots",
  sep = "/"
)

# Define project
project_folder <- "32_aim_various_2021"

# Define input data files
cover_input <- paste(data_folder, project_folder, "excel",
  "05_vegetationcover_aimvarious2021.xlsx",
  sep = "/"
)

# Define output data files
cover_output <- paste(data_folder, project_folder,
  "05_vegetationcover_aimvarious2021.csv",
  sep = "/"
)

# Set repository directory
repository <- "C:/Users/timmn/Documents/Repositories/akveg-database"

# Import required libraries
library(dplyr)
library(readr)
library(readxl)
library(RPostgres)
library(stringr)
library(tibble)
library(tidyr)

# Import database connection function
connection_script <- paste(repository,
  "package_DataProcessing",
  "connectDatabasePostGreSQL.R",
  sep = "/"
)
source(connection_script)

# Create a connection to the AKVEG PostgreSQL database
authentication <- paste(drive,
  root_folder,
  "Administrative/Credentials/accs-postgresql/authentication_akveg.csv",
  sep = "/"
)
database_connection <- connect_database_postgresql(authentication)

# Read constraints into data frames from AKVEG
query_taxon <- "SELECT * FROM taxon_all"
taxon_data <- as_tibble(dbGetQuery(database_connection, query_taxon))

# Read input files into data frames
cover_original <- read_excel(cover_input, sheet = "cover")

# Parse new cover table
cover_data <- cover_original %>%
  # Join name adjudicated
  left_join(taxon_data, by = c("name_original" = "taxon_name"), keep = TRUE) %>%
  rename(name_adjudicated = taxon_name) %>%
  mutate(name_adjudicated = case_when(
    name_original == "Orthilia obovata" ~ "Orthilia obtusata",
    name_original == "Astragalus alpinus var. alpinus" ~
      "Astragalus alpinus",
    name_original == "Vaccinium oxycoccos" ~ "Oxycoccus microcarpus",
    TRUE ~ name_adjudicated
  )) %>%
  # Select final fields
  select(site_visit_id, name_original, name_adjudicated, cover_type, dead_status, cover_percent)

# Check if any problem taxa remain
problem_list <- cover_data %>%
  filter(is.na(name_adjudicated)) %>%
  distinct(name_original, name_adjudicated)

# Export new tables to csv
write.csv(cover_data, file = cover_output, fileEncoding = "UTF-8", row.names = FALSE)
