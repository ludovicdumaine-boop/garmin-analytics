"""PNG decoding and height lookups of the terrain tiles."""
from __future__ import annotations

import math
import struct
import zlib

import pytest

from garmin_analytics_terrain.tiles import TileSource, decode_terrarium


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def _encode(height: float) -> tuple[int, int, int]:
    value = height + 32768
    return int(value // 256), int(value % 256), int((value - int(value)) * 256)


def make_tile(height_at, filters=(0,)) -> bytes:
    """A Terrarium PNG whose pixel (x, y) has height_at(x, y); rows cycle through `filters`."""
    rows, previous = [], bytes(256 * 3)
    for y in range(256):
        raw = bytearray()
        for x in range(256):
            raw += bytes(_encode(height_at(x, y)))
        kind = filters[y % len(filters)]
        if kind == 0:
            out = bytes(raw)
        elif kind == 1:  # Sub
            out = bytes((raw[i] - (raw[i - 3] if i >= 3 else 0)) & 255 for i in range(len(raw)))
        elif kind == 2:  # Up
            out = bytes((raw[i] - previous[i]) & 255 for i in range(len(raw)))
        else:
            raise AssertionError(kind)
        rows.append(bytes([kind]) + out)
        previous = bytes(raw)
    header = struct.pack(">IIBBBBB", 256, 256, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header)
            + _chunk(b"IDAT", zlib.compress(b"".join(rows))) + _chunk(b"IEND", b""))


class TestDecode:
    def test_heights_are_decoded_for_every_filter_type(self) -> None:
        png = make_tile(lambda x, y: x + y * 0.5 - 10, filters=(0, 1, 2))
        heights = decode_terrarium(png)
        assert len(heights) == 256 * 256
        for x, y in [(0, 0), (255, 0), (7, 1), (100, 2), (200, 255)]:
            assert heights[y * 256 + x] == pytest.approx(x + y * 0.5 - 10, abs=0.01)

    def test_rejects_other_files(self) -> None:
        with pytest.raises(ValueError):
            decode_terrarium(b"not a png")


ZOOM = 2
TOTAL = 2**ZOOM * 256


def _lonlat(gx: float, gy: float) -> tuple[float, float]:
    """Latitude and longitude of a point given in global pixel coordinates."""
    lon = gx / TOTAL * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * gy / TOTAL))))
    return lat, lon


class TestLookup:
    def test_height_at_a_pixel_centre(self) -> None:
        png = make_tile(lambda x, y: float(x))  # Rises one metre per pixel to the east.
        source = TileSource(lambda z, x, y: png, zoom=ZOOM)
        lat, lon = _lonlat(300.5, 300.5)  # Pixel (300, 300): column 44 of its tile.
        assert source.height(lat, lon) == pytest.approx(44.0, abs=0.01)

    def test_height_between_two_pixels_is_interpolated(self) -> None:
        png = make_tile(lambda x, y: float(x))
        source = TileSource(lambda z, x, y: png, zoom=ZOOM)
        lat, lon = _lonlat(301.0, 300.5)  # Halfway between columns 44 and 45.
        assert source.height(lat, lon) == pytest.approx(44.5, abs=0.01)

    def test_tiles_are_fetched_once(self) -> None:
        png = make_tile(lambda x, y: 10.0)
        calls = []

        def fetch(z: int, x: int, y: int) -> bytes:
            calls.append((z, x, y))
            return png

        source = TileSource(fetch, zoom=ZOOM)
        lat, lon = _lonlat(300.5, 300.5)
        for _ in range(5):
            source.height(lat, lon)
        assert len(calls) == 1

    def test_missing_tile_gives_none(self) -> None:
        source = TileSource(lambda z, x, y: None, zoom=ZOOM)
        assert source.height(*_lonlat(300.5, 300.5)) is None

    def test_points_beyond_the_map_give_none(self) -> None:
        source = TileSource(lambda z, x, y: None, zoom=ZOOM)
        assert source.height(89.0, 10.0) is None
