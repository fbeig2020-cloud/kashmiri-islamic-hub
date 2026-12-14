"""Convert a thumbnail SVG into a PNG that YouTube can use.

YouTube does not accept SVG files for a thumbnail. This turns the SVG
our thumbnail pipeline already made (src.thumbnails -- unchanged by this
file) into a PNG of the exact same size, without touching the SVG
itself in any way. The SVG stays exactly as the thumbnail pipeline left
it; this only ever reads it.

Uses svglib + reportlab (installed as "svglib[bitmaps]", which pulls in
reportlab's renderPM bitmap backend) to parse the SVG and draw it to a
PNG. No other new library.

Our thumbnails are simple on purpose -- rectangles, polygons and plain
text, see src.thumbnails.generator -- well within what svglib supports,
so the PNG should look like the SVG. Even so, every conversion is
checked before the PNG is kept:
  - the PNG must come out at exactly the thumbnail's width x height
    (1280x720), pixel for pixel
  - the PNG must be under MAX_PNG_BYTES (2 MB)
If either check fails, this raises ThumbnailConversionError and does NOT
leave a PNG file behind. Nothing that calls this should ever upload a
PNG this function did not hand back successfully.

A technical note on the dpi: svglib/reportlab think in points, not
pixels, and by default treat 1 SVG unit as 1 point, which renderPM then
draws at 0.75 pixels per point (the standard 96-dpi px-to-pt ratio).
Left alone, a 1280x720 SVG would come out as a 960x540 PNG. Rendering at
dpi=96 instead undoes that conversion, so the PNG comes out at the SVG's
own pixel size exactly.

A thumbnail marked NEEDS_REDESIGN is refused by convert_thumbnail(): a
thumbnail a human already sent back must not be turned into a PNG and
treated as good enough to use anyway. Whatever calls this should always
pass the THUMBNAIL'S CURRENT status, read fresh, not one cached from
earlier -- a thumbnail can be sent back for redesign at any time.
"""

import os
from pathlib import Path

from PIL import Image
from reportlab.graphics import renderPM
from svglib.svglib import svg2rlg

from src.thumbnails.model import HEIGHT, WIDTH, Thumbnail, ThumbnailStatus

RENDER_DPI = 96
MAX_PNG_BYTES = 2 * 1024 * 1024  # 2 MB


class ThumbnailConversionError(Exception):
    """The SVG could not be converted to a usable PNG. The message says
    which check failed. No PNG file is left behind when this is raised."""


def _remove_if_exists(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def convert_svg_to_png(svg_path, png_path, width: int = WIDTH, height: int = HEIGHT) -> Path:
    """Render the SVG file at svg_path to a PNG at png_path.

    Raises ThumbnailConversionError if:
      - svg_path does not exist, or cannot be parsed as SVG
      - the rendered image is not exactly width x height pixels
      - the rendered PNG is MAX_PNG_BYTES or larger

    png_path is only written once every check has passed; a failed
    conversion never leaves a partial or wrong PNG in its place.
    Returns png_path on success.
    """
    svg_path = Path(svg_path)
    png_path = Path(png_path)

    if not svg_path.exists():
        raise ThumbnailConversionError(f"SVG file {svg_path} does not exist")

    try:
        drawing = svg2rlg(str(svg_path))
    except Exception as err:  # svglib/reportlab raise a variety of exception types
        raise ThumbnailConversionError(f"Could not parse SVG {svg_path}: {err}") from err

    if drawing is None:
        raise ThumbnailConversionError(f"svglib could not read any drawing from {svg_path}")

    png_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = png_path.with_name(png_path.name + ".tmp")

    try:
        renderPM.drawToFile(drawing, str(tmp_path), fmt="PNG", dpi=RENDER_DPI)
    except Exception as err:
        _remove_if_exists(tmp_path)
        raise ThumbnailConversionError(f"Could not render {svg_path} to a PNG: {err}") from err

    try:
        with Image.open(tmp_path) as img:
            actual_size = img.size
    except Exception as err:
        _remove_if_exists(tmp_path)
        raise ThumbnailConversionError(
            f"The PNG rendered from {svg_path} could not be read back: {err}") from err

    if actual_size != (width, height):
        _remove_if_exists(tmp_path)
        raise ThumbnailConversionError(
            f"The PNG rendered from {svg_path} is {actual_size[0]}x{actual_size[1]}, "
            f"expected {width}x{height}")

    size_bytes = tmp_path.stat().st_size
    if size_bytes >= MAX_PNG_BYTES:
        _remove_if_exists(tmp_path)
        raise ThumbnailConversionError(
            f"The PNG rendered from {svg_path} is {size_bytes} bytes, at or over "
            f"the {MAX_PNG_BYTES} byte limit")

    os.replace(tmp_path, png_path)
    return png_path


def convert_thumbnail(thumbnail: Thumbnail, png_dir=None) -> Path:
    """Convert one Thumbnail's SVG to a PNG, named after the thumbnail id.

    png_dir     where to put the PNG; defaults to next to the SVG file
                (same folder as thumbnail.svg_path), same base name.

    Raises ThumbnailConversionError if thumbnail.status is
    ThumbnailStatus.NEEDS_REDESIGN, if thumbnail.svg_path is empty, or
    for any reason convert_svg_to_png() raises it.
    """
    if thumbnail.status == ThumbnailStatus.NEEDS_REDESIGN:
        raise ThumbnailConversionError(
            f"Thumbnail {thumbnail.id!r} is marked needs_redesign; refusing to convert it")
    if not thumbnail.svg_path:
        raise ThumbnailConversionError(
            f"Thumbnail {thumbnail.id!r} has no svg_path saved yet; nothing to convert")

    svg_path = Path(thumbnail.svg_path)
    png_path = Path(png_dir) / f"{thumbnail.id}.png" if png_dir is not None else svg_path.with_suffix(".png")
    return convert_svg_to_png(svg_path, png_path, width=thumbnail.width, height=thumbnail.height)
