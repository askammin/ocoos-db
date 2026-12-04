"""Offline recognition of rasterized PDFs with normalized word bounds."""
import io
import os
import re
import sys
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from statistics import mean, median

from common import DatabaseError, require_names


LANGUAGES = {"eng": "en-US", "deu": "de-DE", "fra": "fr-FR", "ita": "it-IT", "spa": "es-ES"}


@dataclass(frozen=True)
class Word:
    text: str
    confidence: float
    left: float
    top: float
    right: float
    bottom: float

    @property
    def middle(self):
        return (self.top + self.bottom) / 2


def page_numbers(selector, total):
    if not selector:
        return range(1, total + 1)
    result = set()
    for field in selector.split(","):
        match = re.fullmatch(r"\s*(\d+)(?:\s*-\s*(\d+))?\s*", field)
        if not match:
            raise DatabaseError("Enter one-based pages or ranges, such as 1,3-5.")
        first = int(match[1])
        last = int(match[2] or first)
        if not 1 <= first <= last <= total:
            raise DatabaseError(f"Choose pages between 1 and {total}.")
        result.update(range(first, last + 1))
    return sorted(result)


def language_codes(languages):
    codes = (languages or "eng").lower().split("+")
    if any(code not in LANGUAGES for code in codes) or len(set(codes)) != len(codes):
        raise DatabaseError("Choose a supported OCR language: English, German, French, Italian or Spanish.")
    return codes


def apple_words(image, codes, _dpi):
    from Foundation import NSData, NSDictionary
    from Vision import VNImageRequestHandler, VNRecognizeTextRequest, VNRequestTextRecognitionLevelAccurate

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    pixels = buffer.getvalue()
    payload = NSData.dataWithBytes_length_(pixels, len(pixels))
    handler = VNImageRequestHandler.alloc().initWithData_options_(payload, NSDictionary.dictionary())
    request = VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(VNRequestTextRecognitionLevelAccurate)
    request.setRecognitionLanguages_([LANGUAGES[code] for code in codes])
    request.setUsesLanguageCorrection_(False)
    request.setUsesCPUOnly_(True)
    okay, error = handler.performRequests_error_([request], None)
    if not okay:
        description = str(error.localizedDescription()) if error else "recognition failed"
        raise DatabaseError(f"Apple Vision OCR: {description}")
    for observation in request.results():
        candidates = observation.topCandidates_(1)
        if not candidates:
            continue
        candidate = candidates[0]
        text = str(candidate.string())
        bounds = observation.boundingBox()
        for match in re.finditer(r"\S+", text):
            start = len(text[:match.start()].encode("utf-16-le")) // 2
            length = len(match[0].encode("utf-16-le")) // 2
            segment, _ = candidate.boundingBoxForRange_error_((start, length), None)
            if segment:
                box = segment.boundingBox()
                left, right = box.origin.x, box.origin.x + box.size.width
            else:
                box = bounds
                left = box.origin.x + box.size.width * match.start() / len(text)
                right = box.origin.x + box.size.width * match.end() / len(text)
            yield Word(match[0], candidate.confidence() * 100, left, 1 - box.origin.y - box.size.height,
                       right, 1 - box.origin.y)


@contextmanager
def tesseract_reader(codes):
    from tesserocr import OEM, PSM, RIL, PyTessBaseAPI

    package = Path(__file__).resolve().parent
    data = Path(os.environ.get("OCOOS_DB_TESSDATA") or package / "tessdata")
    if not data.is_dir():
        data = package.parents[1] / ".tessdata"
    if any(not (data / f"{code}.traineddata").is_file() for code in codes):
        raise DatabaseError("Offline OCR language data is missing. Install the matching Ocoos DB OCR data.")
    with PyTessBaseAPI(path=str(data), lang="+".join(codes), oem=OEM.LSTM_ONLY, psm=PSM.AUTO) as api:
        def recognize(image, dpi):
            api.SetImage(image)
            api.SetSourceResolution(dpi)
            api.Recognize()
            result = api.GetIterator()
            if not result:
                return
            width, height = image.size
            while True:
                text = (result.GetUTF8Text(RIL.WORD) or "").strip()
                bounds = result.BoundingBox(RIL.WORD)
                if text and bounds:
                    left, top, right, bottom = bounds
                    yield Word(text, result.Confidence(RIL.WORD), left / width, top / height,
                               right / width, bottom / height)
                if not result.Next(RIL.WORD):
                    break
        yield recognize


@contextmanager
def reader(codes):
    use_vision = sys.platform == "darwin"
    fallback = None
    with ExitStack() as stack:
        def recognize(image, dpi):
            nonlocal use_vision, fallback
            if use_vision:
                try:
                    return list(apple_words(image, codes, dpi))
                except (DatabaseError, ImportError, ValueError):
                    use_vision = False
            if fallback is None:
                fallback = stack.enter_context(tesseract_reader(codes))
            return list(fallback(image, dpi))

        yield recognize


def lines(words):
    if not words:
        return
    tolerance = max(0.0015, median(word.bottom - word.top for word in words) * 0.58)
    current = []
    center = 0.0
    for word in sorted(words, key=lambda word: (word.middle, word.left)):
        if current and word.middle - center > tolerance:
            yield sorted(current, key=lambda word: word.left)
            current = []
        current.append(word)
        center = mean(item.middle for item in current)
    if current:
        yield sorted(current, key=lambda word: word.left)


def recognized_pages(path, options):
    import pypdfium2

    codes = language_codes(options.ocr_language)
    dpi = int(options.ocr_dpi or 240)
    if not 120 <= dpi <= 400:
        raise DatabaseError("Choose an OCR resolution between 120 and 400 DPI.")
    rotation = int(options.ocr_rotation or 0)
    if rotation not in {0, 90, 180, 270}:
        raise DatabaseError("Choose an OCR rotation of 0, 90, 180 or 270 degrees.")
    with closing(pypdfium2.PdfDocument(path)) as pdf, reader(codes) as recognize:
        for number in page_numbers(options.ocr_pages, len(pdf)):
            with closing(pdf[number - 1]) as page:
                width, height = page.get_size()
                # Keep unusually large sheet sizes within a predictable raster budget.
                page_dpi = min(dpi, int(72 * (24_000_000 / (width * height)) ** 0.5))
                if page_dpi < 72:
                    raise DatabaseError(f"Page {number} is too large to rasterize for OCR.")
                with closing(page.render(scale=page_dpi / 72, rotation=rotation)) as bitmap:
                    with bitmap.to_pil() as image:
                        words = list(recognize(image, page_dpi))
            yield number, list(lines(words))


def stage_ocr(db, path, options):
    from sources import create_input_table

    pages = recognized_pages(path, options)
    if options.report_mode == "ocr":
        def text_rows():
            any_text = False
            for page, groups in pages:
                for index, group in enumerate(groups, 1):
                    any_text = True
                    yield (page, index, " ".join(word.text for word in group),
                           round(mean(word.confidence for word in group), 1))
            if not any_text:
                raise DatabaseError("OCR found no readable text on the selected pages.")
        with closing(pages):
            create_input_table(db, ("page", "line", "text", "confidence"), text_rows())
        return

    from bisect import bisect_right

    try:
        boundaries = [float(value) / 100 for value in (options.ocr_columns or "").split(",")]
    except ValueError as error:
        raise DatabaseError("Enter comma-separated column boundaries as percentages, such as 30,65.") from error
    if not boundaries or any(not 0 < value < 1 for value in boundaries) or boundaries != sorted(set(boundaries)):
        raise DatabaseError("Use distinct, increasing column boundaries between 0 and 100.")
    columns = len(boundaries) + 1

    def parsed_rows():
        for page, groups in pages:
            for index, group in enumerate(groups, 1):
                cells = [[] for _ in range(columns)]
                for word in group:
                    slot = bisect_right(boundaries, (word.left + word.right) / 2)
                    cells[slot].append(word.text)
                yield ([" ".join(cell) for cell in cells], page, index,
                       round(mean(word.confidence for word in group), 1))

    with closing(pages):
        data = parsed_rows()
        header = None
        if options.ocr_header:
            first = next(data, None)
            if first is None or any(not value for value in first[0]):
                raise DatabaseError("The first OCR line does not fill every column. Adjust boundaries or skip the header.")
            header = first[0]
        names = header or [f"column_{index}" for index in range(1, columns + 1)]
        full = [*names, "_ocr_page", "_ocr_line", "_ocr_confidence"]
        require_names(full, case_sensitive=False)

        def data_rows():
            any_text = False
            for row, page, index, confidence in data:
                if header is not None and row == header:
                    continue
                any_text = True
                yield (*row, page, index, confidence)
            if not any_text:
                raise DatabaseError("OCR found no data rows on the selected pages.")

        create_input_table(db, full, data_rows())
