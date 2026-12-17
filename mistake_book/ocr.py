from pathlib import Path

from PIL import Image, ImageChops, ImageOps
import pytesseract


def extract_text(image_path, crop_box=None):
    path = Path(image_path)
    if not path.is_file():
        raise FileNotFoundError("Seçilen görsel dosyası bulunamadı.")
    try:
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source).convert("RGB")
            if crop_box is not None:
                left, top, right, bottom = crop_box
                if right <= left or bottom <= top:
                    raise ValueError("Seçilen kırpma alanı boş.")
                image = image.crop((left, top, right, bottom))
            image = ImageOps.autocontrast(image)
            background = Image.new("RGB", image.size, "white")
            difference = ImageChops.difference(image, background).convert("L")
            bounds = difference.point(lambda value: 255 if value > 20 else 0).getbbox()
            if bounds:
                image = image.crop(bounds)
            text = pytesseract.image_to_string(image, lang="tur+eng")
    except pytesseract.TesseractNotFoundError as error:
        raise RuntimeError(
            "Tesseract OCR bulunamadı. Tesseract ve tur/eng dil paketlerini "
            "kurup uygulamayı yeniden başlatın."
        ) from error
    except OSError as error:
        raise ValueError("Görsel açılamadı veya desteklenmiyor.") from error

    if not text.strip():
        raise ValueError("Görselden metin okunamadı. Daha net görsel seçin.")
    return text.strip()
