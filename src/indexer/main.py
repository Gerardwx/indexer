#!/usr/bin/env python3
import argparse
import logging
import yaml
from pathlib import Path
from indexer import indexer_logger
from indexer.database import FileDatabase
from indexer.scanner import LocalScanner
from indexer.remote_scanner import RemoteScanner


def load_config(config_path: str) -> dict:
    """Load configuration from YAML file.

    Args:
        config_path: Path to YAML configuration file

    Returns:
        Configuration dictionary
    """
    with open(config_path, 'r') as f:
        config = yaml.safe_load(f)
    return config


def scan_local_directories(db: FileDatabase, directories: list):
    """Scan local directories and populate database.

    Args:
        db: Database instance
        directories: List of directories to scan
    """
    scanner = LocalScanner()

    for directory in directories:
        indexer_logger.info(f"Starting scan of local directory: {directory}")

        try:
            file_count = 0
            for file_metadata in scanner.scan_directory(directory):
                db.insert_file(file_metadata)
                file_count += 1

                # Commit every 1000 files
                if file_count % 1000 == 0:
                    db.commit()
                    indexer_logger.info(f"Processed {file_count} items from {directory}")

            db.commit()
            indexer_logger.info(f"Completed scan of {directory}: {file_count} items")

        except Exception as e:
            indexer_logger.error(f"Error scanning {directory}: {e}")

    indexer_logger.info(f"Local scan complete: {scanner.scanned_count} items scanned, {scanner.error_count} errors")


def scan_remote_hosts(db: FileDatabase, nfs_config: dict):
    """Scan remote hosts via SSH and populate database.

    Args:
        db: Database instance
        nfs_config: NFS configuration dictionary
    """
    for host, config in nfs_config.items():
        indexer_logger.info(f"Processing remote host: {host}")

        user = config.get('user')
        key = config.get('key')
        mapping = config.get('map', {})

        if not user or not key:
            indexer_logger.error(f"Missing user or key for host {host}")
            continue

        try:
            scanner = RemoteScanner(host, user, key)
            scanner.connect()

            for remote_dir, local_path in mapping.items():
                indexer_logger.info(f"Scanning {host}:{remote_dir} -> {local_path}")

                file_count = 0
                for file_metadata in scanner.scan_directory(remote_dir, local_path):
                    db.insert_file(file_metadata)
                    file_count += 1

                    # Commit every 1000 files
                    if file_count % 1000 == 0:
                        db.commit()
                        indexer_logger.info(f"Processed {file_count} items from {host}:{remote_dir}")

                db.commit()
                indexer_logger.info(f"Completed scan of {host}:{remote_dir}: {file_count} items")

            scanner.disconnect()
            indexer_logger.info(f"Remote scan complete for {host}: {scanner.scanned_count} items scanned, {scanner.error_count} errors")

        except Exception as e:
            indexer_logger.error(f"Error scanning remote host {host}: {e}")


def main():
    logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
    parser = argparse.ArgumentParser(
        description="Filesystem indexer that scans local and remote directories",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    parser.add_argument('-l', '--loglevel', default='WARN', help="Python logging level")
    parser.add_argument('-c', '--config', default='indexer.yaml', help="Configuration file path")
    parser.add_argument('--local-only', action='store_true', help="Only scan local directories")
    parser.add_argument('--remote-only', action='store_true', help="Only scan remote directories")

    args = parser.parse_args()
    indexer_logger.setLevel(getattr(logging, args.loglevel))

    # Load configuration
    config_path = args.config
    if not Path(config_path).is_absolute():
        # If relative path, look in the same directory as this script
        config_path = Path(__file__).parent / config_path

    indexer_logger.info(f"Loading configuration from {config_path}")
    config = load_config(config_path)

    # Get database path
    db_path = config.get('database')
    if not db_path:
        indexer_logger.error("No database path specified in configuration")
        return 1

    # Initialize database
    db = FileDatabase(db_path)
    db.connect()

    try:
        # Scan local directories
        if not args.remote_only:
            local_dirs = config.get('directories', [])
            if local_dirs:
                indexer_logger.info(f"Scanning {len(local_dirs)} local directories")
                scan_local_directories(db, local_dirs)
            else:
                indexer_logger.warning("No local directories configured")

        # Scan remote hosts
        if not args.local_only:
            nfs_config = config.get('nfs', {})
            if nfs_config:
                indexer_logger.info(f"Scanning {len(nfs_config)} remote hosts")
                scan_remote_hosts(db, nfs_config)
            else:
                indexer_logger.warning("No remote hosts configured")

        # Print statistics
        stats = db.get_stats()
        indexer_logger.info("=" * 60)
        indexer_logger.info("Indexing complete!")
        indexer_logger.info(f"Total files: {stats['total_files']}")
        indexer_logger.info(f"Total directories: {stats['total_directories']}")
        indexer_logger.info(f"Total hosts: {stats['total_hosts']}")
        indexer_logger.info(f"Database: {db_path}")
        indexer_logger.info("=" * 60)

    finally:
        db.close()

    return 0


if __name__ == "__main__":
    exit(main())

