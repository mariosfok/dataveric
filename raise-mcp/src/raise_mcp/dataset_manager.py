"""Read-only local dataset manager with an mtime/size-aware LRU cache."""

from __future__ import annotations

import threading
from collections import OrderedDict
from pathlib import Path

import pandas as pd

from raise_dq_core.loader import load_dataset_file

from .config import McpServerConfig
from .security import validate_dataset_path

# Cache key tracks path, last modification time (ns), and byte size so edits
# on disk automatically invalidate stale cached DataFrames.
CacheKey = tuple[Path, int, int]


class DatasetManager:
    """Safely loads and caches local datasets without mutating them."""

    def __init__(self, config: McpServerConfig) -> None:
        self._config = config
        self._cache: OrderedDict[CacheKey, pd.DataFrame] = OrderedDict()
        self._lock = threading.Lock()

    def load(self, file_path: str) -> tuple[Path, pd.DataFrame]:
        """Validate path, reuse cached DataFrame if unchanged, or load read-only from disk."""
        resolved = validate_dataset_path(file_path, self._config.allowed_dirs)
        stat = resolved.stat()
        key: CacheKey = (resolved, stat.st_mtime_ns, stat.st_size)

        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                # Mark this dataset as most recently used.
                self._cache.move_to_end(key)
                return resolved, cached

        # Load outside the lock so concurrent reads of other files do not stall.
        df = load_dataset_file(resolved, max_file_mb=self._config.max_file_mb)

        with self._lock:
            self._cache[key] = df
            self._cache.move_to_end(key)
            # Evict oldest entries when the cache exceeds its maximum item count.
            while len(self._cache) > self._config.cache_max_items:
                self._cache.popitem(last=False)

        return resolved, df
