import json
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from PySide6.QtCore import QThread, Signal


def _request_json(url, payload=None, timeout=20):
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST" if body is not None else "GET",
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError) as error:
        raise RuntimeError(
            "Ödeme servisine ulaşılamadı. Backend adresini ve bağlantınızı kontrol edin."
        ) from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise RuntimeError("Ödeme servisi geçersiz yanıt verdi.") from error
    return result


def create_checkout(backend_url, email):
    result = _request_json(
        backend_url.rstrip("/") + "/checkout-session", {"email": email}
    )
    if not result.get("url") or not result.get("session_id"):
        raise RuntimeError("Ödeme servisi Checkout oturumu oluşturamadı.")
    return result


def check_subscription(backend_url, session_id):
    result = _request_json(
        backend_url.rstrip("/") + "/checkout-status/" + session_id, timeout=4
    )
    return bool(result.get("active"))


class SubscriptionPollWorker(QThread):
    activated = Signal()
    timed_out = Signal(str)

    def __init__(
        self,
        backend_url,
        session_id,
        interval_seconds=3,
        timeout_seconds=600,
        parent=None,
    ):
        super().__init__(parent)
        self.backend_url = backend_url
        self.session_id = session_id
        self.interval_seconds = interval_seconds
        self.timeout_seconds = timeout_seconds

    def run(self):
        deadline = time.monotonic() + self.timeout_seconds
        last_error = ""
        while not self.isInterruptionRequested() and time.monotonic() < deadline:
            try:
                if check_subscription(self.backend_url, self.session_id):
                    self.activated.emit()
                    return
                last_error = ""
            except RuntimeError as error:
                last_error = str(error)

            remaining = deadline - time.monotonic()
            if remaining > 0:
                self.msleep(min(int(self.interval_seconds * 1000), int(remaining * 1000)))

        if not self.isInterruptionRequested():
            self.timed_out.emit(last_error)
