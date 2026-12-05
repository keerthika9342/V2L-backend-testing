from pathlib import Path
import zipfile

from django.core.exceptions import ValidationError
from PIL import Image, UnidentifiedImageError


MAX_UPLOAD_SIZE = 10 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
IMAGE_FORMATS = {
    'jpg': 'JPEG',
    'jpeg': 'JPEG',
    'png': 'PNG',
    'webp': 'WEBP',
}
DOCUMENT_EXTENSIONS = {'pdf', 'doc', 'docx'}


def validate_upload(file, allowed_extensions=None):
    if file.size > MAX_UPLOAD_SIZE:
        raise ValidationError('File must be 10 MB or smaller.')

    extension = Path(file.name).suffix.lower().lstrip('.')
    valid_extensions = allowed_extensions or set(IMAGE_FORMATS) | DOCUMENT_EXTENSIONS
    if extension not in valid_extensions:
        raise ValidationError('Allowed file types are PDF, DOC, DOCX, JPG, PNG, and WEBP.')

    original_position = file.tell()
    try:
        file.seek(0)
        signature = file.read(8)
        file.seek(0)

        if extension in IMAGE_FORMATS:
            try:
                image = Image.open(file)
                if image.format != IMAGE_FORMATS[extension]:
                    raise ValidationError('File contents do not match the image extension.')
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise ValidationError('Image dimensions exceed the 40-megapixel limit.')
                image.verify()
            except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
                raise ValidationError('Uploaded image is invalid or cannot be processed.') from exc
        elif extension == 'pdf' and not signature.startswith(b'%PDF-'):
            raise ValidationError('File contents do not match the PDF extension.')
        elif extension == 'docx':
            file.seek(0)
            if not zipfile.is_zipfile(file):
                raise ValidationError('File contents do not match the DOCX extension.')
        elif extension == 'doc' and not signature.startswith(b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'):
            raise ValidationError('File contents do not match the DOC extension.')
    finally:
        file.seek(original_position)
