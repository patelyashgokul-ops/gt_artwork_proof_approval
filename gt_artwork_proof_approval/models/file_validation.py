"""Conservative format validation. This is neither antivirus nor print preflight."""
import base64
import hashlib
import io
import unicodedata
import warnings
from pathlib import PurePosixPath

from PIL import Image
from pypdf import PdfReader
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject

from odoo.exceptions import ValidationError
from odoo.tools import BinaryBytes, BinaryValue


def validate_file(value, filename, limit):
    if not isinstance(filename, str) or not filename or len(filename) > 200:
        raise ValidationError('A filename of at most 200 characters is required.')
    if any(unicodedata.category(c).startswith('C') for c in filename):
        raise ValidationError('Artwork filenames cannot contain control characters.')
    filename = unicodedata.normalize('NFC', filename).strip()
    if (not filename or '/' in filename or '\\' in filename or ':' in filename
            or filename in ('.', '..') or filename.startswith('.') or filename.endswith(('.', ' '))
            or any(unicodedata.category(c).startswith('C') for c in filename)):
        raise ValidationError('Unsafe artwork filename.')
    if isinstance(value, dict):
        value = value.get('content')
    try:
        if isinstance(value, str):
            if len(value) > ((limit + 2) // 3) * 4:
                raise ValidationError('Artwork exceeds the configured size limit.')
            raw = base64.b64decode(value, validate=True)
        elif isinstance(value, BinaryValue):
            if value.size > limit:
                raise ValidationError('Artwork exceeds the configured size limit.')
            raw = value.content
        else:
            raise ValidationError('Artwork must be an Odoo binary value or base64 string.')
    except (ValueError, TypeError) as exc:
        raise ValidationError('Invalid artwork encoding.') from exc
    if not raw or len(raw) > limit:
        raise ValidationError('Artwork is empty or exceeds the configured size limit.')
    suffix = PurePosixPath(filename).suffix.lower()
    try:
        if raw.startswith(b'%PDF-') and suffix == '.pdf':
            if not raw.rstrip().endswith(b'%%EOF'):
                raise ValueError('Missing PDF end marker')
            reader = PdfReader(io.BytesIO(raw), strict=True)
            if reader.is_encrypted or not len(reader.pages) or len(reader.pages) > 2000:
                raise ValueError('Encrypted, empty or excessively complex PDF')
            forbidden = {'/JS', '/JavaScript', '/AA', '/OpenAction', '/Launch',
                         '/EmbeddedFiles', '/EmbeddedFile', '/RichMedia', '/XFA',
                         '/AcroForm', '/URI', '/SubmitForm', '/ImportData',
                         '/GoToR', '/GoToE', '/Sound', '/Movie', '/Rendition',
                         '/Screen', '/3D', '/FileAttachment', '/Filespec', '/AF'}
            seen = set()
            budget = [100000]

            def inspect(obj):
                budget[0] -= 1
                if budget[0] < 0:
                    raise ValueError('PDF object limit exceeded')
                if isinstance(obj, IndirectObject):
                    key = (obj.idnum, obj.generation)
                    if key in seen:
                        return
                    seen.add(key)
                    obj = obj.get_object()
                if isinstance(obj, DictionaryObject):
                    if forbidden.intersection(obj.keys()) or str(obj.get('/S')) in forbidden:
                        raise ValueError('Active or embedded PDF content')
                    if str(obj.get('/Type')) in forbidden:
                        raise ValueError('Embedded PDF content')
                    for item in obj.values():
                        inspect(item)
                elif isinstance(obj, ArrayObject):
                    for item in obj:
                        inspect(item)
            inspect(reader.trailer)
            # Force page content streams to parse/decompress during validation.
            for page in reader.pages:
                contents = page.get_contents()
                if contents is not None and len(contents.get_data()) > 50 * 1024 * 1024:
                    raise ValueError('Excessive page content')
            mimetype = 'application/pdf'
        elif suffix in ('.png', '.jpg', '.jpeg'):
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(raw)) as image:
                    fmt = image.format
                    if fmt not in ('PNG', 'JPEG') or image.width * image.height > 25000000:
                        raise ValueError('Unsupported or excessively large image')
                    if (fmt == 'PNG') != (suffix == '.png'):
                        raise ValueError('Spoofed extension')
                    image.verify()
                with Image.open(io.BytesIO(raw)) as image:
                    image.load()
            if fmt == 'PNG' and not raw.endswith(b'\x00\x00\x00\x00IEND\xaeB`\x82'):
                raise ValueError('Trailing image data')
            if fmt == 'JPEG' and not raw.endswith(b'\xff\xd9'):
                raise ValueError('Trailing image data')
            mimetype = 'image/png' if fmt == 'PNG' else 'image/jpeg'
        else:
            raise ValueError('Unsupported format or spoofed extension')
    except Exception as exc:
        raise ValidationError('Malformed, unsafe or unsupported artwork file.') from exc
    return {
        'file_data': BinaryBytes(raw, filename=filename), 'file_name': filename,
        'file_mimetype': mimetype, 'file_size': len(raw),
        'file_checksum': hashlib.sha256(raw).hexdigest(),
    }
