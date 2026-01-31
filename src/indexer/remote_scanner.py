#!/usr/bin/env python3
"""Remote filesystem scanner module using SSH."""

import logging
import stat
from typing import Generator, Dict, Optional
import paramiko

logger = logging.getLogger(__name__)


class RemoteScanner:
    """Scans remote filesystem via SSH and extracts file metadata."""

    def __init__(self, host: str, user: str, key_file: str):
        """Initialize remote scanner.

        Args:
            host: Remote host to connect to
            user: SSH username
            key_file: Path to SSH private key
        """
        self.host = host
        self.user = user
        self.key_file = key_file
        self.client: Optional[paramiko.SSHClient] = None
        self.sftp: Optional[paramiko.SFTPClient] = None
        self.scanned_count = 0
        self.error_count = 0

    def connect(self):
        """Establish SSH connection."""
        logger.info(f"Connecting to {self.user}@{self.host} using key {self.key_file}")

        self.client = paramiko.SSHClient()
        self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        try:
            self.client.connect(
                hostname=self.host,
                username=self.user,
                key_filename=self.key_file,
                timeout=30
            )
            self.sftp = self.client.open_sftp()
            logger.info(f"Successfully connected to {self.host}")
        except Exception as e:
            logger.error(f"Failed to connect to {self.host}: {e}")
            raise

    def disconnect(self):
        """Close SSH connection."""
        if self.sftp:
            self.sftp.close()
        if self.client:
            self.client.close()
        logger.info(f"Disconnected from {self.host}")

    def scan_directory(self, remote_dir: str, local_path_prefix: str) -> Generator[Dict, None, None]:
        """Recursively scan a remote directory and yield file metadata.

        Args:
            remote_dir: Remote directory path to scan
            local_path_prefix: Local path to use as prefix in database

        Yields:
            Dictionary containing file metadata
        """
        logger.info(f"Scanning remote directory: {remote_dir} (mapped to {local_path_prefix})")

        try:
            yield from self._scan_recursive(remote_dir, local_path_prefix)
        except Exception as e:
            logger.error(f"Error scanning remote directory {remote_dir}: {e}")
            self.error_count += 1

    def _scan_recursive(self, remote_path: str, local_prefix: str) -> Generator[Dict, None, None]:
        """Recursively scan remote directory.

        Args:
            remote_path: Current remote path being scanned
            local_prefix: Local path prefix for mapping

        Yields:
            Dictionary containing file metadata
        """
        try:
            items = self.sftp.listdir_attr(remote_path)

            for item in items:
                remote_item_path = f"{remote_path}/{item.filename}"
                # Map remote path to local path
                relative_path = remote_item_path.replace(remote_path, '').lstrip('/')
                if relative_path:
                    local_item_path = f"{local_prefix}/{relative_path}"
                else:
                    local_item_path = local_prefix

                try:
                    metadata = self._get_file_metadata(remote_item_path, local_item_path, item)
                    if metadata is not None:
                        self.scanned_count += 1
                        yield metadata

                    # If it's a directory, recurse into it
                    if stat.S_ISDIR(item.st_mode):
                        yield from self._scan_recursive(remote_item_path, local_item_path)

                except Exception as e:
                    logger.debug(f"Error processing {remote_item_path}: {e}")
                    self.error_count += 1

        except PermissionError as e:
            logger.debug(f"Permission denied accessing {remote_path}: {e}")
            self.error_count += 1
        except Exception as e:
            logger.debug(f"Error listing {remote_path}: {e}")
            self.error_count += 1

    def _get_file_metadata(self, remote_path: str, local_path: str,
                          file_attr: paramiko.SFTPAttributes) -> Dict:
        """Extract metadata from a remote file.

        Args:
            remote_path: Remote file path
            local_path: Local path to store in database
            file_attr: SFTP file attributes

        Returns:
            Dictionary containing file metadata
        """
        try:
            # Determine file type
            is_directory = stat.S_ISDIR(file_attr.st_mode)
            is_symlink = stat.S_ISLNK(file_attr.st_mode)

            # Get permissions
            permissions_octal = oct(stat.S_IMODE(file_attr.st_mode))
            permissions_str = stat.filemode(file_attr.st_mode)

            # Get owner/group - SFTP gives us UIDs/GIDs
            # We could potentially look them up via SSH command, but that's expensive
            owner_uid = file_attr.st_uid
            group_gid = file_attr.st_gid

            metadata = {
                'full_path': local_path,
                'owner': str(owner_uid),  # Store UID as string since we don't have username
                'owner_uid': owner_uid,
                'group_name': str(group_gid),  # Store GID as string
                'group_gid': group_gid,
                'modification_time': file_attr.st_mtime,
                'access_time': file_attr.st_atime,
                'creation_time': file_attr.st_mtime,  # SFTP doesn't provide ctime
                'permissions': permissions_str,
                'permissions_octal': permissions_octal,
                'size_bytes': file_attr.st_size,
                'is_directory': is_directory,
                'is_symlink': is_symlink,
                'host': self.host
            }

            return metadata

        except Exception as e:
            logger.debug(f"Error getting metadata for {remote_path}: {e}")
            return None
