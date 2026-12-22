# -*- coding: utf-8 -*-
"""
Batch run 'correct' scripts

Iterates through each Python script that identifies and corrects quality control issues. The
output is a series of CSV files that contain the corrected tables.

**IMPORTANT** This script is intended to provide a convenient shortcut only after the results from
the individual corrections scripts have been examined. This script should not be used if new
sites are being added to the AKVEG Database. In such cases, scripts should be run individually.

Author: Amanda Droghini, Alaska Center for Conservation Science
Last Updated: 2026-12-21
Usage: Python 3.13+
"""

# Import packages
from pathlib import Path
from shutil import rmtree
import subprocess

from user_tools.utils_init import load_system_paths

# Set up environment
envr = Path('C:\\Users\\adroghini\\miniforge3\\envs\\accs_akveg\\python.exe')
paths = load_system_paths()

# Define folder structure
repository_folder = paths.repository / '03_data_insert' / 'individual_scripts'
corrected_folder = paths.cloud_assets.plots / 'processed' / 'corrected'

# Remove all files in corrected directory
# Keeps directory clean; prevents accidental loading of old file
for path in corrected_folder.glob("**/*"):
    if path.is_file():
        path.unlink()
    elif path.is_dir():
        rmtree(path)

# List relevant files
file_list = list(repository_folder.glob('[0-9]*Correct*'))

for script in file_list:
    print(script)
    subprocess.call([envr, script])
