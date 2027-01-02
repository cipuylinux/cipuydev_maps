# Distribution

The archive is an offline geographic reference. Retain the existing Indonesia overview release and catalog entry. Publish a detailed region only after checking its source rights, actual tiles, boundaries, package limits and attribution.

## Data and rights

- The [OSMF Japan service documentation](https://wiki.openstreetmap.org/wiki/Japan/OSMFJ_Tileserver) lists the static planet PMTiles and a general CC BY notice. Its [public archive index](https://tile.openstreetmap.jp/static/) lists dated objects. Confirm that the operator permits the intended regional Range extraction and request volume, and confirm the redistribution terms for that archive, before configuring this source.
- [Geofabrik](https://www.geofabrik.de/en/data/download.html) offers public regional OpenStreetMap data under the ODbL. Its experimental Shortbread tiles use a different layer schema. [Protomaps daily builds](https://docs.protomaps.com/basemaps/downloads) document cutout downloads, but the [Protomaps layer schema](https://docs.protomaps.com/basemaps/layers) differs from OpenMapTiles. This pipeline expects OpenMapTiles detail layers.
- [OpenStreetMap copyright and attribution](https://www.openstreetmap.org/copyright) describes reuse, including commercial use under the [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). Display visible OpenStreetMap attribution in any consumer and include the data license with the package.
- Credit the [OpenMapTiles schema (CC BY 4.0)](https://openmaptiles.org/docs/terminology/attribution/) and retain relevant notices if redistributing [BSD-licensed schema implementation code](https://github.com/openmaptiles/openmaptiles/blob/master/LICENSE.md). [Planetiler](https://github.com/onthegomap/planetiler) code uses Apache 2.0. Retain source-specific attribution for water polygons and Natural Earth if used. See [Natural Earth terms](https://www.naturalearthdata.com/about/terms-of-use/) and [OSM-derived coastline data](https://osmdata.openstreetmap.de/data/water-polygons.html).
- The OpenMapTiles build can use [ODbL ocean polygons](https://osmdata.openstreetmap.de/info/license.html) and [OSM-derived lake centerlines](https://github.com/acalcutt/osm-lakelines). The staged source inventory records input URLs, checksums and the OSM replication timestamp for local Planetiler builds.
- Treat the planned vector archive conservatively as an ODbL derivative database because machine-readable geometries and attributes can be extracted. Distribute the OSM-derived database under the ODbL, preserve notices, and make the corresponding database or the complete changes/recreation method available in machine-readable form under ODbL §4.6 as applicable. Confirm that the link in the release notes resolves to that exact material and include processing revisions and other inputs if needed to reconstruct it. Use the [OSMF Produced Work guideline](https://osmfoundation.org/wiki/Licence/Community_Guidelines/Produced_Work_-_Guideline) to assess any different classification.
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

The maintainer reviews and publishes the draft. The verifier reads the public GitHub REST API without credentials and requires the exact tag, asset URL, size, and GitHub-reported SHA-256 to match the local archive. It fails on draft and prerelease state, and on missing digest.

```bash
python3 -B tools/verify_release.py jawa
```

Review the verified catalog diff in the workspace's `staging/jawa-v1/verified/` directory. Copy the verified catalog and manifest into the repository after review. Any required access to the corresponding machine-readable data must be live at publication. The verifier writes its results to the local workspace. [GitHub release asset API](https://docs.github.com/en/rest/releases/assets)

After all five regional releases are public, verify them together from the repository root.

```bash
python3 -B tools/verify_release.py kalimantan bali-nusra sulawesi maluku papua
```

The batch writes a cumulative catalog, five manifests and the verification receipts under `staging/verified-batch/` in the local workspace. It starts from the checked-in catalog and makes the batch available only after every requested asset passes. Review the eight catalog entries and copy the catalog and the five manifests from that directory together.
