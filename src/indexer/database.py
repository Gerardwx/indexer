#!/usr/bin/env python3
"""Database module for managing SQLite database of file metadata."""

import sqlite3
import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class FileDatabase:
    """Manages SQLite database for file metadata."""

    def __init__(self, db_path: str):
        """Initialize database connection.

        Args:
            db_path: Path to SQLite database file
        """
        self.db_path = db_path
        self.conn: Optional[sqlite3.Connection] = None

    def connect(self):
        """Connect to database and create schema if needed."""
        logger.info(f"Connecting to database: {self.db_path}")

        # Ensure parent directory exists
        db_file = Path(self.db_path)
        db_file.parent.mkdir(parents=True, exist_ok=True)

        self.conn = sqlite3.connect(self.db_path)
        self._create_schema()

    def _create_schema(self):
        """Create database schema if it doesn't exist."""
        cursor = self.conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_path TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                owner TEXT,
                owner_uid INTEGER,
                group_name TEXT,
                group_gid INTEGER,
                modification_time REAL,
                access_time REAL,
                creation_time REAL,
                permissions TEXT,
                permissions_octal TEXT,
                size_bytes INTEGER,
                is_directory BOOLEAN,
                is_symlink BOOLEAN,
                host TEXT,
                indexed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Create index on full_path for faster lookups
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_full_path ON files(full_path)
        """)

        # Create index on name for faster name-based searches
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_name ON files(name)
        """)

        # Create index on host for filtering by host
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_host ON files(host)
        """)

        # Create search cache table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS search_cache (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                search_type TEXT NOT NULL,
                search_pattern TEXT NOT NULL,
                result_count INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(search_type, search_pattern)
            )
        """)

        # Create search cache results junction table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS search_cache_results (
                cache_id INTEGER NOT NULL,
                file_id INTEGER NOT NULL,
                result_order INTEGER NOT NULL,
                FOREIGN KEY (cache_id) REFERENCES search_cache(id) ON DELETE CASCADE,
                FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE CASCADE,
                PRIMARY KEY (cache_id, file_id)
            )
        """)

        # Create index on cache_id for faster lookups
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_cache_results ON search_cache_results(cache_id)
        """)

        self.conn.commit()
        logger.info("Database schema created/verified")

    def insert_file(self, file_data: dict):
        """Insert or update a file record.

        Args:
            file_data: Dictionary containing file metadata
        """
        cursor = self.conn.cursor()

        # Extract filename from full_path if not provided
        if 'name' not in file_data:
            file_data['name'] = Path(file_data['full_path']).name

        cursor.execute("""
            INSERT OR REPLACE INTO files (
                full_path, name, owner, owner_uid, group_name, group_gid,
                modification_time, access_time, creation_time,
                permissions, permissions_octal, size_bytes,
                is_directory, is_symlink, host
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            file_data['full_path'],
            file_data['name'],
            file_data.get('owner'),
            file_data.get('owner_uid'),
            file_data.get('group_name'),
            file_data.get('group_gid'),
            file_data.get('modification_time'),
            file_data.get('access_time'),
            file_data.get('creation_time'),
            file_data.get('permissions'),
            file_data.get('permissions_octal'),
            file_data.get('size_bytes'),
            file_data.get('is_directory', False),
            file_data.get('is_symlink', False),
            file_data.get('host', 'localhost')
        ))

    def commit(self):
        """Commit pending transactions."""
        if self.conn:
            self.conn.commit()

    def close(self):
        """Close database connection."""
        if self.conn:
            self.conn.commit()
            self.conn.close()
            logger.info("Database connection closed")

    def get_stats(self) -> dict:
        """Get database statistics.

        Returns:
            Dictionary with database stats
        """
        cursor = self.conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM files")
        total_files = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM files WHERE is_directory = 1")
        total_dirs = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(DISTINCT host) FROM files")
        total_hosts = cursor.fetchone()[0]

        return {
            'total_files': total_files,
            'total_directories': total_dirs,
            'total_hosts': total_hosts
        }
