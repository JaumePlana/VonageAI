"""The account's audio Library Manager: the files dynamic announcements play ("$(zANN Path)Announcer.wav").

Recorded in exports/HAR/audioLibraryManager.har (2026-12-01): VCC Admin's Library Manager page lists
GET <API host>/external-audio-library/Files?page=<n>&pageSize=50 (Accept v1) ->
{"items": [{"relativePath": "FR/FR", "fileName": "AnnouncerClosedHolidays.wav", "lastModified", "size"}],
 "meta": {"page", "count", "pageCount", "totalCount"}}; a file is played from
.../Files/content?filePath=FR%2FFR%2FAnnouncerClosedHolidays.wav. The list answers a token with scope
admin:read (Viessmann-test's portal login; checked 2026-12-01). Read-only here.
"""

from __future__ import annotations

from vccflow.scoped_api import ApiError, ScopedApi

PATH = "external-audio-library/Files"
READ_SCOPES = ("admin:read", "admin:write")
PAGE_SIZE = 50


class AudioLibraryError(ApiError):
    pass


class AudioLibraryClient(ScopedApi):
    error = AudioLibraryError
    what = "the audio Library Manager"

    def __init__(self, account, *args, **kwargs):
        super().__init__(account, *args, **kwargs)
        self.base = f"{account.manager_api_url}/{PATH}"

    def list(self) -> list[dict]:
        """Every file: [{"relativePath", "fileName", "lastModified", "size"}]."""
        files, page = [], 1
        while True:
            body = self._call("GET", self.base, READ_SCOPES, params={"page": page, "pageSize": PAGE_SIZE}).json()
            files += body.get("items") or []
            if page >= int((body.get("meta") or {}).get("pageCount") or 1):
                return files
            page += 1

    def paths(self) -> set[str]:
        """Every file as the path a data source names it by: "FR/FR/AnnouncerClosedHolidays.wav"."""
        return {"/".join(x for x in (f.get("relativePath"), f.get("fileName")) if x) for f in self.list()}
