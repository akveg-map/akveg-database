# -*- coding: utf-8 -*-
"""Utility Functions for Processing AKVEG Datasets

This module provides utility functions for processing and ingestion of datasets into the
AKVEG Database.

Functions include:
1. get_template: Read in template schema for use when validating processed tables.
2. filter_sites_in_alaska: Filter plots that aren't within the map boundary (Alaska and adjacent Canada)
and re-project coordinates of included sites to NAD83.
3. plot_survey_dates: Create a bar chart (histogram) displaying the distribution of survey dates across sites.
Facilitates detection of temporal outliers.
4. get_taxonomy: Queries the AKVEG Database to obtain all taxonomic names in the AKVEG Comprehensive Checklist and
their corresponding accepted name.
5. get_usda_codes: Removes author names from accepted scientific names for USDA plant codes. The resulting cleaned
column can now be joined with the scientific names in the AKVEG Database without further processing.
6. get_abiotic_elements: Queries the AKVEG Database to obtain abiotic/ground elements and their element type.
7. add_missing_elements: Add missing cover elements and assign them a percent cover of 0.
8. get_valid_values: Queries the AKVEG Database to retrieve valid values from a reference table.
9. fill_missing_columns: Aligns a processed DataFrame's columns and column ordering with a template DataFrame (e.g.,
one that matches the AKVEG schema), creating missing columns and filling them with type-specific default null values.
10. max_hits_per_visit: Calculates the total number of point intercept hits per site visit.
11. check_conductivity_values: Identifies soil and water conductivity values that violate hard physical boundaries.
12. check_ph_values: Identifies impossible or suspicious pH values.
13. clean_aim_table: Lightly cleans a source table from BLM AIM and joins it with a processed Site Visit Table to
obtain site visit codes.

Author: Amanda Droghini, Alaska Center for Conservation Science
Last Updated: 2026-12-08
Usage: Python 3.13+
"""

# Import packages

from collections.abc import Sequence
import os
from pathlib import Path
from typing import Literal, Tuple, Union

import geopandas as gpd
import numpy as np
import pandas as pd
import plotly.express as px
from plotly.graph_objects import Figure
import polars as pl
import polars.selectors as cs
from psycopg2 import extensions, sql
from pyproj import CRS

from user_tools.utils_database import query_to_dataframe

# Define file path for the map boundary
BOUNDARY_PATH = os.path.join("C:/", "ACCS_Work", "Projects", "AKVEG_Map", "Data", "region_data",
                             "AlaskaYukon_MapDomain_3338.shp")

# Define project folder
PROJECT_FOLDER = os.path.join("C:/", "ACCS_Work", 'OneDrive - University of Alaska', 'ACCS_Teams', 'Vegetation',
                              'AKVEG_Database')

# Define database credential file
CREDENTIAL_FILE = os.path.join(PROJECT_FOLDER, 'Credentials', 'akveg_public_read',
                               'authentication_akveg_public_read.csv')

# Define USDA Plants file
USDA_CODES_FILE = os.path.join(PROJECT_FOLDER, 'Data', "Tables_Taxonomy", "USDA_Plants", "USDA_Plants_20240301.csv")

# Define allowed element type values
ElementTypes = Literal["all", "ground", "abiotic"]
VALID_ELEMENT_TYPES = {"all", "ground", "abiotic"}  # For validating input during runtime

# Define template folder path
TEMPLATE_DIR = os.path.join(PROJECT_FOLDER, 'Data', 'Data_Entry')

# Map template shorthand codes to their file paths
TEMPLATE_MAP = {}

for file in Path(TEMPLATE_DIR).glob('[0-9][0-9]_*'):
    file_stem = file.stem
    # Split file stem at first underscore only to get rid of the numbers
    file_code = file_stem.split('_', 1)[1]
    TEMPLATE_MAP[file_code] = file

# Define schema for specific template tables
# If table is not listed, uses default Polars type
SCHEMA_OVERRIDES = {
    "project": {"year_start": pl.Int16,
                "year_end": pl.Int16,
                "private": pl.Boolean,
                "source_date": pl.Date,
                "acquisition_date": pl.Date
                },
    "site": {"latitude_dd": pl.Decimal(precision=19, scale=16),
             "longitude_dd": pl.Decimal(precision=19, scale=16),
             "h_error_m": pl.Decimal(precision=6, scale=2)
             },
    "environment": {"disturbance_time_y": pl.Int64,
                    "depth_water_cm": pl.Decimal(precision=4, scale=1),
                    "depth_moss_duff_cm": pl.Decimal(precision=4, scale=1),
                    "depth_restrictive_layer_cm": pl.Decimal(precision=4, scale=1),
                    "microrelief_cm": pl.Decimal(precision=4, scale=1),
                    "surface_water": pl.Boolean,
                    "cryoturbation": pl.Boolean,
                    "depth_15_percent_coarse_fragments_cm": pl.Decimal(precision=4, scale=1)
                    },
    "soil_horizons": {"horizon_order": pl.Int16,
                      "thickness_cm": pl.Decimal(precision=4, scale=1),
                      "depth_upper_cm": pl.Decimal(precision=4, scale=1),
                      "depth_lower_cm": pl.Decimal(precision=4, scale=1),
                      "depth_extend": pl.Boolean,
                      "clay_percent": pl.Decimal(precision=4, scale=1),
                      "total_coarse_fragment_percent": pl.Decimal(precision=4, scale=1),
                      "gravel_percent": pl.Decimal(precision=4, scale=1),
                      "cobble_percent": pl.Decimal(precision=4, scale=1),
                      "stone_percent": pl.Decimal(precision=4, scale=1),
                      "boulder_percent": pl.Decimal(precision=4, scale=1),
                      "matrix_value": pl.Decimal(precision=4, scale=1),
                      "matrix_chroma": pl.Int16,
                      "nonmatrix_value": pl.Decimal(precision=4, scale=1),
                      "nonmatrix_chroma": pl.Int16}
}

# Define mapping dictionary that links column names in data tables (keys) to field names in database dictionary (values)
AKVEG_FIELD_ALIASES = {"moisture_regime": "moisture",
                       "dominant_texture_40_cm": "soil_texture"
                       }

# Define regex pattern for USDA Plants codes
USDA_CODES_PATTERN = r"^([A-Z][a-z\-]+(?:\s+[a-z\-]+)?)(?:.*?\b(ssp\.|var\.)\s+([a-z\-]+))?.*$"


# --- Function 1 ---
def get_template(
        template_code: str
) -> pl.DataFrame:
    """
    Reads an AKVEG template Excel file into a Polars DataFrame. The template file can be used to validate
    column names and column order during processing.

    Parameters
    ----------
    template_code: Short-hand identifier for the table (e.g., 'project').

    Returns
    ----------
    A Polars DataFrame of the template schema.
            """
    # Standardize code
    clean_code = template_code.replace(" ", "_").replace("-", "_").lower()
    # Retrieve file path associated with template code
    template_path = TEMPLATE_MAP.get(clean_code)

    if template_path is None:
        raise ValueError(f"Table '{template_code}' not found. Available: {list(TEMPLATE_MAP.keys())}")

    # Apply schema overrides if they exist and return template table
    overrides = SCHEMA_OVERRIDES.get(clean_code, {})
    return pl.read_excel(template_path, schema_overrides=overrides)


# --- Function 2 ---
def filter_sites_in_alaska(
        site_df: pl.DataFrame | gpd.GeoDataFrame,
        input_crs: str | None = None,
        longitude_col: str | None = "longitude_dd",
        latitude_col: str | None = "latitude_dd",
        return_outside: bool = False
) -> pl.DataFrame | Tuple[pl.DataFrame, gpd.GeoDataFrame] | None:
    """
    Filters a DataFrame of sites (Polars or GeoPandas), keeping only those
    that fall within the map boundary, and re-projects the coordinates to NAD83 (2011).

    Parameters
    ----------
    site_df: The input DataFrame containing site coordinates. Accepted input types: Polars DataFrame,
    GeoPandas GeoDataFrame.
    input_crs: The EPSG code (as a string, e.g., "EPSG:4269") of the input latitude and longitude columns. Required
    if site_df is a Polars DataFrame.
    longitude_col: Column name for longitude.
    latitude_col: Column name for latitude.
    return_outside: bool, default False
        If True, the function returns a tuple containing (sites_inside_df, sites_outside_gdf).
        If False, returns only the sites_inside_df DataFrame.

    Returns
    ----------
    A tuple containing:
        1. sites_inside_df (pl.DataFrame): Sites inside the boundary, re-projected to NAD83 with updated lat/long
        columns.
        2. sites_outside_gdf (gpd.GeoDataFrame): Original sites that fell outside the boundary (for troubleshooting).
        Returns (None, None) if the boundary file cannot be loaded.
    """

    # --- Validate input ---
    if not os.path.exists(BOUNDARY_PATH):
        print(f"ERROR: Map boundary file not found at: {BOUNDARY_PATH}")
        return None

    # --- Setup CRSs ---
    # CRS of map boundary
    TARGET_CRS_INTERSECT = "EPSG:3338"
    # CRS of final output
    ## Use precise realization of NAD83
    TARGET_CRS_NAD83 = "EPSG:6318"
    # Modern realization of WGS84
    MODERN_WGS84_CRS = "EPSG:8999"

    # 1. Load the region boundary
    try:
        region_boundary = gpd.read_file(BOUNDARY_PATH).to_crs(TARGET_CRS_INTERSECT)
    except Exception as e:
        print(f"ERROR loading or reprojecting region boundary: {e}")
        if return_outside:
            return None, None
        return None

    # 2. Determine object type and convert to GeoDataFrame
    if isinstance(site_df, pl.DataFrame):

        ## Ensure user has specified CRS and coordinates
        if input_crs is None:
            raise ValueError("input_crs must be provided for Polars DataFrames.")

        # Validate CRS
        try:
            valid_crs = CRS.from_user_input(input_crs)
        except Exception:
            raise ValueError(f"Invalid CRS provided: {input_crs}")

        # Identify missing coordinate columns
        required_coords = [longitude_col, latitude_col]
        missing_cols = []
        for col_name in required_coords:
            if col_name not in site_df.columns:
                missing_cols.append(col_name)

        # Raise error if any are missing
        if missing_cols:
            raise ValueError(f"Required coordinate columns {missing_cols} are missing from the Polars DataFrame.")

        ## Convert to GeoPandas GeoDataFrame
        site_pd = site_df.to_pandas()
        site_spatial = gpd.GeoDataFrame(
            site_pd,
            geometry=gpd.points_from_xy(site_pd[longitude_col], site_pd[latitude_col]),
            crs=valid_crs
        )
    elif isinstance(site_df, gpd.GeoDataFrame):
        site_spatial = site_df.copy()

    # Log input CRS
    detected_crs = site_spatial.crs.to_string() if site_spatial.crs else "None"
    print(f"Detected Input CRS: {detected_crs}")

    # Override input CRS if generic WGS84 was used
    if site_spatial.crs and site_spatial.crs.to_epsg() == 4326:
        print(f"Re-interpreting generic EPSG:4326 as {MODERN_WGS84_CRS}")
        site_spatial.crs = MODERN_WGS84_CRS

    # 2. Project to NAD83 (2011)
    site_spatial_project = site_spatial.to_crs(TARGET_CRS_NAD83)

    # 3. Create temporary object in EPSG:3338 for boundary check
    ## Prevents having to re-project multiple times, with compounding uncertainty
    site_spatial_temp = site_spatial_project.to_crs(crs=TARGET_CRS_INTERSECT)

    # 4. Find sites within the map boundary
    ## Spatial query returns an ndarray with shape 2 (input_geometries, tree_geometries). Index
    # 0 will contain row indices for the input geometries (i.e., sites) that had at least one intersection with the
    # region_boundary polygon.
    sites_inside_idx = region_boundary.sindex.query(
        geometry=site_spatial_temp.geometry,
        predicate="intersects"
    )[0]

    # 5. Filter the original data using the resulting indices
    unique_idx = np.unique(sites_inside_idx)  ## Necessary because region_boundary is a shapefile with multiple
    # polygons; edge cases where a site is on the border of two polygons can lead to duplicate rows
    sites_inside_gdf = site_spatial_project.iloc[unique_idx].copy()

    # 6. Log sites that fell outside region boundary
    sites_outside_gdf = site_spatial_project[~site_spatial_project.index.isin(sites_inside_gdf.index)].copy()
    print(f"Total input sites: {site_df.shape[0]}")
    print(f"Sites remaining after filtering (inside boundary): {sites_inside_gdf.shape[0]}")
    print(f"Sites filtered out (outside boundary): {sites_outside_gdf.shape[0]}")

    # 7. Add new lat/long columns from the reprojected geometry
    sites_inside_gdf['longitude_dd'] = sites_inside_gdf.geometry.x.round(decimals=6)
    sites_inside_gdf['latitude_dd'] = sites_inside_gdf.geometry.y.round(decimals=6)

    # 8. Convert the filtered GeoDataFrame back to a Polars DataFrame
    # Drop internal geometry column, but preserve original coordinates + NAD83-transformed coordinates
    sites_inside_df = (
        pl.from_pandas(sites_inside_gdf.drop(columns=['geometry']))
    )

    if return_outside:
        return sites_inside_df, sites_outside_gdf

    return sites_inside_df


# --- Function 3 ---
def plot_survey_dates(
        visit_df: pl.DataFrame,
        date_col: str = "observe_date",
        title: str = "Distribution of Survey Dates"
) -> Figure:
    """
    Generates a Plotly bar chart (histogram) showing the frequency of survey dates.

    Parameters
    ----------
    visit_df: The input Polars DataFrame containing site visit dates.
    date_col: The name of the column with the observation dates.
    title: The title of the Plotly figure.

    Returns
    ----------
        A Plotly Figure object.
    """

    # 1. Count number of occurrences per date
    hist_data = (
        visit_df.select(pl.col(date_col).cast(pl.Date).alias(date_col))
        .group_by(date_col)
        .agg(
            pl.len().alias("Count")
        )
        .sort(date_col)  # Sort for proper plotting
    )

    # 2. Create bar chart
    fig = px.bar(
        hist_data.to_pandas(),
        x=date_col,
        y="Count",
        title=title,
        labels={date_col: "Survey Date"}  # Set the x-axis label
    )

    # 3. Style and return Figure object
    fig.update_traces(marker_line_width=1, marker_line_color="black")

    return fig


# --- Function 4 ---
def get_taxonomy(
        db_connection: extensions.connection,
        simple: bool = False
) -> Union[pl.DataFrame, None]:
    """
    Queries the AKVEG Database taxonomy table.

    Parameters
    ----------
        db_connection: A valid database connection to the AKVEG Database.
        simple: Boolean argument specifying whether a simplified version of the dataframe (with only two columns)
        should be returned.

    Returns
    ----------
        A Polars dataframe with all synonymized names and their accepted names.
    """

    try:
        # 1. Define database query for taxonomy checklist
        taxonomy_query = """SELECT taxon_all.taxon_code
        , taxon_all.taxon_name
        , taxon_all.taxon_accepted_code
        , taxon_family.taxon_family as taxon_family
        , taxon_habit.taxon_habit as taxon_habit
        FROM taxon_all
        LEFT JOIN taxon_accepted ON taxon_all.taxon_accepted_code = taxon_accepted.taxon_accepted_code
        LEFT JOIN taxon_hierarchy ON taxon_accepted.taxon_genus_code = taxon_hierarchy.taxon_genus_code
        LEFT JOIN taxon_family ON taxon_hierarchy.taxon_family_id = taxon_family.taxon_family_id
        LEFT JOIN taxon_habit ON taxon_accepted.taxon_habit_id = taxon_habit.taxon_habit_id;"""

        # 2. Get full synonymized checklist
        taxonomy_original = query_to_dataframe(db_connection, taxonomy_query)
        taxonomy_original = pl.from_pandas(taxonomy_original)

        # 3. Create table with only accepted names
        taxonomy_accepted = (
            taxonomy_original.filter(pl.col("taxon_code") == pl.col("taxon_accepted_code"))
            .rename({"taxon_name": "name_adjudicated"})
            .select("taxon_accepted_code", "name_adjudicated")
        )

        # 4. Append accepted names to synonymized checklist
        taxonomy_akveg = (taxonomy_original.join(taxonomy_accepted, on='taxon_accepted_code', how='left')
                          )

        # 5. Drop 'extra' columns if simple = True
        if simple:
            taxonomy_akveg = taxonomy_akveg.select("taxon_code", "taxon_name", "name_adjudicated")

        return taxonomy_akveg

    except Exception as e:
        print(f"An error occurred during query or processing: {e}")
        return None


# --- Function 5 ---
def get_usda_codes(
        usda_file: str = USDA_CODES_FILE
) -> pl.DataFrame:
    """
    Processes the USDA Plants file to remove author names from accepted names.

    Parameters
    ----------
    usda_file: A string and valid file path that contains a list of USDA plant codes.

    Returns
    ----------
    A Polars dataframe with all USDA Plants code and their accepted names without author names.
    """

    codes_original = pl.scan_csv(usda_file, null_values="")

    plant_codes = (codes_original
                   .select(["Symbol", "Synonym Symbol", "Scientific Name with Author"])

                   # Replace null values
                   .with_columns(pl.when(pl.col("Synonym Symbol").is_null())
                                 .then(pl.col("Symbol"))
                                 .otherwise(pl.col("Synonym Symbol"))
                                 .alias("usda_code")
                                 )

                   # Remove author name
                   .with_columns(pl.col("Scientific Name with Author")
                                 .str.replace(USDA_CODES_PATTERN, "${1} ${2} ${3}")
                                 .str.replace_all(r"\s+", " ")
                                 .str.strip_chars()
                                 .alias("name_original"))

                   # Select only desired columns
                   .select(["usda_code", "name_original"])

                   .collect()
                   )

    return plant_codes


# --- Function 6 ---
def get_abiotic_elements(
        db_connection: extensions.connection,
        element_type: ElementTypes = "all"
) -> Union[pl.DataFrame, None]:
    """
    Queries the AKVEG Database ground cover table.

    Parameters
    ----------
        db_connection: A valid database connection to the AKVEG Database.
        element_type: A string literal that identifies what type of element to return. Must be one of the following:
        "all", "ground", or "abiotic".

    Returns
    ----------
        A Polars dataframe with all abiotic elements and their element type (abiotic, ground, or both).
    """

    # --- Validate input ---

    if element_type not in VALID_ELEMENT_TYPES:
        allowed_values = ", ".join(sorted(VALID_ELEMENT_TYPES))
        raise ValueError(
            f"Invalid value for 'element_type': '{element_type}'. "
            f"Argument must be one of: {allowed_values}."
        )

    try:
        # 1. Query database for abiotic elements
        abiotic_query = """SELECT ground_element.ground_element, ground_element.element_type
                    FROM ground_element;"""

        # 2. Convert to Polars dataframe
        all_elements = pl.from_pandas(query_to_dataframe(db_connection, abiotic_query))

        # 3. Subset based on element type
        ground_elements = all_elements.filter(pl.col("element_type") != "abiotic")
        abiotic_elements = all_elements.filter(pl.col("element_type") != "ground")

        if element_type == "abiotic":
            return abiotic_elements
        elif element_type == "ground":
            return ground_elements
        else:
            return all_elements

    except Exception as e:
        print(f"An error occurred during query or processing: {e}")
        return None


# --- Function 7 ---
def add_missing_elements(
        visit_df: pl.DataFrame,
        percent_df: pl.DataFrame,
        elements_df: pl.DataFrame,
        visit_col: str = "site_visit_code",
        elements_col: str = "abiotic_element",
        percent_col: str = "abiotic_top_cover_percent"
) -> pl.DataFrame:
    """
        Adds missing cover elements for each site visit and assigns them a percent cover value of 0%.

        Parameters
        ----------
            visit_df: A Polars DataFrame of site visit codes.
            percent_df: A Polars DataFrame of percent cover, aggregated by site visit code and cover element.
            elements_df: A Polars DataFrame with the full set of cover elements in the first column.
            visit_col: Column identifying site visit codes. Must be the same for visit_df and percent_df. Defaults to
            "site_visit_code".
            elements_col: Column identifying the cover elements in percent_df. Defaults to "abiotic_element".
            percent_col: Column identifying percent cover values in percent_df. Defaults to
            "abiotic_top_cover_percent".

        Returns
        ----------
            A Polars DataFrame with a row for each site visit and cover element, with missing elements assigned
            0% cover.
        """

    # Perform Cartesian cross-join to obtain unique combination of every site visit code and cover element
    # Rename first column in elements_df to have the same name as percent_df
    cross_table = (visit_df.select(visit_col).unique()
                   .join(elements_df.select(pl.first().unique().alias(elements_col)),
                         how="cross"))

    # Join with percent_df and assign a value of 0 to every element not in percent_df
    visit_elements_full = (cross_table.join(percent_df.select([visit_col, elements_col, percent_col]), how="left",
                                            on=[visit_col, elements_col])
                           .with_columns(pl.col(percent_col).fill_null(value=0.0).round(decimals=2))
                           .sort(by=[visit_col, elements_col]))
    return visit_elements_full


# --- Function 8 ---
def get_valid_values(
        db_connection: extensions.connection,
        table_name: str,
        field_name: str,
        field_mapping: dict = None
) -> set:
    """
    Queries the AKVEG Database to retrieve valid values from a reference table. Because this function triggers a
    transaction rollback if the query fails, care must be taken if using it when loading data into a database.

    Parameters
    ----------
        db_connection: A valid database connection to the AKVEG Database.
        table_name: Name of reference table.
        field_name: The column name in the reference table that has the constrained values.
        field_mapping: An optional dictionary that maps column names in a DataFrame (keys) to their corresponding
        database
        field names (values). Used to resolve instances when table columns differ from the database's internal
        field names. Defaults to None.

    Returns
    ----------
        A set of constrained values.
    """

    # Update field name to match field mapping (if specified)
    if field_mapping and field_name in field_mapping:
        db_field_name = field_mapping[field_name]
    else:
        db_field_name = field_name

    # Query database for constrained values
    if table_name == 'database_dictionary':
        query_valid_values = (sql.SQL("SELECT field, data_attribute FROM database_dictionary LEFT JOIN "
                                      "database_schema ON database_schema.field_id = database_dictionary.field_id "
                                      "WHERE field = {field}")
                              .format(field=sql.Literal(db_field_name)
                                      )
                              )
        # Identify which column holds the values
        target_column = "data_attribute"

    else:
        query_valid_values = (sql.SQL("SELECT {field} FROM {table}")
                              .format(field=sql.Identifier(db_field_name),
                                      table=sql.Identifier(table_name)
                                      )
                              )

        # Identify which column holds the values
        target_column = db_field_name

    # Execute query and extract values as a Set
    values_original = query_to_dataframe(db_connection, query_valid_values.as_string(db_connection))

    if isinstance(values_original, pd.DataFrame):
        values_set = set(values_original[target_column].dropna().unique())
        return values_set
    # If values_original does not return a DataFrame, reset transaction block and raise an error
    else:
        db_connection.rollback()
        raise ValueError('Query result is invalid. Confirm table name and field name exist in the database.')


# --- Function 9 ---
def fill_missing_columns(data_df: pl.DataFrame,
                         template_df: pl.DataFrame) -> pl.DataFrame:
    """
    Aligns a processed DataFrame's schema and column order with a template DataFrame. The function creates columns
    that are in the template DataFrame but missing from the processed DataFrame, and populates those columns with
    default null values that are appropriate for the columns data types (e.g., "NULL" for strings, -999 for decimals
    and integers).

    Parameters
    ----------
        data_df: A Polars DataFrame with processed data.
        template_df: A Polars DataFrame serving as the target schema.

    Returns
    ----------
        A new DataFrame with the same columns and column ordering as the template, populated with appropriate default
        null values.
    """

    # Identify columns missing from dataframe
    missing_cols = [col for col in template_df.columns if col not in data_df.columns]

    # Create expression and cast to appropriate data type
    missing_exprs = [
        pl.lit(None).cast(template_df.schema[col]).alias(col)
        for col in missing_cols
    ]

    # Add missing columns to match the template
    extended_df = data_df.with_columns(missing_exprs)

    # Build fill_null expressions based on template schema
    fill_exprs = []
    for col, dtype in template_df.schema.items():

        if dtype == pl.String:
            fill_exprs.append(pl.col(col).fill_null(pl.lit("NULL")))

        elif dtype == pl.Int64 or isinstance(dtype, pl.Decimal):
            fill_exprs.append(pl.col(col).fill_null(pl.lit(-999).cast(dtype)))
        else:
            # Keep all other data types as is
            fill_exprs.append(pl.col(col))

    # Apply expressions and return only columns in template
    return extended_df.select(fill_exprs)


# --- Function 10 ---
def max_hits_per_visit(cover_df: Union[pl.DataFrame, pl.LazyFrame],
                       group_col: str = "site_visit_code",
                       output_col: str = "max_hits"
                       ) -> Union[pl.DataFrame, pl.LazyFrame]:
    """Calculate the total number of point intercept hits per site visit.

        Aggregates point intercept cover records by site visit code to determine the maximum
        number of points sampled during a site visit. Used as the denominator for calculating percent cover
        per site visit.

        Parameters
        ----------
        cover_df : Union[pl.DataFrame, pl.LazyFrame]
            Input Polars DataFrame or LazyFrame of point intercept data where each row represents an individual
            point (e.g., on a line) within a site visit.
        group_col : str, default "site_visit_code"
            Column name identifying unique site visits to group by.
        output_col : str, default "max_hits"
            Column name for the output total point count.

        Returns
        -------
        Union[pl.DataFrame, pl.LazyFrame]
            Aggregated table containing the grouping column and the total point count
            per site visit. Matches the input execution type (Eager or Lazy).
        """
    return cover_df.group_by(group_col).agg(pl.len().alias(output_col))


# --- Function 11 ---
def check_conductivity_values(soil_metrics_df: Union[pl.DataFrame, pl.LazyFrame],
                              conductivity_col: str = "conductivity_mus"):
    """
    Filters a dataset for records that violate physical conductivity boundaries. Because electrical
    conductivity varies drastically across sites, this function only evaluates hard physical boundaries. It flags
    negative values, hypersaline readings exceeding seawater limits (i.e., >50,000), and suspiciously low values that
    may
    indicate uncalibrated probes or artifacts from rinsing in distilled water.

    Parameters
    ----------
    soil_metrics_df : Union[pl.DataFrame, pl.LazyFrame]
        Input Polars DataFrame or LazyFrame of soil metrics data where each row represents an individual
        conductivity measurement within a site visit.
    conductivity_col : str, default "conductivity_mus"
        Column name containing electrical conductivity measurements. Must be in microSiemens per centimeter (µS/cm).

    Returns
    -------
    Union[pl.DataFrame, pl.LazyFrame]
        Dataset containing only the records that failed at least one physical boundary check. Matches the input
        execution type (Eager or
        Lazy).
    """

    invalid_records = (soil_metrics_df.with_columns(
        flag_negative=pl.col(conductivity_col) <= 0,
        flag_hypersaline=pl.col(conductivity_col) > 50000,
        flag_distilled=pl.col(conductivity_col) < 5,
    ).filter(
        pl.any_horizontal([pl.col("flag_negative"),
                           pl.col("flag_hypersaline"),
                           pl.col("flag_distilled")])))

    return invalid_records


# --- Function 12 ---
def check_ph_values(soil_metrics_df: Union[pl.DataFrame, pl.LazyFrame],
                    ph_col: str = "ph"):
    """
    Filters a dataset for records that violate pH boundaries. This function flags
    negative values and suspiciously low or high values (i.e., less than 3.5 or greater than 10).

    Parameters
    ----------
    soil_metrics_df : Union[pl.DataFrame, pl.LazyFrame]
        Input Polars DataFrame or LazyFrame of soil metrics data where each row represents an individual
        pH measurement within a site visit.
    ph_col : str, default "ph"
        Column name containing soil or water pH measurements.

    Returns
    -------
    Union[pl.DataFrame, pl.LazyFrame]
        Dataset containing only the records that failed the pH quality control check. Matches the input
        execution type (Eager or Lazy).
    """

    invalid_records = (soil_metrics_df.with_columns(
        flag_impossible=(pl.col(ph_col) <= 0) | (pl.col(ph_col) > 14),
        flag_very_acidic=(pl.col(ph_col) > 0) & (pl.col(ph_col) < 3.5),
        flag_very_alkaline=(pl.col(ph_col) > 10.0) & (pl.col(ph_col) <= 14)
    ).filter(
        pl.any_horizontal([pl.col("flag_impossible"),
                           pl.col("flag_very_acidic"),
                           pl.col("flag_very_alkaline")])))

    return invalid_records


# --- Function 13 ---
def clean_aim_table(
        original_df: pl.DataFrame,
        site_visit_table: pl.DataFrame,
        unique_id: str = "EvaluationID",
        exclude_cols: Sequence[str] = ()) -> pl.DataFrame:
    """
    Clean strings, format site visit codes, and retain only valid site visit codes from BLM AIM original source data.

    Replaces whitespace-only strings with nulls, converts string columns to lowercase (excluding the unique
    identifier and any other column passed to the exclude_cols parameter), formats the unique visit identifier as
    sitecode_yyyymmdd, and joins with the processed Site Visit table to retain only valid site visits.

    Parameters
    ----------
    original_df: pl.DataFrame
        Original source table of BLM AIM data.
    site_visit_table: pl.DataFrame
        Processed Site Visit table with valid site visit IDs.
    unique_id: str, default "EvaluationID"
        Column name of the unique visit identifier column.
    exclude_cols:
        Columns to exclude from conversion to lowercase. Accepts a list of column names.

    Returns
    -------
    pl.DataFrame
        Cleaned Polars DataFrame with only valid site visit codes.
    """

    cleaned_df = (original_df
                  .with_columns(cs.string().str.strip_chars().replace("", None))
                  .with_columns(cs.string().exclude(unique_id, *exclude_cols).str.to_lowercase())
                  # Create site visit code from EvaluationID
                  .with_columns(pl.col(unique_id).str.split_exact("_", 1)
                                .struct.rename_fields(["site_code", "date_string"])
                                .alias("fields")
                                )
                  .unnest("fields")
                  .with_columns(pl.col("date_string").str.replace_all(pattern="-", value="").alias("date_string"))
                  .with_columns((pl.col("site_code") + "_" + pl.col("date_string")).alias("site_visit_code"))
                  .drop(["site_code", "date_string"])
                  )
    # Join with Site Visit Table to retain only valid plots
    cleaned_df = cleaned_df.join(site_visit_table, on="site_visit_code", how="semi")
    return cleaned_df
