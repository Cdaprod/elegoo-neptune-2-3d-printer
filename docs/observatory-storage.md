# Observatory storage and recovery

Neptune Observatory stores its SQLite history and command/capability records in
the Compose named volume `mks-wifi_commissioning-data`, mounted at `/data`.
The database is `/data/neptune-observatory.db`; it is not in the disposable
container writable layer. SQLite journal files, if present, are created beside
the database in the same mounted volume.

The `/api/diagnostics` response includes `history_storage` with the database
size, available bytes, whether the path is persistent, and a storage status.
`/health` reports `degraded` if the shared poller is down or history storage is
unavailable, low on free space, or not persistent. This is an on-demand check;
it starts no background storage job. If a SQLite write fails because the disk
is full, the API returns an actionable insufficient-storage response and live
telemetry remains independent of history persistence.

The Compose service rotates JSON logs at 10 MB and keeps at most three files.
This bounds the Observatory container's own log footprint.

For recovery, inspect Docker Desktop capacity and `docker system df -v` first.
The supported safe cleanup is reclaimable BuildKit build cache only. Do not
prune volumes, images, or containers to recover Observatory history. After
recovery, check `PRAGMA quick_check` and verify `/health` and
`/api/diagnostics` before considering deployment restored.

Do not publish local Docker Desktop capacity, filesystem paths, or database
sizes as project defaults. Those values vary by host; use the diagnostics
endpoint and Docker Desktop storage panel on the machine running the service.

## Consistent archive backup

From the deployed Compose project, first confirm enough free space in `/data`
and on a secure backup destination. The following creates a new SQLite snapshot
and includes the immutable fabrication originals with checksum verification:

```sh
docker compose exec -T neptune-observatory python -m mks_wifi_bridge.archive_backup backup /data/neptune-observatory.db /data/pre-cutover-archive.tar.gz
docker compose cp neptune-observatory:/data/pre-cutover-archive.tar.gz /secure/backup/pre-cutover-archive.tar.gz
```

Use a new destination name for each backup. Keep the copy private and verify a
restore into a new, separate directory before cutover. The restore command is
`python -m mks_wifi_bridge.archive_backup restore BACKUP NEW_DIRECTORY` and
refuses an existing destination. Preserve the other persistent volume data and
private configuration separately; this archive covers the ledger and fabrication
originals, not every file in the volume. The temporary archive in `/data` can
be removed after the external copy and restore have been verified.
