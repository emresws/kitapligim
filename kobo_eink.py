"""Kobo Clara BW (1072x1448) E-Ink cover optimizer, pure-Python EPUB cover embedder, and kepubify runner."""
import base64
import hashlib
import io
import os
import posixpath
import re
import secrets
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import quote, unquote
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image, ImageFilter, ImageOps

TARGET_W, TARGET_H = 1072, 1448  # Kobo Clara BW native resolution
THUMB_W, THUMB_H = 320, 432      # Grid thumbnail matching 1072:1448 ratio

COVER_STYLES = {
    'aydinlik_detay': 'Aydınlık Detay',
    'koyu_dengeli': 'Koyu Dengeli',
    'acik_zemin': 'Açık Zemin',
    'raw': 'Orijinal (İşlemsiz)',
}

OPF_NS = 'http://www.idpf.org/2007/opf'
DC_NS = 'http://purl.org/dc/elements/1.1/'
CONTAINER_NS = 'urn:oasis:names:tc:opendocument:xmlns:container'


def fit_to_kobo_rgb(img: Image.Image, target_w: int = TARGET_W, target_h: int = TARGET_H) -> Image.Image:
    """Scale cover to fit target_w x target_h without distortion, padding sides with median border color."""
    w, h = img.size
    arr = np.array(img)
    strip = max(4, w // 40)
    border_samples = np.concatenate([
        arr[h // 4 : max(h // 4 + 1, 3 * h // 4), :strip].reshape(-1, 3),
        arr[h // 4 : max(h // 4 + 1, 3 * h // 4), -strip:].reshape(-1, 3),
    ], axis=0)
    bg_color = tuple(int(c) for c in np.median(border_samples, axis=0))

    scale = min(target_w / w, target_h / h)
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

    canvas = Image.new('RGB', (target_w, target_h), bg_color)
    offset_x = (target_w - new_w) // 2
    offset_y = (target_h - new_h) // 2
    canvas.paste(resized, (offset_x, offset_y))
    return canvas


def quantize_eink_16(gray_img: Image.Image, dither: bool = True) -> Image.Image:
    """Quantize grayscale image to 16-level E-Ink Carta grayscale palette."""
    levels = [int(round(i * 255 / 15)) for i in range(16)]
    pal_img = Image.new('P', (1, 1))
    palette = []
    for lv in levels:
        palette.extend([lv, lv, lv])
    palette.extend([0] * (768 - len(palette)))
    pal_img.putpalette(palette)

    rgb = gray_img.convert('RGB')
    dither_mode = Image.Dither.FLOYDSTEINBERG if dither else Image.Dither.NONE
    return rgb.quantize(palette=pal_img, dither=dither_mode).convert('L')


def enhance_local_contrast(gray_arr: np.ndarray, radius: float = 16.0, strength: float = 0.36) -> np.ndarray:
    pil_g = Image.fromarray(np.clip(gray_arr, 0, 255).astype(np.uint8), mode='L')
    blurred = np.array(pil_g.filter(ImageFilter.GaussianBlur(radius=radius)), dtype=np.float32)
    return np.clip(gray_arr + strength * (gray_arr - blurred), 0, 255)


def adaptive_eink_luminance(arr: np.ndarray, shadow_lift: float = 1.40) -> np.ndarray:
    """Perceptual E-Ink luminance converter preserving whites while lifting dark warm midtones."""
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    lum = 0.40 * r + 0.46 * g + 0.14 * b

    warmth = np.clip(np.maximum(r, 0.5 * r + 0.5 * g) - b, 0.0, 200.0)
    mid_weight = np.clip(1.0 - (lum / 220.0) ** 2, 0.0, 1.0)
    gray = lum + 0.28 * warmth * mid_weight

    p_low, p_high = np.percentile(gray, [0.5, 99.6])
    if p_high - p_low > 20:
        gray = (gray - p_low) / (p_high - p_low) * 255.0
    gray = np.clip(gray, 0, 255)

    norm = gray / 255.0
    lifted = np.power(norm, 1.0 / shadow_lift)
    anchored = np.where(lifted < 0.16, lifted * (lifted / 0.16) ** 0.50, lifted)
    return np.clip(anchored * 255.0, 0, 255)


def process_cover(
    img: Image.Image,
    style: str = 'aydinlik_detay',
    target_w: int = TARGET_W,
    target_h: int = TARGET_H,
) -> Image.Image:
    """Process a book cover for Kobo Clara BW E-Ink display."""
    rgb_img = ImageOps.exif_transpose(img).convert('RGB')
    canvas = fit_to_kobo_rgb(rgb_img, target_w=target_w, target_h=target_h)
    if style == 'raw':
        return canvas

    arr = np.array(canvas, dtype=np.float32)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    blur_radius = max(4.0, 16.0 * (target_w / TARGET_W))

    if style == 'aydinlik_detay':
        base = adaptive_eink_luminance(arr, shadow_lift=1.42)
        is_neutral_white = (r > 210) & (g > 200) & (b > 175)
        tamed = np.where(is_neutral_white, np.maximum(base, 250.0), np.minimum(base, 206.0))
        enhanced = enhance_local_contrast(tamed, radius=blur_radius, strength=0.36)
        out = Image.fromarray(np.clip(enhanced, 0, 255).astype(np.uint8), mode='L')
        out = out.filter(ImageFilter.UnsharpMask(radius=1.4, percent=145, threshold=2))
        return quantize_eink_16(out, dither=True)

    if style == 'koyu_dengeli':
        base = adaptive_eink_luminance(arr, shadow_lift=1.24)
        is_neutral_white = (r > 210) & (g > 200) & (b > 175)
        tamed = np.where(is_neutral_white, np.maximum(base, 250.0), np.minimum(base, 204.0))
        enhanced = enhance_local_contrast(tamed, radius=blur_radius, strength=0.30)
        out = Image.fromarray(np.clip(enhanced, 0, 255).astype(np.uint8), mode='L')
        out = out.filter(ImageFilter.UnsharpMask(radius=1.3, percent=135, threshold=2))
        return quantize_eink_16(out, dither=True)

    if style == 'acik_zemin':
        h, _, _ = arr.shape
        strip = max(4, int(16 * target_w / TARGET_W))
        bg_rgb = np.median(arr[h // 4 : max(h // 4 + 1, 3 * h // 4), :strip].reshape(-1, 3), axis=0)
        dist_bg = np.linalg.norm(arr - bg_rgb[None, None, :], axis=2)
        base = adaptive_eink_luminance(arr, shadow_lift=1.35)
        if np.mean(bg_rgb) < 110:
            border_mask = np.clip((18.0 - dist_bg) / 10.0, 0.0, 1.0)
            base = border_mask * 255.0 + (1.0 - border_mask) * base
        enhanced = enhance_local_contrast(base, radius=blur_radius, strength=0.35)
        out = Image.fromarray(np.clip(enhanced, 0, 255).astype(np.uint8), mode='L')
        out = out.filter(ImageFilter.UnsharpMask(radius=1.3, percent=135, threshold=2))
        return quantize_eink_16(out, dither=True)

    raise ValueError(f'Unknown cover style: {style}')


def render_cover_png(cover_bytes: bytes, style: str = 'aydinlik_detay', target_w: int = TARGET_W, target_h: int = TARGET_H) -> bytes:
    """Convert raw cover image bytes into an optimized PNG for Kobo Clara BW."""
    with Image.open(io.BytesIO(cover_bytes)) as im:
        processed = process_cover(im, style=style, target_w=target_w, target_h=target_h)
        buf = io.BytesIO()
        processed.save(buf, format='PNG', optimize=True)
        return buf.getvalue()


def decode_data_url(data_url: str | None) -> bytes | None:
    """Decode a data:image/...;base64,... string into raw image bytes (ignores SVG)."""
    if not data_url or not isinstance(data_url, str):
        return None
    match = re.match(r'^data:image/([a-zA-Z0-9.+-]+);base64,(.+)$', data_url, re.DOTALL)
    if not match:
        return None
    subtype = match.group(1).lower()
    if 'svg' in subtype:
        return None
    try:
        return base64.b64decode(match.group(2))
    except Exception:
        return None


def _local_name(tag: str) -> str:
    return tag.rsplit('}', 1)[-1] if '}' in tag else tag


def _find_opf_path(zf: zipfile.ZipFile) -> str | None:
    if 'META-INF/container.xml' not in zf.namelist():
        return None
    try:
        root = ET.fromstring(zf.read('META-INF/container.xml'))
    except ET.ParseError:
        return None
    for elem in root.iter():
        if _local_name(elem.tag) == 'rootfile':
            full_path = elem.attrib.get('full-path')
            if full_path and full_path in zf.namelist():
                return full_path
    return None


def _find_cover_item(opf_root: ET.Element) -> ET.Element | None:
    manifest = None
    metadata = None
    for child in opf_root:
        name = _local_name(child.tag)
        if name == 'manifest':
            manifest = child
        elif name == 'metadata':
            metadata = child
    if manifest is None:
        return None

    items = [el for el in manifest if _local_name(el.tag) == 'item']

    # 1. EPUB 3 properties="cover-image"
    for item in items:
        props = (item.attrib.get('properties') or '').split()
        if 'cover-image' in props:
            return item

    # 2. EPUB 2 <meta name="cover" content="..."/>
    cover_id = None
    if metadata is not None:
        for meta in metadata.iter():
            if _local_name(meta.tag) == 'meta' and meta.attrib.get('name') == 'cover':
                cover_id = meta.attrib.get('content')
                if cover_id:
                    break
    if cover_id:
        for item in items:
            if item.attrib.get('id') == cover_id:
                return item

    # 3. Heuristic fallback by id/href
    for item in items:
        media = (item.attrib.get('media-type') or '').lower()
        if media.startswith('image/') and media != 'image/svg+xml':
            iid = (item.attrib.get('id') or '').lower()
            href = (item.attrib.get('href') or '').lower()
            if 'cover' in iid or 'cover' in posixpath.basename(href):
                return item
    return None


def _resolve_epub_path(opf_path: str, href: str) -> str:
    opf_dir = posixpath.dirname(opf_path)
    joined = posixpath.normpath(posixpath.join(opf_dir, unquote(href)))
    return joined.lstrip('/')


def extract_epub_cover(epub_path: Path) -> bytes | None:
    """Extract the cover image bytes from an EPUB file if present."""
    try:
        with zipfile.ZipFile(epub_path, 'r') as zf:
            opf_path = _find_opf_path(zf)
            if not opf_path:
                return None
            opf_root = ET.fromstring(zf.read(opf_path))
            cover_item = _find_cover_item(opf_root)
            if cover_item is None:
                return None
            media = (cover_item.attrib.get('media-type') or '').lower()
            if not media.startswith('image/') or media == 'image/svg+xml':
                return None
            href = cover_item.attrib.get('href')
            if not href:
                return None
            cover_zip_path = _resolve_epub_path(opf_path, href)
            if cover_zip_path in zf.namelist():
                return zf.read(cover_zip_path)
    except Exception:
        return None
    return None


def embed_cover_in_epub_pure(epub_path: Path, cover_png_bytes: bytes, out_epub: Path) -> None:
    """Embed a 1072x1448 E-Ink PNG cover into an EPUB in pure Python (no Calibre required)."""
    with zipfile.ZipFile(epub_path, 'r') as zin:
        opf_path = _find_opf_path(zin)
        if not opf_path:
            shutil.copy2(epub_path, out_epub)
            return

        opf_bytes = zin.read(opf_path)
        ET.register_namespace('', OPF_NS)
        ET.register_namespace('dc', DC_NS)
        opf_root = ET.fromstring(opf_bytes)

        manifest = None
        metadata = None
        for child in opf_root:
            name = _local_name(child.tag)
            if name == 'manifest':
                manifest = child
            elif name == 'metadata':
                metadata = child

        if manifest is None:
            shutil.copy2(epub_path, out_epub)
            return

        opf_ns_prefix = ''
        if opf_root.tag.startswith('{'):
            opf_ns_prefix = opf_root.tag.split('}')[0] + '}'

        version = opf_root.attrib.get('version', '2.0')
        is_epub3 = version.startswith('3')

        old_cover_zip_path = None
        old_cover_basename = None
        new_cover_filename = 'kobo_eink_cover.png'

        cover_item = _find_cover_item(opf_root)
        if cover_item is not None and (cover_item.attrib.get('media-type') or '').lower().startswith('image/'):
            old_href = cover_item.attrib.get('href', '')
            old_cover_zip_path = _resolve_epub_path(opf_path, old_href)
            old_cover_basename = posixpath.basename(unquote(old_href))
            href_dir = posixpath.dirname(unquote(old_href))
            new_href = posixpath.join(href_dir, new_cover_filename) if href_dir else new_cover_filename
            new_cover_zip_path = _resolve_epub_path(opf_path, new_href)

            cover_item.attrib['href'] = quote(new_href, safe='/')
            cover_item.attrib['media-type'] = 'image/png'
            cover_id = cover_item.attrib.get('id') or 'kobo-eink-cover'
            cover_item.attrib['id'] = cover_id
            if is_epub3:
                props = (cover_item.attrib.get('properties') or '').split()
                if 'cover-image' not in props:
                    props.append('cover-image')
                cover_item.attrib['properties'] = ' '.join(props)
        else:
            cover_id = 'kobo-eink-cover'
            existing_ids = {el.attrib.get('id') for el in manifest if _local_name(el.tag) == 'item'}
            while cover_id in existing_ids:
                cover_id += '-1'
            new_href = new_cover_filename
            new_cover_zip_path = _resolve_epub_path(opf_path, new_href)
            attrs = {
                'id': cover_id,
                'href': new_href,
                'media-type': 'image/png',
            }
            if is_epub3:
                attrs['properties'] = 'cover-image'
            ET.SubElement(manifest, f'{opf_ns_prefix}item', attrs)

        # Ensure EPUB 2 <meta name="cover" content="..."/> exists for maximum Kobo compatibility
        if metadata is not None:
            meta_cover = None
            for meta in metadata:
                if _local_name(meta.tag) == 'meta' and meta.attrib.get('name') == 'cover':
                    meta_cover = meta
                    break
            if meta_cover is None:
                ET.SubElement(metadata, f'{opf_ns_prefix}meta', {'name': 'cover', 'content': cover_id})
            else:
                meta_cover.attrib['content'] = cover_id

        updated_opf = ET.tostring(opf_root, encoding='utf-8', xml_declaration=True)

        with zipfile.ZipFile(out_epub, 'w') as zout:
            # EPUB spec requires mimetype to be the very first uncompressed entry
            if 'mimetype' in zin.namelist():
                zout.writestr('mimetype', zin.read('mimetype'), compress_type=zipfile.ZIP_STORED)

            written_new_cover = False
            for info in zin.infolist():
                name = info.filename
                if name == 'mimetype':
                    continue
                if name == opf_path:
                    zout.writestr(opf_path, updated_opf, compress_type=zipfile.ZIP_DEFLATED)
                    continue
                if old_cover_zip_path and name == old_cover_zip_path:
                    # Drop the old cover image; we write the new PNG at new_cover_zip_path
                    continue
                if name == new_cover_zip_path:
                    zout.writestr(new_cover_zip_path, cover_png_bytes, compress_type=zipfile.ZIP_DEFLATED)
                    written_new_cover = True
                    continue

                data = zin.read(name)
                # Update cover references in XHTML/HTML/SVG pages if cover filename changed
                if (
                    old_cover_basename
                    and old_cover_basename != new_cover_filename
                    and name.lower().endswith(('.xhtml', '.html', '.htm', '.svg'))
                ):
                    try:
                        text = data.decode('utf-8')
                        encoded_old = quote(old_cover_basename, safe='')
                        if old_cover_basename in text or encoded_old in text:
                            text = text.replace(encoded_old, new_cover_filename)
                            text = text.replace(old_cover_basename, new_cover_filename)
                            data = text.encode('utf-8')
                    except UnicodeDecodeError:
                        pass

                zout.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)

            if not written_new_cover:
                zout.writestr(new_cover_zip_path, cover_png_bytes, compress_type=zipfile.ZIP_DEFLATED)


def find_kepubify() -> str | None:
    env_bin = os.environ.get('KEPUBIFY_BIN')
    if env_bin and Path(env_bin).is_file():
        return env_bin
    return shutil.which('kepubify')


def convert_to_kepub(epub_path: Path, out_kepub: Path) -> bool:
    """Convert an EPUB file to KEPUB using kepubify. Returns True on success."""
    kepubify_bin = find_kepubify()
    if not kepubify_bin:
        return False
    res = subprocess.run(
        [kepubify_bin, '-o', str(out_kepub), str(epub_path)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    return res.returncode == 0 and out_kepub.is_file()


def get_best_cover_bytes(metadata: dict, book_path: Path | None) -> bytes | None:
    """Return raw cover image bytes from metadata['cover'] or fall back to the EPUB's internal cover."""
    cover_bytes = decode_data_url(metadata.get('cover'))
    if cover_bytes:
        return cover_bytes
    if book_path and book_path.is_file() and metadata.get('format') == 'EPUB':
        return extract_epub_cover(book_path)
    return None


def cache_fingerprint(bid: str, style: str, as_kepub: bool, cover_bytes: bytes | None) -> str:
    h = hashlib.sha256()
    h.update(bid.encode('ascii'))
    h.update(b'|')
    h.update(style.encode('ascii'))
    h.update(b'|kepub|' if as_kepub else b'|epub|')
    if cover_bytes:
        h.update(hashlib.sha256(cover_bytes).digest())
    return h.hexdigest()[:32]


def prepare_kobo_book(
    epub_path: Path,
    cover_bytes: bytes | None,
    cache_path: Path,
    style: str = 'aydinlik_detay',
    as_kepub: bool = True,
) -> tuple[Path, bool]:
    """
    Build (or return cached) Kobo-ready EPUB/KEPUB with 1072x1448 E-Ink cover embedded.
    Returns (file_path, is_kepub).
    """
    if style not in COVER_STYLES:
        style = 'aydinlik_detay'

    kepub_available = bool(as_kepub and find_kepubify())
    if cache_path.is_file():
        return cache_path, kepub_available

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = cache_path.with_name(cache_path.name + '.' + secrets.token_hex(6) + '.tmp')

    try:
        with tempfile.TemporaryDirectory(prefix='kobo-prep-') as tmpdir:
            work_epub = epub_path
            if style != 'raw':
                src_cover = cover_bytes or extract_epub_cover(epub_path)
                if src_cover:
                    try:
                        eink_png = render_cover_png(src_cover, style=style, target_w=TARGET_W, target_h=TARGET_H)
                        embedded_epub = Path(tmpdir) / 'embedded.epub'
                        embed_cover_in_epub_pure(epub_path, eink_png, embedded_epub)
                        work_epub = embedded_epub
                    except Exception:
                        # Fall back to original EPUB if cover processing fails
                        work_epub = epub_path

            if kepub_available:
                kepub_tmp = Path(tmpdir) / 'book.kepub.epub'
                if convert_to_kepub(work_epub, kepub_tmp):
                    shutil.copy2(kepub_tmp, tmp_out)
                    os.replace(tmp_out, cache_path)
                    return cache_path, True
                kepub_available = False

            shutil.copy2(work_epub, tmp_out)
            os.replace(tmp_out, cache_path)
            return cache_path, False
    finally:
        tmp_out.unlink(missing_ok=True)
