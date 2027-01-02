"""Build and audit one region using approved inputs."""
import argparse
from contextlib import contextmanager, nullcontext
from datetime import date
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit

from inspect_region import (EmptyTileError, PACKAGE_LIMIT, REQUIRED, TILE_LIMIT, bounds_valid,
                            digest, inspect, mercator_position, remove_empty_tiles, require,
                            sample_tile, tile_coordinates)
from range_source import TRANSFER_LIMIT, range_source

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WORK_DIR = ROOT / "data"
GIB = 1024**3
REPO = "cipuylinux/cipuydev_maps"
LICENSE = "ODbL 1.0"
JAVA_SAMPLES = {
    "Jakarta": (106.827, -6.175), "Bogor": (106.800, -6.598),
    "Bandung": (107.6098, -6.9175), "Semarang": (110.4203, -6.9848),
    "Yogyakarta": (110.3695, -7.7956), "Selat Sunda": (105.641, -5.984),
    "Banten (Serang)": (106.151, -6.115), "Merak": (106.001, -5.931),
    "Bakauheni": (105.752, -5.871), "Kepulauan Seribu": (106.614, -5.745),
    "Ujung Kulon": (105.249, -6.751), "Karimunjawa": (110.434, -5.884),
    "Bawean": (112.660, -5.850), "Surabaya": (112.737, -7.257),
    "Madura": (113.255, -7.154), "Banyuwangi": (114.367, -8.209),
    "Selat Bali": (114.413, -8.156), "Bali (Gilimanuk)": (114.438, -8.171),
    "Tanjung Priok": (106.890, -6.104), "Tanjung Perak": (112.733, -7.198),
    "Kangean": (115.273, -6.888), "Java Sea overlap": (111.25, -5.0),
    "Indian Ocean": (109.0, -9.15),
}
JAVA_OCEAN_POINTS = {"Selat Sunda", "Selat Bali", "Indian Ocean", "Java Sea overlap"}
JAVA_LAND_POINTS = {"Jakarta", "Surabaya", "Bali (Gilimanuk)", "Kepulauan Seribu", "Bawean"}


def load_json(path):
    return json.loads(path.read_text())


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


@contextmanager
def directory_lock(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def contains(outer, inner):
    return (outer[0] <= inner[0] < inner[2] <= outer[2] and
            outer[1] <= inner[1] < inner[3] <= outer[3])


def configuration():
    config = load_json(ROOT / "config/regions.json")
    catalog = load_json(ROOT / "catalog.json")
    groups = {group["regionId"]: group for group in catalog["groups"]}
    require(catalog["schemaVersion"] == 1 and len(groups) == len(catalog["groups"]),
            "Invalid catalog hierarchy")
    bases = [item for item in catalog["regions"] if item["regionId"] == "indonesia-base"]
    require(len(bases) == 1, "Expected exactly one Indonesia base package")
    base = bases[0]
    outer = [base["bounds"][axis] for axis in ("minLon", "minLat", "maxLon", "maxLat")]
    regions = {}
    for region_id, settings in config["regions"].items():
        region = {**config["defaults"], **settings, "regionId": region_id}
        west, south, east, north = region["bounds"]
        parent = groups[region["parentId"]]
        continent = groups[parent["parentId"]]
        world = groups[continent["parentId"]]
        require(re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", region_id) and
                parent["level"] == "country" and continent["level"] == "continent" and
                world["level"] == "world" and "parentId" not in world and
                parent["countryCode"] == region["countryCode"], f"Invalid hierarchy for {region_id}")
        require(bounds_valid(region["bounds"]) and contains(outer, [west, south, east, north]),
                f"Invalid bounds for {region_id}")
        require(all(type(region[key]) is int for key in ("minZoom", "maxZoom", "version")) and
                0 <= region["minZoom"] <= region["maxZoom"] <= 22 and region["version"] > 0,
                f"Invalid zooms or version for {region_id}")
        regions[region_id] = region
    for first, second in config["overlaps"]:
        a, b = regions[first]["bounds"], regions[second]["bounds"]
        require(first != second and max(a[0], b[0]) < min(a[2], b[2]) and
                max(a[1], b[1]) < min(a[3], b[3]), f"Missing overlap between {first} and {second}")
    return regions


def external_work_dir():
    value = os.environ.get("MAP_WORK_DIR")
    work = (Path(value).expanduser() if value else DEFAULT_WORK_DIR).resolve()
    require(value or work == DEFAULT_WORK_DIR, "Default MAP_WORK_DIR must resolve to repository data/")
    require(work == DEFAULT_WORK_DIR or
            (not work.is_relative_to(ROOT) and not ROOT.is_relative_to(work)),
            "MAP_WORK_DIR must be repository data/ or a separate external directory")
    return work


def pmtiles_tool(work):
    bundled = work / "tools/pmtiles"
    command = os.environ.get("PMTILES_BIN", str(bundled) if bundled.is_file() else "pmtiles")
    result = shutil.which(command)
    require(result, "PMTiles CLI is missing; set PMTILES_BIN")
    return str(Path(result).resolve())


def run(command, stage, timeout=120, capture=False, log=None):
    env = {**os.environ, "GOMAXPROCS": "2", "TMPDIR": str(stage),
           "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost"}
    log = log or stage / "command.log"
    with log.open("wb") as output:
        result = subprocess.run(command, cwd=stage, env=env, timeout=timeout, check=False,
                                stdout=subprocess.PIPE if capture else output, stderr=output)
    if result.returncode:
        with log.open("rb") as stream:
            stream.seek(max(0, log.stat().st_size - 1800))
            tail = stream.read().decode(errors="replace").strip()
        raise ValueError(f"{Path(command[0]).name} failed ({result.returncode}): {tail}")
    return result.stdout


def https_url(value):
    parts = urlsplit(value)
    require(parts.scheme == "https" and parts.hostname and not parts.username and
            not parts.password and not parts.fragment and not parts.query, "Expected a public HTTPS URL")
    return value


def source_config(path):
    source = load_json(path)
    require(source["mode"] in {"remote-pmtiles", "local-pmtiles", "planetiler"}, "Unknown source mode")
    source["url"] = https_url(source["url"])
    require(date.fromisoformat(source["dataDate"]).isoformat() == source["dataDate"], "Invalid snapshot date")
    require(0 < len(source["name"].strip()) <= 256, "Invalid source name")
    require(len(source["attribution"].strip()) <= 1024 and
            all(label in source["attribution"] for label in ("OpenStreetMap contributors", "OpenMapTiles")),
            "Attribution must credit OpenStreetMap contributors and OpenMapTiles")
    https_url(source["machineReadableUrl"])
    https_url(source["permissionUrl"])
    return source


def checked_input(specification, work):
    relative = Path(specification["path"])
    require(not relative.is_absolute() and ".." not in relative.parts, "Expected a workspace-relative input path")
    path = (work / relative).resolve()
    require(path.is_relative_to(work) and path.is_file(), f"Missing external input: {path}")
    require(digest(path) == specification["sha256"], f"Input checksum mismatch: {path.name}")
    return path


def extract(pmtiles, source, region, archive, stage, work):
    remote = source["mode"] == "remote-pmtiles"
    if remote:
        etag = source["etag"]
        budget = source.get("transferLimitBytes", TRANSFER_LIMIT)
        require(re.fullmatch(r'"[^"\r\n]+"', etag), "A strong snapshot ETag is required")
        require(type(budget) is int and 16384 < budget <= TRANSFER_LIMIT, "Invalid transfer budget")
        context = range_source(source["url"], etag, budget)
    else:
        context = nullcontext((str(checked_input(source["archive"], work)), {}))
    with context as (input_path, stats):
        header = json.loads(run([pmtiles, "show", input_path, "--header-json"], stage, capture=True))
        metadata = json.loads(run([pmtiles, "show", input_path, "--metadata"], stage, capture=True))
        require((header["tile_type"], header["tile_compression"]) == ("mvt", "gzip") and
                header["minzoom"] <= region["minZoom"] <= region["maxZoom"] <= header["maxzoom"] and
                contains(header["bounds"], region["bounds"]) and
                REQUIRED <= {layer["id"] for layer in metadata["vector_layers"]},
                "Upstream bounds, zooms, MVT/gzip or OpenMapTiles layers are incompatible")
        options = [f"--bbox={','.join(map(str, region['bounds']))}", f"--minzoom={region['minZoom']}",
                   f"--maxzoom={region['maxZoom']}", "--download-threads=2", "--overfetch=0.05"]
        command = [pmtiles, "extract", input_path, str(archive), *options]
        if remote:
            plan = run([*command, "--dry-run"], stage, capture=True)
            plan += (stage / "command.log").read_bytes()
            match = re.search(rb"Extract transferred ([\d.]+) ([kMGT]?B).*?archive size of ([\d.]+) ([kMGT]?B)", plan)
            require(match, "Unrecognized PMTiles dry-run estimate; use CLI 1.31.2")
            units = {b"B": 1, b"kB": 1000, b"MB": 1000**2, b"GB": 1000**3, b"TB": 1000**4}
            planned, estimated_size = (float(match[i]) * units[match[i+1]] for i in (1, 3))
            require(planned + stats["reservedRangeBytes"] < budget, "Dry run exceeds the transfer budget")
            require(estimated_size < PACKAGE_LIMIT, "Dry run exceeds the 1.5 GiB package limit")
            print(f"Dry run estimates {planned / 1024**2:.1f} MiB of tile transfer", flush=True)
        run(command, stage, timeout=7200)
        return stats


def planetiler_java(work):
    portable = work / "tools" / "temurin-21" / "bin" / "java"
    default = str(portable) if os.access(portable, os.X_OK) else "java"
    java = shutil.which(os.environ.get("MAP_JAVA_BIN", default))
    require(java, "Java 21+ is required for the Planetiler v0.10.2 fallback")
    result = subprocess.run([java, "-version"], capture_output=True, timeout=15, check=True, text=True)
    version = re.search(r'version "(\d+)', result.stderr + result.stdout)
    require(version and int(version[1]) >= 21, "Java 21+ is required; set MAP_JAVA_BIN")
    return java


def planetiler(java, source, region, archive, stage, work):
    require(region["maxZoom"] <= 16, "Planetiler v0.10.2 supports at most zoom 16")
    paths = {key: checked_input(source["inputs"][key], work)
             for key in ("jar", "osm", "waterPolygons", "lakeCenterlines", "naturalEarth")}
    require(shutil.disk_usage(stage).free >= 10 * paths["osm"].stat().st_size + 4 * GIB,
            "Insufficient free disk for Planetiler")
    args = ["--download=false", "--fetch-wikidata=false", "--use-wikidata=false",
            f"--osm-path={paths['osm']}", f"--water-polygons-path={paths['waterPolygons']}",
            f"--lake-centerlines-path={paths['lakeCenterlines']}", f"--natural-earth-path={paths['naturalEarth']}",
            f"--bounds={','.join(map(str, region['bounds']))}", f"--minzoom={region['minZoom']}",
            f"--maxzoom={region['maxZoom']}", "--threads=3", "--process-threads=2", "--write-threads=1",
            "--sort-max-readers=2", "--sort-max-writers=1", "--storage=mmap",
            "--nodemap-type=sparsearray", "--mmap-temp=false", "--tile-compression=gzip"]
    heap = int(os.environ.get("MAP_JAVA_HEAP_MIB", "1536"))
    require(1024 <= heap <= 4096, "MAP_JAVA_HEAP_MIB must be between 1024 and 4096")
    key_data = [args, {key: spec["sha256"] for key, spec in source["inputs"].items()}]
    key = hashlib.sha256(json.dumps(key_data, sort_keys=True).encode()).hexdigest()[:16]
    cache = (work / "work" / "planetiler" / f"{region['regionId']}-{key}").resolve()
    require(cache.is_relative_to(work), "Planetiler cache must be inside MAP_WORK_DIR")
    cache.mkdir(parents=True, exist_ok=True)
    checkpoint = cache / "raw.pmtiles"
    log = cache / "planetiler.log"
    layer_stats = cache / "raw.pmtiles.layerstats.tsv.gz"
    started = monotonic()
    lock_path = cache / "build.lock"
    with open(lock_path, "a", opener=lambda path, flags: os.open(path, flags | os.O_NOFOLLOW)) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for path in (checkpoint, log, layer_stats):
            require(not path.is_symlink() and (not path.exists() or path.is_file()),
                    f"Expected a regular Planetiler cache file: {path.name}")
        reused = checkpoint.is_file()
        if not reused:
            print(f"Planetiler log: {log}", flush=True)
            with TemporaryDirectory(prefix="run-", dir=cache) as temp:
                scratch = Path(temp)
                output = scratch / "raw.pmtiles"
                run([java, f"-Xmx{heap}m", "-XX:ActiveProcessorCount=3", f"-Djava.io.tmpdir={scratch}",
                     "-jar", str(paths["jar"]),
                     *args, f"--output={output}"], scratch, timeout=12 * 3600, log=log)
                generated_stats = scratch / layer_stats.name
                if generated_stats.is_file():
                    generated_stats.replace(layer_stats)
                output.rename(checkpoint)
        if checkpoint.stat().st_size > PACKAGE_LIMIT:
            raise ValueError(f"Planetiler archive exceeds 1.5 GiB: {checkpoint}")
        shutil.copyfile(checkpoint, archive)
    stats = {"planetilerSeconds": round(monotonic() - started, 1), "checkpointReused": reused,
             "planetilerLog": str(log)}
    if layer_stats.is_file():
        stats["layerStats"] = str(layer_stats)
    return stats


def samples(pmtiles, archive, stage, region, extra):
    points = dict(JAVA_SAMPLES) if region["regionId"] == "jawa" else {}
    require(not points.keys() & extra.keys(), "Additional sample names must be unique")
    points.update(extra)
    result = {}
    expected = {"Jakarta": {"transportation": "line", "building": "polygon"},
                "Bogor": {"transportation": "line", "building": "polygon"},
                "Bandung": {"transportation": "line", "building": "polygon"},
                "Semarang": {"transportation": "line", "building": "polygon"},
                "Yogyakarta": {"transportation": "line", "building": "polygon"},
                "Surabaya": {"transportation": "line", "building": "polygon"},
                "Selat Bali": {"water": "polygon"}, "Indian Ocean": {"water": "polygon"},
                "Java Sea overlap": {"water": "polygon"},
                "Bakauheni": {"transportation": "line"}, "Bali (Gilimanuk)": {"transportation": "line"}}
    for label, (lon, lat) in points.items():
        west, south, east, north = region["bounds"]
        require(west <= lon <= east and south <= lat <= north, f"Sample outside region: {label}")
        zooms = {region["maxZoom"], max(region["minZoom"], min(region["maxZoom"], 10))}
        for zoom in sorted(zooms):
            tile = tile_coordinates(lon, lat, zoom)
            data = run([pmtiles, "tile", str(archive), *map(str, tile)], stage, capture=True)
            require(0 < len(data) <= TILE_LIMIT, f"Missing or oversized sample at {label} z{zoom}")
            x, y = mercator_position(lon, lat, zoom)
            layers = sample_tile(data, point=(x - tile[1], y - tile[2]))
            require(layers, f"MVT sample has no layers at {label} z{zoom}")
            if region["regionId"] == "jawa" and zoom == region["maxZoom"] == 14:
                ocean = layers.get("water", {}).get("oceanAtPoint", False)
                if label in JAVA_OCEAN_POINTS:
                    require(ocean, f"Sample point is outside ocean polygons at {label} z{zoom}")
                if label in JAVA_LAND_POINTS:
                    require(not ocean, f"Ocean polygons cover the land sample at {label} z{zoom}")
                for layer, geometry in expected.get(label, {}).items():
                    require(layers.get(layer, {}).get("geometry", {}).get(geometry),
                            f"Sample lacks {layer} {geometry} at {label} z{zoom}")
            result[f"{label} z{zoom}"] = {"tile": tile, "layers": layers}
    return result


def load_samples(path, region):
    points = load_json(Path(path))
    require(isinstance(points, dict), "Expected an object of named sample points")
    if region["regionId"] == "jawa":
        require(not JAVA_SAMPLES.keys() & points.keys(), "Additional sample names must be unique")
    west, south, east, north = region["bounds"]
    for label, point in points.items():
        require(label.strip() and isinstance(point, list) and len(point) == 2 and
                all(type(value) in (int, float) for value in point), f"Invalid sample point: {label}")
        lon, lat = point
        require(west <= lon <= east and south <= lat <= north, f"Sample outside region: {label}")
    return points


def output_paths(work, region):
    tag = f"{region['regionId']}-v{region['version']}"
    destination = work / "output" / f"{tag}.pmtiles"
    staging = work / "staging" / tag
    require(destination.resolve().is_relative_to(work) and staging.resolve().is_relative_to(work),
            "Output and staging must stay inside MAP_WORK_DIR")
    return tag, destination, staging


def build(args):
    regions = configuration()
    if args.check_config:
        print(f"Validated {len(regions)} regions")
        return
    require(args.region in regions, f"Unknown region: {args.region}")
    region = regions[args.region]
    work = external_work_dir()
    tag, destination, staging = output_paths(work, region)
    require(not os.path.lexists(destination) and not os.path.lexists(staging), f"Output collision for {tag}")
    extra = load_samples(args.samples, region) if args.samples else {}
    pmtiles = pmtiles_tool(work)
    override = os.environ.get("MAP_SOURCE_CONFIG")
    path = Path(override).expanduser() if override else work / "upstream.json"
    require(override or path.resolve().is_relative_to(work),
            "Default upstream configuration must stay inside MAP_WORK_DIR")
    require(path.is_file(), f"Approved upstream configuration is missing: {path}")
    source = source_config(path)
    java = planetiler_java(work) if source["mode"] == "planetiler" else None
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging.parent.mkdir(parents=True, exist_ok=True)
    require(shutil.disk_usage(destination.parent).free >= 4 * GIB, "At least 4 GiB free disk is required")
    with TemporaryDirectory(prefix=f".{tag}-", dir=destination.parent) as temporary:
        stage = Path(temporary)
        archive = stage / destination.name
        tools = {"pmtiles": run([pmtiles, "version"], stage, capture=True).decode().strip()}
        if source["mode"] == "planetiler":
            stats = planetiler(java, source, region, archive, stage, work)
        else:
            stats = extract(pmtiles, source, region, archive, stage, work)
        # Planetiler emits tile data before metadata and leaves. PMTiles edit
        # rewrites the sections in the order required by the offline reader.
        try:
            info = inspect(archive, client_layout=False)
        except EmptyTileError:
            if source["mode"] != "planetiler":
                raise
            repacked = stage / "nonempty.pmtiles"
            stats["emptyTilesRemoved"] = remove_empty_tiles(archive, repacked)
            print(f"Removed {stats['emptyTilesRemoved']} empty MVT entries from the Planetiler archive", flush=True)
            repacked.replace(archive)
            info = inspect(archive)
        require(all(abs(actual - requested) <= 1e-7 + 1e-12
                    for actual, requested in zip(info["bounds"], region["bounds"])) and
                (info["minZoom"], info["maxZoom"]) == (region["minZoom"], region["maxZoom"]),
                "Output zooms or bounds differ from the configured region")
        header = json.loads(run([pmtiles, "show", str(archive), "--header-json"], stage, capture=True))
        west, south, east, north = info["bounds"]
        center = header["center"]
        if not (west <= center[0] <= east and south <= center[1] <= north):
            center = [(west + east) / 2, (south + north) / 2, (info["minZoom"] + info["maxZoom"]) // 2]
            header["center"] = center
        metadata = info["metadata"]
        metadata.update(name=region["name"], attribution=source["attribution"], source=source["name"],
                        license=LICENSE, bounds=info["bounds"], center=center,
                        minzoom=info["minZoom"], maxzoom=info["maxZoom"])
        write_json(stage / "header.json", header)
        write_json(stage / "metadata.json", metadata)
        run([pmtiles, "edit", str(archive), "--header-json=header.json", "--metadata=metadata.json"],
            stage, timeout=900)
        run([pmtiles, "verify", str(archive)], stage, timeout=900)
        require(json.loads(run([pmtiles, "show", str(archive), "--header-json"], stage, capture=True))["bounds"]
                == info["bounds"], "PMTiles metadata update changed archive bounds")
        info = inspect(archive)
        require(info["metadata"] == metadata, "Packaged metadata differs from the validated metadata")
        show = run([pmtiles, "show", str(archive)], stage, capture=True).decode()
        sample_results = samples(pmtiles, archive, stage, region, extra)
        declared = {layer["id"] for layer in info["metadata"]["vector_layers"]}
        observed = {layer for sample in sample_results.values() for layer in sample["layers"]}
        require(observed <= declared, f"Samples contain undeclared layers: {sorted(observed - declared)}")
        receipt = {"tag": tag, "region": region, "source": source, "tools": tools, "transfer": stats,
                   "archive": info, "samples": sample_results, "observedLayers": sorted(observed)}
        bundle = stage / "release"
        bundle.mkdir()
        write_json(bundle / "build-receipt.json", receipt)
        (bundle / "pmtiles-show.txt").write_text(show)
        (bundle / "SHA256SUMS").write_text(f"{info['sha256']}  {destination.name}\n")
        from verify_release import stage_candidate
        stage_candidate(receipt, bundle, published_at=None)
        with directory_lock(staging.parent):
            require(not os.path.lexists(staging), f"Output collision for {tag}")
            try:
                os.link(archive, destination)
                bundle.rename(staging)
            except BaseException:
                if bundle.exists() and destination.exists() and archive.samefile(destination):
                    destination.unlink()
                raise
    print(f"{destination}\n{info['sizeBytes']} bytes · SHA-256 {info['sha256']}\n"
          f"Zoom {info['minZoom']}–{info['maxZoom']} · bounds {info['bounds']} · {info['tiles']} tiles\n"
          f"Sampled layers: {', '.join(sorted(observed))} · review: {staging}")


def interrupted(*_):
    raise KeyboardInterrupt


def main():
    if sys.version_info < (3, 12):
        sys.exit("Python 3.12+ is required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("region", nargs="?")
    parser.add_argument("--check-config", action="store_true")
    parser.add_argument("--samples", help="Local JSON file of extra named [longitude, latitude] checks")
    signal.signal(signal.SIGTERM, interrupted)
    try:
        build(parser.parse_args())
    except KeyboardInterrupt:
        sys.exit("Build interrupted")
    except (OSError, ValueError, KeyError, TypeError, StopIteration, subprocess.SubprocessError) as error:
        sys.exit(f"Build blocked: {error}")


if __name__ == "__main__":
    main()
