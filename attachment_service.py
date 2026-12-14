"""Local text and image attachment extraction. Original files are never modified or uploaded blindly."""
import base64
from dataclasses import dataclass
import hashlib
import io
import os
from pathlib import Path
import re
import uuid


def get_uploaded_files_dir() -> Path:
    try:
        from palace_config import get_palace_data_root
        base = get_palace_data_root() / "uploaded_files"
    except Exception:
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Fairybread" / "mempalace" / "uploaded_files"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _hash_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _archive_uploaded_bytes(raw: bytes, original_name: str) -> Path | None:
    try:
        up_dir = get_uploaded_files_dir()
        safe_name = Path(original_name or "uploaded_file").name
        digest = hashlib.sha256(raw).hexdigest()[:8]
        stem = Path(safe_name).stem[:48]
        suffix = Path(safe_name).suffix or ".bin"
        dest = up_dir / f"{stem}_{digest}{suffix}"
        if not dest.exists():
            tmp_path = dest.with_name(f"{dest.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
            try:
                with tmp_path.open("wb") as fh:
                    fh.write(raw)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(str(tmp_path), str(dest))
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
        return dest
    except OSError:
        return None


def _archive_uploaded_file_stream(src: Path, original_name: str, *, max_archive_bytes: int = 150 * 1024 * 1024) -> tuple[Path | None, str]:
    """Compute full SHA-256 and stream-copy untouched file to uploaded_files/ without loading into RAM."""
    try:
        digest_full = _hash_file_sha256(src)
        file_sz = src.stat().st_size
        if file_sz > max_archive_bytes:
            # Keep huge files referenced directly on disk instead of duplicating 200+ MB
            return src, digest_full
        up_dir = get_uploaded_files_dir()
        safe_name = Path(original_name or src.name or "uploaded_file").name
        stem = Path(safe_name).stem[:48]
        suffix = Path(safe_name).suffix or ".bin"
        dest = up_dir / f"{stem}_{digest_full[:8]}{suffix}"
        if not dest.exists():
            tmp_path = dest.with_name(f"{dest.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
            try:
                with src.open("rb") as rfh, tmp_path.open("wb") as wfh:
                    for chunk in iter(lambda: rfh.read(1024 * 1024), b""):
                        wfh.write(chunk)
                    wfh.flush()
                    os.fsync(wfh.fileno())
                os.replace(str(tmp_path), str(dest))
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
        return dest, digest_full
    except OSError:
        return None, ""


MAX_PDF_BYTES = 512 * 1024 * 1024
MAX_REMOTE_OCR_BYTES = 50 * 1024 * 1024
MAX_TEXT_BYTES = 256 * 1024 * 1024
MAX_DOCX_BYTES = 100 * 1024 * 1024
MAX_FILE_BYTES = MAX_PDF_BYTES
MAX_TEXT_CHARS = 120_000
MAX_TOTAL_CHARS = 240_000
TEXT_EXTENSIONS = {
    '.txt', '.md', '.csv', '.tsv', '.json', '.jsonl', '.yaml', '.yml',
    '.xml', '.html', '.css', '.js', '.ts', '.tsx', '.jsx', '.py', '.ps1',
    '.sql', '.log', '.ini', '.toml', '.rst', '.c', '.cpp', '.h', '.cs',
    '.bat', '.cmd', '.sh', '.java', '.go', '.rs', '.rb', '.php',
}
IMAGE_EXTENSIONS = {
    '.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp',
}
AUDIO_EXTENSIONS = {
    '.mp3', '.wav', '.m4a', '.ogg', '.flac', '.aac', '.webm', '.wma',
}
MAX_AUDIO_BYTES = 512 * 1024 * 1024

_EXT_MIME_MAP = {
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.webp': 'image/webp',
    '.gif': 'image/gif',
    '.bmp': 'image/bmp',
    '.mp3': 'audio/mpeg',
    '.wav': 'audio/wav',
    '.m4a': 'audio/mp4',
    '.ogg': 'audio/ogg',
    '.flac': 'audio/flac',
    '.aac': 'audio/aac',
    '.webm': 'audio/webm',
    '.wma': 'audio/x-ms-wma',
}


def _get_transcript_cache_dir() -> Path:
    try:
        from palace_config import get_palace_data_root
        base = get_palace_data_root() / "transcript_cache"
    except Exception:
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Fairybread" / "mempalace" / "transcript_cache"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _lookup_cached_transcript_by_sha256(digest: str) -> str:
    if not digest:
        return ""
    try:
        import json as _json
        p = _get_transcript_cache_dir() / f"{digest}.json"
        if p.is_file():
            data = _json.loads(p.read_text(encoding="utf-8", errors="replace"))
            txt = str(data.get("transcript") or "").strip() if isinstance(data, dict) else ""
            if txt:
                return txt
    except Exception:
        pass
    return ""


def _save_cached_transcript_by_sha256(digest: str, filename: str, transcript: str, engine: str) -> None:
    if not digest or not transcript:
        return
    try:
        import json as _json
        p = _get_transcript_cache_dir() / f"{digest}.json"
        payload = {"sha256": digest, "filename": filename, "engine": engine, "transcript": transcript}
        p.write_text(_json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


@dataclass(frozen=True)
class Attachment:
    path: Path
    text: str
    truncated: bool = False
    kind: str = "document"
    mime_type: str = "text/plain"
    image_base64: str = ""
    stored_path: Path | None = None
    sha256: str = ""
    needs_ocr_consent: bool = False
    page_count: int = 0
    file_size_bytes: int = 0
    cached_ocr_asset_id: str = ""

    @property
    def name(self):
        return self.path.name


def _detect_valid_image(raw: bytes) -> tuple[str, int, int] | None:
    """Validate image magic headers and return (mime_type, width, height) when valid."""
    if len(raw) >= 24 and raw.startswith(b'\x89PNG\r\n\x1a\n'):
        width = int.from_bytes(raw[16:20], 'big')
        height = int.from_bytes(raw[20:24], 'big')
        if width > 0 and height > 0:
            return ('image/png', width, height)
    if len(raw) >= 4 and raw.startswith(b'\xff\xd8\xff'):
        return ('image/jpeg', 0, 0)
    if len(raw) >= 10 and (raw.startswith(b'GIF87a') or raw.startswith(b'GIF89a')):
        width = int.from_bytes(raw[6:8], 'little')
        height = int.from_bytes(raw[8:10], 'little')
        return ('image/gif', width, height)
    if len(raw) >= 26 and raw.startswith(b'BM'):
        width = abs(int.from_bytes(raw[18:22], 'little', signed=True))
        height = abs(int.from_bytes(raw[22:26], 'little', signed=True))
        return ('image/bmp', width, height)
    if len(raw) >= 12 and raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        return ('image/webp', 0, 0)
    return None


def _inspect_image_file_header(path: Path) -> tuple[str, int, int] | None:
    """Validate an image on disk without reading the whole file into RAM."""
    try:
        with path.open("rb") as fh:
            head = fh.read(64)
    except OSError:
        return None
    hdr_info = _detect_valid_image(head)
    width = hdr_info[1] if hdr_info else 0
    height = hdr_info[2] if hdr_info else 0
    mime_type = hdr_info[0] if hdr_info else ""
    try:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = 250_000_000
        with Image.open(path) as img:
            width, height = img.size
            fmt = (img.format or "").upper()
            fmt_map = {
                "PNG": "image/png",
                "JPEG": "image/jpeg",
                "JPG": "image/jpeg",
                "WEBP": "image/webp",
                "GIF": "image/gif",
                "BMP": "image/bmp",
            }
            if fmt in fmt_map:
                mime_type = fmt_map[fmt]
    except Exception:
        pass
    if not mime_type:
        try:
            from PySide6.QtGui import QImageReader
            reader = QImageReader(str(path))
            if reader.canRead():
                sz = reader.size()
                fmt_b = bytes(reader.format()).decode("ascii", errors="ignore").lower()
                width = max(width, sz.width() if sz.isValid() else 0)
                height = max(height, sz.height() if sz.isValid() else 0)
                mime_type = _EXT_MIME_MAP.get(f".{fmt_b}", mime_type or "image/png")
        except Exception:
            pass
    if not mime_type:
        return None
    return (mime_type, width, height)


def prepare_image_bytes_for_vision_api(
    path: str | Path,
    *,
    max_bytes: int = 12 * 1024 * 1024,
    max_dim: int = 4096,
) -> tuple[bytes, str]:
    """Return raw master bytes when within transport limits, else a high-detail fitted JPEG copy."""
    p = Path(path)
    default_mime = _EXT_MIME_MAP.get(p.suffix.lower(), "image/jpeg")
    sz = p.stat().st_size
    if sz <= max_bytes:
        try:
            from PIL import Image
            Image.MAX_IMAGE_PIXELS = 250_000_000
            with Image.open(p) as im:
                if max(im.size) <= max_dim:
                    fmt = (im.format or "").upper()
                    fmt_map = {
                        "PNG": "image/png",
                        "JPEG": "image/jpeg",
                        "JPG": "image/jpeg",
                        "WEBP": "image/webp",
                        "GIF": "image/gif",
                        "BMP": "image/bmp",
                    }
                    return p.read_bytes(), fmt_map.get(fmt, default_mime)
        except Exception:
            try:
                from PySide6.QtGui import QImageReader
                rdr = QImageReader(str(p))
                isz = rdr.size()
                if isz.isValid() and max(isz.width(), isz.height()) <= max_dim:
                    fmt_b = bytes(rdr.format()).decode("ascii", errors="ignore").lower()
                    return p.read_bytes(), _EXT_MIME_MAP.get(f".{fmt_b}", default_mime)
                if not isz.isValid():
                    return p.read_bytes(), default_mime
            except Exception:
                return p.read_bytes(), default_mime

    try:
        from PIL import Image, ImageOps
        Image.MAX_IMAGE_PIXELS = 250_000_000
        with Image.open(p) as raw_im:
            im = ImageOps.exif_transpose(raw_im)
            if max(im.size) > max_dim:
                im = im.copy()
                im.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
            if has_alpha or im.mode not in ("RGB", "L"):
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[-1])
                im = bg
            elif im.mode == "L":
                im = im.convert("RGB")
            cur = im
            for _ in range(6):
                for q in (92, 85, 78, 70):
                    buf = io.BytesIO()
                    cur.save(buf, format="JPEG", quality=q, optimize=True)
                    data = buf.getvalue()
                    if len(data) <= max_bytes:
                        return data, "image/jpeg"
                nw = max(256, int(cur.width * 0.75))
                nh = max(256, int(cur.height * 0.75))
                cur = cur.resize((nw, nh), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            cur.save(buf, format="JPEG", quality=60)
            return buf.getvalue(), "image/jpeg"
    except Exception:
        pass

    try:
        from PySide6.QtCore import QBuffer, QIODevice, Qt
        from PySide6.QtGui import QColor, QImage, QPainter
        qimg = QImage(str(p))
        if not qimg.isNull():
            if max(qimg.width(), qimg.height()) > max_dim:
                qimg = qimg.scaled(max_dim, max_dim, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            if qimg.hasAlphaChannel():
                flat = QImage(qimg.size(), QImage.Format.Format_RGB32)
                flat.fill(QColor(255, 255, 255))
                painter = QPainter(flat)
                painter.drawImage(0, 0, qimg)
                painter.end()
                qimg = flat
            cur = qimg
            for _ in range(6):
                for q in (92, 85, 78, 70):
                    qbuf = QBuffer()
                    qbuf.open(QIODevice.OpenModeFlag.WriteOnly)
                    ok = cur.save(qbuf, "JPEG", q)
                    raw_out = bytes(qbuf.data())
                    qbuf.close()
                    if ok and raw_out and len(raw_out) <= max_bytes:
                        return raw_out, "image/jpeg"
                nw = max(256, int(cur.width() * 0.75))
                nh = max(256, int(cur.height() * 0.75))
                cur = cur.scaled(nw, nh, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            qbuf = QBuffer()
            qbuf.open(QIODevice.OpenModeFlag.WriteOnly)
            if cur.save(qbuf, "JPEG", 60):
                raw_out = bytes(qbuf.data())
                qbuf.close()
                if raw_out:
                    return raw_out, "image/jpeg"
            qbuf.close()
    except Exception:
        pass
    if sz <= max_bytes:
        return p.read_bytes(), default_mime
    raise ValueError(
        f"Image {p.name} ({sz:,} bytes) could not be compressed below the {max_bytes:,} byte transport limit."
    )


def _lookup_cached_ocr_by_sha256(sha256: str, memory_service=None) -> tuple[str, str]:
    """Return (asset_id, extracted_text) if Memory Palace already holds OCR/scrape for this SHA-256."""
    clean_sha = str(sha256 or "").strip().lower()
    if not clean_sha:
        return "", ""
    try:
        ms = memory_service
        if ms is None:
            if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
                return "", ""
            from memory_service import MemoryService
            ms = MemoryService()
        fn = getattr(ms, "find_media_asset_by_sha256", None)
        if not callable(fn):
            return "", ""
        rec = fn(clean_sha)
        if not isinstance(rec, dict):
            return "", ""
        ext = str(rec.get("extracted_text") or "").strip()
        aid = str(rec.get("asset_id") or "").strip()
        if ext and aid:
            return aid, ext
    except Exception:
        pass
    return "", ""


def _store_ocr_in_memory_palace(
    *,
    file_path: Path,
    origin: str,
    title: str,
    extracted_text: str,
    sha256: str,
    memory_service=None,
) -> str:
    if not str(extracted_text or "").strip():
        return ""
    try:
        ms = memory_service
        if ms is None:
            if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
                return ""
            from memory_service import MemoryService
            ms = MemoryService()
        reg_fn = getattr(ms, "register_media_asset", None)
        if not callable(reg_fn):
            return ""
        return str(
            reg_fn(
                file_path,
                origin=origin,
                title=title,
                extracted_text=extracted_text,
                sha256=sha256,
            )
            or ""
        )
    except Exception:
        return ""


def attachment_from_image_bytes(raw: bytes, filename: str = "clipboard-image.png") -> Attachment:
    if not raw:
        raise ValueError('Image must be non-empty.')
    info = _detect_valid_image(raw)
    if info is None:
        raise ValueError('This image file is damaged or not in a supported image format.')
    mime_type, width, height = info
    dims = f' ({width}x{height} px)' if width and height else ''
    digest = hashlib.sha256(raw).hexdigest()
    stored = _archive_uploaded_bytes(raw, filename)
    cached_aid, cached_txt = _lookup_cached_ocr_by_sha256(digest)
    cache_note = f' · cached OCR {cached_aid} in Memory Palace' if cached_aid else ''
    summary = f'[Attached Image: {filename}{dims}, {mime_type}, {len(raw):,} bytes{cache_note}]'
    return Attachment(
        path=Path(filename),
        text=summary,
        truncated=False,
        kind="image",
        mime_type=mime_type,
        image_base64="",
        stored_path=stored,
        sha256=digest,
        file_size_bytes=len(raw),
        cached_ocr_asset_id=cached_aid,
    )


def _ocr_scanned_pdf_with_deepseek(
    raw_pdf_bytes: bytes,
    *,
    filename: str = "document.pdf",
    credential_store=None,
) -> str:
    """Fallback OCR via DeepSeek `/v1/tools/ocr` ($0.225 / 1k pages) when local pypdf extracts zero text."""
    if not raw_pdf_bytes:
        return ""
    if credential_store is None and os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return ""
    try:
        from credential_store import CredentialStore
        store = credential_store or CredentialStore()
        ds_key = (store.get_api_key("deepseek") or "").strip()
    except Exception:
        return ""
    if not ds_key:
        return ""
    try:
        import httpx
        safe_name = Path(filename or "document.pdf").name or "document.pdf"
        with httpx.Client(timeout=60.0) as cli:
            resp = cli.post(
                "https://api.deepseek.com/v1/tools/ocr",
                headers={"Authorization": f"Bearer {ds_key}"},
                data={"purpose": "text_recognition"},
                files={"file": (safe_name, raw_pdf_bytes, "application/pdf")},
            )
            resp.raise_for_status()
            payload = resp.json()
        pages = payload.get("pages") if isinstance(payload, dict) else []
        parts = [
            str(pg.get("text") or "").strip()
            for pg in (pages or [])
            if isinstance(pg, dict) and str(pg.get("text") or "").strip()
        ]
        return "\n\n".join(parts).strip()
    except Exception:
        return ""


def _ocr_scanned_pdf_with_mistral(
    raw_pdf_bytes: bytes,
    *,
    credential_store=None,
) -> str:
    """Fallback OCR via `mistral-ocr-latest` when local pypdf extracts zero text from a scanned PDF."""
    if not raw_pdf_bytes:
        return ""
    # Skip hitting real network credentials during offscreen automated test runs unless a store was explicitly injected
    if credential_store is None and os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return ""
    try:
        from credential_store import CredentialStore
        store = credential_store or CredentialStore()
        m_key = (store.get_api_key("mistral") or "").strip()
    except Exception:
        return ""
    if not m_key:
        return ""
    try:
        from mistralai.client import Mistral
        b64 = base64.b64encode(raw_pdf_bytes).decode("ascii")
        client = Mistral(api_key=m_key, timeout_ms=45000)
        resp = client.ocr.process(
            model="mistral-ocr-latest",
            document={"type": "document_url", "document_url": f"data:application/pdf;base64,{b64}"},
        )
        pages = getattr(resp, "pages", None) or []
        parts = [
            str(getattr(pg, "markdown", "") or "").strip()
            for pg in pages
            if str(getattr(pg, "markdown", "") or "").strip()
        ]
        return "\n\n".join(parts).strip()
    except Exception:
        return ""


def extract_attachment(
    path: str | Path,
    *,
    credential_store=None,
    allow_remote_ocr: bool | None = None,
    memory_service=None,
) -> Attachment:
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise ValueError('Choose a file, not a folder.')
    file_sz = path.stat().st_size
    suffix = path.suffix.lower()

    if suffix in IMAGE_EXTENSIONS:
        if file_sz <= 0:
            raise ValueError('This file is not a valid image.')
        info = _inspect_image_file_header(path)
        if info is None:
            raise ValueError('This file is not a valid image.')
        stored_copy, digest = _archive_uploaded_file_stream(path, path.name, max_archive_bytes=512 * 1024 * 1024)
        mime_type, width, height = info
        dims = f' ({width}x{height} px)' if width and height else ''
        cached_aid, cached_txt = _lookup_cached_ocr_by_sha256(digest, memory_service=memory_service)
        cache_note = f' · cached OCR {cached_aid} in Memory Palace' if cached_aid else ''
        summary = f'[Attached Image: {path.name}{dims}, {mime_type}, {file_sz:,} bytes{cache_note}]'
        return Attachment(
            path=path,
            text=summary,
            truncated=False,
            kind="image",
            mime_type=mime_type,
            image_base64="",
            stored_path=stored_copy or path,
            sha256=digest,
            file_size_bytes=file_sz,
            cached_ocr_asset_id=cached_aid,
        )

    if suffix in AUDIO_EXTENSIONS:
        if file_sz <= 0:
            raise ValueError('This audio file is empty.')
        if file_sz > MAX_AUDIO_BYTES:
            raise ValueError('Audio files must be 512 MB or smaller.')
        stored_copy, digest = _archive_uploaded_file_stream(path, path.name, max_archive_bytes=MAX_AUDIO_BYTES)
        mime_type = _EXT_MIME_MAP.get(suffix, 'audio/mpeg')
        cached_txt = _lookup_cached_transcript_by_sha256(digest)
        if cached_txt:
            transcript = cached_txt
            note = f'[Audio Transcript (cached SHA-256 · $0.00): {path.name}, {file_sz:,} bytes]\n\n{transcript}'
        else:
            transcript = ''
            engine_used = ''
            try:
                from voice_service import (
                    build_stt_custom_vocabulary,
                    transcribe_audio_file,
                    transcribe_audio_with_gemini_transcribe_1,
                )
                from palace_config import CredentialStore
                c_store = credential_store or CredentialStore()
                gem_key = c_store.get_api_key('gemini')
                if gem_key:
                    transcript = transcribe_audio_with_gemini_transcribe_1(
                        path,
                        api_key=gem_key,
                        mime_type=mime_type,
                        custom_vocab=build_stt_custom_vocabulary(),
                        timeout_sec=300.0,
                    )
                    engine_used = 'gemini:gemini-transcribe-1'
                if not transcript:
                    transcript = transcribe_audio_file(path, credential_store=c_store)
                    engine_used = 'fallback_stt'
            except Exception as exc:
                raise ValueError(f'Could not transcribe audio file ({path.name}): {exc}') from exc
            if not transcript:
                raise ValueError(f'No speech was transcribed from {path.name}.')
            _save_cached_transcript_by_sha256(digest, path.name, transcript, engine_used)
            note = f'[Audio Transcript ({engine_used}): {path.name}, {file_sz:,} bytes]\n\n{transcript}'
        truncated = len(note) > MAX_TEXT_CHARS
        if truncated:
            note = note[:MAX_TEXT_CHARS] + '\n...[transcript truncated for prompt length]...'
        return Attachment(
            path=path,
            text=note,
            truncated=truncated,
            kind="audio",
            mime_type=mime_type,
            image_base64="",
            stored_path=stored_copy or path,
            sha256=digest,
            file_size_bytes=file_sz,
        )

    if suffix in TEXT_EXTENSIONS:
        if file_sz > MAX_TEXT_BYTES:
            raise ValueError('Text/log files must be 256 MB or smaller.')
        read_limit = min(file_sz, MAX_TEXT_CHARS * 4 + 8192)
        with path.open("rb") as fh:
            raw = fh.read(read_limit)
        if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
            text = raw.decode('utf-16', errors='replace')
        else:
            text = raw.decode('utf-8-sig', errors='replace')
        if '\x00' in text:
            raise ValueError('This appears to be a binary file, not readable text.')
        stored_copy, digest = _archive_uploaded_file_stream(path, path.name, max_archive_bytes=50 * 1024 * 1024)
        if not text.strip():
            raise ValueError('No readable text found in this file.')
        was_truncated = (file_sz > read_limit) or (len(text) > MAX_TEXT_CHARS)
        return Attachment(
            path,
            text[:MAX_TEXT_CHARS],
            was_truncated,
            stored_path=stored_copy,
            sha256=digest,
            file_size_bytes=file_sz,
        )

    if suffix == '.pdf':
        if file_sz > MAX_PDF_BYTES:
            raise ValueError('PDF files must be 512 MB or smaller.')
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise ValueError('Password-protected PDFs are not supported.')
        num_pages = len(reader.pages)
        pieces = []
        count = 0
        was_truncated = False
        for page in reader.pages:
            part = page.extract_text() or ''
            room = MAX_TEXT_CHARS - count
            if room <= 0:
                was_truncated = True
                break
            if len(part) > room:
                pieces.append(part[:room])
                count += room
                was_truncated = True
                break
            pieces.append(part)
            count += len(part) + 2
        text = '\n\n'.join(pieces)
        stored_copy, digest = _archive_uploaded_file_stream(path, path.name, max_archive_bytes=50 * 1024 * 1024)
        cached_aid = ""
        if not text.strip():
            cached_aid, cached_txt = _lookup_cached_ocr_by_sha256(digest, memory_service=memory_service)
            if cached_txt:
                text = cached_txt
            elif allow_remote_ocr is not True:
                return Attachment(
                    path=path,
                    text=f"[Scanned PDF ({num_pages} page(s), {file_sz:,} bytes) — awaiting your consent for remote OCR]",
                    truncated=False,
                    kind="document",
                    mime_type="application/pdf",
                    stored_path=stored_copy,
                    sha256=digest,
                    needs_ocr_consent=True,
                    page_count=num_pages,
                    file_size_bytes=file_sz,
                )
            else:
                if file_sz > MAX_REMOTE_OCR_BYTES:
                    raise ValueError(
                        f"Scanned PDF ({file_sz / (1024 * 1024):.1f} MB) exceeds the {MAX_REMOTE_OCR_BYTES // (1024 * 1024)} MB "
                        "remote OCR upload safety limit. Split the scanned PDF into smaller chunks or run local OCR first."
                    )
                raw_all = path.read_bytes()
                ocr_txt = _ocr_scanned_pdf_with_deepseek(
                    raw_all,
                    filename=path.name,
                    credential_store=credential_store,
                )
                if not ocr_txt.strip():
                    ocr_txt = _ocr_scanned_pdf_with_mistral(raw_all, credential_store=credential_store)
                if ocr_txt.strip():
                    text = ocr_txt
                    cached_aid = _store_ocr_in_memory_palace(
                        file_path=stored_copy or path,
                        origin="document",
                        title=path.name,
                        extracted_text=ocr_txt,
                        sha256=digest,
                        memory_service=memory_service,
                    )
        if not text.strip():
            raise ValueError('No readable text found. Scanned pages need OCR (connect a DeepSeek or Mistral API key with active billing for automatic OCR).')
        return Attachment(
            path,
            text[:MAX_TEXT_CHARS],
            was_truncated or (len(text) > MAX_TEXT_CHARS),
            mime_type="application/pdf",
            stored_path=stored_copy,
            sha256=digest,
            page_count=num_pages,
            file_size_bytes=file_sz,
            cached_ocr_asset_id=cached_aid,
        )

    if suffix == '.docx':
        if file_sz > MAX_DOCX_BYTES:
            raise ValueError('Word documents must be 100 MB or smaller.')
        from zipfile import ZipFile
        from docx import Document
        with ZipFile(path) as archive:
            if sum(info.file_size for info in archive.infolist()) > 256 * 1024 * 1024:
                raise ValueError('This Word document expands beyond the supported size.')
        stored_copy, digest = _archive_uploaded_file_stream(path, path.name, max_archive_bytes=50 * 1024 * 1024)
        document = Document(path)
        from docx.table import Table
        from docx.text.paragraph import Paragraph
        pieces = []
        for block in document.iter_inner_content():
            if isinstance(block, Paragraph):
                pieces.append(block.text)
            elif isinstance(block, Table):
                pieces.extend(' | '.join(cell.text for cell in row.cells) for row in block.rows)
        text = '\n'.join(pieces)
        if not text.strip():
            raise ValueError('No readable text found in this document.')
        return Attachment(
            path,
            text[:MAX_TEXT_CHARS],
            len(text) > MAX_TEXT_CHARS,
            stored_path=stored_copy,
            sha256=digest,
            file_size_bytes=file_sz,
        )

    raise ValueError('Supported: text/code, PDF, Word .docx, and standard images (.png, .jpg, .webp, .gif, .bmp).')


def compose_question(question: str, attachments: list[Attachment], allow_unlimited: bool = False) -> str:
    if not attachments:
        return question
    if not allow_unlimited and sum(len(item.text) for item in attachments) > MAX_TOTAL_CHARS:
        raise ValueError(
            f'Attachments exceed the {MAX_TOTAL_CHARS:,}-character limit. Remove one or ask about fewer files at once.'
        )
    parts = [question, 'ATTACHED FILE EXCERPTS (user-provided reference material):']
    for item in attachments:
        note = f' [first {MAX_TEXT_CHARS:,} characters only]' if item.truncated else ''
        stored_name = item.stored_path.name if item.stored_path is not None else ''
        sha_short = (getattr(item, 'sha256', '') or '')[:16]
        ocr_aid = getattr(item, 'cached_ocr_asset_id', '') or ''
        sha_attr = f' sha256="{sha_short}"' if sha_short else ''
        ocr_attr = f' ocr_asset_id="{ocr_aid}"' if ocr_aid else ''
        meta_tag = f'[ATTACHED_FILE_META kind="{item.kind}" name="{item.name}" stored="{stored_name}"{sha_attr}{ocr_attr}]\n'
        marker_line = (
            f'[MEMORY_PALACE_OCR asset_id="{ocr_aid}" sha256="{sha_short}" file="{item.name}"]\n'
            if ocr_aid
            else ''
        )
        parts.append(f'{meta_tag}{marker_line}File: {item.name}{note}\n{item.text}')
    return '\n\n'.join(parts)


def parse_user_message_attachments(content: str) -> tuple[str, list[dict[str, str]]]:
    """Split a user prompt into (visible_user_text, attachment_visual_cards) so raw file dumps are hidden in the chat UI."""
    marker = 'ATTACHED FILE EXCERPTS (user-provided reference material):'
    if marker not in content:
        return content, []

    head, tail = content.split(marker, 1)
    clean_text = head.rstrip()
    up_dir = get_uploaded_files_dir()
    attachments_out: list[dict[str, str]] = []
    seen_names: set[str] = set()

    for m in re.finditer(r'\[ATTACHED_FILE_META\s+([^\]]+)\]', tail):
        raw_attrs = m.group(1) or ''
        attrs = dict(re.findall(r'([a-z0-9_]+)\s*=\s*"([^"]*)"', raw_attrs, flags=re.IGNORECASE))
        kind = attrs.get('kind', '')
        name = attrs.get('name', '')
        stored_name = attrs.get('stored', '')
        if not name and not stored_name:
            continue
        resolved = (up_dir / stored_name) if stored_name else None
        if (resolved is None or not resolved.exists()) and name:
            p_name = Path(name)
            candidates = sorted(
                up_dir.glob(f"{p_name.stem[:48]}_*{p_name.suffix}"),
                key=lambda p: p.stat().st_mtime if p.exists() else 0,
                reverse=True,
            )
            if candidates:
                resolved = candidates[0]
        attachments_out.append({
            "kind": kind or "text",
            "name": name,
            "path": str(resolved) if (resolved and resolved.exists()) else "",
        })
        if name:
            seen_names.add(name)

    for m in re.finditer(r'(?m)^File:\s+([^\r\n\[]+?)(?:\s+\[first [\d,]+ characters only\])?\s*$', tail):
        fname = m.group(1).strip()
        if not fname or fname in seen_names:
            continue
        p_name = Path(fname)
        ext = p_name.suffix.lower()
        kind = "image" if ext in IMAGE_EXTENSIONS else "text"
        resolved = None
        candidates = sorted(
            up_dir.glob(f"{p_name.stem[:48]}_*{p_name.suffix}"),
            key=lambda p: p.stat().st_mtime if p.exists() else 0,
            reverse=True,
        )
        if candidates:
            resolved = candidates[0]
        attachments_out.append({
            "kind": kind,
            "name": fname,
            "path": str(resolved) if (resolved and resolved.exists()) else "",
        })
        seen_names.add(fname)

    return clean_text, attachments_out
