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

class DatabaseSearcher:
    """Searches the filesystem index database."""

    def __init__(self, db_path: str):
        """Initialize database searcher.

        Args:
            db_path: Path to SQLite database file
        """
        self.db_path = db_path
        self.conn = None

    def connect(self):
        """Connect to database."""
        if not Path(self.db_path).exists():
            raise FileNotFoundError(f"Database not found: {self.db_path}")

        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row  # Return rows as dictionaries
        indexer_logger.info(f"Connected to database: {self.db_path}")

    def close(self):
        """Close database connection."""
        if self.conn:
            self.conn.close()

    def search_by_name(self, pattern: str) -> List[Dict]:
        """Search for files by name using SQL LIKE.

        Args:
            pattern: Search pattern (filename only, not full path)

        Returns:
            List of matching file records
        """
        cursor = self.conn.cursor()

        # Search for pattern in filename (after last /)
        # This matches files where pattern appears after a / or at the start
        query = """
            SELECT * FROM files
            WHERE full_path LIKE '%/' || ? || '%'
            ORDER BY full_path
        """
        cursor.execute(query, (pattern,))
        return [dict(row) for row in cursor.fetchall()]

    def search_by_name_regex(self, pattern: str) -> List[Dict]:
        """Search for files by name using regex.

        Args:
            pattern: Regular expression pattern (filename only)

        Returns:
            List of matching file records
        """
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

        return results

    def search_by_path(self, pattern: str) -> List[Dict]:
        """Search for files by full path using SQL LIKE.

        Args:
            pattern: Search pattern (matches anywhere in full path)

        Returns:
            List of matching file records
        """
        cursor = self.conn.cursor()
        query = "SELECT * FROM files WHERE full_path LIKE ? ORDER BY full_path"
        cursor.execute(query, (f"%{pattern}%",))
        return [dict(row) for row in cursor.fetchall()]

    def search_by_path_regex(self, pattern: str) -> List[Dict]:
        """Search for files by full path using regex.

        Args:
            pattern: Regular expression pattern

        Returns:
            List of matching file records
        """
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

        return results

    def search_by_owner(self, owner: str) -> List[Dict]:
        """Search for files by owner.

        Args:
            owner: Owner name or UID

        Returns:
            List of matching file records
        """
        cursor = self.conn.cursor()
        query = "SELECT * FROM files WHERE owner = ? ORDER BY full_path"
        cursor.execute(query, (owner,))
        return [dict(row) for row in cursor.fetchall()]

    def search_by_host(self, host: str) -> List[Dict]:
        """Search for files by host.

        Args:
            host: Host name

        Returns:
            List of matching file records
        """
        cursor = self.conn.cursor()
        query = "SELECT * FROM files WHERE host = ? ORDER BY full_path"
        cursor.execute(query, (host,))
        return [dict(row) for row in cursor.fetchall()]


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

    # Perform search
    try:
        if args.name:
            if args.regex:
                results = searcher.search_by_name_regex(args.name)
            else:
                results = searcher.search_by_name(args.name)
        elif args.path:
            if args.regex:
                results = searcher.search_by_path_regex(args.path)
            else:
                results = searcher.search_by_path(args.path)
        elif args.owner:
            results = searcher.search_by_owner(args.owner)
        elif args.host:
            results = searcher.search_by_host(args.host)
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
