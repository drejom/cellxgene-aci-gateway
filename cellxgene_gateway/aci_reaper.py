"""Stop idle ACI viewers.

Azure, not the in-memory cache, decides which viewers exist. That covers viewers left
by an earlier gateway process, failed launches and evicted cache entries.
"""
import logging
import time

from cellxgene_gateway.cache_entry import CacheEntryStatus
from cellxgene_gateway.util import current_time_stamp

logger = logging.getLogger(__name__)


class ACIReaper:
    def __init__(self, backend, cache, expire_seconds):
        self.backend = backend
        self.cache = cache
        self.expire_seconds = expire_seconds
        self.first_seen = {}

    def __call__(self):
        while True:
            time.sleep(60)
            try:
                self.reap()
            except Exception:
                logger.exception("[ACI] idle check failed; retrying in a minute")

    def _entries(self, group_name):
        # A dataset and its annotation files are separate entries on one group.
        return [
            e
            for e in list(self.cache.entry_list)
            if self.backend._container_group_name(e.key.file_path) == group_name
        ]

    def reap(self):
        live = self.backend.list_group_names()
        now = current_time_stamp()
        self.first_seen = {name: self.first_seen.get(name, now) for name in live}

        for entry in list(self.cache.entry_list):
            name = self.backend._container_group_name(entry.key.file_path)
            if entry.status == CacheEntryStatus.loaded and name not in live:
                entry.status = CacheEntryStatus.terminated

        for name in live:
            # Read the last use just before deleting, so a request in this pass counts.
            entries = self._entries(name)
            last_used = max([self.first_seen[name], *(e.timestamp for e in entries)])
            if current_time_stamp() - last_used > self.expire_seconds:
                logger.info(f"[ACI] {name} idle for over {self.expire_seconds}s")
                # Delete first: a relaunch must find the deletion and wait for it.
                self.backend.terminate(name)
                for entry in entries:
                    entry.status = CacheEntryStatus.terminated

        cutoff = current_time_stamp() - self.expire_seconds
        for entry in list(self.cache.entry_list):
            if entry.timestamp < cutoff and entry.status in (
                CacheEntryStatus.terminated,
                CacheEntryStatus.error,
            ):
                self.cache.entry_list.remove(entry)
