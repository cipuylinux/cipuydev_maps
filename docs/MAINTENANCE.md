# Maintenance

Indonesia v1 has one Natural Earth overview and seven detailed regions.
Baseline `d0ffc6f` lists eight archives totaling **1,627,169,600 bytes**.
Active development is paused after the final audit.

## Workspace and health

Use Ubuntu with Bash, Python 3.12+, curl, sha256sum and go-pmtiles 1.31.2.
Keep Java 21+, Planetiler 0.10.2 and Osmium for the local OSM workflow.
GDAL is useful for checking water polygons and other vector inputs. The
build's memory, disk and tool settings are in [BUILD.md](BUILD.md).

- `data/source/` and `data/upstream.json` hold inputs and the pinned snapshot descriptor.
- `data/tools/` holds the portable tools. `data/output/` holds the archives.
- `data/work/` holds logs, checkpoints and geographic review samples.
- `data/staging/` holds receipts, checksums, source inventories and publication candidates.
- `data/audit-b10.9.4/` holds local audit evidence where available.

From the repository root, check the default workspace as follows.

```bash
bash -n tools/build_region.sh
bash tools/build_region.sh --check-config
PYTHONPATH=tools python3 -B -m unittest discover -s tools -p 'test_*.py'
python3 -B tools/verify_release.py --check-catalog
(
  set -e
  cd data/output
  sha256sum -c indonesia-base-v1.pmtiles.sha256
  for checksum in ../staging/*-v1/SHA256SUMS; do sha256sum -c "$checksum"; done
  for archive in *-v1.pmtiles; do ../tools/pmtiles verify "$archive"; done
)
git check-ignore data/output data/staging
git diff --check
```

Compare all eight public releases with the catalog and the saved receipts.
Check the tag, publication time, asset name, size and API SHA-256. For each
canonical asset URL request bytes 0–126, require HTTP 206 and compare the
Content-Range total and 127-byte PMTiles header to the local archive. Bound
the response body and use deadlines. Check draft state with authorized
maintainer access when preparing publication.

## Manual refresh and versioning

Every 3–6 months, check the national Geofabrik extract date. For an approved
update, pin a dated snapshot in a new source directory and record the
replication timestamp from `osmium fileinfo`. Verify disk space before
acquisition. Resume only a pinned object whose Range support and identity
were checked. Verify the expected size, upstream checksum where available
and local SHA-256 before promoting a partial file. Keep the exact ocean,
lake and Natural Earth inputs with checksums and preserve the v1 descriptor.
See [approved inputs and disk requirements](BUILD.md#approved-sources).

Back up the v1 workspace and catalog. Set `version` to 2 for the configured
regions being refreshed and point `MAP_SOURCE_CONFIG` at the new descriptor.
Build a single region with `bash tools/build_region.sh jawa`. Use a
fail-fast sequential loop for a batch to stay within the documented resources.

```bash
(
  set -e
  for region in jawa sumatra kalimantan bali-nusra sulawesi maluku papua; do
    bash tools/build_region.sh "$region"
  done
)
```

Keep v1 releases, manifests and archives for recovery. A v2 build creates
new tagged paths. A failed Planetiler finalization can reuse the matching
raw checkpoint with the same input paths and settings. After a hard stop,
inspect output, staging and the checkpoint before retrying. PMTiles
extraction starts over with a fresh preflight and dry run for remote sources.
Treat archived scripts under `data/work/` as historical audit material.

## Publication and rollback

Before publication, confirm the following.

- The tag and target filenames are unused. The candidate version is higher
  than the current catalog version. Check for drafts with maintainer access.
- The draft's archive, checksum and inventory match staging. Record input
  hashes, software revisions, build settings, notices and derivative access.
- Validate PMTiles, SHA-256, bounds, zooms, layer declarations, coastal and
  inland samples and region overlaps. Review attribution in the consumer.
- Publish the approved draft and run `python3 -B tools/verify_release.py jawa`
  or pass multiple region IDs for a cumulative verified batch. Compare API
  publication timestamps and sample HTTP Range before promoting the metadata.
- Review and promote the catalog and corresponding manifests together from
  `verified/` or `verified-batch/`. Keep preview metadata in the workspace.
  Validate the repository again with `--check-catalog`. Preserve earlier
  local verification bundles before reusing their output paths.

For a catalog incident, restore the last known-good catalog and its matching
manifests from the reviewed Git revision or backup through a new repository
change. Validate the restored catalog and check those public URLs. Record
the manual rollback and keep release assets and tags available. The regular
verification path rejects lower versions and conflicting metadata at the same
version. [Distribution workflow](DISTRIBUTION.md#maintainer-workflow)

## Safe cleanup and recovery

Inventory `data/` by path and byte count before and after cleanup. Check
that no job is active. Remove only individually identified scratch files
whose owner, purpose and recreation steps are known. Keep the final eight
archives, pinned sources, portable binaries, receipts, checksums, staging,
verified metadata, raw checkpoints and geographic debugging evidence. Keep
locks while any worker can be active. Restore missing files to the original
workspace paths from backups, validate hashes and run the health checks.
Avoid blanket cleanup of ignored files.

## Geographic audit

The nine overlap pairs were resampled at z6, z10 and z14. Where both tiles
were present, the probes found zero water-class differences. Prior local
coastline samples found zero disagreements along compared tile edges for
the five later regions. Six z10 Kalimantan coastline edge pairs lacked at
least one tile. Samples include small islands such as Kakorotan and
Marampit. Coverage between sample points and outside detailed package bounds
remains unverified.

Seven empty overlap probes across five locations were reproduced in both
archives at their recorded zooms. Natural Earth classified all five points
as land and the pinned OSM ocean polygons excluded them. The points near
Tawau and elsewhere in eastern Sabah fall outside the national extract's
detail coverage. Local PBF tile extracts, including the Kabaena and southern
Papua probes, contained zero nodes, ways and relations for all seven tiles.
These findings support valid
empty land tiles and source limitations. They provide no evidence of a lost
coastline feature at those probes.

The repack drops only gzip streams that expand to zero bytes. A dropped tile
contains no land or water geometry. Consumers should preserve the land
background and available ocean polygons or use the overview fallback. A
missing tile alone cannot classify a point as sea or land. For a future
version, resample the inland gaps and national clip edges, verify small
islands and render seam and sparse-tile cases in the consumer. Assess
ferry, pier, harbor and seamark coverage separately. The maps are for
geographic reference. Use official charts for navigation.

## Roadmap

- B.10.9.4 Final Audit & Maintenance
- B.10.9.5 Dataset Update Automation — DEFERRED
- B.10.9.6 Maritime Detail Enhancement — DEFERRED
- B.10.9.7 Distribution Optimization — DEFERRED
- B.10.9.8 Southeast Asia Expansion — DEFERRED
- B.10.9.9 Asia & Global Expansion — DEFERRED
