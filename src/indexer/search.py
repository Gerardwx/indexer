#!/usr/bin/env python3
"""Search utility for filesystem index database."""

import argparse
import sqlite3
import re
import sys
import logging
from pathlib import Path
from typing import List, Dict


from indexer import indexer_logger

# Maximum number of searches to keep in cache
MAX_CACHE_SIZE = 20


class DatabaseSearcher:
    """Searches the filesystem index database."""

    def __init__(self, db_path: str):
        """Initialize database searcher.

        Args:
            db_path: Path to SQLite database file
        """
        self.db_path = db_path
        self.conn = None
        self.cache_available = False

    def connect(self):
        """Connect to database."""
        if not Path(self.db_path).exists():
            raise FileNotFoundError(f"Database not found: {self.db_path}")

        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row  # Return rows as dictionaries

        # Try to create cache schema, disable caching if database is read-only
        try:
            self._create_cache_schema()
            self.cache_available = True
        except sqlite3.OperationalError as e:
            if "readonly" in str(e).lower():
                indexer_logger.warning("Database is read-only, caching disabled")
                self.cache_available = False
            else:
                raise

        indexer_logger.info(f"Connected to database: {self.db_path}")

    def _create_cache_schema(self):
        """Create cache tables if they don't exist."""
        cursor = self.conn.cursor()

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

    def close(self):
        """Close database connection."""
        if self.conn:
            self.conn.close()

    def _get_cache_key(self, search_type: str, pattern: str) -> tuple:
        """Generate cache key from search parameters.

        Args:
            search_type: Type of search (name, name_regex, path, path_regex, owner, host)
            pattern: Search pattern

        Returns:
            Tuple of (search_type, pattern)
        """
        return (search_type, pattern)

    def _get_cached_results(self, search_type: str, pattern: str) -> List[Dict]:
        """Get cached search results if available.

        Args:
            search_type: Type of search
            pattern: Search pattern

        Returns:
            List of cached results or None if not in cache
        """
        if not self.cache_available:
            return None

        cursor = self.conn.cursor()

        # Check if this search is cached
        cursor.execute("""
            SELECT id FROM search_cache
            WHERE search_type = ? AND search_pattern = ?
        """, (search_type, pattern))

        cache_row = cursor.fetchone()
        if not cache_row:
            return None

        cache_id = cache_row['id']

        # Update last_used_at timestamp (skip if read-only)
        try:
            cursor.execute("""
                UPDATE search_cache
                SET last_used_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (cache_id,))
            self.conn.commit()
        except sqlite3.OperationalError:
            pass  # Ignore if read-only

        # Fetch cached results
        cursor.execute("""
            SELECT f.* FROM files f
            JOIN search_cache_results scr ON f.id = scr.file_id
            WHERE scr.cache_id = ?
            ORDER BY scr.result_order
        """, (cache_id,))

        indexer_logger.info(f"Cache hit for {search_type}:{pattern}")
        return [dict(row) for row in cursor.fetchall()]

    def _cache_results(self, search_type: str, pattern: str, results: List[Dict]):
        """Cache search results.

        Args:
            search_type: Type of search
            pattern: Search pattern
            results: List of search results to cache
        """
        if not self.cache_available:
            return

        try:
            cursor = self.conn.cursor()

            # Check cache size and remove oldest entries if needed
            cursor.execute("SELECT COUNT(*) as count FROM search_cache")
            cache_count = cursor.fetchone()['count']

            if cache_count >= MAX_CACHE_SIZE:
                # Remove the oldest cache entry (by last_used_at)
                cursor.execute("""
                    DELETE FROM search_cache
                    WHERE id IN (
                        SELECT id FROM search_cache
                        ORDER BY last_used_at ASC
                        LIMIT ?
                    )
                """, (cache_count - MAX_CACHE_SIZE + 1,))

            # Insert cache entry (or update if exists due to UNIQUE constraint)
            cursor.execute("""
                INSERT OR REPLACE INTO search_cache (search_type, search_pattern, result_count)
                VALUES (?, ?, ?)
            """, (search_type, pattern, len(results)))

            cache_id = cursor.lastrowid

            # If this was a replace, we need to get the actual ID
            if cache_id == 0:
                cursor.execute("""
                    SELECT id FROM search_cache
                    WHERE search_type = ? AND search_pattern = ?
                """, (search_type, pattern))
                cache_id = cursor.fetchone()['id']

            # Delete old results for this cache entry
            cursor.execute("DELETE FROM search_cache_results WHERE cache_id = ?", (cache_id,))

            # Insert results
            for order, result in enumerate(results):
                # Get file_id from full_path
                cursor.execute("SELECT id FROM files WHERE full_path = ?", (result['full_path'],))
                file_row = cursor.fetchone()
                if file_row:
                    cursor.execute("""
                        INSERT INTO search_cache_results (cache_id, file_id, result_order)
                        VALUES (?, ?, ?)
                    """, (cache_id, file_row['id'], order))

            self.conn.commit()
            indexer_logger.info(f"Cached {len(results)} results for {search_type}:{pattern}")
        except sqlite3.OperationalError:
            # Ignore caching errors for read-only databases
            pass

    def search_by_name(self, pattern: str, use_cache: bool = True) -> List[Dict]:
        """Search for files by name using SQL LIKE.

        Args:
            pattern: Search pattern (filename only, not full path)
            use_cache: Whether to use cache

        Returns:
            List of matching file records
        """
        search_type = 'name'

        # Check cache first
        if use_cache:
            cached = self._get_cached_results(search_type, pattern)
            if cached is not None:
                return cached

        cursor = self.conn.cursor()

        # Check if name column exists, fall back to old method if not
        cursor.execute("PRAGMA table_info(files)")
        columns = [row[1] for row in cursor.fetchall()]

        if 'name' in columns:
            # Use indexed name column for much faster searches
            query = """
                SELECT * FROM files
                WHERE name LIKE '%' || ? || '%'
                ORDER BY name
            """
        else:
            # Fallback to old method for backwards compatibility
            query = """
                SELECT * FROM files
                WHERE full_path LIKE '%/' || ? || '%'
                ORDER BY full_path
            """

        cursor.execute(query, (pattern,))
        results = [dict(row) for row in cursor.fetchall()]

        # Cache results
        if use_cache:
            self._cache_results(search_type, pattern, results)

        return results

    def search_by_name_regex(self, pattern: str, use_cache: bool = True) -> List[Dict]:
        """Search for files by name using regex.

        Args:
            pattern: Regular expression pattern (filename only)
            use_cache: Whether to use cache

        Returns:
            List of matching file records
        """
        search_type = 'name_regex'

        # Check cache first
        if use_cache:
            cached = self._get_cached_results(search_type, pattern)
            if cached is not None:
                return cached

        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM files ORDER BY full_path")
        all_files = cursor.fetchall()

        try:
            regex = re.compile(pattern)
        except re.error as e:
            raise ValueError(f"Invalid regex pattern: {e}")

        results = []
        for row in all_files:
            filename = Path(row['full_path']).name
            if regex.search(filename):
                results.append(dict(row))

        # Cache results
        if use_cache:
            self._cache_results(search_type, pattern, results)

        return results

    def search_by_path(self, pattern: str, use_cache: bool = True) -> List[Dict]:
        """Search for files by full path using SQL LIKE.

        Args:
            pattern: Search pattern (matches anywhere in full path)
            use_cache: Whether to use cache

        Returns:
            List of matching file records
        """
        search_type = 'path'

        # Check cache first
        if use_cache:
            cached = self._get_cached_results(search_type, pattern)
            if cached is not None:
                return cached

        cursor = self.conn.cursor()
        query = "SELECT * FROM files WHERE full_path LIKE ? ORDER BY full_path"
        cursor.execute(query, (f"%{pattern}%",))
        results = [dict(row) for row in cursor.fetchall()]

        # Cache results
        if use_cache:
            self._cache_results(search_type, pattern, results)

        return results

    def search_by_path_regex(self, pattern: str, use_cache: bool = True) -> List[Dict]:
        """Search for files by full path using regex.

        Args:
            pattern: Regular expression pattern
            use_cache: Whether to use cache

        Returns:
            List of matching file records
        """
        search_type = 'path_regex'

        # Check cache first
        if use_cache:
            cached = self._get_cached_results(search_type, pattern)
            if cached is not None:
                return cached

        cursor = self.conn.cursor()
        cursor.execute("SELECT * FROM files ORDER BY full_path")
        all_files = cursor.fetchall()

        try:
            regex = re.compile(pattern)
        except re.error as e:
            raise ValueError(f"Invalid regex pattern: {e}")

        results = []
        for row in all_files:
            if regex.search(row['full_path']):
                results.append(dict(row))

        # Cache results
        if use_cache:
            self._cache_results(search_type, pattern, results)

        return results

    def search_by_owner(self, owner: str, use_cache: bool = True) -> List[Dict]:
        """Search for files by owner.

        Args:
            owner: Owner name or UID
            use_cache: Whether to use cache

        Returns:
            List of matching file records
        """
        search_type = 'owner'

        # Check cache first
        if use_cache:
            cached = self._get_cached_results(search_type, owner)
            if cached is not None:
                return cached

        cursor = self.conn.cursor()
        query = "SELECT * FROM files WHERE owner = ? ORDER BY full_path"
        cursor.execute(query, (owner,))
        results = [dict(row) for row in cursor.fetchall()]

        # Cache results
        if use_cache:
            self._cache_results(search_type, owner, results)

        return results

    def search_by_host(self, host: str, use_cache: bool = True) -> List[Dict]:
        """Search for files by host.

        Args:
            host: Host name
            use_cache: Whether to use cache

        Returns:
            List of matching file records
        """
        search_type = 'host'

        # Check cache first
        if use_cache:
            cached = self._get_cached_results(search_type, host)
            if cached is not None:
                return cached

        cursor = self.conn.cursor()
        query = "SELECT * FROM files WHERE host = ? ORDER BY full_path"
        cursor.execute(query, (host,))
        results = [dict(row) for row in cursor.fetchall()]

        # Cache results
        if use_cache:
            self._cache_results(search_type, host, results)

        return results


def format_file_info(file_info: Dict, verbose_level: int = 0) -> str:
    """Format file information for display.

    Args:
        file_info: File information dictionary
        verbose_level: 0 = path only, 1 = one-line summary, 2+ = detailed multi-line

    Returns:
        Formatted string
    """
    if verbose_level == 0:
        # Just the path
        return file_info['full_path']
    elif verbose_level == 1:
        # One-line summary: permissions owner:group size path
        return f"{file_info['permissions']} {file_info['owner']:8} {file_info['group_name']:8} {file_info['size_bytes']:>10} {file_info['full_path']}"
    else:
        # Detailed multi-line output
        lines = []
        lines.append(f"Path:         {file_info['full_path']}")
        lines.append(f"Owner:        {file_info['owner']} (UID: {file_info['owner_uid']})")
        lines.append(f"Group:        {file_info['group_name']} (GID: {file_info['group_gid']})")
        lines.append(f"Permissions:  {file_info['permissions']} ({file_info['permissions_octal']})")
        lines.append(f"Size:         {file_info['size_bytes']} bytes")
        lines.append(f"Modified:     {file_info['modification_time']}")
        lines.append(f"Type:         {'Directory' if file_info['is_directory'] else 'File'}")
        if file_info['is_symlink']:
            lines.append(f"Symlink:      Yes")
        lines.append(f"Host:         {file_info['host']}")
        return '\n'.join(lines)


def main():
    logging.basicConfig(format='%(levelname)s: %(message)s', level=logging.WARNING)

    parser = argparse.ArgumentParser(
        description="Search filesystem index database",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )

    parser.add_argument('-d', '--database', default='/var/tmp/indexer.db',
                        help="Path to database file")
    parser.add_argument('-l', '--loglevel', default='WARN', help="Python logging level")
    parser.add_argument('--no-cache', action='store_true',
                        help="Disable search cache")

    # Search type options (mutually exclusive)
    search_group = parser.add_mutually_exclusive_group(required=True)
    search_group.add_argument('-n', '--name', metavar='PATTERN',
                              help="Search by filename")
    search_group.add_argument('-p', '--path', metavar='PATTERN',
                              help="Search by full path")
    search_group.add_argument('-o', '--owner', metavar='OWNER',
                              help="Search by owner name or UID")
    search_group.add_argument('-H', '--host', metavar='HOST',
                              help="Search by host name")

    # Regex option
    parser.add_argument('-r', '--regex', action='store_true',
                        help="Treat search pattern as regular expression (for --name and --path)")

    # Output options
    parser.add_argument('-v', '--verbose', action='count', default=0,
                        help="Increase output verbosity (use -v for one-line summary, -vv for detailed info)")
    parser.add_argument('-c', '--count', action='store_true',
                        help="Only show count of matching files")
    parser.add_argument('-m', '--most', type=int, metavar='N',
                        help="Limit number of results displayed")

    args = parser.parse_args()
    indexer_logger.setLevel(getattr(logging, args.loglevel))

    # Initialize searcher
    try:
        searcher = DatabaseSearcher(args.database)
        searcher.connect()
    except Exception:
        indexer_logger.exception("connecting")
        return 1

    # Determine if we should use cache
    use_cache = not args.no_cache

    # Perform search
    try:
        if args.name:
            if args.regex:
                results = searcher.search_by_name_regex(args.name, use_cache)
            else:
                results = searcher.search_by_name(args.name, use_cache)
        elif args.path:
            if args.regex:
                results = searcher.search_by_path_regex(args.path, use_cache)
            else:
                results = searcher.search_by_path(args.path, use_cache)
        elif args.owner:
            results = searcher.search_by_owner(args.owner, use_cache)
        elif args.host:
            results = searcher.search_by_host(args.host, use_cache)
        else:
            print("Error: No search criteria specified", file=sys.stderr)
            return 1

    except ValueError as e:
        indexer_logger.exception("connecting")
        return 1
    except Exception as e:
        indexer_logger.exception("connecting")
        return 1
    finally:
        searcher.close()

    # Display results
    if args.count:
        print(f"Found {len(results)} matching files")
    else:
        # Apply limit if specified
        display_results = results[:args.most] if args.most else results

        if not display_results:
            print("No matching files found")
        else:
            for i, file_info in enumerate(display_results):
                if args.verbose >= 2:
                    # Multi-line detailed output
                    if i > 0:
                        print("-" * 60)
                    print(format_file_info(file_info, verbose_level=2))
                else:
                    # Single line (path only or summary)
                    print(format_file_info(file_info, verbose_level=args.verbose))

            # Show count if limited
            if args.most and len(results) > args.most:
                print(f"\n... {len(results) - args.most} more results (use -m to show more)")
            elif args.verbose == 0:
                print(f"\nTotal: {len(results)} files")

    return 0


if __name__ == "__main__":
    sys.exit(main())
