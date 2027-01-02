from copy import deepcopy
import errno
import gzip
import io
import json
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import build_region
from inspect_region import (EmptyTileError, TILE_LIMIT, directory, encode_directory, expand,
                            inspect, polygon_contains, remove_empty_tiles, sample_tile)
from range_source import range_source
from verify_release import add_release, asset_url, stage_candidate, stage_verified, validate_catalog, verified_asset


class PipelineTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        mock_env = patch.dict(os.environ, {"MAP_WORK_DIR": temp.name})
        mock_env.start()
        self.addCleanup(mock_env.stop)

    def test_configuration_and_invalid_region(self):
        regions = build_region.configuration()
        self.assertEqual(len(regions), 7)
        with self.assertRaisesRegex(ValueError, "Unknown region"):
            build_region.build(SimpleNamespace(region="../bad", check_config=False, samples=None))

    def test_default_workspace_from_another_directory(self):
        env = {key: value for key, value in os.environ.items() if key != "MAP_WORK_DIR"}
        result = subprocess.run(
            [sys.executable, "-B", "-c", "from build_region import external_work_dir; print(external_work_dir())"],
            cwd=self.work, env={**env, "PYTHONPATH": str(build_region.ROOT / "tools")},
            check=True, capture_output=True, text=True,
        )
        self.assertEqual(Path(result.stdout.strip()), build_region.ROOT / "data")

    def test_workspace_override_containment(self):
        self.assertEqual(build_region.external_work_dir(), self.work.resolve())
        self.work.joinpath("repo-link").symlink_to(build_region.ROOT / "tools")
        for path in (build_region.DEFAULT_WORK_DIR, build_region.ROOT, build_region.ROOT.parent,
                     build_region.ROOT / "tools", build_region.DEFAULT_WORK_DIR / "source",
                     self.work / "repo-link"):
            with self.subTest(path=path), patch.dict(os.environ, {"MAP_WORK_DIR": str(path)}):
                if path == build_region.DEFAULT_WORK_DIR:
                    self.assertEqual(build_region.external_work_dir(), path)
                else:
                    with self.assertRaisesRegex(ValueError, "separate external directory"):
                        build_region.external_work_dir()

    def test_output_and_staging_reject_symlink_escape(self):
        region = build_region.configuration()["sumatra"]
        for name in ("output", "staging"):
            with self.subTest(name=name):
                link = self.work / name
                link.symlink_to(build_region.ROOT / "docs")
                with self.assertRaisesRegex(ValueError, "inside MAP_WORK_DIR"):
                    build_region.output_paths(self.work, region)
                link.unlink()

    def test_checked_input_rejects_nonrelative_paths_and_symlink_escape(self):
        target = self.work / "input"
        target.touch()
        outside = build_region.ROOT / "README.md"
        link = self.work / "link"
        link.symlink_to(outside)
        for path in (str(target), "folder/../input", "link"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                build_region.checked_input({"path": path}, self.work)

    def test_invalid_sample_is_rejected_before_build(self):
        points = self.work / "points.json"
        points.write_text('{"bad":[true,-5]}')
        with self.assertRaisesRegex(ValueError, "Invalid sample point"):
            build_region.build(SimpleNamespace(region="jawa", check_config=False, samples=points))

    def test_missing_tool(self):
        with patch.dict(os.environ, {"PMTILES_BIN": str(self.work / "missing")}):
            with self.assertRaisesRegex(ValueError, "CLI is missing"):
                build_region.build(SimpleNamespace(region="jawa", check_config=False, samples=None))

    def test_existing_output_is_preserved(self):
        path = self.work / "output/jawa-v1.pmtiles"
        path.parent.mkdir()
        path.write_bytes(b"existing")
        with self.assertRaisesRegex(ValueError, "Output collision"):
            build_region.build(SimpleNamespace(region="jawa", check_config=False, samples=None))
        self.assertEqual(path.read_bytes(), b"existing")

    def test_interrupted_build_cleans_stage(self):
        descriptor = self.work / "upstream.json"
        descriptor.write_text("{}")
        with (patch.object(build_region, "source_config", return_value={"mode": "local-pmtiles"}),
              patch.object(build_region, "pmtiles_tool", return_value="pmtiles"),
              patch.object(build_region, "run", return_value=b"pmtiles 1.31.2"),
              patch.object(build_region, "extract", side_effect=KeyboardInterrupt)):
            with self.assertRaises(KeyboardInterrupt):
                build_region.build(SimpleNamespace(region="jawa", check_config=False, samples=None))
        self.assertEqual(list((self.work / "output").iterdir()), [])
        self.assertEqual(list((self.work / "staging").iterdir()), [])

    def test_build_promotion_rolls_back_archive_after_rename_failure(self):
        (self.work / "upstream.json").write_text("{}")
        region = build_region.configuration()["jawa"]
        info = {"bounds": region["bounds"], "minZoom": 0, "maxZoom": 14, "sha256": "a" * 64,
                "metadata": {"vector_layers": []}}
        source = self.release_receipt(region)["source"] | {"mode": "local-pmtiles"}

        def extract(_pmtiles, _source, _region, archive, _stage, _work):
            archive.write_bytes(b"test archive")
            return {}

        header = json.dumps({"bounds": region["bounds"], "center": [110, -6, 7]}).encode()
        with (patch.object(build_region, "source_config", return_value=source),
              patch.object(build_region, "pmtiles_tool", return_value="pmtiles"),
              patch.object(build_region, "run", return_value=header),
              patch.object(build_region, "extract", side_effect=extract),
              patch.object(build_region, "inspect", return_value=info),
              patch.object(build_region, "samples", return_value={}),
              patch("verify_release.stage_candidate"),
              patch.object(Path, "rename", side_effect=OSError(errno.ENOSPC, "disk full")),
              self.assertRaisesRegex(OSError, "disk full")):
            build_region.build(SimpleNamespace(region="jawa", check_config=False, samples=None))
        self.assertEqual(list((self.work / "output").iterdir()), [])
        self.assertEqual(list((self.work / "staging").iterdir()), [])

    def test_runner_handles_signal(self):
        command = [sys.executable, "-c", "import os, signal; os.kill(os.getppid(), signal.SIGTERM)"]
        previous = signal.signal(signal.SIGTERM, build_region.interrupted)
        try:
            with self.assertRaises(KeyboardInterrupt):
                build_region.run(command, self.work)
        finally:
            signal.signal(signal.SIGTERM, previous)

    def test_corrupted_archive_and_size_limit(self):
        path = self.work / "broken.pmtiles"
        path.write_bytes(b"x" * 200)
        with self.assertRaisesRegex(ValueError, "PMTiles v3"):
            inspect(path)
        with self.assertRaisesRegex(ValueError, "Expanded"):
            expand(gzip.compress(b"x" * (TILE_LIMIT + 1)), TILE_LIMIT)
        with self.assertRaisesRegex(ValueError, "Truncated protobuf"):
            sample_tile(gzip.compress(b"\x1a\x09x"))

    def test_mvt_ocean_polygon_preserves_a_land_hole(self):
        # Exterior [0,0]–[10,10], followed by the interior [3,3]–[7,7].
        geometry = bytes([9, 0, 0, 26, 20, 0, 0, 20, 19, 0, 15,
                          9, 6, 13, 26, 0, 8, 8, 0, 0, 7, 15])
        self.assertTrue(polygon_contains(geometry, (2, 2)))
        self.assertFalse(polygon_contains(geometry, (5, 5)))
        self.assertFalse(polygon_contains(geometry, (11, 5)))

    def test_repack_drops_empty_run_and_preserves_shared_payloads(self):
        raw, packed = (self.work / name for name in ("raw.pmtiles", "packed.pmtiles"))
        first, empty, last = (gzip.compress(data) for data in (b"first", b"", b"last"))
        tile_data = first + empty + last
        leaf = gzip.compress(encode_directory([(0, 1, len(first), 0),
                                                (1, 2, len(empty), len(first)),
                                                (3, 1, len(last), len(first) + len(empty)),
                                                (4, 1, len(first), 0)]))
        root = gzip.compress(encode_directory([(0, 0, len(leaf), 0)]))
        metadata = gzip.compress(b'{"vector_layers":[{"id":"water"}]}')
        tile_offset = 127 + len(root)
        meta_offset = tile_offset + len(tile_data)
        header = bytearray(127)
        header[:8] = b"PMTiles\x03"
        struct.pack_into("<11Q", header, 8, 127, len(root), meta_offset, len(metadata),
                         meta_offset + len(metadata), len(leaf), tile_offset, len(tile_data), 5, 4, 3)
        header[96:102] = bytes((1, 2, 2, 1, 0, 1))
        struct.pack_into("<4i", header, 102, -10000000, -10000000, 10000000, 10000000)
        raw.write_bytes(header + root + tile_data + metadata + leaf)
        with self.assertRaises(EmptyTileError):
            inspect(raw, regional=False, client_layout=False)
        self.assertEqual(remove_empty_tiles(raw, packed), 2)
        self.assertEqual(inspect(packed, regional=False)["tiles"], 3)
        data = packed.read_bytes()
        leaf_offset, leaf_len, tile_offset, _ = struct.unpack_from("<4Q", data, 40)
        self.assertEqual(list(directory(gzip.decompress(data[leaf_offset:leaf_offset + leaf_len]))),
                         [(0, 1, len(first), 0), (3, 1, len(last), len(first)), (4, 1, len(first), 0)])
        self.assertEqual(data[tile_offset:], first + last)

    def release_receipt(self, region):
        return {
            "tag": f"{region['regionId']}-v{region['version']}", "region": region,
            "archive": {"sizeBytes": 800, "sha256": "a" * 64, "bounds": [94.5, -6.5, 109.25, 7.5],
                        "minZoom": 0, "maxZoom": 14},
            "source": {"dataDate": "2026-12-21", "name": "Test source", "attribution": "Test credits",
                       "url": "https://example.org/input", "machineReadableUrl": "https://example.org/database"},
        }

    def test_catalog_keeps_baseline_and_hierarchy(self):
        public = build_region.load_json(build_region.ROOT / "catalog.json")
        baseline = {**public, "regions": [entry for entry in public["regions"]
                                        if entry["regionId"] in {"indonesia-base", "jawa", "sumatra"}]}
        receipt = self.release_receipt(build_region.configuration()["kalimantan"])
        with patch("verify_release.load_json", side_effect=lambda _: deepcopy(baseline)):
            stage_candidate(receipt, self.work, published_at=None)
        candidate = json.loads((self.work / "catalog.json").read_text())
        self.assertEqual(candidate["groups"], baseline["groups"])
        self.assertEqual(baseline["regions"], candidate["regions"][:-1])
        self.assertIsNone(candidate["regions"][-1]["publishedAt"])
        self.assertEqual(public, build_region.load_json(build_region.ROOT / "catalog.json"))

    def test_verified_batch_is_cumulative_and_atomic(self):
        public = build_region.load_json(build_region.ROOT / "catalog.json")
        baseline = {**public, "regions": [entry for entry in public["regions"]
                                        if entry["regionId"] in {"indonesia-base", "jawa", "sumatra"}]}
        batch = ["kalimantan", "bali-nusra", "sulawesi", "maluku", "papua"]
        published = "2027-01-02T03:58:13Z"
        (self.work / "staging").mkdir()

        def verify(work, region):
            receipt = self.release_receipt(region)
            return receipt, {"tag": receipt["tag"], "publishedAt": published}

        def load(path):
            return deepcopy(baseline) if path.name == "catalog.json" else build_region.load_json(path)

        with (patch("verify_release.load_json", side_effect=load),
              patch("verify_release.verify", side_effect=[
                  verify(self.work, build_region.configuration()[batch[0]]), ValueError("digest mismatch")
              ])):
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                stage_verified(self.work, batch)
        self.assertEqual(list((self.work / "staging").iterdir()), [])
        with (patch("verify_release.load_json", side_effect=load),
              patch("verify_release.verify", side_effect=verify) as verifier):
            output = stage_verified(self.work, batch)
        self.assertEqual(verifier.call_count, 5)
        catalog = build_region.load_json(output / "catalog.json")
        self.assertEqual(catalog["groups"], baseline["groups"])
        self.assertEqual(catalog["regions"][:3], baseline["regions"])
        self.assertEqual([item["regionId"] for item in catalog["regions"][3:]], batch)
        for item in catalog["regions"][3:]:
            manifest = output / "manifests/world/asia/indonesia" / item["regionId"] / "v1.json"
            self.assertEqual(build_region.load_json(manifest), item)
            self.assertEqual(item["publishedAt"], published)
        self.assertEqual(build_region.load_json(build_region.ROOT / "catalog.json"), public)

    def test_catalog_rejects_invalid_publication_and_duplicates(self):
        catalog = build_region.load_json(build_region.ROOT / "catalog.json")
        validate_catalog(catalog, build_region.ROOT)
        for value in (None, "", "2027-02-30T03:58:13Z", "2027-01-02"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                invalid = deepcopy(catalog)
                invalid["regions"][0]["publishedAt"] = value
                validate_catalog(invalid)
        catalog["regions"].append(catalog["regions"][0])
        with self.assertRaisesRegex(ValueError, "Duplicate catalog region"):
            validate_catalog(catalog)

    def test_catalog_rejects_lower_version_and_same_version_replacement(self):
        baseline = build_region.load_json(build_region.ROOT / "catalog.json")
        receipt = self.release_receipt(build_region.configuration()["jawa"])
        for version in (1, 2):
            catalog = deepcopy(baseline)
            entry = next(entry for entry in catalog["regions"] if entry["regionId"] == "jawa")
            entry["version"] = version
            with self.subTest(version=version), self.assertRaisesRegex(ValueError, "version rollback"):
                add_release(receipt, self.work, "2027-01-02T00:00:00Z", catalog)
        self.assertEqual(list(self.work.iterdir()), [])

    def test_verified_single_and_batch_reject_null_publication(self):
        staging = self.work / "staging"
        (staging / "jawa-v1").mkdir(parents=True)
        regions = build_region.configuration()
        baseline = build_region.load_json(build_region.ROOT / "catalog.json")
        jawa = next(entry for entry in baseline["regions"] if entry["regionId"] == "jawa")
        receipt = self.release_receipt(regions["jawa"])
        receipt["source"].update(dataDate=jawa["dataDate"], name=jawa["source"], attribution=jawa["attribution"])
        receipt["archive"].update(sizeBytes=jawa["sizeBytes"], sha256=jawa["sha256"],
                                  bounds=regions["jawa"]["bounds"])
        good = (receipt, {"publishedAt": jawa["publishedAt"]})
        for keys in (["jawa"], ["jawa", "sumatra"]):
            bad = (self.release_receipt(regions[keys[-1]]), {"publishedAt": None})
            with (self.subTest(keys=keys),
                  patch("verify_release.verify", side_effect=[good, bad] if len(keys) > 1 else [bad]),
                  self.assertRaisesRegex(ValueError, "publishedAt")):
                stage_verified(self.work, keys)
            self.assertEqual(list(staging.iterdir()), [staging / "jawa-v1"])
            self.assertEqual(list((staging / "jawa-v1").iterdir()), [])
        with patch("verify_release.verify", return_value=good):
            output = stage_verified(self.work, ["jawa"])
        self.assertEqual(build_region.load_json(output / "catalog.json"), baseline)

    def test_public_asset_must_match(self):
        archive = {"sizeBytes": 800, "sha256": "a" * 64}
        tag = "jawa-v1"
        asset = {"name": f"{tag}.pmtiles", "state": "uploaded", "browser_download_url": asset_url(tag),
                 "size": 800, "digest": f"sha256:{archive['sha256']}"}
        release = {"tag_name": tag, "draft": False, "prerelease": False, "assets": [asset],
                   "published_at": "2027-01-01T03:58:13Z"}
        self.assertEqual(verified_asset(release, tag, archive)[0], asset)
        for invalid in ({"size": 801}, {"digest": None}, {"browser_download_url": "https://example.org"}):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "differs"):
                verified_asset({**release, "assets": [{**asset, **invalid}]}, tag, archive)
        with self.assertRaisesRegex(ValueError, "published public"):
            verified_asset({**release, "draft": True}, tag, archive)


class RangeTests(unittest.TestCase):
    def test_range_budget_and_no_whole_object_request(self):
        etag = '"pinned"'
        size = 18000
        requests = []

        def fake_open(request, timeout):
            requests.append(request)
            interval = request.headers.get("Range")
            if not interval:
                response = io.BytesIO()
                response.status = 200
                response.headers = {"ETag": etag, "Content-Length": str(size)}
                return response
            start, end = map(int, interval[6:].split("-"))
            length = end - start + 1
            response = io.BytesIO((b"PMTiles\x03" + b"x" * size)[start:start + length])
            response.status = 206
            response.headers = {"ETag": etag, "Content-Length": str(length),
                                "Content-Range": f"bytes {start}-{end}/{size}"}
            return response

        opener = SimpleNamespace(open=fake_open)
        with patch("range_source.build_opener", return_value=opener):
            with range_source("https://example.org/pinned.pmtiles", etag, 16385) as (url, stats):
                with urlopen(Request(url, headers={"Range": "bytes=16384-16384"}), timeout=2) as result:
                    self.assertEqual(result.read(), b"x")
                for interval, error in [("bytes=0-17999", 416), ("bytes=" + "9" * 30 + "-1", 416),
                                        ("bytes=16385-16385", 502)]:
                    with self.subTest(interval=interval), self.assertRaises(HTTPError) as raised:
                        urlopen(Request(url, headers={"Range": interval}), timeout=2)
                    self.assertEqual(raised.exception.code, error)
                self.assertEqual(stats["reservedRangeBytes"], 16385)
        self.assertEqual(len(requests), 3)
        self.assertEqual(requests[-1].headers["If-match"], etag)
