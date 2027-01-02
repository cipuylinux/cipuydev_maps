# CipuyDev Maps

Offline geographic map packages for mobile
and geospatial applications.

## Indonesia v1

The [catalog](catalog.json) contains the Indonesia overview and seven detailed
packages for Jawa, Sumatra, Kalimantan, Bali–Nusa Tenggara, Sulawesi, Maluku and
Papua. Active development is paused. See the [maintenance guide](docs/MAINTENANCE.md).

## Supported Format

- PMTiles v3
- Mapbox Vector Tiles
- Gzip compression
- Offline geographic rendering

## Distribution

Map packages are distributed through
versioned GitHub Releases.

## Data Sources

- The overview uses Natural Earth.
- The detailed regions use OpenStreetMap via Geofabrik with the Planetiler
  OpenMapTiles profile, OSM-derived water polygons and lake centerlines, and
  Natural Earth.

See [data attribution and licenses](ATTRIBUTION.md).

## Disclaimer

Maps are provided for geographic reference.
Geographic information may be incomplete
or outdated.

These datasets are not official nautical charts.

## Maintainer

CipuyDev

## Building Detailed Regions

The build uses the repository's ignored `data/` directory by default. From
the repository root, run `bash tools/build_region.sh sumatra` with the local
inputs and tools in place. Keep a backup of `data/` because `git clean -fdx`
can delete it, including the local sources and finished maps.

See [regional builds](docs/BUILD.md) and [distribution](docs/DISTRIBUTION.md) for
the build, validation, source attribution and release process.
