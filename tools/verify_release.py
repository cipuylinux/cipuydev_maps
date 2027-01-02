"""Verify an already published public release and stage catalog metadata."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from urllib.request import Request, build_opener

from build_region import (LICENSE, REPO, ROOT, configuration, external_work_dir,
                          load_json, output_paths, write_json)
from inspect_region import PACKAGE_LIMIT, digest, require
from range_source import NoRedirect

API = f"https://api.github.com/repos/{REPO}"


def asset_url(tag):
    return f"https://github.com/{REPO}/releases/download/{tag}/{tag}.pmtiles"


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
    if previous is not None and previous != manifest:
        require(region["version"] > previous["version"] and
                (published_at is None or published_at >= previous["publishedAt"]), "Catalog version rollback")
    if previous != manifest:
        catalog["regions"] = [item for item in catalog["regions"] if item is not previous] + [manifest]
    path = directory / "manifests/world/asia" / region["parentId"] / region["regionId"] / f"v{region['version']}.json"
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
            "The PMTiles asset is a machine-readable vector database distributed under ODbL 1.0.\n\n"
            f"[Source snapshot]({source['url']}) · [Corresponding upstream database]({source['machineReadableUrl']})"
            f" · [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/)"
            " · [OpenMapTiles attribution](https://openmaptiles.org/docs/terminology/attribution/)\n\n"
            "For geographic reference only. Consult official charts for navigation.\n")


def verified_asset(release, tag, archive):
    published_at = release.get("published_at") or ""
    require(release.get("tag_name") == tag and release.get("draft") is False and
            release.get("prerelease") is False and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", published_at),
            "Expected a published public release with the exact tag")
    datetime.fromisoformat(published_at)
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
    require(all(item.get("publishedAt") for item in catalog["regions"]), "Baseline contains unpublished entries")
    receipts = []
    # Verify the full batch before making any catalog or manifest available.
    with TemporaryDirectory(prefix=".verify-", dir=verified.parent) as temp:
        candidate = Path(temp) / "verified"
        candidate.mkdir()
        for region_id in region_ids:
            receipt, release = verify(work, regions[region_id])
            add_release(receipt, candidate, release["publishedAt"], catalog)
            receipts.append(release)
        write_json(candidate / "catalog.json", catalog)
        if batch:
            write_json(candidate / "release-receipts.json", receipts)
        else:
            write_json(candidate / "release-receipt.json", receipts[0])
        candidate.rename(verified)
    return verified


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("region", nargs="+")
    args = parser.parse_args()
    try:
        verified = stage_verified(external_work_dir(), args.region)
        print(f"Verified GitHub asset and staged catalog: {verified}")
    except (OSError, TypeError, ValueError, KeyError) as error:
        sys.exit(f"Verification blocked: {error}")


if __name__ == "__main__":
    main()
