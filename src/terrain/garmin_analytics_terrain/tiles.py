"""Terrain heights from Terrarium tiles (Mapzen Terrain Tiles, public on AWS Open Data).

A tile is a 256 x 256 PNG whose pixels encode the height in metres as
(red * 256 + green + blue / 256) - 32768. The tiles use the web-mercator grid.
Heights between pixels are interpolated bilinearly.
"""

from __future__ import annotations

import math
import struct
import zlib
from array import array
from collections import OrderedDict
from collections.abc import Callable

TILE_SIZE = 256
TILE_BUCKET = "elevation-tiles-prod"
TILE_KEY = "terrarium/{z}/{x}/{y}.png"

# Fetches a tile's PNG bytes, or None if the tile does not exist.
TileFetcher = Callable[[int, int, int], bytes | None]


def decode_terrarium(png: bytes) -> array:
    """Heights in metres of one tile, row by row (256 * 256 values).

    Supports what the tiles use: 8-bit RGB or RGBA, not interlaced.
    """
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG file")
    position, compressed, header = 8, bytearray(), None
    while position < len(png):
        (length,) = struct.unpack(">I", png[position:position + 4])
        kind = png[position + 4:position + 8]
        body = png[position + 8:position + 8 + length]
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            compressed += body
        position += 12 + length
    if header is None:
        raise ValueError("PNG has no header")
    width, height, depth, color_type, _, _, interlace = header
    if depth != 8 or color_type not in (2, 6) or interlace != 0:
        raise ValueError(f"unsupported PNG layout {header}")
    if (width, height) != (TILE_SIZE, TILE_SIZE):
        raise ValueError(f"unexpected tile size {width}x{height}")

    bpp = 3 if color_type == 2 else 4
    stride = width * bpp
    raw = zlib.decompress(bytes(compressed))
    previous = bytearray(stride)
    heights = array("f")
    for row in range(height):
        start = row * (stride + 1)
        filter_type = raw[start]
        line = bytearray(raw[start + 1:start + 1 + stride])
        if filter_type == 1:
            for x in range(bpp, stride):
                line[x] = (line[x] + line[x - bpp]) & 255
        elif filter_type == 2:
            for x in range(stride):
                line[x] = (line[x] + previous[x]) & 255
        elif filter_type == 3:
            for x in range(stride):
                left = line[x - bpp] if x >= bpp else 0
                line[x] = (line[x] + ((left + previous[x]) >> 1)) & 255
        elif filter_type == 4:
            for x in range(stride):
                left = line[x - bpp] if x >= bpp else 0
                up = previous[x]
                up_left = previous[x - bpp] if x >= bpp else 0
                estimate = left + up - up_left
                d_left, d_up, d_up_left = abs(estimate - left), abs(estimate - up), abs(estimate - up_left)
                if d_left <= d_up and d_left <= d_up_left:
                    predictor = left
                elif d_up <= d_up_left:
                    predictor = up
                else:
                    predictor = up_left
                line[x] = (line[x] + predictor) & 255
        elif filter_type != 0:
            raise ValueError(f"bad PNG filter {filter_type}")
        heights.extend(
            line[x] * 256 + line[x + 1] + line[x + 2] / 256 - 32768 for x in range(0, stride, bpp)
        )
        previous = line
    return heights


class TileSource:
    """Looks up terrain heights, keeping recently used tiles in memory."""

    def __init__(self, fetch: TileFetcher, zoom: int = 14, max_tiles: int = 300) -> None:
        self._fetch = fetch
        self.zoom = zoom
        self._zoom = zoom
        self._max_tiles = max_tiles
        self._tiles: OrderedDict[tuple[int, int], array | None] = OrderedDict()
        self.fetched = 0

    def _tile(self, x: int, y: int) -> array | None:
        key = (x, y)
        if key in self._tiles:
            self._tiles.move_to_end(key)
            return self._tiles[key]
        png = self._fetch(self._zoom, x, y)
        self.fetched += 1
        tile = decode_terrarium(png) if png is not None else None
        self._tiles[key] = tile
        if len(self._tiles) > self._max_tiles:
            self._tiles.popitem(last=False)
        return tile

    def _pixel(self, gx: int, gy: int) -> float | None:
        size = 2 ** self._zoom
        gy = min(max(gy, 0), size * TILE_SIZE - 1)
        tile = self._tile((gx // TILE_SIZE) % size, gy // TILE_SIZE)
        if tile is None:
            return None
        return tile[(gy % TILE_SIZE) * TILE_SIZE + gx % TILE_SIZE]

    def height(self, lat: float, lon: float) -> float | None:
        """Terrain height in metres at a point, or None if it cannot be determined."""
        if not (-85.0 < lat < 85.0) or not (-180.0 <= lon <= 180.0):
            return None
        total = 2 ** self._zoom * TILE_SIZE
        x = (lon + 180.0) / 360.0 * total - 0.5
        lat_rad = math.radians(lat)
        y = (1 - math.log(math.tan(lat_rad) + 1 / math.cos(lat_rad)) / math.pi) / 2 * total - 0.5
        x0, y0 = math.floor(x), math.floor(y)
        fx, fy = x - x0, y - y0
        corners = (
            self._pixel(x0, y0), self._pixel(x0 + 1, y0),
            self._pixel(x0, y0 + 1), self._pixel(x0 + 1, y0 + 1),
        )
        if any(c is None for c in corners):
            return None
        h00, h10, h01, h11 = corners
        return (h00 * (1 - fx) + h10 * fx) * (1 - fy) + (h01 * (1 - fx) + h11 * fx) * fy  # type: ignore[operator]


def s3_fetcher() -> TileFetcher:
    """Reads tiles from the public Open Data bucket without credentials."""
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config
    from botocore.exceptions import ClientError

    client = boto3.client(
        "s3", region_name="us-east-1",
        config=Config(signature_version=UNSIGNED, retries={"max_attempts": 5, "mode": "standard"}),
    )

    def fetch(z: int, x: int, y: int) -> bytes | None:
        try:
            response = client.get_object(Bucket=TILE_BUCKET, Key=TILE_KEY.format(z=z, x=x, y=y))
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("NoSuchKey", "404"):
                return None
            raise
        return bytes(response["Body"].read())

    return fetch
