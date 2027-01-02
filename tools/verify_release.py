"""Verify an already published public release and stage catalog metadata."""
import argparse
from datetime import date, datetime
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from urllib.request import Request, build_opener

from build_region import (LICENSE, REPO, ROOT, configuration, directory_lock, external_work_dir,
                          load_json, output_paths, write_json)
from inspect_region import PACKAGE_LIMIT, bounds_valid, digest, require
from range_source import NoRedirect

API = f"https://api.github.com/repos/{REPO}"


def asset_url(tag):
    return f"https://github.com/{REPO}/releases/download/{tag}/{tag}.pmtiles"


def publication_time(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value),
            "Expected a valid publishedAt timestamp")
    return datetime.fromisoformat(value)


def manifest_path(root, entry):
    for key in ("parentId", "regionId"):
        require(re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", entry[key]), f"Invalid {key}")
    require(type(entry["version"]) is int and entry["version"] > 0, "Invalid package version")
    return root / "manifests/world/asia" / entry["parentId"] / entry["regionId"] / f"v{entry['version']}.json"


def validate_catalog(catalog, manifest_root=None):
    require(catalog["schemaVersion"] == 1, "Invalid catalog schema")
    groups = {group["regionId"]: group for group in catalog["groups"]}
    require(len(groups) == len(catalog["groups"]), "Duplicate catalog group")
    seen = set(groups)
    for entry in catalog["regions"]:
        region_id = entry["regionId"]
        require(region_id not in seen, f"Duplicate catalog region: {region_id}")
        seen.add(region_id)
        published = publication_time(entry.get("publishedAt"))
        snapshot = date.fromisoformat(entry["dataDate"])
        require(snapshot.isoformat() == entry["dataDate"] and snapshot <= published.date(), "Invalid dataDate")
        path = manifest_path(manifest_root or ROOT, entry)
        parent = groups[entry["parentId"]]
        bounds = [entry["bounds"][axis] for axis in ("minLon", "minLat", "maxLon", "maxLat")]
        tag = f"{region_id}-v{entry['version']}"
        require(entry["schemaVersion"] == 1 and entry["formatVersion"] == 3 and
                parent["level"] == "country" and parent["countryCode"] == entry["countryCode"] and
                type(entry["isBaseMap"]) is bool and bounds_valid(bounds) and
                all(type(entry[key]) is int for key in ("minZoom", "maxZoom", "sizeBytes")) and
                0 <= entry["minZoom"] <= entry["maxZoom"] <= 22 and
                0 < entry["sizeBytes"] <= PACKAGE_LIMIT and re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]) and
                entry["downloadUrl"] == asset_url(tag), f"Invalid catalog package: {tag}")
        if manifest_root is not None:
            require(path.is_file() and load_json(path) == entry, f"Missing or inconsistent manifest: {tag}")


def add_release(receipt, directory, published_at, catalog):
    region, archive, source = (receipt[key] for key in ("region", "archive", "source"))
    tag = receipt["tag"]
    manifest = {
        "schemaVersion": 1, "formatVersion": 3, "regionId": region["regionId"],
        "parentId": region["parentId"], "countryCode": region["countryCode"],
        "isBaseMap": False, "name": region["name"], "version": region["version"],
        "publishedAt": published_at, "dataDate": source["dataDate"],
        "sizeBytes": archive["sizeBytes"], "sha256": archive["sha256"],
        "bounds": dict(zip(("minLon", "minLat", "maxLon", "maxLat"), archive["bounds"])),
        "minZoom": archive["minZoom"], "maxZoom": archive["maxZoom"],
        "source": source["name"], "attribution": source["attribution"],
        "license": LICENSE, "downloadUrl": asset_url(tag),
    }
    previous = next((item for item in catalog["regions"] if item["regionId"] == region["regionId"]), None)
    if published_at is not None:
        publication_time(published_at)
    if previous is not None and previous != manifest:
        require(region["version"] > previous["version"] and
                (published_at is None or publication_time(published_at) >= publication_time(previous["publishedAt"])),
                "Catalog version rollback")
    path = manifest_path(directory, manifest)
    if previous != manifest:
        catalog["regions"] = [item for item in catalog["regions"] if item is not previous] + [manifest]
    path.parent.mkdir(parents=True)
    write_json(path, manifest)


def stage_candidate(receipt, directory, published_at):
    region, archive, source = (receipt[key] for key in ("region", "archive", "source"))
    tag = receipt["tag"]
    catalog = load_json(ROOT / "catalog.json")
    add_release(receipt, directory, published_at, catalog)
    write_json(directory / "catalog.json", catalog)
    if published_at is None:
        input_files = {
            name: {key: spec[key] for key in ("url", "sha256", "officialMd5", "sizeBytes", "lastModified")
                   if key in spec}
            for name, spec in source.get("inputs", {}).items()
        }
        if input_files:
            write_json(directory / "source-inventory.json", {
                "dataDate": source["dataDate"], "replicationTimestamp": source.get("replicationTimestamp"),
                "bounds": archive["bounds"],
                "minZoom": archive["minZoom"], "maxZoom": archive["maxZoom"],
                "inputs": input_files, "source": source["name"], "attribution": source["attribution"],
                "license": LICENSE,
            })
        (directory / "release-notes.md").write_text(
            f"# {region['name']} ({tag})\n\n"
            f"PMTiles v3 with gzip-compressed vector tiles, zoom {archive['minZoom']}–{archive['maxZoom']}.\n\n"
            f"Bounds (west, south, east, north) {archive['bounds']}.\n\n"
            f"OSM data snapshot {source['dataDate']}.\n\n"
            f"Size {archive['sizeBytes']} bytes. SHA-256 `{archive['sha256']}`.\n\n"
            f"{source['attribution']}\n\n"
            "The PMTiles asset contains the corresponding machine-readable derivative database under ODbL 1.0.\n\n"
            f"[Source snapshot]({source['url']}) · [Upstream data]({source['machineReadableUrl']})"
            f" · [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/)"
            " · [OpenMapTiles attribution](https://openmaptiles.org/docs/terminology/attribution/)\n\n"
            "For geographic reference only. Consult official charts for navigation.\n")


def verified_asset(release, tag, archive):
    published_at = release.get("published_at")
    require(release.get("tag_name") == tag and release.get("draft") is False and
            release.get("prerelease") is False,
            "Expected a published public release with the exact tag")
    publication_time(published_at)
    assets = [asset for asset in release["assets"] if asset["name"] == f"{tag}.pmtiles"]
    require(len(assets) == 1, "Exact release asset is missing or duplicated")
    asset = assets[0]
    require(asset.get("state") == "uploaded" and asset.get("browser_download_url") == asset_url(tag) and
            0 < archive["sizeBytes"] <= PACKAGE_LIMIT and asset.get("size") == archive["sizeBytes"] and
            asset.get("digest") == f"sha256:{archive['sha256']}", "Published asset URL, size or digest differs")
    return asset, published_at


def verify(work, region):
    tag, output, staging = output_paths(work, region)
    receipt_path = staging / "build-receipt.json"
    require(receipt_path.resolve().is_relative_to(work), "Build receipt must stay inside MAP_WORK_DIR")
    receipt = load_json(receipt_path)
    archive = receipt["archive"]
    require(receipt["tag"] == tag and receipt["region"] == region and
            bounds_valid(archive["bounds"]) and all(abs(actual - requested) <= 1e-7 + 1e-12
                for actual, requested in zip(archive["bounds"], region["bounds"])) and
            (archive["minZoom"], archive["maxZoom"]) == (region["minZoom"], region["maxZoom"]) and
            output.stat().st_size == archive["sizeBytes"] and digest(output) == archive["sha256"],
            "Local archive or region differs from the build receipt")
    request = Request(f"{API}/releases/tags/{tag}", headers={"Accept": "application/vnd.github+json",
                                                            "User-Agent": "CipuyDev-Maps release verifier"})
    with build_opener(NoRedirect()).open(request, timeout=30) as response:
        body = response.read(2 * 1024**2 + 1)
        require(len(body) <= 2 * 1024**2, "Unexpected release API response size")
        release = json.loads(body)
    asset, published = verified_asset(release, tag, archive)
    return receipt, {"tag": tag, "publishedAt": published, "asset": asset}


def stage_verified(work, region_ids):
    regions = configuration()
    require(region_ids and len(set(region_ids)) == len(region_ids), "Region IDs must be unique")
    for region_id in region_ids:
        require(region_id in regions, f"Unknown region: {region_id}")
    batch = len(region_ids) > 1
    _, _, staging = output_paths(work, regions[region_ids[0]])
    verified = work / "staging" / "verified-batch" if batch else staging / "verified"
    require(verified.parent.resolve().is_relative_to(work), "Verified staging must stay inside MAP_WORK_DIR")
    require(not verified.exists() and not verified.is_symlink(), f"Verified staging already exists: {verified}")
    catalog = load_json(ROOT / "catalog.json")
    validate_catalog(catalog, ROOT)
    receipts = []
    # Verify the full batch before making any catalog or manifest available.
    with TemporaryDirectory(prefix=".verify-", dir=verified.parent) as temp:
        candidate = Path(temp) / "verified"
        candidate.mkdir()
        for region_id in region_ids:
            receipt, release = verify(work, regions[region_id])
            publication_time(release.get("publishedAt"))
            add_release(receipt, candidate, release["publishedAt"], catalog)
            receipts.append(release)
        validate_catalog(catalog)
        write_json(candidate / "catalog.json", catalog)
        if batch:
            write_json(candidate / "release-receipts.json", receipts)
        else:
            write_json(candidate / "release-receipt.json", receipts[0])
        with directory_lock(verified.parent):
            require(not verified.exists() and not verified.is_symlink(), f"Verified staging already exists: {verified}")
            candidate.rename(verified)
    return verified


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("region", nargs="*")
    parser.add_argument("--check-catalog", action="store_true", help="Check the repository catalog and manifests offline")
    args = parser.parse_args()
    if bool(args.region) == args.check_catalog:
        parser.error("supply region IDs or --check-catalog")
    try:
        if args.check_catalog:
            catalog = load_json(ROOT / "catalog.json")
            validate_catalog(catalog, ROOT)
            print(f"Validated {len(catalog['regions'])} published catalog entries and manifests")
            return
        verified = stage_verified(external_work_dir(), args.region)
        print(f"Verified GitHub asset and staged catalog: {verified}")
    except (OSError, TypeError, ValueError, KeyError) as error:
        sys.exit(f"Verification blocked: {error}")


if __name__ == "__main__":
    main()
