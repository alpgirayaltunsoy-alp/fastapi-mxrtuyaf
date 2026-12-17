import logging
import os
import re

import stripe
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, EmailStr, Field
from dotenv import load_dotenv

from mistake_book.ai_service import analyze_question, generate_exam


load_dotenv()
logger = logging.getLogger(__name__)
app = FastAPI(title="Akıllı Hata Defteri Ödeme Servisi")
stripe.api_key = os.environ.get("STRIPE_SECRET_KEY", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
PRICE_ID = os.environ.get("STRIPE_PRICE_ID", "")
SUCCESS_URL = os.environ.get(
    "STRIPE_SUCCESS_URL", "https://example.com/payment-success"
)
CANCEL_URL = os.environ.get("STRIPE_CANCEL_URL", "https://example.com/payment-cancel")
WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
SESSION_ID_PATTERN = re.compile(r"^cs_(test|live)_[A-Za-z0-9]+$")


class CheckoutRequest(BaseModel):
    email: EmailStr


class AnalyzeRequest(BaseModel):
    question_text: str = Field(min_length=1, max_length=20000)
    subject: str = Field(min_length=1, max_length=100)
    grade: str = Field(min_length=1, max_length=100)


class ExamRequest(BaseModel):
    subject: str = Field(min_length=1, max_length=100)
    grade: str = Field(min_length=1, max_length=100)
    topic: str = Field(min_length=1, max_length=200)
    question_count: int = Field(default=10, ge=5, le=20)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/analyze")
def analyze(request: AnalyzeRequest):
    if not GEMINI_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="Backend yapılandırmasında GEMINI_API_KEY eksik.",
        )
    try:
        return analyze_question(
            GEMINI_API_KEY, request.question_text, request.subject, request.grade
        )
    except (ValueError, RuntimeError) as error:
        logger.exception("Gemini analyze request failed")
        raise HTTPException(status_code=502, detail=str(error)) from error
    except Exception as error:
        logger.exception("Unexpected Gemini analyze failure")
        raise HTTPException(status_code=502, detail="Gemini analizi başarısız oldu.") from error


@app.post("/generate-exam")
def create_exam(request: ExamRequest):
    if not GEMINI_API_KEY:
        raise HTTPException(
            status_code=503,
            detail="Backend yapılandırmasında GEMINI_API_KEY eksik.",
        )
    try:
        return generate_exam(
            GEMINI_API_KEY,
            request.subject,
            request.grade,
            request.topic,
            request.question_count,
        )
    except (ValueError, RuntimeError) as error:
        logger.exception("Gemini exam generation failed")
        raise HTTPException(status_code=502, detail=str(error)) from error
    except Exception as error:
        logger.exception("Unexpected Gemini exam generation failure")
        raise HTTPException(status_code=502, detail="Gemini denemesi oluşturulamadı.") from error


@app.post("/checkout-session")
def create_checkout_session(request: CheckoutRequest):
    if not stripe.api_key or not PRICE_ID:
        raise HTTPException(
            status_code=503,
            detail="Stripe yapılandırması eksik; STRIPE_SECRET_KEY ve STRIPE_PRICE_ID gerekli.",
        )
    try:
        session = stripe.checkout.Session.create(
            mode="subscription",
            customer_email=request.email,
            line_items=[{"price": PRICE_ID, "quantity": 1}],
            success_url=SUCCESS_URL,
            cancel_url=CANCEL_URL,
            client_reference_id=request.email,
        )
    except stripe.StripeError as error:
        raise HTTPException(status_code=502, detail="Stripe Checkout oluşturulamadı.") from error
    if not session.url or not session.id:
        raise HTTPException(status_code=502, detail="Stripe Checkout geçersiz yanıt verdi.")
    return {"url": session.url, "session_id": session.id}


@app.get("/checkout-status/{session_id}")
def checkout_status(session_id: str):
    if not SESSION_ID_PATTERN.fullmatch(session_id):
        raise HTTPException(status_code=400, detail="Checkout oturumu geçersiz.")
    if not stripe.api_key:
        raise HTTPException(status_code=503, detail="Stripe yapılandırması eksik.")
    try:
        session = stripe.checkout.Session.retrieve(
            session_id, expand=["subscription"]
        )
    except stripe.StripeError as error:
        raise HTTPException(status_code=502, detail="Stripe oturumu doğrulanamadı.") from error
    subscription = session.subscription
    status = getattr(subscription, "status", None)
    active = session.payment_status in ("paid", "no_payment_required") and status in (
        "active",
        "trialing",
    )
    return {"active": bool(active)}


@app.post("/stripe-webhook")
async def stripe_webhook(request: Request):
    if not WEBHOOK_SECRET:
        raise HTTPException(status_code=503, detail="Webhook yapılandırması eksik.")
    payload = await request.body()
    signature = request.headers.get("stripe-signature")
    try:
        stripe.Webhook.construct_event(payload, signature, WEBHOOK_SECRET)
    except (ValueError, stripe.SignatureVerificationError) as error:
        raise HTTPException(status_code=400, detail="Webhook imzası geçersiz.") from error
    return {"received": True}
