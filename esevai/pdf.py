"""
Generates a professional, downloadable PDF summary of an E-Sevai application.
Uses reportlab (pure-Python, no external binaries required).
"""
import io
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, HRFlowable, PageBreak,
)

from .models import ESevaiPayment, ESevaiDigitalSignature


MAX_TARGET_DIMENSION = 4000
MAX_TARGET_PIXELS = 16_000_000
MAX_PDF_PAGES = 30


def _validate_target_size(width, height):
    if width is None and height is None:
        return
    if width is None or height is None:
        raise ValueError('Both output dimensions must be specified.')
    width, height = int(width), int(height)
    if (
        width < 1 or height < 1
        or width > MAX_TARGET_DIMENSION or height > MAX_TARGET_DIMENSION
        or width * height > MAX_TARGET_PIXELS
    ):
        raise ValueError('Output image dimensions exceed the allowed limit.')


def _bounded_zoom(page, zoom):
    import pymupdf

    width, height = page.rect.width * zoom, page.rect.height * zoom
    if width <= 0 or height <= 0:
        raise ValueError('PDF page dimensions are invalid.')
    scale = min(
        1.0,
        MAX_TARGET_DIMENSION / width,
        MAX_TARGET_DIMENSION / height,
        (MAX_TARGET_PIXELS / (width * height)) ** 0.5,
    )
    return pymupdf.Matrix(zoom * scale, zoom * scale)


BRAND_BLUE = colors.HexColor('#2563eb')
DARK = colors.HexColor('#0f172a')
GREY = colors.HexColor('#64748b')
LIGHT = colors.HexColor('#f1f5f9')


def pdf_file_to_image(file_field, fmt='png', quality=90, width=None, height=None):
    """Renders the first page of an uploaded PDF to a PNG or JPEG image, so
    the person can choose to receive a PDF document as an image instead.
    `quality` (1-100) controls render DPI and, for JPEG, compression quality —
    lower quality renders at a lower DPI and compresses harder, for a smaller
    file. `width`/`height`, if given, resize the result to those exact pixels."""
    import pymupdf
    from PIL import Image as PILImage

    _validate_target_size(width, height)
    quality = max(1, min(100, int(quality or 90)))
    if file_field.size > 10 * 1024 * 1024:
        raise ValueError('PDF exceeds the 10 MB processing limit.')
    with file_field.open('rb') as fh:
        data = fh.read()
    doc = pymupdf.open(stream=data, filetype='pdf')
    try:
        if doc.page_count < 1:
            raise ValueError('PDF contains no pages.')
        page = doc[0]
        # Scale render DPI with quality: 72 DPI (native/lowest) .. 220 DPI (crisp)
        dpi = 72 + (quality / 100) * (220 - 72)
        zoom = dpi / 72
        pix = page.get_pixmap(matrix=_bounded_zoom(page, zoom))
        png_bytes = pix.tobytes('png')
    finally:
        doc.close()

    img = PILImage.open(io.BytesIO(png_bytes))
    if width and height:
        img = img.resize((int(width), int(height)), PILImage.LANCZOS)

    buffer = io.BytesIO()
    if fmt == 'jpg':
        if img.mode != 'RGB':
            img = img.convert('RGB')
        img.save(buffer, format='JPEG', quality=quality, optimize=True)
    else:
        # PNG has no lossy "quality" — approximate it via compress_level
        # (0 = fastest/biggest .. 9 = slowest/smallest), inverted from quality.
        compress_level = round((100 - quality) / 100 * 9)
        img.save(buffer, format='PNG', optimize=True, compress_level=compress_level)
    buffer.seek(0)
    return buffer


def resize_image_file(file_field, fmt='png', quality=90, width=None, height=None):
    """Re-encodes an uploaded image (document/payment/signature) at a new
    size and/or quality/format — used for the 'download as image' option so
    the file meets a target pixel size and/or file size for external forms."""
    from PIL import Image as PILImage

    _validate_target_size(width, height)
    quality = max(1, min(100, int(quality or 90)))
    if file_field.size > 10 * 1024 * 1024:
        raise ValueError('Image exceeds the 10 MB processing limit.')
    with file_field.open('rb') as fh:
        fh.seek(0)
        img = PILImage.open(fh)
        if img.width * img.height > MAX_TARGET_PIXELS:
            raise ValueError('Source image dimensions exceed the 16-megapixel processing limit.')
        img.load()

    if width and height:
        img = img.resize((int(width), int(height)), PILImage.LANCZOS)

    buffer = io.BytesIO()
    if fmt == 'jpg':
        if img.mode != 'RGB':
            img = img.convert('RGB')
        img.save(buffer, format='JPEG', quality=quality, optimize=True)
    else:
        compress_level = round((100 - quality) / 100 * 9)
        if img.mode not in ('RGB', 'RGBA', 'L', 'LA', 'P'):
            img = img.convert('RGBA')
        img.save(buffer, format='PNG', optimize=True, compress_level=compress_level)
    buffer.seek(0)
    return buffer


def image_file_to_pdf(file_field, quality=90):
    """Wraps an uploaded image (document/payment/signature) in a single-page,
    reasonably-sized A4 PDF so it can be offered as a 'Download as PDF' option.
    `quality` (1-100) controls the embedded JPEG compression — lower quality
    gives a smaller PDF."""
    from PIL import Image as PILImage

    quality = max(1, min(100, int(quality or 90)))
    with file_field.open('rb') as fh:
        fh.seek(0)
        img = PILImage.open(fh)
        img.load()
        if img.mode not in ('RGB', 'L'):
            img = img.convert('RGB')

        page_w, page_h = A4
        margin = 15 * mm
        # SimpleDocTemplate's default Frame reserves an additional 6pt of
        # padding on every side beyond the document's own margins — omitting
        # this caused tall/wide images to be sized a few points too large and
        # raise reportlab's LayoutError ("... too large on page ... in frame").
        frame_padding = 6
        safety = 4  # extra buffer against floating-point rounding at the fit boundary
        max_w = page_w - 2 * margin - 2 * frame_padding - safety
        max_h = page_h - 2 * margin - 2 * frame_padding - safety
        w, h = img.size
        scale = min(max_w / w, max_h / h, 1.0) if w and h else 1.0
        draw_w, draw_h = w * scale, h * scale

        img_buffer = io.BytesIO()
        img.save(img_buffer, format='JPEG', quality=quality, optimize=True)
        img_buffer.seek(0)

    pdf_buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        pdf_buffer, pagesize=A4,
        leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=margin,
    )
    story = [Image(img_buffer, width=draw_w, height=draw_h)]
    doc.build(story)
    pdf_buffer.seek(0)
    return pdf_buffer


def compress_pdf_file(file_field, quality=90):
    """Recompresses an already-PDF file by rasterising every page and
    rebuilding a new PDF from those pages at a quality-dependent DPI/JPEG
    compression — used for the 'Compress PDF' download option."""
    import pymupdf
    from PIL import Image as PILImage

    quality = max(1, min(100, int(quality or 90)))
    dpi = 60 + (quality / 100) * (200 - 60)
    zoom = dpi / 72
    jpeg_quality = max(20, min(95, quality))

    if file_field.size > 10 * 1024 * 1024:
        raise ValueError('PDF exceeds the 10 MB processing limit.')
    with file_field.open('rb') as fh:
        data = fh.read()
    src = pymupdf.open(stream=data, filetype='pdf')
    if src.page_count > MAX_PDF_PAGES:
        src.close()
        raise ValueError(f'PDFs may contain no more than {MAX_PDF_PAGES} pages.')
    page_images = []
    try:
        for page in src:
            pix = page.get_pixmap(matrix=_bounded_zoom(page, zoom))
            img = PILImage.open(io.BytesIO(pix.tobytes('png'))).convert('RGB')
            buf = io.BytesIO()
            img.save(buf, format='JPEG', quality=jpeg_quality, optimize=True)
            buf.seek(0)
            page_images.append((buf, img.size))
    finally:
        src.close()

    margin = 10 * mm
    pdf_buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        pdf_buffer, pagesize=A4,
        leftMargin=margin, rightMargin=margin, topMargin=margin, bottomMargin=margin,
    )
    page_w, page_h = A4
    frame_padding = 6
    safety = 4
    max_w = page_w - 2 * margin - 2 * frame_padding - safety
    max_h = page_h - 2 * margin - 2 * frame_padding - safety

    story = []
    for i, (buf, (w, h)) in enumerate(page_images):
        scale = min(max_w / w, max_h / h, 1.0) if w and h else 1.0
        story.append(Image(buf, width=w * scale, height=h * scale))
        if i < len(page_images) - 1:
            story.append(PageBreak())
    doc.build(story)
    pdf_buffer.seek(0)
    return pdf_buffer


def _styles():
    ss = getSampleStyleSheet()
    ss.add(ParagraphStyle(name='V2LTitle', fontSize=18, textColor=BRAND_BLUE, spaceAfter=2, fontName='Helvetica-Bold'))
    ss.add(ParagraphStyle(name='V2LSubtitle', fontSize=10, textColor=GREY, spaceAfter=10))
    ss.add(ParagraphStyle(name='V2LSection', fontSize=12, textColor=DARK, spaceBefore=14, spaceAfter=6, fontName='Helvetica-Bold'))
    ss.add(ParagraphStyle(name='V2LBody', fontSize=9.5, textColor=DARK, leading=14))
    ss.add(ParagraphStyle(name='V2LMuted', fontSize=8.5, textColor=GREY))
    return ss


def generate_application_pdf(application):
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4,
        topMargin=18 * mm, bottomMargin=18 * mm, leftMargin=18 * mm, rightMargin=18 * mm,
    )
    styles = _styles()
    story = []

    # Header
    story.append(Paragraph('V2L — E-Sevai', styles['V2LTitle']))
    story.append(Paragraph('Government Service Assistance — Application Summary', styles['V2LSubtitle']))
    story.append(HRFlowable(width='100%', thickness=1, color=LIGHT, spaceAfter=10))

    def kv_table(rows):
        t = Table(rows, colWidths=[45 * mm, 125 * mm])
        t.setStyle(TableStyle([
            ('FONTSIZE', (0, 0), (-1, -1), 9.5),
            ('TEXTCOLOR', (0, 0), (0, -1), GREY),
            ('TEXTCOLOR', (1, 0), (1, -1), DARK),
            ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
        ]))
        return t

    story.append(Paragraph('Application Details', styles['V2LSection']))
    story.append(kv_table([
        ['Application Number', application.application_number],
        ['Service', application.service.name],
        ['Category', application.service.category.name],
        ['Status', application.get_status_display()],
        ['Submitted On', application.submitted_at.strftime('%d %b %Y, %I:%M %p') if application.submitted_at else '—'],
    ]))

    story.append(Paragraph('Applicant Information', styles['V2LSection']))
    story.append(kv_table([
        ['Name', application.applicant_name],
        ['Mobile', application.applicant_mobile],
        ['Email', application.applicant_email or '—'],
        ['Address', application.applicant_address or '—'],
    ]))

    story.append(Paragraph('Beneficiary Information', styles['V2LSection']))
    story.append(kv_table([
        ['Name', application.beneficiary_name],
        ['Mobile', application.beneficiary_mobile or '—'],
        ['Relation', application.beneficiary_relation or 'Self'],
    ]))

    docs = list(application.documents.all())
    if docs:
        story.append(Paragraph('Submitted Documents', styles['V2LSection']))
        rows = [['Document', 'Required', 'Status']]
        for d in docs:
            rows.append([d.document_name, 'Yes' if d.is_required else 'No', d.get_verification_status_display()])
        t = Table(rows, colWidths=[85 * mm, 30 * mm, 55 * mm])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), LIGHT),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('GRID', (0, 0), (-1, -1), 0.5, LIGHT),
        ]))
        story.append(t)

    # Note: hasattr() only swallows AttributeError, but a reverse OneToOneField
    # accessor with no related row raises RelatedObjectDoesNotExist (a subclass
    # of DoesNotExist, not AttributeError) — so hasattr() alone does NOT safely
    # detect "no payment yet" / "no signature yet" and would crash here instead.
    try:
        payment = application.payment
    except ESevaiPayment.DoesNotExist:
        payment = None
    if payment is not None:
        story.append(Paragraph('Payment Details', styles['V2LSection']))
        story.append(kv_table([
            ['Amount', f'₹ {payment.amount}'],
            ['Payment Status', payment.get_payment_status_display()],
        ]))

    try:
        signature = application.signature
    except ESevaiDigitalSignature.DoesNotExist:
        signature = None
    if signature is not None and signature.signature_image:
        story.append(Paragraph('Digital Signature', styles['V2LSection']))
        sig_added = False
        try:
            from PIL import Image as PILImage
            with signature.signature_image.open('rb') as fh:
                PILImage.open(fh).verify()
            img = Image(signature.signature_image.path, width=50 * mm, height=20 * mm)
            story.append(img)
            sig_added = True
        except Exception:
            sig_added = False
        if not sig_added:
            story.append(Paragraph('(signature on file)', styles['V2LMuted']))

    story.append(Spacer(1, 14))
    story.append(HRFlowable(width='100%', thickness=1, color=LIGHT))
    story.append(Paragraph(
        'This is a system-generated summary of your E-Sevai application. '
        'For queries, contact your assigned member or the V2L support team.',
        styles['V2LMuted'],
    ))

    doc.build(story)
    buf.seek(0)
    return buf
