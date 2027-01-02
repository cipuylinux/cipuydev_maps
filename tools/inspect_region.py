"""Bounded PMTiles v3 inspection and MVT sample summaries."""
from bisect import bisect_left
import gzip
import hashlib
import io
import json
import math
import re
import struct
from itertools import accumulate

TILE_LIMIT = 4 * 1024**2
PACKAGE_LIMIT = 1536 * 1024**2
METADATA_LIMIT = DIRECTORY_LIMIT = 2 * 1024**2
REQUIRED = {"water", "transportation", "building", "place"}


class EmptyTileError(ValueError):
    """An indexed gzip stream expands to an empty MVT."""


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def bounds_valid(bounds):
    if len(bounds) != 4 or any(type(value) not in (int, float) or not math.isfinite(value) for value in bounds):
        return False
    west, south, east, north = bounds
    return -180 <= west < east <= 180 and -85.0511288 <= south < north <= 85.0511288


def expand(data, limit, compression=2):
    if compression == 2:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            result = stream.read(limit + 1)
    else:
        result = data
    require(len(result) <= limit, "Expanded PMTiles section exceeds client limit")
    return result


def varint(data, index):
    value = 0
    for shift in range(0, 70, 7):
        require(index < len(data), "Truncated varint")
        byte = data[index]
        index += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, index
    raise ValueError("Oversized varint")


def directory(data):
    count, index = varint(data, 0)
    require(0 < count <= (len(data) - index) // 4, "Invalid directory entry count")
    columns = []
    for _ in range(4):
        column = []
        for _ in range(count):
            value, index = varint(data, index)
            column.append(value)
        columns.append(column)
    require(index == len(data), "Unexpected directory bytes")
    offset = 0
    tile_id = 0
    for delta, run, length, encoded_offset in zip(*columns):
        tile_id += delta
        offset = encoded_offset - 1 if encoded_offset else offset
        yield tile_id, run, length, offset
        offset += length


def encode_directory(entries):
    def varints(values):
        for value in values:
            while value >= 128:
                yield (value & 127) | 128
                value >>= 7
            yield value

    ids, runs, lengths, offsets = zip(*entries)
    deltas = [tile_id - previous for tile_id, previous in zip(ids, (0, *ids))]
    encoded_offsets = [offset + 1 if i == 0 or offset != offsets[i - 1] + lengths[i - 1] else 0
                       for i, offset in enumerate(offsets)]
    return b"".join(bytes(varints(values)) for values in
                    [(len(entries),), deltas, runs, lengths, encoded_offsets])


def remove_empty_tiles(path, output):
    """Drop zero-byte MVTs from a clustered Planetiler checkpoint, preserving other payloads."""
    size = path.stat().st_size
    require(127 < size <= PACKAGE_LIMIT, "Invalid checkpoint size during repack")
    with path.open("rb") as stream:
        def read(start, length):
            require(127 <= start <= start + length <= size,
                    "Invalid PMTiles section during repack")
            stream.seek(start)
            data = stream.read(length)
            require(len(data) == length, "Truncated PMTiles section during repack")
            return data

        header = bytearray(stream.read(127))
        require(header[:8] == b"PMTiles\x03" and header[96:100] == bytes((1, 2, 2, 1)),
                "Expected a clustered PMTiles v3 checkpoint with gzip directories and MVTs")
        root, root_len, meta, meta_len, leaf, leaf_len, tiles, tiles_len, original_count = struct.unpack_from(
            "<9Q", header, 8)
        require(0 < root_len <= 16384 - root and 0 < meta_len <= METADATA_LIMIT and
                tiles_len > 0, "Invalid section lengths during repack")
        end = 127
        for start, length in sorted(((root, root_len), (meta, meta_len), (leaf, leaf_len), (tiles, tiles_len))):
            require(start >= end and start + length <= size, "Overlapping or truncated section during repack")
            end = start + length
        groups = []
        contents = {}
        removed = {}
        metadata = read(meta, meta_len)
        for entry in directory(expand(read(root, root_len), DIRECTORY_LIMIT)):
            tile_id, run, length, offset = entry
            require(run or (0 < length <= DIRECTORY_LIMIT and offset + length <= leaf_len),
                    "Leaf directory exceeds its section")
            entries = [entry] if run else list(directory(expand(read(leaf + offset, length), DIRECTORY_LIMIT)))
            groups.append((not run, entries))
            for _, tile_run, tile_length, tile_offset in entries:
                require(tile_run and 0 < tile_length <= TILE_LIMIT and tile_offset + tile_length <= tiles_len,
                        "Invalid tile index during repack")
                if tile_offset in contents:
                    require(contents[tile_offset] == tile_length, "Tile offset has conflicting lengths")
                    continue
                contents[tile_offset] = tile_length
                if not expand(read(tiles + tile_offset, tile_length), TILE_LIMIT):
                    removed[tile_offset] = tile_length
        end = 0
        for offset, length in sorted(contents.items()):
            require(offset >= end, "Overlapping tile payloads during repack")
            end = offset + length
        require(removed and len(removed) < len(contents), "Repack needs both empty and nonempty tiles")
        offsets = sorted(removed)
        cumulative = list(accumulate((removed[offset] for offset in offsets), initial=0))
        roots = []
        leaves = bytearray()
        entries_count = addressed_count = 0
        for is_leaf, entries in groups:
            kept = [(tile_id, run, length, offset - cumulative[bisect_left(offsets, offset)])
                    for tile_id, run, length, offset in entries if offset not in removed]
            if not kept:
                continue
            entries_count += len(kept)
            addressed_count += sum(run for _, run, _, _ in kept)
            if is_leaf:
                compressed = gzip.compress(encode_directory(kept), mtime=0)
                roots.append((kept[0][0], 0, len(compressed), len(leaves)))
                leaves.extend(compressed)
            else:
                roots.extend(kept)
        root_data = gzip.compress(encode_directory(roots), mtime=0)
        require(127 + len(root_data) <= 16384, "Repacked root exceeds the PMTiles limit")
        meta = 127 + len(root_data)
        leaf = meta + len(metadata)
        struct.pack_into("<11Q", header, 8, 127, len(root_data), meta, len(metadata), leaf, len(leaves),
                         leaf + len(leaves), tiles_len - cumulative[-1], addressed_count, entries_count,
                         len(contents) - len(removed))
        with output.open("xb") as target:
            for section in (header, root_data, metadata, leaves):
                target.write(section)
            start = 0
            for end in (*offsets, tiles_len):
                while start < end:
                    chunk = read(tiles + start, min(end - start, 1024**2))
                    target.write(chunk)
                    start += len(chunk)
                start += removed.get(end, 0)
        return original_count - addressed_count


def inspect(path, regional=True, client_layout=True):
    size = path.stat().st_size
    require(127 < size <= PACKAGE_LIMIT, "Archive is empty, truncated or above 1.5 GiB")
    with path.open("rb") as stream:
        header = stream.read(127)
        require(header[:8] == b"PMTiles\x03", "Expected PMTiles v3")
        root, root_len, meta, meta_len, leaf, leaf_len, tiles, tiles_len = struct.unpack_from("<8Q", header, 8)
        internal, compression, tile_type, min_zoom, max_zoom = header[97:102]
        bounds = [value / 1e7 for value in struct.unpack_from("<4i", header, 102)]
        require(internal in (1, 2) and (compression, tile_type) == (2, 1), "Expected MVT/gzip")
        require(bounds_valid(bounds) and 0 <= min_zoom <= max_zoom <= 22, "Invalid header bounds or zoom")
        require(root + root_len <= 16384 and root_len > 0 and 0 < meta_len <= METADATA_LIMIT,
                "Invalid root or metadata length")
        sections = [(root, root_len), (meta, meta_len), (leaf, leaf_len), (tiles, tiles_len)]
        end = 127
        for start, length in sections if client_layout else sorted(sections):
            require(start >= end and start + length <= size, "Overlapping or truncated PMTiles section")
            end = start + length
        require(tiles_len > 0, "Empty PMTiles tile data section")

        def read(start, length):
            stream.seek(start)
            return stream.read(length)

        metadata = json.loads(expand(read(meta, meta_len), METADATA_LIMIT, internal))
        layers = [entry["id"] for entry in metadata["vector_layers"]]
        require(0 < len(layers) <= 256 and len(set(layers)) == len(layers) and
                all(re.fullmatch(r"[A-Za-z0-9_-]{1,80}", layer) for layer in layers),
                "Invalid vector layer declarations")
        require(not regional or REQUIRED <= set(layers), "Required OpenMapTiles layers are missing")

        def entries(data, allow_leaves):
            for tile_id, run, length, offset in directory(expand(data, DIRECTORY_LIMIT, internal)):
                require(0 < length <= TILE_LIMIT, "Compressed tile or directory exceeds 4 MiB")
                if run:
                    require(offset + length <= tiles_len, "Tile outside tile section")
                    yield tile_id, run, length, offset
                else:
                    require(allow_leaves and length <= DIRECTORY_LIMIT and offset + length <= leaf_len, "Invalid leaf pointer")
                    yield from entries(read(leaf + offset, length), False)

        max_compressed = max_expanded = count = 0
        zooms = set()
        for tile_id, run, length, offset in entries(read(root, root_len), True):
            payload = expand(read(tiles + offset, length), TILE_LIMIT)
            if not payload:
                raise EmptyTileError(f"Empty MVT payload at tile ID {tile_id}")
            max_compressed = max(max_compressed, length)
            max_expanded = max(max_expanded, len(payload))
            count += run
            first = ((3 * tile_id + 1).bit_length() - 1) // 2
            last = ((3 * (tile_id + run - 1) + 1).bit_length() - 1) // 2
            require(min_zoom <= first <= last <= max_zoom, "Tile outside header zoom range")
            zooms.update(range(first, last + 1))
        require(count > 0 and zooms == set(range(min_zoom, max_zoom + 1)),
                "Tile directory zoom range differs from header")
    return dict(sizeBytes=size, sha256=digest(path), bounds=bounds, minZoom=min_zoom, maxZoom=max_zoom,
                tiles=count, maxCompressedTileBytes=max_compressed,
                maxExpandedTileBytes=max_expanded, metadata=metadata)


def protobuf(data):
    data = memoryview(data)
    index = 0
    while index < len(data):
        key, index = varint(data, index)
        field, wire = divmod(key, 8)
        if wire == 0:
            value, index = varint(data, index)
        else:
            if wire == 2:
                length, index = varint(data, index)
            else:
                require(wire in (1, 5), "Unsupported protobuf wire type")
                length = 8 if wire == 1 else 4
            require(index + length <= len(data), "Truncated protobuf field")
            value = data[index:index + length]
            index += length
        yield field, value


def polygon_contains(commands, point):
    """Test a point in an MVT polygon using even-odd ring containment."""
    x = y = index = 0
    ring = []
    inside = False
    px, py = point
    while index < len(commands):
        instruction, index = varint(commands, index)
        count, opcode = divmod(instruction, 8)
        require(count and opcode in (1, 2, 7), "Invalid MVT polygon command")
        if opcode == 7:
            require(count == 1 and len(ring) >= 3, "Invalid MVT polygon ring")
            x1, y1 = ring[-1]
            for x2, y2 in ring:
                if (y1 > py) != (y2 > py) and px < x1 + (py - y1) * (x2 - x1) / (y2 - y1):
                    inside = not inside
                x1, y1 = x2, y2
            ring = []
            continue
        require(count <= (len(commands) - index) // 2, "Truncated MVT polygon coordinates")
        for _ in range(count):
            dx, index = varint(commands, index)
            dy, index = varint(commands, index)
            x += (dx >> 1) ^ -(dx & 1)
            y += (dy >> 1) ^ -(dy & 1)
            ring.append((x, y))
    require(not ring, "Unclosed MVT polygon")
    return inside


def sample_tile(payload, point=None):
    summary = {}
    for field, data in protobuf(expand(payload, TILE_LIMIT)):
        if field != 3:
            continue
        layer = list(protobuf(data))
        name = next(bytes(value).decode() for field, value in layer if field == 1)
        keys = [bytes(value).decode() for field, value in layer if field == 3]
        values = [next((bytes(v).decode() for f, v in protobuf(value) if f == 1), None)
                  for field, value in layer if field == 4]
        extent = next((value for field, value in layer if field == 5), 4096)
        classes = set()
        names = set()
        ocean_at_point = False
        geometries = {"point": 0, "line": 0, "polygon": 0}
        for field, feature in layer:
            if field != 2:
                continue
            fields = dict(protobuf(feature))
            kind = fields.get(3)
            require(kind in (1, 2, 3) and fields.get(4), f"Missing feature geometry in {name}")
            geometries[("point", "line", "polygon")[kind - 1]] += 1
            tags = fields.get(2, b"")
            index = 0
            while index < len(tags):
                key, index = varint(tags, index)
                value, index = varint(tags, index)
                if keys[key] in ("class", "subclass") and values[value]:
                    classes.add(values[value])
                if (name == "water" and kind == 3 and keys[key] == "class" and values[value] == "ocean"
                        and point is not None and not ocean_at_point):
                    ocean_at_point = polygon_contains(fields[4], (point[0] * extent, point[1] * extent))
                if keys[key] == "name" and values[value] and name in ("place", "water_name"):
                    names.add(values[value])
        summary[name] = dict(geometry={key: count for key, count in geometries.items() if count},
                             classes=sorted(classes), names=sorted(names)[:30])
        if name == "water" and point is not None:
            summary[name]["oceanAtPoint"] = ocean_at_point
    return summary


def mercator_position(lon, lat, zoom):
    size = 2**zoom
    return (lon + 180) / 360 * size, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * size


def tile_coordinates(lon, lat, zoom):
    size = 2**zoom
    x, y = mercator_position(lon, lat, zoom)
    return zoom, min(math.floor(x), size - 1), min(math.floor(y), size - 1)
