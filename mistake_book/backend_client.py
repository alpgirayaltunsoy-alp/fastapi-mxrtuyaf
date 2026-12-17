import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


def _post_json(backend_url, endpoint, payload):
    base_url = backend_url.strip().rstrip("/")
    parsed_url = urlparse(base_url)
    if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
        raise ValueError("Ayarlar bölümüne geçerli bir backend adresi girin.")
    body = json.dumps(payload).encode("utf-8")
    request = Request(
        base_url + endpoint,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=60) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        try:
            details = json.loads(error.read().decode("utf-8")).get("detail")
        except (UnicodeDecodeError, json.JSONDecodeError):
            details = None
        raise RuntimeError(details or "Backend isteği başarısız oldu.") from error
    except (URLError, TimeoutError) as error:
        raise RuntimeError(
            "Backend'e ulaşılamadı. Backend adresini ve internet bağlantınızı kontrol edin."
        ) from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RuntimeError("Backend geçersiz yanıt verdi.") from error
    if not isinstance(result, dict):
        raise RuntimeError("Backend beklenen JSON nesnesini döndürmedi.")
    return result


def analyze_question(backend_url, question_text, subject, grade):
    result = _post_json(
        backend_url,
        "/analyze",
        {"question_text": question_text, "subject": subject, "grade": grade},
    )
    return result


def generate_exam(backend_url, subject, grade, topic, question_count):
    return _post_json(
        backend_url,
        "/generate-exam",
        {
            "subject": subject,
            "grade": grade,
            "topic": topic,
            "question_count": question_count,
        },
    )
