#!/usr/bin/env python3
"""Local filesystem scanner module."""

import os
import stat
import pwd
import grp
import logging
from pathlib import Path
from typing import Generator, Dict

logger = logging.getLogger(__name__)


class LocalScanner:
    """Scans local filesystem and extracts file metadata."""

    def __init__(self):
        """Initialize local scanner."""
        self.scanned_count = 0
        self.error_count = 0

    def scan_directory(self, directory: str) -> Generator[Dict, None, None]:
        """Recursively scan a directory and yield file metadata.

        Args:
            directory: Path to directory to scan

        Yields:
            Dictionary containing file metadata
        """
        logger.info(f"Scanning directory: {directory}")

        try:
            for root, dirs, files in os.walk(directory, followlinks=False):
                # Process directories
                for dir_name in dirs:
                    dir_path = os.path.join(root, dir_name)
                    try:
                        metadata = self._get_file_metadata(dir_path, is_directory=True)
                        if metadata:
                            self.scanned_count += 1
                            yield metadata
                    except (PermissionError, OSError) as e:
                        logger.debug(f"Error accessing directory {dir_path}: {e}")
                        self.error_count += 1

                # Process files
                for file_name in files:
                    file_path = os.path.join(root, file_name)
                    try:
                        metadata = self._get_file_metadata(file_path, is_directory=False)
                        if metadata:
                            self.scanned_count += 1
                            yield metadata
                    except (PermissionError, OSError) as e:
                        logger.debug(f"Error accessing file {file_path}: {e}")
                        self.error_count += 1

        except (PermissionError, OSError) as e:
            logger.error(f"Error scanning directory {directory}: {e}")
            self.error_count += 1

    def _get_file_metadata(self, file_path: str, is_directory: bool = False) -> Dict:
        """Extract metadata from a file or directory.

        Args:
            file_path: Path to file or directory
            is_directory: Whether the path is a directory

        Returns:
            Dictionary containing file metadata
        """
        try:
            # Use lstat to not follow symlinks
            file_stat = os.lstat(file_path)

            # Get owner information
            try:
                owner_info = pwd.getpwuid(file_stat.st_uid)
                owner_name = owner_info.pw_name
            except KeyError:
                owner_name = str(file_stat.st_uid)

            # Get group information
            try:
                group_info = grp.getgrgid(file_stat.st_gid)
                group_name = group_info.gr_name
            except KeyError:
                group_name = str(file_stat.st_gid)

            # Get permissions
            permissions_octal = oct(stat.S_IMODE(file_stat.st_mode))
            permissions_str = stat.filemode(file_stat.st_mode)

            # Check if symlink
            is_symlink = os.path.islink(file_path)

            metadata = {
                'full_path': file_path,
                'owner': owner_name,
                'owner_uid': file_stat.st_uid,
                'group_name': group_name,
                'group_gid': file_stat.st_gid,
                'modification_time': file_stat.st_mtime,
                'access_time': file_stat.st_atime,
                'creation_time': file_stat.st_ctime,
                'permissions': permissions_str,
                'permissions_octal': permissions_octal,
                'size_bytes': file_stat.st_size,
                'is_directory': is_directory,
                'is_symlink': is_symlink,
                'host': 'localhost'
            }

            return metadata

        except (PermissionError, OSError) as e:
            logger.debug(f"Error getting metadata for {file_path}: {e}")
            return None
