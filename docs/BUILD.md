# Regional builds

Use Python 3.12, Bash and go-pmtiles 1.31.2. The build uses two PMTiles workers, or three Planetiler workers with a 1.5 GiB Java heap. Set `MAP_JAVA_HEAP_MIB` for a different heap between 1024 and 4096 MiB. It requires 4 GiB of free disk for extraction. Planetiler also needs 10 times the OSM input size plus 4 GiB free.

```bash
bash tools/build_region.sh --check-config
bash tools/build_region.sh sumatra
```

The tools resolve the default workspace as `<repository-root>/data` from the script location, so the current directory can vary. Override it with `MAP_WORK_DIR` to use a separate external workspace, for example for rebuild comparisons. Keep inputs, work files and outputs on the same filesystem. Within the workspace, `source/` holds inputs, `tools/` holds portable binaries, `work/` holds build intermediates, `output/` holds finished archives and `staging/` holds release metadata. Git ignores the entire repository `data/` tree. Back it up outside the repository before running commands such as `git clean -fdx`, which can delete ignored files.

PMTiles is resolved from `PMTILES_BIN`, `tools/pmtiles` within the workspace or `PATH`. Set `MAP_SOURCE_CONFIG` to select a local JSON file other than the default workspace `upstream.json`. Use one complete source descriptor per approved snapshot. The build writes to `output/<region>-v<version>.pmtiles` and `staging/<region>-v<version>/` within the workspace. Existing output and release staging are protected against replacement. Partial work is discarded on handled interruptions. An extraction restarts from its dry run after interruption because the PMTiles CLI has no extract resume option.

## Approved sources

All modes require the fields below. Fill them from the actual provider, pinned snapshot and redistribution review. Record the OSM replication date in `dataDate`. A filename, upload timestamp or build date alone does not establish the OSM data date.

| Key | Meaning |
| --- | --- |
| `mode` | `remote-pmtiles`, `local-pmtiles` or `planetiler` |
| `url` | Public HTTPS URL of the pinned upstream |
| `dataDate` | Verified OSM snapshot date in YYYY-MM-DD |
| `name` | Source and profile name, up to 256 characters |
| `attribution` | OpenStreetMap contributors, OpenMapTiles and additional source credits |
| `permissionUrl` | Public documentation or permission statement reviewed for that source and use |
| `machineReadableUrl` | Exact public corresponding database or complete machine-readable changes for the release |

For remote archives, also set `etag` to the strong ETag returned by HEAD, including its quote characters. Use the final HTTPS URL. Redirects and servers without a matching ETag and exact HTTP 206 byte ranges fail preflight. Start with a bounded Range request and use `pmtiles show` and `extract --dry-run` before tile transfer. The loopback server caps concurrent connections at four and cumulative transfer at 2 GiB across the probe, metadata, dry run, extraction and retries. Set `transferLimitBytes` to lower the byte cap. Server permission must cover both offline extraction and the expected request volume.

For local archives, set `archive` to an object with `path` relative to the workspace and `sha256` for that file. Approve redistribution before using this mode. Both extraction modes require clustered OpenMapTiles MVT/gzip covering the configured extent and zooms. Format or schema mismatches stop the build.

## Local Geofabrik and Planetiler

Use the [Planetiler v0.10.2 jar](https://github.com/onthegomap/planetiler/releases/tag/v0.10.2) and Java 21+. The launcher prefers `$MAP_WORK_DIR/tools/temurin-21/bin/java` when present. Set `MAP_JAVA_BIN` to select another dedicated executable. Set `mode` to `planetiler` and provide an `inputs` object containing `jar`, `osm`, `waterPolygons`, `lakeCenterlines` and `naturalEarth`. Each entry requires `path` relative to the work directory and `sha256`. Supply the OpenMapTiles profile's compatible water polygon shapefile ZIP, lake centerline shapefile ZIP and Natural Earth SQLite ZIP. See the [Planetiler release documentation](https://raw.githubusercontent.com/onthegomap/planetiler/v0.10.2/README.md) and [OpenMapTiles profile source](https://github.com/openmaptiles/planetiler-openmaptiles/blob/main/src/main/java/org/openmaptiles/OpenMapTilesMain.java).

Choose dated [Geofabrik Indonesia extracts](https://download.geofabrik.de/asia/indonesia/) and compare their clipping polygons with the region before downloading. The national extract, used with the configured Planetiler output bounds, includes the required Lampung and Bali coasts. The [Jawa clip polygon](https://download.geofabrik.de/asia/indonesia/java/java.poly) places the Bakauheni terminal and the Gilimanuk sample outside that extract. If using multiple extracts, prepare one consistent regional PBF with preserved ways and relations, matching replication dates and a checked clip boundary.

Check aggregate declared bytes before acquisition and keep downloads in the workspace. For stable URLs supporting Range, `curl --fail --location --continue-at - --output FILE.part URL` resumes a partial download. Compare the finished size and published checksum before renaming the partial file. Record the PBF replication timestamp from `osmium fileinfo`. For each input, optionally include `url`, `sizeBytes` and `lastModified` alongside the required `sha256` in the source descriptor. These public fields go into the staged source inventory.

The build runs with Planetiler downloads and Wikidata fetching disabled. Its node and multipolygon stores are disk-backed. Planetiler logs are retained under `work/planetiler/` in the workspace, along with a raw PMTiles checkpoint keyed to the input checksums and build arguments, including resolved input paths. If final inspection fails, fix the issue and rerun the same command from the same workspace location to reuse the checkpoint. The final archive is copied from that checkpoint before writing release metadata.

## Coverage and review

Jawa's planned bounds are 104.5°E to 116.35°E and 9.5°S to 4.75°S. The western edge covers the Sunda Strait and southern Lampung. The east reaches the outer Sumenep island group and overlaps western Bali. The north includes the Thousand Islands, Karimunjawa, Bawean and Masalembu, and overlaps Kalimantan by 0.5° of latitude in the central Java Sea. The southern edge reserves an offshore band; detailed inland coverage beyond the straits is a side effect of rectangular extraction. Review the dry-run size before transfer. If Jawa exceeds 1.5 GiB, plan western, central and eastern packages with shared coastal and offshore corridors before changing detail levels. [Sumenep geographic extent](https://www.sumenepkab.go.id/uploads/ipkd/file-12.pdf)

The seven configured rectangles overlap across the Sunda and Bali straits, the Java and Karimata seas, the Makassar Strait, and the seas around Sulawesi, Maluku and Papua. These planned overlaps require verification against each generated archive and tile coverage along the seams. The Indonesia overview fills areas outside detailed regional footprints.

Sulawesi extends east to 127.35°E to cover the eastern Talaud islands, including Kakorotan and Marampit. Both islands fall north of the Maluku package.

The build checks all indexed payloads against the 4 MiB compressed and expanded limits and checks sampled MVT feature types, classes and label values at representative coastal, inland and open-water locations. Use `--samples /path/to/local-points.json` for additional named `[longitude, latitude]` checks within the region. The local receipt reports declared layers and sample observations. Review island outlines, water/land transitions, roads and buildings visually, and review actual harbor, ferry, pier and seamark tags before publishing. A tile's presence or an empty optional layer says little about the coverage of a specific feature. Keep local sample coordinates and build receipts out of publication assets. See [the v1 geographic audit](MAINTENANCE.md#geographic-audit) for sparse tile interpretation.

```bash
bash -n tools/build_region.sh
PYTHONPATH=tools python3 -B -m unittest discover -s tools -p 'test_*.py'
```
