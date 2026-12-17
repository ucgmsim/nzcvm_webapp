"""
Helper functions for NZCVM webapp backend.
"""

import logging
import zipfile
from pathlib import Path

# Get logger
logger = logging.getLogger(__name__)


def create_config_file(
    config_data: dict[str, str | float | int], directory: str | Path
) -> Path:
    """Creates a temporary config file from a dictionary.
    Assumes keys in config_data are already in the correct (uppercase) format.

    Parameters
    ----------
    config_data : dict[str, str | float | int]
        A dictionary containing configuration key-value pairs.
        Keys are expected to be uppercase strings representing configuration
        parameter names, and values can be strings, floats, or integers.
    directory : str | Path
        The path to the directory where the configuration file will be created.

    Raises
    ------
    OSError
        If there is an issue creating or writing to the config file.
    """
    config_content = [f"{key}={value}" for key, value in config_data.items()]
    config_path = Path(directory) / "nzcvm.cfg"
    with open(config_path, "w") as f:
        f.write("\n".join(config_content))
    logger.info(f"Generated config file at: {config_path}")
    logger.info("Config file content:")
    logger.info("\n".join(config_content))  # Log the actual content written
    return config_path


def zip_output_files(directory_to_zip: Path, zip_path: Path) -> None:
    """Zips the contents of the specified directory.

    Creates a zip archive containing all files within the given directory.

    Parameters
    ----------
    directory_to_zip : Path
        The path to the directory whose contents should be zipped.
        All files and subdirectories within this directory will be included
        in the zip archive.
    zip_path : Path
        The desired path for the output zip file, including the filename
        (e.g., '/path/to/archive.zip').

    Returns
    -------
    None

    Raises
    ------
    OSError
        If there is an issue accessing the directory to zip or writing the zip file.
    zipfile.BadZipFile
        If there is an issue with the zip file format during creation (unlikely for 'w' mode).
    zipfile.LargeZipFile
        If a file in the directory exceeds ZIP file size limits and allowZip64 is False (default is True).
    """
    logger.info(f"Zipping contents of {directory_to_zip} into {zip_path}")
    # Deflate, because common tools such as unzip cannot open the smaller LZMA.
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zipf:
        for file_path in directory_to_zip.rglob("*"):
            if file_path.is_file():
                # archive_name is the name inside the zip file
                archive_name = file_path.relative_to(directory_to_zip)
                logger.debug(f"Adding {file_path} as {archive_name}")
                zipf.write(file_path, arcname=archive_name)
    logger.info("Zipping complete.")
