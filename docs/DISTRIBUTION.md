# Distribution

The archive is an offline geographic reference. Retain the existing Indonesia overview release and catalog entry. Publish a detailed region only after checking its source rights, actual tiles, boundaries, package limits and attribution.

## Data and rights

- The [OSMF Japan service documentation](https://wiki.openstreetmap.org/wiki/Japan/OSMFJ_Tileserver) lists the static planet PMTiles and a general CC BY notice. Its [public archive index](https://tile.openstreetmap.jp/static/) lists dated objects. Confirm that the operator permits the intended regional Range extraction and request volume, and confirm the redistribution terms for that archive, before configuring this source.
- [Geofabrik](https://www.geofabrik.de/en/data/download.html) offers public regional OpenStreetMap data under the ODbL. Its experimental Shortbread tiles use a different layer schema. [Protomaps daily builds](https://docs.protomaps.com/basemaps/downloads) document cutout downloads, but the [Protomaps layer schema](https://docs.protomaps.com/basemaps/layers) differs from OpenMapTiles. This pipeline expects OpenMapTiles detail layers.
- [OpenStreetMap copyright and attribution](https://www.openstreetmap.org/copyright) describes reuse, including commercial use under the [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Display visible OpenStreetMap attribution in any consumer and include the data license with the package.
- Credit the [OpenMapTiles schema (CC BY 4.0)](https://openmaptiles.org/docs/terminology/attribution/) and retain relevant notices if redistributing [BSD-licensed schema implementation code](https://github.com/openmaptiles/openmaptiles/blob/master/LICENSE.md). [Planetiler](https://github.com/onthegomap/planetiler) code uses Apache 2.0. Retain source-specific attribution for water polygons and Natural Earth if used. See [Natural Earth terms](https://www.naturalearthdata.com/about/terms-of-use/) and [OSM-derived coastline data](https://osmdata.openstreetmap.de/data/water-polygons.html).
- The OpenMapTiles build can use [ODbL ocean polygons](https://osmdata.openstreetmap.de/info/license.html) and [OSM-derived lake centerlines](https://github.com/acalcutt/osm-lakelines). The staged source inventory records input URLs, checksums and the OSM replication timestamp for local Planetiler builds.
- Treat the vector archive as an ODbL derivative database because machine-readable geometries and attributes can be extracted. Distribute the entire derivative PMTiles under the ODbL with its notices and make it available free of charge online under §4.6. If using the complete alterations or recreation method for §4.6 instead, include the additional contents needed to recreate the derivative. Keep exact input snapshots, processing revisions and any applicable patches for reproducibility. [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/) · [OSMF Produced Work guideline](https://osmfoundation.org/wiki/Licence/Community_Guidelines/Produced_Work_-_Guideline)
- Publish the exact upstream snapshot and data date, credit any additional upstream under its own terms and identify schema-specific limitations. Ordinary basemap layers can carry some ferry, pier and harbor features. Specialized seamarks require confirmation in actual data and dedicated coverage review.

## Maintainer workflow

From the repository root, check the build receipt and preview in the local workspace. The preview sets `publishedAt` to null pending publication. Keep the preview outside the public catalog.

```bash
map_work_dir="${MAP_WORK_DIR:-$PWD/data}"
(cd "$map_work_dir/output" && sha256sum -c ../staging/jawa-v1/SHA256SUMS)
gh release create jawa-v1 --repo cipuylinux/cipuydev_maps --draft \
  --title "Jawa dan Perairan Sekitarnya v1" \
  --notes-file "$map_work_dir/staging/jawa-v1/release-notes.md" \
  "$map_work_dir/output/jawa-v1.pmtiles" "$map_work_dir/staging/jawa-v1/SHA256SUMS" \
  "$map_work_dir/staging/jawa-v1/source-inventory.json"
```

Before creating a draft, check for an existing release, draft, tag and assets
with maintainer access. If any exist, reconcile them before taking action.
Keep published assets under their original tags and use a higher version for
changed bytes. Review the draft's asset names, size, SHA-256, inventory and
license notices before publishing. The verifier then reads the public GitHub
REST API without credentials and requires the exact tag, asset URL, size and
GitHub-reported SHA-256 to match the local archive. Draft, prerelease and
missing-digest checks must pass. An unauthenticated listing cannot establish
whether drafts exist. [GitHub release listing](https://docs.github.com/en/rest/releases/releases#list-releases)

```bash
python3 -B tools/verify_release.py jawa
```

Review the verified catalog diff in the workspace's `staging/jawa-v1/verified/`
directory. Promote only the reviewed catalog and manifest from `verified/` or
`verified-batch/` and run `python3 -B tools/verify_release.py --check-catalog`
after copying them into the repository. Keep corresponding machine-readable
data accessible at publication. [GitHub release asset API](https://docs.github.com/en/rest/releases/assets)

After all five regional releases are public, verify them together from the repository root.

```bash
python3 -B tools/verify_release.py kalimantan bali-nusra sulawesi maluku papua
```

The batch writes a cumulative catalog, five manifests and the verification receipts under `staging/verified-batch/` in the local workspace. It starts from the checked-in catalog and makes the batch available only after every requested asset passes. Review the eight catalog entries and copy the catalog and the five manifests from that directory together.

## v1 audit notes

- The eight public v1 archives matched GitHub-reported size, SHA-256 and
  publication time. Each returned a matching 127-byte HTTP Range sample. The
  releases are mutable on GitHub, so retain verified receipts and monitor
  asset identity and hashes. Draft visibility requires maintainer access.
- All seven regional inventories matched the local copies. The ocean polygon
  URL already served a different snapshot during the audit. Keep the matching
  local v1 files backed up and establish durable access to the exact inputs
  where their terms permit. Jawa's release inventory lacks the full
  reproduction record. Confirm and document its build revision and tool
  settings. Use the released PMTiles as the derivative database and describe
  the PBF as an upstream input in future notes.
- The overview embeds three layers and lacks attribution and license keys in
  its PMTiles metadata. The catalog, manifest and release notes carry the
  Natural Earth credit and public-domain designation. Preserve those notices
  with copies and include them in any future archive metadata.
- Follow up on the exact lake centerline artifact's license notice and
  provenance. Reproduction from public sources alone and legal compliance
  remain unverified.
